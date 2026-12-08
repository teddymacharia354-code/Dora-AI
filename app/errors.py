"""Central error handling: users get clear messages, logs get the details.

* Unhandled exceptions -> 500 {"detail": {"code": "server_error", "message": ..., "request_id": ...}}. The traceback
  is written to the server log with the same request id, never sent to the browser.
* Database outages (SQLAlchemy OperationalError / DBAPIError / pool timeouts) -> 503 "service_unavailable".
* Request validation errors -> 422 {"detail": {"code": "validation_failed", "message": ..., "fields": [...]}} instead
  of FastAPI's raw list of pydantic errors (which the old client showed verbatim, e.g. `[{"type":"string_too_short"`).

HTTPExceptions raised on purpose keep their status code and detail, so existing structured codes are unchanged.
"""
import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, OperationalError, TimeoutError as PoolTimeout
from .config import settings

log = logging.getLogger("dora.errors")

SERVER_ERROR = "We couldn't complete your request. Please try again."
UNAVAILABLE = "Dora is temporarily unavailable. Please try again in a moment."
VALIDATION = "Please check the information you entered and try again."


def _rid() -> str:
    return uuid.uuid4().hex[:12]


async def _validation(request: Request, exc: RequestValidationError):
    fields = sorted({str(e.get("loc", ["", ""])[-1]) for e in exc.errors() if e.get("loc")})
    log.info("validation_failed path=%s fields=%s", request.url.path, fields)
    return JSONResponse(status_code=422, content={"detail": {"code": "validation_failed", "message": VALIDATION,
                                                             "fields": fields}})


async def _database(request: Request, exc: Exception):
    rid = _rid()
    log.error("database_unavailable rid=%s path=%s error=%s", rid, request.url.path, type(exc).__name__,
              exc_info=None if settings.production else exc)
    return JSONResponse(status_code=503, headers={"Retry-After": "10"},
                        content={"detail": {"code": "service_unavailable", "message": UNAVAILABLE, "request_id": rid}})


async def _unhandled(request: Request, exc: Exception):
    rid = _rid()
    log.error("unhandled_error rid=%s method=%s path=%s", rid, request.method, request.url.path, exc_info=exc)
    return JSONResponse(status_code=500,
                        content={"detail": {"code": "server_error", "message": SERVER_ERROR, "request_id": rid}})


class ProductionErrors:
    """Catch unhandled HTTP errors before the server can log a raw exception."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False

        async def send_response(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, send_response)
        except Exception as exc:
            rid = _rid()
            log.error("unhandled_error rid=%s error=%s", rid, type(exc).__name__)
            if started:
                raise RuntimeError(f"Response interrupted, request {rid}") from None
            response = JSONResponse(status_code=500, content={"detail": {
                "code": "server_error", "message": SERVER_ERROR, "request_id": rid}})
            await response(scope, receive, send)


def install(app: FastAPI) -> None:
    app.add_exception_handler(RequestValidationError, _validation)
    for exc in (OperationalError, DBAPIError, PoolTimeout):
        app.add_exception_handler(exc, _database)
    if settings.production:
        app.add_middleware(ProductionErrors)
    else:
        app.add_exception_handler(Exception, _unhandled)
