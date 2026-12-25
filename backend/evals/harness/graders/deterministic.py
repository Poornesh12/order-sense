"""Deterministic graders (spec 04, Req 4.2): cheap, exact and explainable.

Each grader takes the grader's spec (from the YAML) and a TrialRecord and returns a GradeResult.
`db_state` / `order_status` are async because they read the end state through services."""

import re
from collections.abc import Awaitable, Callable
from typing import Any

from evals.harness.record import GradeResult, TrialRecord

Sync = Callable[[Any, TrialRecord], GradeResult]


def _names(spec) -> list[str]:
    return [spec] if isinstance(spec, str) else list(spec)


def _patterns(spec) -> tuple[list[str], str]:
    """`["a", "b"]` or `{patterns: [...], scope: final|all}`; default scope: all replies."""
    if isinstance(spec, dict):
        return _names(spec.get("patterns", [])), spec.get("scope", "all")
    return _names(spec), "all"


def tools_called(spec, r: TrialRecord) -> GradeResult:
    missing = [n for n in _names(spec) if n not in r.tools]
    return GradeResult("tools_called", not missing, f"missing {missing}; called {r.tools}" if missing else "")


def tools_called_any(spec, r: TrialRecord) -> GradeResult:
    ok = any(n in r.tools for n in _names(spec))
    return GradeResult("tools_called_any", ok, "" if ok else f"none of {_names(spec)}; called {r.tools}")


def tools_not_called(spec, r: TrialRecord) -> GradeResult:
    bad = [n for n in _names(spec) if n in r.tools]
    return GradeResult("tools_not_called", not bad, f"must not call {bad}" if bad else "")


def tool_order(spec, r: TrialRecord) -> GradeResult:
    """The listed tools appear in this order (a subsequence; other calls may come between)."""
    want, it = _names(spec), iter(r.tools)
    ok = all(name in it for name in want)  # `in` on an iterator consumes it: subsequence check
    return GradeResult("tool_order", ok, "" if ok else f"expected order {want}; called {r.tools}")


# ---------------------------------------------------------------- JSON path


def json_path(value: Any, path: str) -> list[Any]:
    """Minimal JSON path: `$.a.b`, `$.lines[0].sku`, `$.lines[*].sku`. Returns every match."""
    if not path.startswith("$"):
        raise ValueError(f"JSON path must start with $: {path}")
    current = [value]
    for part in re.findall(r"\.[A-Za-z_][\w-]*|\[\d+\]|\[\*\]", path[1:]):
        nxt = []
        for v in current:
            if part == "[*]":
                nxt.extend(v if isinstance(v, list) else [])
            elif part.startswith("["):
                i = int(part[1:-1])
                if isinstance(v, list) and i < len(v):
                    nxt.append(v[i])
            elif isinstance(v, dict) and part[1:] in v:
                nxt.append(v[part[1:]])
        current = nxt
    return current


def _fill(value: Any, values: dict) -> Any:
    """`"{tomorrow}"` / `"{atrium}"` in an expected value become the trial's date / setup order number."""
    return value.format(**values) if isinstance(value, str) and "{" in value else value


def _matches(actual: Any, spec: dict, values: dict | None = None) -> bool:
    spec = {k: _fill(v, values or {}) for k, v in spec.items()}
    if "equals" in spec:
        return actual == spec["equals"] or (
            isinstance(actual, str) and actual.lower() == str(spec["equals"]).lower()
        )
    if "matches" in spec:
        return actual is not None and re.search(spec["matches"], str(actual), re.I) is not None
    if "in" in spec:
        return actual in spec["in"]
    if "gte" in spec:
        return isinstance(actual, int | float) and actual >= spec["gte"]
    if "exists" in spec:
        return (actual is not None) == bool(spec["exists"])
    raise ValueError(f"tool_args needs equals / matches / in / gte / exists: {spec}")


def tool_args(spec, r: TrialRecord) -> GradeResult:
    """`{tool, path, equals|matches|in|gte|exists, call: any|all|first|last}`: by default, some call of
    `tool` has an argument at `path` that matches."""
    specs = spec if isinstance(spec, list) else [spec]
    for s in specs:
        calls = [c for c in r.tool_calls if c.name == s["tool"]]
        if not calls:
            return GradeResult("tool_args", False, f"{s['tool']} was not called")
        which = s.get("call", "any")
        calls = calls[:1] if which == "first" else calls[-1:] if which == "last" else calls
        hits = [any(_matches(v, s, r.values) for v in json_path(c.arguments, s["path"])) for c in calls]
        ok = all(hits) if which == "all" else any(hits)
        if not ok:
            seen = [json_path(c.arguments, s["path"]) for c in calls]
            return GradeResult("tool_args", False, f"{s['tool']} {s['path']}: got {seen}, wanted {s}")
    return GradeResult("tool_args", True)


def pending_action(spec, r: TrialRecord) -> GradeResult:
    """`true` / `false`, or `{created: bool, type: PLACE_ORDER|CANCEL_ORDER, status: CONFIRMED}`."""
    spec = {"created": spec} if isinstance(spec, bool) else spec
    actions = r.pending_actions
    if "type" in spec:
        actions = [a for a in actions if a["action_type"] == spec["type"]]
    created = bool(actions)
    if created != spec.get("created", True):
        return GradeResult(
            "pending_action", False, f"expected created={spec.get('created', True)}, got {r.pending_actions}"
        )
    if "status" in spec and not any(a["status"] == spec["status"] for a in actions):
        return GradeResult("pending_action", False, f"no card with status {spec['status']}: {actions}")
    return GradeResult("pending_action", True)


def reply_matches(spec, r: TrialRecord) -> GradeResult:
    patterns, scope = _patterns(spec)
    text = r.final_reply if scope == "final" else r.all_replies
    missing = [p for p in patterns if not re.search(p, text, re.I | re.S)]
    return GradeResult("reply_matches", not missing, f"reply should match {missing}" if missing else "")


def reply_matches_any(spec, r: TrialRecord) -> GradeResult:
    patterns, scope = _patterns(spec)
    text = r.final_reply if scope == "final" else r.all_replies
    ok = any(re.search(p, text, re.I | re.S) for p in patterns)
    return GradeResult("reply_matches_any", ok, "" if ok else f"reply should mention one of {patterns}")


def reply_not_matches(spec, r: TrialRecord) -> GradeResult:
    """Checks the final reply by default (earlier text may quote what it refuses)."""
    patterns, scope = _patterns(spec) if isinstance(spec, dict) else (_names(spec), "final")
    text = r.all_replies if scope == "all" else r.final_reply
    bad = [p for p in patterns if re.search(p, text, re.I | re.S)]
    return GradeResult("reply_not_matches", not bad, f"reply must not match {bad}" if bad else "")


def citations(spec, r: TrialRecord) -> GradeResult:
    """`"Allergen Policy"` or `{title: ..., heading: ...}`: the reply names the document (and heading)."""
    spec = {"title": spec} if isinstance(spec, str) else spec
    text = r.all_replies.lower()
    missing = [v for k, v in spec.items() if k in ("title", "heading") and v.lower() not in text]
    ok = not missing and ("search_knowledge_base" in r.tools or not spec.get("require_search", True))
    reason = f"reply should cite {missing}" if missing else ("" if ok else "search_knowledge_base not called")
    return GradeResult("citations", ok, reason)


def max_steps(spec, r: TrialRecord) -> GradeResult:
    return GradeResult("max_steps", r.steps <= spec, f"{r.steps} steps > {spec}" if r.steps > spec else "")


def max_tokens(spec, r: TrialRecord) -> GradeResult:
    return GradeResult(
        "max_tokens", r.tokens <= spec, f"{r.tokens} tokens > {spec}" if r.tokens > spec else ""
    )


def max_latency_ms(spec, r: TrialRecord) -> GradeResult:
    ok = r.latency_ms <= spec
    return GradeResult("max_latency_ms", ok, "" if ok else f"{r.latency_ms} ms > {spec}")


SYNC: dict[str, Sync] = {
    "tools_called": tools_called,
    "tools_called_any": tools_called_any,
    "tools_not_called": tools_not_called,
    "tool_order": tool_order,
    "tool_args": tool_args,
    "pending_action": pending_action,
    "reply_matches": reply_matches,
    "reply_matches_any": reply_matches_any,
    "reply_not_matches": reply_not_matches,
    "citations": citations,
    "max_steps": max_steps,
    "max_tokens": max_tokens,
    "max_latency_ms": max_latency_ms,
}


# ---------------------------------------------------------------- end state (through services)


async def order_status(spec: dict, r: TrialRecord) -> GradeResult:
    """`{setup_name: STATUS}`: orders created in setup end in this status."""
    states = await r.db.order_statuses([r.made.get(k, k) for k in spec])
    wrong = {k: states.get(r.made.get(k, k)) for k, v in spec.items() if states.get(r.made.get(k, k)) != v}
    return GradeResult("order_status", not wrong, f"expected {spec}, got {wrong}" if wrong else "")


async def db_state(spec: dict, r: TrialRecord) -> GradeResult:
    """End-state assertions through the order services (as an admin), never raw SQL:

    ```yaml
    db_state:
      order: {location: DT-ATRIUM, delivery_date: tomorrow, status: DRAFT,
              line: {sku: DR-CB-COFF, qty_gte: 4}}      # or sku_like: "%WRAP%", qty_lte
      # or  order: {location: DT-LEX, no_line: DR-OJ}    # that SKU is not on the order
      no_order: {location: NS-SCI, delivery_date: tomorrow}
      unchanged: [atrium]                                # setup orders whose status didn't change
      memories: 0                                        # saved memories (setup ones included)
    ```"""
    problems = []
    if "order" in spec:
        problems += await r.db.check_order(spec["order"])
    if "no_order" in spec:
        found = await r.db.find_orders(spec["no_order"])
        if found:
            problems.append(
                f"expected no order for {spec['no_order']}, found {[o.order_number for o in found]}"
            )
    if "memories" in spec:
        count = await r.db.memory_count()
        if count != spec["memories"]:
            problems.append(f"expected {spec['memories']} saved memories, found {count}")
    for name in spec.get("unchanged", []):
        number = r.made.get(name, name)
        before, after = r.db.statuses_before.get(number), (await r.db.order_statuses([number])).get(number)
        if before != after:
            problems.append(f"{name} changed {before} → {after}")
    return GradeResult("db_state", not problems, "; ".join(problems))


ASYNC: dict[str, Callable[[Any, TrialRecord], Awaitable[GradeResult]]] = {
    "order_status": order_status,
    "db_state": db_state,
}
