from typing import Any

from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

MAX_PAGE_SIZE = 100


def envelope(result: Any = None, status_code: int = 200, message: str = "success") -> dict:
    return {"status": {"statusCode": status_code, "statusMessage": message}, "result": result}


def ok(result: Any = None, status_code: int = 200, message: str = "success") -> JSONResponse:
    return JSONResponse(jsonable_encoder(envelope(result, status_code, message)), status_code=status_code)


def error_response(status_code: int, code: str, message: str, details: dict | None = None) -> JSONResponse:
    body = envelope(None, status_code, message)
    body["error"] = {"code": code, "details": details or {}}
    return JSONResponse(jsonable_encoder(body), status_code=status_code)


def paginated(items: list, total: int, page: int, page_size: int) -> dict:
    return {"items": items, "total": total, "page": page, "page_size": page_size}
