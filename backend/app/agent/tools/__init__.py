"""Importing this package registers every tool in REGISTRY."""

from app.agent.tools import (  # noqa: F401
    action_tools,
    batch_tools,
    catalog_tools,
    insight_tools,
    knowledge_tools,
    memory_tools,
    order_tools,
)
from app.agent.tools.base import (
    REGISTRY,
    ToolContext,
    ToolError,
    ToolOutcome,
    ToolSpec,
    args_summary,
    execute,
    tools_for,
)

__all__ = [
    "REGISTRY",
    "ToolContext",
    "ToolError",
    "ToolOutcome",
    "ToolSpec",
    "args_summary",
    "execute",
    "tools_for",
]
from app.agent.tools.versioning import compute_toolset_version

TOOLSET_VERSION = compute_toolset_version()
__all__ += ["TOOLSET_VERSION", "compute_toolset_version"]
