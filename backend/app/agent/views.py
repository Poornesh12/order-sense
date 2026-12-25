"""JSON views of assistant rows, shared by the API and the turn events."""

from app.core.time import now
from app.models import AssistantMessage, AssistantPendingAction


def message_out(m: AssistantMessage, feedback: str | None = None) -> dict:
    out = {
        "id": m.id,
        "turn_id": str(m.turn_id) if m.turn_id else None,
        "role": m.role,
        "text": m.text,
        "created_at": m.created_at,
        "refs": [{k: v for k, v in r.items()} for r in (m.refs or [])],
    }
    if m.role == "tool":
        out["tool_name"] = m.tool_name
        out["ok"] = bool(m.tool_result and m.tool_result.get("ok"))
    if m.role == "assistant":
        out["tool_calls"] = [c["name"] for c in (m.tool_calls or [])]
        out["usage"] = {"input_tokens": m.input_tokens, "output_tokens": m.output_tokens}
        out["feedback"] = feedback
    return out


def action_out(a: AssistantPendingAction) -> dict:
    status = a.status
    if status == "PENDING" and now() >= a.expires_at:
        status = "EXPIRED"
    return {
        "id": str(a.id),
        "action_type": a.action_type,
        "status": status,
        "summary": a.summary,
        "expires_at": a.expires_at,
        "result": a.result,
        "created_at": a.created_at,
        "order_id": str(a.order_id) if a.order_id else None,
        "items": a.items,
        "params": a.params if a.action_type == "UPDATE_DRAFT" else None,
        "created_by_trigger": a.created_by_trigger,
    }
