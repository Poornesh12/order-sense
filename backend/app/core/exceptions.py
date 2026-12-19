from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from loguru import logger
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.responses import error_response


class AppError(Exception):
    """Base for every domain error. Subclasses set a stable `code` and HTTP status."""

    status_code: int = 400
    code: str = "BAD_REQUEST"

    def __init__(self, message: str = "", details: dict | None = None):
        super().__init__(message or self.code)
        self.message = message or self.code.replace("_", " ").capitalize()
        self.details = details or {}


class ValidationAppError(AppError):
    status_code, code = 400, "VALIDATION_ERROR"


class NotFoundError(AppError):
    status_code, code = 404, "NOT_FOUND"


class ForbiddenError(AppError):
    status_code, code = 403, "FORBIDDEN"


class UnauthenticatedError(AppError):
    status_code, code = 401, "UNAUTHENTICATED"


class ConflictError(AppError):
    status_code, code = 409, "CONFLICT"


class InvalidCredentialsError(AppError):
    status_code, code = 401, "INVALID_CREDENTIALS"


class AccountLockedError(AppError):
    status_code, code = 429, "ACCOUNT_LOCKED"


class EmailExistsError(AppError):
    status_code, code = 409, "EMAIL_EXISTS"


class CannotModifySelfError(AppError):
    status_code, code = 400, "CANNOT_MODIFY_SELF"


_HTTP_CODES = {401: "UNAUTHENTICATED", 403: "FORBIDDEN", 404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError):
        return error_response(exc.status_code, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError):
        fields = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
        return error_response(400, "VALIDATION_ERROR", "Invalid request", {"fields": fields})

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, exc: StarletteHTTPException):
        code = _HTTP_CODES.get(exc.status_code, "HTTP_ERROR")
        return error_response(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def _unhandled(_: Request, exc: Exception):
        logger.opt(exception=exc).error("unhandled error")
        return error_response(500, "INTERNAL_ERROR", "Something went wrong")
