import json as json_lib
import logging
import re
import sys
import traceback
from contextvars import ContextVar

from loguru import logger

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
user_id_var: ContextVar[int | None] = ContextVar("user_id", default=None)
route_var: ContextVar[str | None] = ContextVar("route", default=None)

_SECRET_PATTERNS = [
    re.compile(r"(?i)(authorization|cookie|set-cookie)(['\"]?\s*[:=]\s*)(['\"]?)[^'\",}\s]+(\s[^'\",}\s]+)?"),
    re.compile(
        r"(?i)(password|token|secret|refresh_token|access_token)(['\"]?\s*[:=]\s*)(['\"]?)[^'\",}\s]+"
    ),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # JWTs
]


def redact(text: str) -> str:
    for pattern in _SECRET_PATTERNS[:2]:
        text = pattern.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}[REDACTED]", text)
    return _SECRET_PATTERNS[2].sub("[REDACTED_JWT]", text)


def _patch(record) -> None:
    record["message"] = redact(record["message"])
    record["extra"].setdefault("request_id", request_id_var.get())
    if record["extra"].get("user_id") is None:
        record["extra"]["user_id"] = user_id_var.get()
    record["extra"].setdefault("route", route_var.get())


class _InterceptHandler(logging.Handler):
    """Send stdlib logging (uvicorn, sqlalchemy, alembic) through loguru."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno
        logger.opt(depth=6, exception=record.exc_info).log(level, record.getMessage())


def _json_sink(message) -> None:
    record = message.record
    line = {
        "ts": record["time"].isoformat(timespec="milliseconds"),
        "level": record["level"].name,
        "msg": record["message"],
        "logger": record["name"],
        **{k: v for k, v in record["extra"].items() if v is not None},
    }
    if record["exception"] is not None:
        line["exception"] = "".join(traceback.format_exception(*record["exception"]))[-4000:]
    sys.stdout.write(json_lib.dumps(line, default=str) + "\n")


def setup_logging(level: str = "INFO", json: bool = True) -> None:
    logger.remove()
    logger.configure(patcher=_patch)
    if json:
        logger.add(_json_sink, level=level.upper(), backtrace=False, diagnose=False)
    else:
        logger.add(sys.stdout, level=level.upper(), backtrace=False, diagnose=False)
    logging.basicConfig(handlers=[_InterceptHandler()], level=0, force=True)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers = [_InterceptHandler()]
        logging.getLogger(name).propagate = False
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)  # our middleware logs requests
