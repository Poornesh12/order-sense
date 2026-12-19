import time
import uuid

from loguru import logger
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.logging import request_id_var, route_var, user_id_var


class RequestContextMiddleware:
    """Assigns/propagates X-Request-ID, binds it to logs and logs one line per request."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        request_id = headers.get("x-request-id") or uuid.uuid4().hex
        request_id_var.set(request_id)
        user_id_var.set(None)
        route_var.set(f"{scope['method']} {scope['path']}")
        started = time.perf_counter()
        status = 500

        async def _send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", [])
                message["headers"].append((b"x-request-id", request_id.encode()))
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            if not scope["path"].endswith("/health/live"):
                user = scope.get("state", {}).get("user")
                logger.bind(user_id=getattr(user, "id", None)).info(
                    "request",
                    status=status,
                    duration_ms=round((time.perf_counter() - started) * 1000, 1),
                )
