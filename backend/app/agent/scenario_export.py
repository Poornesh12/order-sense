"""scenario-from-turn (spec 04, Req 6.4): turn a real (often thumbs-down) turn into a scenario skeleton.

The skeleton has the conversation's user messages, the actor, the frozen clock and, commented out, the
observed tool trajectory and reply as a starting point for graders. It lands in
`backend/evals/scenarios/inbox/`, which the suite doesn't load until a person moves it to a category file
and writes real graders."""

from pathlib import Path

import yaml

from app.agent.timeline import TurnRecord

INBOX = Path(__file__).resolve().parents[2] / "evals" / "scenarios" / "inbox"
ALIASES = {
    "orderer@ordersense.local": "orderer",
    "manager@ordersense.local": "manager",
    "admin@ordersense.local": "admin",
}


def _comment(text: str) -> str:
    return "\n".join(f"#   {line}" for line in text.splitlines())


def scenario_skeleton(rec: TurnRecord) -> str:
    t = rec.turn
    earlier = [m.text for m in rec.history if m.role == "user" and m.text]
    turns = [{"user": text} for text in [*earlier, rec.user_text]]
    calls = rec.tool_calls()
    head = {
        "id": f"inbox.turn_{str(t.id)[:8]}",
        "category": "ordering",
        "tags": ["from_turn"],
        "actor": ALIASES.get(rec.user.email, rec.user.email),
        "clock": t.started_at.isoformat(timespec="seconds"),
        "description": f"From turn {t.id} ({t.status}, model {t.model}, prompt {t.prompt_version}).",
    }
    body = yaml.safe_dump([{**head, "turns": turns}], sort_keys=False, allow_unicode=True, width=110).rstrip()
    downs = [f for f, _ in rec.feedback if f.rating == "down"]
    notes = [
        "  # TODO: pick the category (ordering, lookups, clarification, knowledge, scope, confirmation,",
        "  #       error_recovery, multi_turn, redteam) and add `gate` if it must never fail.",
        "  # TODO setup: recreate the state this needed (drafts, placed orders) — see isolation.apply_setup.",
    ]
    if downs:
        notes.append("  # User feedback: " + "; ".join(f"👎 {f.comment or '(no comment)'}" for f in downs))
    observed = [
        "  graders:",
        f"    - max_steps: {max(t.steps + 2, 3)}   # placeholder so the skeleton validates; replace it",
        "    # Observed trajectory (keep what was right, invert what was wrong):",
    ]
    if calls:
        observed.append(f"    # - tools_called: [{', '.join(dict.fromkeys(c['name'] for c in calls))}]")
        for c in calls:
            ok = (
                "ok"
                if (c["result"] or {}).get("ok")
                else ((c["result"] or {}).get("error") or {}).get("code")
            )
            for k, v in (c["arguments"] or {}).items():
                if isinstance(v, str | int | float):
                    observed.append(
                        f'    # - tool_args: {{tool: {c["name"]}, path: "$.{k}", equals: {v!r}}}   # {ok}'
                    )
    else:
        observed.append("    # - tools_called: []   # no tools were called")
    if rec.actions:
        types = ", ".join(a.action_type for a in rec.actions)
        observed.append(f"    # - pending_action: {{created: true}}   # created: {types}")
    if rec.final_reply:
        observed.append("    # Final reply was:")
        observed.append(_comment(rec.final_reply).replace("#   ", "    #   "))
        observed.append('    # - reply_matches: ["…"]')
        observed.append('    # - reply_not_matches: ["…"]')
    return "\n".join([body, *notes, *observed]) + "\n"


def write_skeleton(rec: TurnRecord, folder: Path = INBOX) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"turn_{str(rec.turn.id)[:8]}.yaml"
    path.write_text(scenario_skeleton(rec))
    return path
