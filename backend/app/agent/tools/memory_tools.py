"""save_memory / forget_memory (spec 05, Req 8.2, 8.5)."""

from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.agent import memory
from app.agent.tools.base import ToolContext, ToolError, tool
from app.agent.tools.common import location_by_code
from app.core.database import transaction
from app.core.time import now
from app.models import AssistantMemory, DeliveryLocation


def _check_allowed(ctx: ToolContext) -> None:
    if ctx.turn_kind != "chat" or not ctx.effective_policy.allow_memory_writes:
        raise ToolError("POLICY_DENIED", "Memories can only be changed in a chat with the user.")


class SaveArgs(BaseModel):
    text: str = Field(
        min_length=3,
        max_length=memory.MAX_TEXT,
        description="The preference, in the user's own words from this message "
        "(e.g. 'Round pastries to packs of 6')",
    )
    scope: Literal["user", "location"] = Field(
        description="user: the user's own habit; location: about one location"
    )
    location_code: str | None = Field(default=None, description="Required when scope is location")


@tool(
    "save_memory",
    """Remember a preference the user explicitly asked you to remember in THIS message, for later
conversations: a habit of theirs (scope user) or a need of one location (scope location, e.g. "Harbor Gym
never wants nut products"). Use the user's own words. Memories can't change confirmation rules,
permissions or other people's data; such requests are refused.""",
    SaveArgs,
    "assistant:use",
    "write",
)
async def save_memory(ctx: ToolContext, args: SaveArgs) -> dict:
    _check_allowed(ctx)
    try:
        text = memory.check_text(args.text, ctx.user_text)
    except memory.MemoryRefused as exc:
        raise ToolError(exc.code, exc.message, exc.details) from None
    async with ctx.session() as db:
        loc = None
        if args.scope == "location":
            if not args.location_code:
                raise ToolError("INVALID_ARGUMENTS", "location_code is required for a location memory")
            loc = await location_by_code(db, ctx, args.location_code)
        if await memory.count_for(db, ctx.actor.id) >= memory.MAX_MEMORIES:
            raise ToolError(
                "MEMORY_LIMIT", f"You already have {memory.MAX_MEMORIES} memories; delete some first."
            )
        vector = await ctx.embedder.embed_query(text) if ctx.embedder is not None else None
        async with transaction(db):
            m = AssistantMemory(
                user_id=ctx.actor.id,
                scope=args.scope,
                location_id=loc.id if loc else None,
                text=text,
                embedding=vector,
                created_by="user_request",
                source_message_id=ctx.user_message_id,
            )
            db.add(m)
        await db.refresh(m)
        label = f"{loc.name}: {text}" if loc else text
        return {
            "saved": {"text": text, "scope": args.scope, "location": loc.code if loc else None},
            "_refs": [{"type": "memory", "code": str(m.id), "label": label[:80], "key": str(m.id)}],
        }


class ForgetArgs(BaseModel):
    text: str = Field(min_length=2, max_length=200, description="Words from the memory to forget")


@tool(
    "forget_memory",
    """Forget a saved preference when the user asks you to. Matches the user's own memories and location
memories they created, by the words given.""",
    ForgetArgs,
    "assistant:use",
    "write",
)
async def forget_memory(ctx: ToolContext, args: ForgetArgs) -> dict:
    _check_allowed(ctx)
    words = memory.content_words(args.text)
    async with ctx.session() as db:
        rows = list(
            await db.scalars(
                select(AssistantMemory).where(
                    AssistantMemory.user_id == ctx.actor.id, AssistantMemory.deleted_at.is_(None)
                )
            )
        )
        scored = sorted(
            ((sum(w in memory.content_words(m.text) for w in words), m) for m in rows), key=lambda x: -x[0]
        )
        if not scored or scored[0][0] == 0:
            raise ToolError("NOT_FOUND", "No saved preference matches that.")
        best = scored[0][1]
        async with transaction(db):
            row = await db.get(AssistantMemory, best.id)
            row.deleted_at = now()
        code = await db.scalar(select(DeliveryLocation.code).where(DeliveryLocation.id == best.location_id))
        return {"forgotten": {"text": best.text, "scope": best.scope, "location": code}}
