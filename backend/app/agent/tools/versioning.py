"""TOOLSET_VERSION: a short hash of every tool's name, description and JSON schema.

Stored on every turn (with PROMPT_VERSION and the model) so eval results and traces can be compared across
versions. A unit test fails if the hash changes without a matching entry in TOOLSET_CHANGELOG.md."""

import hashlib
import json
from pathlib import Path

from app.agent.tools.base import REGISTRY, ToolSpec

CHANGELOG = Path(__file__).resolve().parents[3] / "TOOLSET_CHANGELOG.md"


def toolset_fingerprint(specs: list[ToolSpec] | None = None) -> list[dict]:
    specs = sorted(specs if specs is not None else REGISTRY.values(), key=lambda s: s.name)
    out = []
    for spec in specs:
        decl = spec.declaration()
        out.append(
            {
                "name": decl.name,
                "kind": spec.kind,
                "description": decl.description,
                "parameters": decl.parameters,
            }
        )
    return out


def compute_toolset_version(specs: list[ToolSpec] | None = None) -> str:
    canonical = json.dumps(toolset_fingerprint(specs), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:12]
