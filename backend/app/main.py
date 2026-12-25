from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.agent import tasks as agent_tasks
from app.core import metrics
from app.core.config import get_settings
from app.core.database import close_db, init_db
from app.core.exceptions import register_exception_handlers
from app.core.logging import setup_logging
from app.core.middleware import RequestContextMiddleware
from app.routers import (
    admin_assistant,
    admin_events,
    admin_inbound,
    admin_knowledge,
    admin_users,
    alerts,
    assistant,
    auth,
    catalog,
    health,
    insights,
    me,
    notifications,
    orders,
    routes,
)

API_PREFIX = "/api/v1"


def create_app() -> FastAPI:
    settings = get_settings()
    setup_logging(settings.log_level, json=settings.app_env != "test")

    from app.agent.providers import get_embedder
    from app.core.database import writer
    from app.mcp.server import McpApp

    def session(*a, **k):
        return writer().session(*a, **k)

    mcp_app = McpApp(session, embedder_factory=get_embedder)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        init_db("ordersense-api")
        async with mcp_app.manager.run():  # the MCP SDK's session manager (spec 05)
            yield
        await agent_tasks.drain(timeout_s=30)  # let streamed turns finish (graceful drain)
        await close_db()

    app = FastAPI(title="OrderSense API", version="0.1.0", lifespan=lifespan)
    if settings.otel_exporter_otlp_endpoint:
        from app.agent import telemetry
        from app.core.database import writer

        telemetry.setup_tracing(settings.otel_service_name, app=app, engine=writer().engine)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)

    api = APIRouter(prefix=API_PREFIX)
    for module in (
        health,
        auth,
        routes,
        catalog,
        orders,
        insights,
        alerts,
        me,
        notifications,
        assistant,
        admin_users,
        admin_events,
        admin_knowledge,
        admin_assistant,
        admin_inbound,
    ):
        api.include_router(module.router)
    app.include_router(api)
    app.include_router(metrics.router)
    app.mount("/mcp", mcp_app)
    app.state.mcp = mcp_app
    return app


app = create_app()
