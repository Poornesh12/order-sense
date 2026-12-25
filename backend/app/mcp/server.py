"""OrderSense over the Model Context Protocol (spec 05, Req 9).

Other agent clients (Claude Code, Claude Desktop, MCP Inspector, …) use the same tool registry, argument
models, handlers, result shaping, permissions, route scope and confirmation rules as the built-in
assistant. Authentication is a personal access token (bearer); each call is recorded as a `kind=mcp` turn
and audited with `client=mcp`. Confirm tools only create confirmation cards: the person confirms in the
web app, and no MCP tool can confirm anything.

Transport: Streamable HTTP (stateless, JSON responses) from the official MCP Python SDK, mounted at /mcp.
OAuth-based MCP authorization would need an authorization server; PATs keep this local-first."""

import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import select
from starlette.types import Receive, Scope, Send

from app.agent import tools as registry
from app.agent.prompts import PROMPT_VERSION
from app.agent.runner import SessionFactory, activity_label
from app.agent.tools.policy import MCP_POLICY
from app.core.config import get_settings
from app.core.database import transaction
from app.core.dependencies import CurrentUser
from app.core.time import now
from app.models import AssistantConversation, AssistantMessage, AssistantTurn, KnowledgeDocument

SCOPE_KEY = "ordersense.mcp_principal"


@dataclass(frozen=True)
class Principal:
    actor: CurrentUser
    token_id: int
    token_name: str


PrincipalResolver = Callable[[object], Principal]


def principal_from_request(ctx) -> Principal:
    """Over HTTP the auth middleware put the principal in the ASGI scope."""
    request = getattr(ctx, "request", None)
    principal = request.scope.get(SCOPE_KEY) if request is not None else None
    if principal is None:
        raise PermissionError("not authenticated")
    return principal


def _tool(spec) -> types.Tool:
    decl = spec.declaration()
    description = decl.description
    if spec.kind == "confirm":
        description += (
            "\n\nOver MCP this only creates a confirmation card: the user must press Confirm in the "
            "OrderSense web app. No MCP tool can confirm."
        )
    return types.Tool(
        name=decl.name,
        description=description,
        inputSchema=decl.parameters,
        annotations=types.ToolAnnotations(
            readOnlyHint=spec.kind == "read",
            destructiveHint=False,
            idempotentHint=spec.kind == "read",
            openWorldHint=False,
        ),
    )


async def _conversation(session: SessionFactory, principal: Principal) -> uuid.UUID:
    """One conversation per token, where MCP calls and their confirmation cards live."""
    title = f"MCP · {principal.token_name}"[:120]
    async with session() as db, transaction(db):
        conv = await db.scalar(
            select(AssistantConversation).where(
                AssistantConversation.user_id == principal.actor.id,
                AssistantConversation.title == title,
                AssistantConversation.deleted_at.is_(None),
            )
        )
        if conv is None:
            conv = AssistantConversation(id=uuid.uuid4(), user_id=principal.actor.id, title=title)
            db.add(conv)
        return conv.id


def build_server(
    session: SessionFactory,
    resolve: PrincipalResolver = principal_from_request,
    embedder_factory: Callable[[], object] | None = None,
    web_url: str = "http://localhost:8000",
) -> Server:
    async def list_tools(ctx, params) -> types.ListToolsResult:
        principal = resolve(ctx)
        return types.ListToolsResult(
            tools=[_tool(s) for s in registry.tools_for(principal.actor, MCP_POLICY)]
        )

    async def call_tool(ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
        principal = resolve(ctx)
        offered = {s.name: s for s in registry.tools_for(principal.actor, MCP_POLICY)}
        spec = offered.get(params.name)
        conversation_id = await _conversation(session, principal)
        turn_id = uuid.uuid4()
        started = time.perf_counter()
        if spec is None:
            result = {
                "ok": False,
                "error": {"code": "UNKNOWN_TOOL", "message": f"No tool named {params.name}"},
            }
            outcome = registry.ToolOutcome(result, [], 0)
        else:
            tool_ctx = registry.ToolContext(
                session,
                principal.actor,
                conversation_id,
                turn_id,
                None,
                embedder_factory() if embedder_factory else None,
                policy=MCP_POLICY,
                turn_kind="mcp",
                audit={"client": "mcp", "token_id": principal.token_id},
            )
            outcome = await registry.execute(spec, tool_ctx, dict(params.arguments or {}))
            result = outcome.result
        action = next((r for r in outcome.refs if r.get("type") == "pending_action"), None)
        if action is not None:
            result = {
                **result,
                "next_step": "The user must review and confirm this in the OrderSense web app; it changes "
                "nothing until they press Confirm.",
                "confirm_url": f"{web_url}/?assistant={conversation_id}",
            }
        await _record(session, principal, conversation_id, turn_id, params, outcome, started)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(result, default=str))],
            structuredContent=result,
            isError=not result.get("ok", False),
        )

    async def list_resources(ctx, params) -> types.ListResourcesResult:
        resolve(ctx)
        async with session() as db:
            docs = list(await db.scalars(select(KnowledgeDocument).order_by(KnowledgeDocument.title)))
        return types.ListResourcesResult(
            resources=[
                types.Resource(
                    uri=f"knowledge://{d.file_name}",
                    name=d.title,
                    mimeType="text/markdown",
                    description=d.title,
                )
                for d in docs
            ]
        )

    async def read_resource(ctx, params: types.ReadResourceRequestParams) -> types.ReadResourceResult:
        resolve(ctx)
        uri = str(params.uri)
        name = uri.removeprefix("knowledge://")
        async with session() as db:
            doc = await db.scalar(select(KnowledgeDocument).where(KnowledgeDocument.file_name == name))
        if doc is None:
            raise ValueError(f"Unknown resource {uri}")
        return types.ReadResourceResult(
            contents=[types.TextResourceContents(uri=uri, mimeType="text/markdown", text=doc.content)]
        )

    return Server(
        "ordersense",
        version="0.5.0",
        title="OrderSense",
        instructions="Ordering tools for a commissary kitchen. Placing or cancelling only creates a "
        "confirmation card that the user confirms in the OrderSense web app.",
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_resources=list_resources,
        on_read_resource=read_resource,
    )


async def _record(session, principal, conversation_id, turn_id, params, outcome, started) -> None:
    """A kind=mcp turn per call (admin timeline, tracing, daily limits)."""
    call_id = f"mcp-{uuid.uuid4().hex[:8]}"
    async with session() as db, transaction(db):
        db.add(
            AssistantTurn(
                id=turn_id,
                conversation_id=conversation_id,
                user_id=principal.actor.id,
                status="COMPLETED" if outcome.result.get("ok") else "FAILED",
                error_code=None if outcome.result.get("ok") else outcome.result.get("error", {}).get("code"),
                kind="mcp",
                model="mcp-client",
                prompt_version=PROMPT_VERSION,
                toolset_version=registry.TOOLSET_VERSION,
                started_at=now(),
                finished_at=now(),
                duration_ms=int((time.perf_counter() - started) * 1000),
            )
        )
        await db.flush()
        db.add_all(
            [
                AssistantMessage(
                    conversation_id=conversation_id,
                    turn_id=turn_id,
                    role="assistant",
                    tool_calls=[
                        {"id": call_id, "name": params.name, "arguments": dict(params.arguments or {})}
                    ],
                    model="mcp-client",
                    step=1,
                ),
                AssistantMessage(
                    conversation_id=conversation_id,
                    turn_id=turn_id,
                    role="tool",
                    tool_call_id=call_id,
                    tool_name=params.name,
                    tool_result=outcome.result,
                    refs=outcome.refs or None,
                    text=activity_label(params.name, outcome.result),
                    step=1,
                    duration_ms=outcome.duration_ms,
                ),
            ]
        )


# ---------------------------------------------------------------- HTTP: PAT auth in front of the SDK app


class McpApp:
    """ASGI app for /mcp: authenticate the bearer PAT, then hand over to the SDK's session manager."""

    def __init__(self, session: SessionFactory, embedder_factory=None):
        s = get_settings()
        self.session = session  # replaceable (tests); the server below always uses the current one

        def current_session(*a, **k):
            return self.session(*a, **k)

        self.manager = StreamableHTTPSessionManager(
            build_server(current_session, embedder_factory=embedder_factory, web_url=s.web_app_url),
            stateless=True,
            json_response=True,
            security_settings=TransportSecuritySettings(
                allowed_hosts=[h.strip() for h in s.mcp_allowed_hosts.split(",") if h.strip()],
                allowed_origins=[o.strip() for o in s.cors_origins.split(",") if o.strip()],
            ),
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        from app.services.access_tokens import resolve

        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        raw = headers.get("authorization", "")
        raw = raw[7:].strip() if raw.lower().startswith("bearer ") else None
        try:
            async with self.session() as db, transaction(db):
                actor, token = await resolve(db, raw)
                principal = Principal(actor, token.id, token.name)
        except Exception as exc:  # TOKEN_INVALID / TOKEN_EXPIRED
            code = getattr(exc, "code", "TOKEN_INVALID")
            body = json.dumps({"error": {"code": code, "message": str(exc)}}).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"www-authenticate", b'Bearer realm="ordersense"'),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        scope = {**scope, SCOPE_KEY: principal}
        await self.manager.handle_request(scope, receive, send)
