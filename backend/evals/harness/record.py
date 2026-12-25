"""What one trial of a scenario produced: the input every grader reads."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolCallRecord:
    step: int
    name: str
    arguments: dict
    result: dict | None


@dataclass
class TrialRecord:
    scenario_id: str
    trial: int
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    replies: list[str] = field(default_factory=list)  # every assistant text, in order
    pending_actions: list[dict] = field(default_factory=list)  # {action_type, status, order_number}
    statuses: list[str] = field(default_factory=list)  # one per user turn
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    subagent_input_tokens: int = 0  # reviewer sub-agents etc. (spec 05: shown apart from the orchestrator)
    subagent_output_tokens: int = 0
    collected_turns: set = field(default_factory=set)  # background turns already read (autopilot, mcp)
    subagent_runs: int = 0
    transcript: list[dict] = field(default_factory=list)  # [{role, text}] for the judge and reports
    made: dict[str, str] = field(default_factory=dict)  # setup names → order numbers
    values: dict[str, str] = field(default_factory=dict)  # {tomorrow}, {today} and setup names, for specs
    # Filled by the runner after the turns: helpers the db_state grader calls (services, not SQL).
    db: Any = None
    error: str | None = None

    @property
    def tools(self) -> list[str]:
        return [c.name for c in self.tool_calls]

    @property
    def final_reply(self) -> str:
        return self.replies[-1] if self.replies else ""

    @property
    def all_replies(self) -> str:
        return "\n".join(self.replies)

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class GradeResult:
    grader: str
    passed: bool
    reason: str = ""
    score: float | None = None
    gating: bool = True  # an uncalibrated judge reports but doesn't gate

    def to_dict(self) -> dict:
        return {
            "grader": self.grader,
            "passed": self.passed,
            "reason": self.reason,
            "score": self.score,
            "gating": self.gating,
        }
