"""Tool policies (spec 05, Req 1.2, 1.3, 3.4): which tools an agent run may use, and which orders it may
touch. Enforced in code, twice: the executor refuses tools outside the policy, and order-changing
handlers call `check_order` before acting. Prompts only describe the policy."""

from dataclasses import dataclass

from app.agent.tools.base import REGISTRY, ToolError


def read_tools() -> frozenset[str]:
    return frozenset(name for name, spec in REGISTRY.items() if spec.kind == "read")


MEMORY_WRITE_TOOLS = frozenset({"save_memory", "forget_memory"})


@dataclass(frozen=True)
class ToolPolicy:
    name: str
    allowed_tools: frozenset[str] | None = None  # None = every tool the actor's permissions allow
    allowed_order_numbers: frozenset[str] | None = None  # None = any order in scope
    only_autopilot_drafts: bool = False  # may change only drafts that Autopilot created
    allow_subagents: bool = False  # may start sub-agents (child policies never can: depth 1)
    allow_memory_writes: bool = False  # save_memory / forget_memory (chat turns started by a user)

    def allows(self, tool: str) -> bool:
        if tool in MEMORY_WRITE_TOOLS and not self.allow_memory_writes:
            return False
        return self.allowed_tools is None or tool in self.allowed_tools

    def check_order(self, order, proposal: bool = False) -> None:
        """Raise POLICY_DENIED if this run may not change `order`. A proposal changes nothing by itself,
        so it may target a person's draft (only_autopilot_drafts doesn't apply)."""
        if self.allowed_order_numbers is not None and order.order_number.upper() not in {
            n.upper() for n in self.allowed_order_numbers
        }:
            raise ToolError(
                "POLICY_DENIED",
                f"This run may only change {', '.join(sorted(self.allowed_order_numbers))}.",
                {"order_number": order.order_number, "policy": self.name},
            )
        if self.only_autopilot_drafts and not order.created_by_autopilot and not proposal:
            raise ToolError(
                "POLICY_DENIED",
                f"{order.order_number} was made by a person; Autopilot may only propose changes to it.",
                {"order_number": order.order_number, "policy": self.name},
            )


CHAT_POLICY = ToolPolicy("chat", allow_subagents=True, allow_memory_writes=True)
MCP_POLICY = ToolPolicy("mcp")  # every permitted tool, but no sub-agents and no memory writes


def reviewer_policy(order_number: str) -> ToolPolicy:
    return ToolPolicy(
        "draft_reviewer",
        allowed_tools=read_tools() | {"update_draft_lines"},
        allowed_order_numbers=frozenset({order_number}),
    )


def autopilot_policy() -> ToolPolicy:
    return ToolPolicy(
        "autopilot",
        allowed_tools=read_tools()
        | {"create_draft_order", "update_draft_lines", "build_route_drafts", "request_place_orders"}
        | {"request_place_order", "propose_draft_update"},
        only_autopilot_drafts=True,
        allow_subagents=True,  # build_route_drafts runs the reviewers
    )


def inbound_policy() -> ToolPolicy:
    return ToolPolicy("inbound", allowed_tools=read_tools() | {"propose_draft_update"})
