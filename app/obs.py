"""Observability: request ids, optional structured JSON access logs, readiness probe."""
import json
import logging
import time
import uuid
from fastapi.responses import JSONResponse
from sqlalchemy import inspect, text
from .config import settings
from .db import engine

log = logging.getLogger("dora.access")
REQUIRED_TABLES = ("jobs", "plans", "audit", "channel_inbox", "memories")
OPERATOR_TABLES = ("environments", "inventory_resources", "findings", "audit_seals")


def install(app):
    @app.middleware("http")
    async def request_id(request, call_next):
        rid = request.headers.get("x-request-id", "")
        rid = rid if rid and len(rid) <= 64 and rid.replace("-", "").isalnum() else uuid.uuid4().hex
        t0 = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        if settings.log_format == "json":
            # Path only (no query string: it can carry identifiers); never headers or bodies.
            log.info(json.dumps({"request_id": rid, "method": request.method, "path": request.url.path,
                                 "status": response.status_code,
                                 "ms": round((time.perf_counter() - t0) * 1000, 1)}))
        return response

    if settings.log_format == "json" and not log.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
        log.propagate = False


def readiness():
    checks = {}
    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception as e:
        checks["database"] = f"error: {type(e).__name__}"
    if checks["database"] == "ok":
        ins = inspect(engine)
        missing = [t for t in REQUIRED_TABLES if not ins.has_table(t)]
        checks["schema"] = "ok" if not missing else f"missing {missing}; run alembic upgrade head"
        op_missing = [t for t in OPERATOR_TABLES if not ins.has_table(t)]
        checks["operator_schema"] = "ok" if not op_missing else "not migrated (0008); operator features disabled"
    try:
        settings.validate()
        checks["config"] = "ok"
    except Exception as e:
        checks["config"] = f"error: {str(e)[:200]}"
    ok = checks.get("database") == "ok" and checks.get("schema") == "ok" and checks.get("config") == "ok"
    return JSONResponse({"ready": ok, "checks": checks}, status_code=200 if ok else 503)
