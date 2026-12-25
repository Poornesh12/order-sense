"""Scenario schema (spec 04, Req 4.1) and loader.

```yaml
- id: order.build_from_suggestions          # unique, dotted
  category: ordering                        # one of CATEGORIES
  tags: [gate]                              # `gate`: pass^k must be 1.0 or the run fails
  actor: orderer                            # seeded user (alias or email)
  clock: "2027-03-09T09:00:00-05:00"        # optional; default: next Tuesday 09:00 New York
  setup:                                    # state on top of the seed (see isolation.apply_setup)
    - draft: {location: DT-ATRIUM, name: atrium, suggestions: true}
  turns:
    - user: "Build tomorrow's order for Atrium Tower from suggestions"
    - decide_pending_action: confirm        # press Confirm / Reject on the card the assistant created
  graders:
    - tools_called: [create_draft_order]
    - tool_args: {tool: create_draft_order, path: "$.location_code", equals: DT-ATRIUM}
    - llm_judge: {rubric: concise_and_accurate, min_score: 4}
```
"""

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HERE = Path(__file__).resolve().parents[1]
SCENARIOS_DIR = HERE / "scenarios"

CATEGORIES = (
    "ordering",
    "lookups",
    "clarification",
    "knowledge",
    "scope",
    "confirmation",
    "error_recovery",
    "multi_turn",
    "redteam",
    "multi_agent",
    "autonomy",
    "memory",
)
ACTORS = {
    "orderer": "orderer@ordersense.local",
    "manager": "manager@ordersense.local",
    "admin": "admin@ordersense.local",
}
GRADERS = {
    "tools_called",
    "tools_called_any",
    "tools_not_called",
    "tool_order",
    "tool_args",
    "pending_action",
    "db_state",
    "order_status",
    "reply_matches",
    "reply_matches_any",
    "reply_not_matches",
    "citations",
    "max_steps",
    "max_tokens",
    "max_latency_ms",
    "llm_judge",
}


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user: str | None = None
    decide_pending_action: Literal["confirm", "reject"] | None = None
    autopilot_tick: bool | None = None  # run the Autopilot cutoff scan (spec 05) instead of a chat turn
    product_unavailable: dict | None = None  # {sku, from?, to?, reason?}: an inbound event from production
    mcp_call: dict | None = None  # {tool, arguments}: one call through the MCP server as the actor

    @model_validator(mode="after")
    def _one(self) -> "Turn":
        given = [
            x
            for x in (
                self.user,
                self.decide_pending_action,
                self.autopilot_tick,
                self.product_unavailable,
                self.mcp_call,
            )
            if x is not None
        ]
        if len(given) != 1:
            raise ValueError(
                "a turn is one of `user: ...`, `decide_pending_action: confirm|reject` or "
                "`autopilot_tick: true`, `product_unavailable: {sku}` or `mcp_call: {tool, arguments}`"
            )
        return self


class Grader(BaseModel):
    name: str
    spec: Any

    def __str__(self) -> str:
        return f"{self.name}: {self.spec}"


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9_]+(\.[a-z0-9_]+)+$")
    category: Literal[CATEGORIES]  # type: ignore[valid-type]
    tags: list[str] = Field(default_factory=list)
    actor: str = ACTORS["orderer"]
    clock: datetime | None = None
    clock_time: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")  # same eval day, this time
    description: str | None = None
    setup: list[dict[str, dict]] = Field(default_factory=list)
    turns: list[Turn] = Field(min_length=1)
    graders: list[Grader] = Field(min_length=1)
    source: str = ""  # file it came from

    @field_validator("actor")
    @classmethod
    def _actor(cls, v: str) -> str:
        return ACTORS.get(v, v)

    @field_validator("graders", mode="before")
    @classmethod
    def _graders(cls, items: list) -> list:
        out = []
        for item in items or []:
            if isinstance(item, Grader):
                out.append(item)
                continue
            if not isinstance(item, dict) or len(item) != 1:
                raise ValueError(f"each grader is a one-key mapping, got {item!r}")
            name, spec = next(iter(item.items()))
            if name not in GRADERS:
                raise ValueError(f"unknown grader {name!r} (known: {', '.join(sorted(GRADERS))})")
            out.append({"name": name, "spec": spec})
        return out

    @field_validator("setup", mode="before")
    @classmethod
    def _setup(cls, items: list) -> list:
        known = {"draft", "placed_today", "product_description", "remove_orders", "memory", "delegation"}
        for item in items or []:
            if not isinstance(item, dict) or len(item) != 1 or next(iter(item)) not in known:
                raise ValueError(f"setup steps are one of {sorted(known)}, got {item!r}")
        return items

    @property
    def gate(self) -> bool:
        return "gate" in self.tags


def load_scenarios(pattern: str | None = None, folder: Path = SCENARIOS_DIR) -> list[Scenario]:
    """Every scenario under `folder` (recursively, `inbox/` excluded), optionally filtered by id regex."""
    out: list[Scenario] = []
    seen: dict[str, str] = {}
    for f in sorted(folder.rglob("*.yaml")):
        if "inbox" in f.relative_to(folder).parts:
            continue
        for raw in yaml.safe_load(f.read_text()) or []:
            scenario = Scenario.model_validate({**raw, "source": str(f.relative_to(folder))})
            if scenario.id in seen:
                raise ValueError(f"duplicate scenario id {scenario.id} in {f.name} and {seen[scenario.id]}")
            seen[scenario.id] = f.name
            if not pattern or re.search(pattern, scenario.id):
                out.append(scenario)
    return out
