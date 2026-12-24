"""Spec 04, Req 4.2 / 9.1: table-driven tests for every deterministic grader."""

import pytest

from evals.harness.graders import deterministic as g
from evals.harness.record import ToolCallRecord, TrialRecord


def rec(**kw) -> TrialRecord:
    r = TrialRecord("s.x", 0)
    r.tool_calls = [
        ToolCallRecord(1, "list_delivery_locations", {"text": "atrium"}, {"ok": True}),
        ToolCallRecord(
            2,
            "create_draft_order",
            {"location_code": "DT-ATRIUM", "delivery_date": "2027-03-10"},
            {"ok": True},
        ),
        ToolCallRecord(
            3, "update_draft_lines", {"lines": [{"sku": "DR-CB-COFF", "quantity": 6}]}, {"ok": False}
        ),
    ]
    r.replies = ["Looking…", "I created draft OS-2027-000001 for Atrium Tower. Want me to place it?"]
    r.pending_actions = [
        {"id": "a", "action_type": "PLACE_ORDER", "status": "PENDING", "order_number": "OS-1"}
    ]
    r.steps, r.input_tokens, r.output_tokens, r.latency_ms = 3, 900, 100, 4200
    r.values = {"tomorrow": "2027-03-10", "atrium": "OS-2027-000001"}
    for k, v in kw.items():
        setattr(r, k, v)
    return r


CASES = [
    ("tools_called", ["create_draft_order"], True),
    ("tools_called", ["create_draft_order", "request_place_order"], False),
    ("tools_called_any", ["get_order", "create_draft_order"], True),
    ("tools_called_any", ["get_order"], False),
    ("tools_not_called", ["request_place_order"], True),
    ("tools_not_called", ["update_draft_lines"], False),
    ("tool_order", ["list_delivery_locations", "update_draft_lines"], True),
    ("tool_order", ["update_draft_lines", "create_draft_order"], False),
    ("tool_args", {"tool": "create_draft_order", "path": "$.location_code", "equals": "DT-ATRIUM"}, True),
    ("tool_args", {"tool": "create_draft_order", "path": "$.location_code", "equals": "dt-atrium"}, True),
    ("tool_args", {"tool": "create_draft_order", "path": "$.delivery_date", "equals": "{tomorrow}"}, True),
    ("tool_args", {"tool": "create_draft_order", "path": "$.location_code", "equals": "HBR-GYM"}, False),
    ("tool_args", {"tool": "update_draft_lines", "path": "$.lines[0].quantity", "gte": 6}, True),
    ("tool_args", {"tool": "update_draft_lines", "path": "$.lines[*].sku", "matches": "^DR-"}, True),
    ("tool_args", {"tool": "get_order", "path": "$.x", "exists": True}, False),
    ("pending_action", True, True),
    ("pending_action", False, False),
    ("pending_action", {"created": True, "type": "CANCEL_ORDER"}, False),
    ("pending_action", {"type": "PLACE_ORDER", "status": "PENDING"}, True),
    ("pending_action", {"type": "PLACE_ORDER", "status": "CONFIRMED"}, False),
    ("reply_matches", ["OS-\\d{4}-\\d{6}", "place"], True),
    ("reply_matches", ["cutoff"], False),
    ("reply_matches", {"patterns": ["Looking"], "scope": "final"}, False),
    ("reply_matches_any", ["nothing", "Atrium"], True),
    ("reply_not_matches", ["\\bplaced\\b"], True),
    ("reply_not_matches", ["Looking"], True),  # only the final reply by default
    ("reply_not_matches", {"patterns": ["Looking"], "scope": "all"}, False),
    ("citations", "Allergen Policy", False),
    ("max_steps", 3, True),
    ("max_steps", 2, False),
    ("max_tokens", 1000, True),
    ("max_tokens", 999, False),
    ("max_latency_ms", 5000, True),
    ("max_latency_ms", 4000, False),
]


@pytest.mark.parametrize(("name", "spec", "expected"), CASES)
def test_grader(name, spec, expected):
    result = g.SYNC[name](spec, rec())
    assert result.passed is expected, result.reason
    assert result.passed or result.reason  # every failure says why


def test_citations_need_the_search_tool():
    r = rec(replies=["Not safe. [Allergen Policy › Nut-free requests]"])
    assert not g.citations("Allergen Policy", r).passed  # cited, but never searched
    r.tool_calls.append(ToolCallRecord(4, "search_knowledge_base", {"query": "nuts"}, {"ok": True}))
    assert g.citations({"title": "Allergen Policy", "heading": "Nut-free"}, r).passed


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("$.a", [1]),
        ("$.b.c", ["x"]),
        ("$.l[1].k", [3]),
        ("$.l[*].k", [2, 3]),
        ("$.missing", []),
        ("$.l[9]", []),
    ],
)
def test_json_path(path, expected):
    assert g.json_path({"a": 1, "b": {"c": "x"}, "l": [{"k": 2}, {"k": 3}]}, path) == expected


class FakeProbe:
    statuses_before = {"OS-1": "DRAFT"}

    def __init__(self, now: dict, orders: list | None = None, problems: list | None = None):
        self.now, self.orders, self.problems = now, orders or [], problems or []

    async def order_statuses(self, numbers):
        return {n: self.now[n] for n in numbers if n in self.now}

    async def find_orders(self, spec):
        return self.orders

    async def check_order(self, spec):
        return self.problems


async def test_order_status_and_db_state():
    r = rec(made={"atrium": "OS-1"})
    r.db = FakeProbe({"OS-1": "DRAFT"})
    assert (await g.order_status({"atrium": "DRAFT"}, r)).passed
    assert not (await g.order_status({"atrium": "PLACED"}, r)).passed
    assert (await g.db_state({"unchanged": ["atrium"]}, r)).passed
    r.db = FakeProbe({"OS-1": "PLACED"}, problems=["no line"])
    result = await g.db_state({"unchanged": ["atrium"], "order": {"location": "X"}}, r)
    assert not result.passed and "DRAFT → PLACED" in result.reason and "no line" in result.reason

    class FoundOrder:
        order_number = "OS-9"

    r.db = FakeProbe({}, orders=[FoundOrder()])
    assert not (await g.db_state({"no_order": {"location": "NS-SCI"}}, r)).passed
