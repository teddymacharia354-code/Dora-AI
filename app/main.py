import asyncio
import os
import time
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from .config import settings
from sqlalchemy import inspect
from sqlalchemy.exc import OperationalError
from .db import engine, require_schema
from . import models  # noqa: F401  (register tables)
from .api import router
from .channels_api import router as channels_router
from .oauth import router as oauth_router
from .v3_api import router as v3_router
from .hybrid_api import router as hybrid_router
from .org_api import router as org_router, terms_router
from .connect_api import router as connect_router
from .automation_api import router as automation_router
from .graph.api import router as dii_router
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from . import errors


@asynccontextmanager
async def lifespan(app):
    settings.validate()
    if settings.production:
        # The existing PostgreSQL container can still be booting when Docker restarts this API.
        boot_wait = 40 if settings.existing_database_role == "dora_runtime" else 0
        deadline = time.monotonic() + boot_wait
        while True:
            try:
                await asyncio.to_thread(require_schema)
                break
            except OperationalError:
                if time.monotonic() < deadline:
                    await asyncio.sleep(1)
                    continue
                raise RuntimeError("Production startup could not connect to PostgreSQL") from None
            except Exception:
                raise RuntimeError("Production startup requires PostgreSQL at this release's schema revision") from None
        yield
        return
    cols = {c["name"] for c in inspect(engine).get_columns("jobs")} if inspect(engine).has_table("jobs") else set()
    ins = inspect(engine)
    conv_cols = {c["name"] for c in ins.get_columns("conversations")} if ins.has_table("conversations") else set()
    if "locked_until" not in cols or not ins.has_table("channel_inbox") or "summary" not in conv_cols \
            or not ins.has_table("memories"):
        raise RuntimeError("Database is not migrated. Run: alembic upgrade head")
    if not ins.has_table("workspace_snapshots"):
        # Additive migration 0007. Dora still runs; server-side snapshot storage reports snapshot_store_unavailable.
        print("[dora] WARNING: run `alembic upgrade head` to enable server-side snapshot storage (0007)", flush=True)
    if not ins.has_table("automations"):
        # Additive migration 0009: the console keeps working, the Automation pages report that it is not enabled.
        print("[dora] WARNING: run `alembic upgrade head` to enable Automation (0009)", flush=True)
    elif ins.has_table("automation_runs") and "recovered" not in {
            c["name"] for c in ins.get_columns("automation_runs")}:
        # Additive migration 0010: lease recovery and heartbeats for automation runs.
        print("[dora] WARNING: run `alembic upgrade head` to enable automation lease recovery (0010)", flush=True)
    yield


app = FastAPI(title="Dora", lifespan=lifespan, debug=False)
errors.install(app)
# Cross-origin access only for the exact origins configured (Firebase Hosting frontend, see docs/DEPLOYMENT.md).
# The API authenticates with an Authorization: Bearer header, not cookies, so credentials stay disabled and no
# wildcard is ever used. With no origins configured (backend serves the app itself) no CORS headers are sent.
if settings.allowed_origins():
    app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins(), allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type"], max_age=600)
app.include_router(router)
app.include_router(channels_router)
app.include_router(oauth_router)
app.include_router(v3_router)
app.include_router(hybrid_router)
app.include_router(org_router)
app.include_router(terms_router)
app.include_router(connect_router)
app.include_router(automation_router)
app.include_router(dii_router)
_STATIC = os.path.join(os.path.dirname(__file__), "static")


app.mount("/static", StaticFiles(directory=_STATIC), name="static")


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/ready", include_in_schema=False)
def ready():
    try:
        require_schema()
    except Exception:
        return JSONResponse(status_code=503, content={"ok": False}, headers={"Cache-Control": "no-store"})
    return JSONResponse(content={"ok": True}, headers={"Cache-Control": "no-store"})


@app.get("/")
def index():
    return FileResponse(os.path.join(_STATIC, "index.html"))


@app.get("/console")
def console():
    """The Dora console: contexts, cloud connections, cloud worlds and organization management."""
    return FileResponse(os.path.join(_STATIC, "console.html"))


@app.get("/terms")
def terms_page():
    """A real, readable Terms & Conditions page with its version (spec PART 2)."""
    return FileResponse(os.path.join(_STATIC, "terms.html"))


@app.get("/sw.js")
def service_worker():
    # Served from the root so it can cache the whole app for offline mode.
    return FileResponse(os.path.join(_STATIC, "sw.js"), media_type="text/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(os.path.join(_STATIC, "manifest.webmanifest"), media_type="application/manifest+json")
