"""Pure ordering rules: delivery dates, cutoffs, line validation and suggestions.

Nothing here touches the database or reads the clock: `today`/`now` are always passed in, so every
rule is deterministic and unit-tested without infrastructure. Services and agent tools both use them.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, Protocol
from zoneinfo import ZoneInfo

from app.core.errors_ordering import (
    CutoffPassedError,
    InvalidDeliveryDateError,
    InvalidQuantityError,
    ProductNotOnMenuError,
    ProductUnavailableOnDateError,
)
from app.core.exceptions import ValidationAppError

CENT = Decimal("0.01")


class LocationRules(Protocol):
    delivery_weekdays: list[int]  # ISO 1=Mon..7=Sun
    cutoff_days_before: int
    cutoff_time: time


# ---------------------------------------------------------------- delivery dates and cutoffs


def delivery_dates(
    location: LocationRules, exceptions: set[date], today: date, horizon_days: int
) -> list[date]:
    """Dates from today to today + horizon on which the location receives deliveries."""
    weekdays = set(location.delivery_weekdays)
    days = (today + timedelta(days=i) for i in range(horizon_days + 1))
    return [d for d in days if d.isoweekday() in weekdays and d not in exceptions]


def cutoff_at(location: LocationRules, delivery_date: date, tz: ZoneInfo) -> datetime:
    """Local wall-clock cutoff. ZoneInfo picks the right UTC offset on each side of a DST change."""
    day = delivery_date - timedelta(days=location.cutoff_days_before)
    return datetime.combine(day, location.cutoff_time, tzinfo=tz)


def check_delivery_date(
    location: LocationRules, d: date, exceptions: set[date], today: date, horizon_days: int
) -> None:
    reason = None
    if d < today:
        reason = "IN_THE_PAST"
    elif d > today + timedelta(days=horizon_days):
        reason = "OUTSIDE_HORIZON"
    elif d.isoweekday() not in set(location.delivery_weekdays):
        reason = "NOT_A_DELIVERY_DAY"
    elif d in exceptions:
        reason = "SERVICE_EXCEPTION"
    if reason:
        raise InvalidDeliveryDateError(
            f"{d.isoformat()} is not a delivery date for this location ({reason.lower().replace('_', ' ')})",
            {"reason": reason, "delivery_date": d.isoformat()},
        )


def check_before_cutoff(location: LocationRules, d: date, now: datetime, tz: ZoneInfo) -> None:
    cutoff = cutoff_at(location, d, tz)
    if now >= cutoff:
        raise CutoffPassedError(
            f"The cutoff for {d.isoformat()} was {cutoff.isoformat()}", {"cutoff_at": cutoff.isoformat()}
        )


# ---------------------------------------------------------------- line validation


@dataclass(frozen=True)
class MenuEntry:
    product_id: int
    sku: str
    name: str
    unit_price: Decimal
    min_qty: int | None
    max_qty: int | None
    par_qty: int | None
    is_available: bool
    unavailable_reason: str | None = None  # production can't make it on the order's delivery date


@dataclass(frozen=True)
class LineInput:
    product_id: int | None = None
    sku: str | None = None
    quantity: int | float | Decimal = 0


@dataclass(frozen=True)
class ValidatedLine:
    product_id: int
    sku: str
    quantity: int
    unit_price: Decimal

    @property
    def line_amount(self) -> Decimal:
        return (self.unit_price * self.quantity).quantize(CENT)


def validate_lines(lines: Iterable[LineInput], menu: dict[int, MenuEntry]) -> list[ValidatedLine]:
    """Resolve, validate and price lines. Collects every problem, then raises one error.

    Lines with quantity 0 are dropped. Lines may name a product by id or by SKU.
    """
    by_sku = {m.sku.upper(): m for m in menu.values()}
    not_on_menu: list[str] = []
    unavailable: list[dict] = []
    bad_qty: list[dict] = []
    seen: set[int] = set()
    duplicates: list[str] = []
    result: list[ValidatedLine] = []

    for line in lines:
        entry = menu.get(line.product_id) if line.product_id is not None else None
        if entry is None and line.sku:
            entry = by_sku.get(line.sku.upper())
        if entry is None or not entry.is_available:
            not_on_menu.append(entry.sku if entry else (line.sku or f"product:{line.product_id}"))
            continue
        if entry.product_id in seen:
            duplicates.append(entry.sku)
            continue
        if entry.unavailable_reason is not None and Decimal(str(line.quantity)) > 0:
            unavailable.append({"sku": entry.sku, "name": entry.name, "reason": entry.unavailable_reason})
            continue
        seen.add(entry.product_id)

        q = Decimal(str(line.quantity))
        problem = None
        if q != q.to_integral_value():
            problem = "not a whole number"
        elif q < 0:
            problem = "negative"
        elif q > 0 and entry.min_qty is not None and q < entry.min_qty:
            problem = f"below minimum {entry.min_qty}"
        elif entry.max_qty is not None and q > entry.max_qty:
            problem = f"above maximum {entry.max_qty}"
        if problem:
            bad_qty.append(
                {
                    "sku": entry.sku,
                    "quantity": float(q) if q != q.to_integral_value() else int(q),
                    "min_qty": entry.min_qty,
                    "max_qty": entry.max_qty,
                    "problem": problem,
                }
            )
            continue
        if q > 0:
            result.append(ValidatedLine(entry.product_id, entry.sku, int(q), entry.unit_price))

    if duplicates:
        raise ValidationAppError("A product appears more than once", {"skus": sorted(set(duplicates))})
    if unavailable:
        raise ProductUnavailableOnDateError(
            "Some products can't be made for this delivery date", {"products": unavailable}
        )
    if not_on_menu:
        raise ProductNotOnMenuError(
            "Some products are not on this location's menu or not available", {"skus": not_on_menu}
        )
    if bad_qty:
        raise InvalidQuantityError("Some quantities are outside the allowed limits", {"lines": bad_qty})
    return result


def totals(lines: Iterable[ValidatedLine]) -> tuple[int, Decimal]:
    lines = list(lines)
    return sum(line.quantity for line in lines), sum((line.line_amount for line in lines), Decimal("0.00"))


# ---------------------------------------------------------------- suggestions

Basis = Literal["history", "par", "none"]


@dataclass(frozen=True)
class Suggestion:
    product_id: int
    sku: str
    quantity: int
    basis: Basis
    history: list[int] = field(default_factory=list)


def round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def clamp(qty: int, entry: MenuEntry) -> int:
    if qty <= 0:
        return 0
    if entry.min_qty is not None:
        qty = max(qty, entry.min_qty)
    if entry.max_qty is not None:
        qty = min(qty, entry.max_qty)
    return qty


def suggest(menu: Iterable[MenuEntry], history: dict[int, list[int]], order_count: int) -> list[Suggestion]:
    """`history[product_id]` = quantities in each of the last `order_count` qualifying orders
    (same weekday, last 8 weeks, at most 4), with 0 where the product was not ordered."""
    out = []
    for entry in sorted(menu, key=lambda m: m.sku):
        if not entry.is_available or entry.unavailable_reason is not None:
            continue
        if order_count > 0:
            qtys = history.get(entry.product_id, [])
            qtys = qtys + [0] * (order_count - len(qtys))
            raw = round_half_up(Decimal(sum(qtys)) / Decimal(order_count))
            out.append(Suggestion(entry.product_id, entry.sku, clamp(raw, entry), "history", qtys))
        elif entry.par_qty:
            out.append(Suggestion(entry.product_id, entry.sku, clamp(entry.par_qty, entry), "par"))
        else:
            out.append(Suggestion(entry.product_id, entry.sku, 0, "none"))
    return out
