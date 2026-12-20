import asyncio
import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

import boto3
from botocore.config import Config

from app.core.config import get_settings
from app.events.contracts import SOURCE
from app.models import OutboxEvent


@dataclass(frozen=True)
class PublishResult:
    ok: bool
    error: str | None = None


class EventPublisher(Protocol):
    async def publish(self, events: list[OutboxEvent]) -> list[PublishResult]: ...


@lru_cache
def events_client():
    s = get_settings()
    return boto3.client(
        "events",
        endpoint_url=s.aws_endpoint_url or None,
        region_name=s.aws_region,
        config=Config(connect_timeout=3, read_timeout=10, retries={"max_attempts": 1}),
    )


def to_entry(event: OutboxEvent, bus: str) -> dict:
    return {
        "Source": SOURCE,
        "DetailType": event.event_type,
        "EventBusName": bus,
        "Time": event.created_at,
        "Detail": json.dumps(event.payload, separators=(",", ":")),
    }


class EventBridgePublisher:
    """boto3 is synchronous, so the call runs in a worker thread."""

    def __init__(self, client=None, bus: str | None = None):
        self.client = client or events_client()
        self.bus = bus or get_settings().event_bus_name

    async def publish(self, events: list[OutboxEvent]) -> list[PublishResult]:
        if not events:
            return []
        entries = [to_entry(e, self.bus) for e in events]
        try:
            response = await asyncio.to_thread(self.client.put_events, Entries=entries)
        except Exception as exc:  # network error, throttling, bad endpoint...
            return [PublishResult(False, f"{type(exc).__name__}: {exc}"[:500])] * len(events)
        out = []
        for item in response.get("Entries", []):
            if item.get("EventId"):
                out.append(PublishResult(True))
            else:
                out.append(PublishResult(False, f"{item.get('ErrorCode')}: {item.get('ErrorMessage')}"[:500]))
        return out


async def event_bus_reachable() -> bool:
    try:
        await asyncio.wait_for(
            asyncio.to_thread(events_client().describe_event_bus, Name=get_settings().event_bus_name),
            timeout=4,
        )
        return True
    except Exception:
        return False
