from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import ReadDBSessionDep
from app.core.responses import ok
from app.events.publisher import event_bus_reachable

router = APIRouter(prefix="/health", tags=["health"])

_ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def _alembic_head() -> str | None:
    cfg = Config(str(_ALEMBIC_INI))
    cfg.set_main_option("script_location", str(_ALEMBIC_INI.parent / "alembic"))
    return ScriptDirectory.from_config(cfg).get_current_head()


@router.get("/live")
async def live():
    return ok({"status": "up"})


@router.get("/ready")
async def ready(db: ReadDBSessionDep):
    checks: dict = {}
    try:
        await db.execute(text("SELECT 1"))
        checks["database"] = "ok"
        current = await db.scalar(text("SELECT version_num FROM alembic_version"))
        head = _alembic_head()
        checks["migrations"] = "ok" if current == head else f"behind (db={current}, head={head})"
    except Exception as exc:
        checks["database"] = f"error: {type(exc).__name__}"
        checks.setdefault("migrations", "unknown")
    checks["event_bus"] = "ok" if await event_bus_reachable() else "unreachable"
    checks["assistant"] = "configured" if get_settings().assistant_configured else "not_configured"
    healthy = checks["database"] == "ok" and checks["migrations"] == "ok"
    return ok({"ready": healthy, "checks": checks}, status_code=200 if healthy else 503)
