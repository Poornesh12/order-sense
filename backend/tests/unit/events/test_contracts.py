import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from app.events.contracts import EventLine, OrderSnapshot, Ref, json_schemas
from app.events.outbox import build_detail
from app.events.worker import backoff_seconds

DOCS = Path(__file__).resolve().parents[3] / "docs" / "events"


def snapshot(lines: int = 1) -> OrderSnapshot:
    return OrderSnapshot(
        order_id=uuid.uuid4(),
        order_number="OS-2027-000001",
        status="PLACED",
        delivery_date=date(2027, 3, 10),
        currency="USD",
        delivery_location=Ref(id=1, code="L1", name="Loc"),
        route=Ref(id=1, code="R", name="R"),
        account=Ref(id=1, code="A", name="A"),
        total_quantity=2,
        total_amount=Decimal("12.5"),
        notes=None,
        placed_at=datetime(2027, 3, 9, tzinfo=UTC),
        placed_by=None,
        source="ui",
        lines=[
            EventLine(
                sku=f"S{i}",
                product_name="P",
                quantity=2,
                unit_price=Decimal("6.25"),
                line_amount=Decimal("12.5"),
            )
            for i in range(lines)
        ],
    )


def test_money_is_two_decimal_strings():
    detail = build_detail("OrderPlaced", uuid.uuid4(), snapshot())
    assert detail["order"]["total_amount"] == "12.50"
    assert detail["order"]["lines"][0]["unit_price"] == "6.25"
    assert detail["schema_version"] == "1.0" and detail["cancellation"] is None
    json.dumps(detail)  # fully JSON-serialisable


def test_committed_json_schemas_are_up_to_date():
    for name, schema in json_schemas().items():
        committed = json.loads((DOCS / name).read_text())
        assert committed == json.loads(json.dumps(schema, sort_keys=True)), (
            f"{name} is stale: run `python -m app.cli export-event-schemas`"
        )


def test_cancelled_schema_requires_cancellation():
    schema = json_schemas()["order-cancelled.v1.json"]
    assert "cancellation" in schema["required"]


def test_backoff_grows_and_caps():
    import random

    rng = random.Random(1)
    first = backoff_seconds(1, rng)
    assert 4 <= first <= 6
    assert 32 <= backoff_seconds(4, rng) <= 48  # 5 * 2^3 = 40 ± 20%
    assert backoff_seconds(30, rng) <= 15 * 60 * 1.2
