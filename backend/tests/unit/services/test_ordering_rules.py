from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.core.errors_ordering import (
    CutoffPassedError,
    InvalidDeliveryDateError,
    InvalidQuantityError,
    ProductNotOnMenuError,
)
from app.core.exceptions import ValidationAppError
from app.services import ordering_rules as rules

NY = ZoneInfo("America/New_York")


@dataclass
class Loc:
    delivery_weekdays: list[int]
    cutoff_days_before: int = 1
    cutoff_time: time = time(14, 0)


WEEKDAYS = Loc([1, 2, 3, 4, 5])


def entry(pid=1, sku="A", price="2.50", mn=None, mx=None, par=None, available=True):
    return rules.MenuEntry(pid, sku, f"Product {sku}", Decimal(price), mn, mx, par, available)


# --------------------------------------------------------------- delivery dates


def test_delivery_dates_respect_weekdays_exceptions_and_horizon():
    today = date(2027, 3, 8)  # Monday
    dates = rules.delivery_dates(WEEKDAYS, {date(2027, 3, 10)}, today, horizon_days=7)
    assert dates == [date(2027, 3, d) for d in (8, 9, 11, 12, 15)]


@pytest.mark.parametrize(
    ("d", "reason"),
    [
        (date(2027, 3, 7), "IN_THE_PAST"),
        (date(2027, 3, 27), "OUTSIDE_HORIZON"),
        (date(2027, 3, 13), "NOT_A_DELIVERY_DAY"),  # Saturday
        (date(2027, 3, 10), "SERVICE_EXCEPTION"),
    ],
)
def test_check_delivery_date_reasons(d, reason):
    with pytest.raises(InvalidDeliveryDateError) as exc:
        rules.check_delivery_date(WEEKDAYS, d, {date(2027, 3, 10)}, date(2027, 3, 8), 14)
    assert exc.value.details["reason"] == reason


def test_valid_delivery_date_passes():
    rules.check_delivery_date(WEEKDAYS, date(2027, 3, 9), set(), date(2027, 3, 8), 14)


def test_cutoff_is_local_wall_clock_across_dst():
    # US DST starts 2027-03-14 (Sun) and ends 2027-11-07 (Sun).
    spring = rules.cutoff_at(Loc([1], 1), date(2027, 3, 15), NY)  # cutoff Sunday 14 Mar, after the jump
    before = rules.cutoff_at(Loc([7], 1), date(2027, 3, 14), NY)  # cutoff Saturday 13 Mar
    assert spring.hour == 14 and spring.utcoffset().total_seconds() == -4 * 3600
    assert before.hour == 14 and before.utcoffset().total_seconds() == -5 * 3600
    autumn = rules.cutoff_at(Loc([1], 1), date(2027, 11, 8), NY)
    assert autumn.hour == 14 and autumn.utcoffset().total_seconds() == -5 * 3600


def test_cutoff_days_before():
    c = rules.cutoff_at(Loc([3], 2, time(16, 0)), date(2027, 3, 10), NY)
    assert (c.date(), c.time()) == (date(2027, 3, 8), time(16, 0))


def test_check_before_cutoff():
    loc = Loc([3])
    open_ = datetime(2027, 3, 9, 13, 59, tzinfo=NY)
    closed = datetime(2027, 3, 9, 14, 0, tzinfo=NY)
    rules.check_before_cutoff(loc, date(2027, 3, 10), open_, NY)
    with pytest.raises(CutoffPassedError) as exc:
        rules.check_before_cutoff(loc, date(2027, 3, 10), closed, NY)
    assert exc.value.details["cutoff_at"].startswith("2027-03-09T14:00:00-05:00")


# --------------------------------------------------------------- validation


MENU = {
    1: entry(1, "WRAP", "7.50", mn=2, mx=20),
    2: entry(2, "JUICE", "4.25", mx=10),
    3: entry(3, "GONE", available=False),
}


def test_validate_lines_by_id_or_sku_drops_zero_and_prices():
    out = rules.validate_lines(
        [rules.LineInput(product_id=1, quantity=3), rules.LineInput(sku="juice", quantity=2.0)],
        MENU,
    )
    assert [(v.sku, v.quantity) for v in out] == [("WRAP", 3), ("JUICE", 2)]
    assert out[0].line_amount == Decimal("22.50")
    assert rules.totals(out) == (5, Decimal("31.00"))


def test_zero_quantity_lines_are_dropped():
    assert rules.validate_lines([rules.LineInput(product_id=1, quantity=0)], MENU) == []


def test_not_on_menu_and_unavailable_listed_together():
    with pytest.raises(ProductNotOnMenuError) as exc:
        rules.validate_lines(
            [rules.LineInput(sku="NOPE", quantity=1), rules.LineInput(product_id=3, quantity=1)], MENU
        )
    assert exc.value.details["skus"] == ["NOPE", "GONE"]


def test_quantity_problems_collected():
    with pytest.raises(InvalidQuantityError) as exc:
        rules.validate_lines(
            [rules.LineInput(product_id=1, quantity=1), rules.LineInput(product_id=2, quantity=11)], MENU
        )
    problems = {x["sku"]: x["problem"] for x in exc.value.details["lines"]}
    assert problems == {"WRAP": "below minimum 2", "JUICE": "above maximum 10"}


@pytest.mark.parametrize("qty", [-1, 2.5])
def test_negative_or_fractional_rejected(qty):
    with pytest.raises(InvalidQuantityError):
        rules.validate_lines([rules.LineInput(product_id=2, quantity=qty)], MENU)


def test_duplicates_rejected():
    with pytest.raises(ValidationAppError):
        rules.validate_lines(
            [rules.LineInput(product_id=2, quantity=1), rules.LineInput(sku="JUICE", quantity=2)], MENU
        )


# --------------------------------------------------------------- suggestions


def test_suggest_from_history_rounds_half_up_and_counts_missing_as_zero():
    menu = [entry(1, "A"), entry(2, "B")]
    out = {s.sku: s for s in rules.suggest(menu, {1: [3, 2], 2: [5, 0, 0, 0]}, order_count=4)}
    assert (out["A"].quantity, out["A"].history) == (1, [3, 2, 0, 0])  # 5/4 = 1.25 -> 1
    assert out["B"].quantity == 1 and out["B"].basis == "history"  # 5/4
    out2 = {s.sku: s for s in rules.suggest(menu, {1: [3, 2]}, order_count=2)}
    assert out2["A"].quantity == 3  # 2.5 -> 3 (half up, not banker's)


def test_suggest_clamps_and_falls_back_to_par():
    menu = [entry(1, "A", mn=4, mx=6, par=5), entry(2, "B", par=None)]
    hist = {s.sku: s for s in rules.suggest(menu, {1: [1, 2]}, order_count=2)}
    assert hist["A"].quantity == 4  # 1.5 -> 2 -> clamped up to min 4
    assert rules.suggest(menu, {1: [20, 20]}, order_count=2)[0].quantity == 6
    par = {s.sku: s for s in rules.suggest(menu, {}, order_count=0)}
    assert (par["A"].quantity, par["A"].basis) == (5, "par")
    assert (par["B"].quantity, par["B"].basis) == (0, "none")


def test_suggest_skips_unavailable_and_is_deterministic():
    menu = [entry(1, "A"), entry(2, "B", available=False)]
    a = rules.suggest(menu, {1: [3, 4, 5]}, 3)
    assert a == rules.suggest(list(reversed(menu)), {1: [3, 4, 5]}, 3)
    assert [s.sku for s in a] == ["A"]


# --------------------------------------------------------------- unavailable on date (spec 05)


def test_unavailable_on_date_is_rejected_but_zero_quantity_is_fine():
    from dataclasses import replace

    from app.core.errors_ordering import ProductUnavailableOnDateError

    menu = {1: entry(1, "A"), 2: replace(entry(2, "B"), unavailable_reason="oven repair")}
    with pytest.raises(ProductUnavailableOnDateError) as err:
        rules.validate_lines(
            [rules.LineInput(sku="A", quantity=2), rules.LineInput(sku="B", quantity=3)], menu
        )
    assert err.value.details == {"products": [{"sku": "B", "name": "Product B", "reason": "oven repair"}]}
    assert [v.sku for v in rules.validate_lines([rules.LineInput(sku="B", quantity=0)], menu)] == []
    suggested = rules.suggest(menu.values(), {}, 0)
    assert all(s.product_id != 2 for s in suggested)
