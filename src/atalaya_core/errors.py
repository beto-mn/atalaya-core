import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping
from http import HTTPStatus

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

VALIDATION_ERROR = "validation_error"
INTERNAL_ERROR = "internal_error"


def error_code_for(status_code: int) -> str:
    """Map an HTTP status to a stable code, e.g. 404 -> "not_found"."""
    return HTTPStatus(status_code).phrase.lower().replace(" ", "_").replace("-", "_")


def _error_response(
    request: Request,
    status_code: int,
    error_code: str,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    # BR-SEC-006: log only codes and ids, never paths, messages or tracebacks.
    logger.warning(
        "request_error error_code=%s method=%s request_id=%s",
        error_code,
        request.method,
        uuid.uuid4().hex,
    )
    return JSONResponse({"error_code": error_code}, status_code=status_code, headers=headers)


async def _http_exception_handler(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    return _error_response(request, exc.status_code, error_code_for(exc.status_code), exc.headers)


async def _validation_exception_handler(request: Request, exc: Exception) -> Response:
    return _error_response(request, HTTPStatus.UNPROCESSABLE_CONTENT, VALIDATION_ERROR)


async def _unhandled_exception_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    # A middleware instead of an `Exception` handler: Starlette re-raises after the
    # 500 handler, and the server would then log the traceback (BR-SEC-006).
    try:
        return await call_next(request)
    except Exception:
        return _error_response(request, HTTPStatus.INTERNAL_SERVER_ERROR, INTERNAL_ERROR)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)
    app.middleware("http")(_unhandled_exception_middleware)
