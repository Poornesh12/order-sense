"""Versioned event contracts published to EventBridge. JSON Schemas live in docs/events/."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, PlainSerializer, WithJsonSchema

SOURCE = "ordersense.orders"
SCHEMA_VERSION = "1.0"
MAX_DETAIL_BYTES = 256 * 1024

# Money is always a 2-decimal string in events ("12.50"), never a float.
Money = Annotated[
    Decimal,
    PlainSerializer(lambda d: f"{d:.2f}", return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "pattern": r"^-?\d+\.\d{2}$", "examples": ["12.50"]}),
]

EventType = Literal["OrderPlaced", "OrderCancelled"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Ref(_Model):
    id: int
    code: str
    name: str


class UserRef(_Model):
    id: int
    name: str


class EventLine(_Model):
    sku: str
    product_name: str
    quantity: int
    unit_price: Money
    line_amount: Money


class OrderSnapshot(_Model):
    order_id: uuid.UUID
    order_number: str
    status: Literal["DRAFT", "PLACED", "CANCELLED"]
    delivery_date: date
    currency: str
    delivery_location: Ref
    route: Ref
    account: Ref
    total_quantity: int
    total_amount: Money
    notes: str | None
    placed_at: datetime | None
    placed_by: UserRef | None
    source: Literal["ui", "assistant", "system"]
    lines: list[EventLine]


class Cancellation(_Model):
    reason: str
    cancelled_at: datetime
    cancelled_by: UserRef


class OrderEventDetail(_Model):
    schema_version: Literal["1.0"] = SCHEMA_VERSION
    event_id: uuid.UUID
    occurred_at: datetime
    correlation_id: str | None
    order: OrderSnapshot
    cancellation: Cancellation | None = None


class OrderPlacedDetail(OrderEventDetail):
    """Detail of an `OrderPlaced` event."""


class OrderCancelledDetail(OrderEventDetail):
    """Detail of an `OrderCancelled` event (`cancellation` is always set)."""

    cancellation: Cancellation


DETAIL_MODELS: dict[str, type[OrderEventDetail]] = {
    "OrderPlaced": OrderPlacedDetail,
    "OrderCancelled": OrderCancelledDetail,
}

SCHEMA_FILES = {"OrderPlaced": "order-placed.v1.json", "OrderCancelled": "order-cancelled.v1.json"}


def json_schemas() -> dict[str, dict]:
    """File name -> JSON Schema for every published event type (committed under docs/events/)."""
    out = {}
    for event_type, model in DETAIL_MODELS.items():
        schema = model.model_json_schema(mode="serialization")
        schema["title"] = f"{event_type} detail (schema {SCHEMA_VERSION})"
        schema["x-eventbridge"] = {"source": SOURCE, "detail-type": event_type}
        out[SCHEMA_FILES[event_type]] = schema
    from app.events.inbound.contracts import json_schemas as inbound_schemas

    return {**out, **inbound_schemas()}
