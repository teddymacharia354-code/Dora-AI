import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import FileResponse
from .config import settings
from sqlalchemy import inspect
from .db import engine
from . import models  # noqa: F401  (register tables)
from .api import router
from .channels_api import router as channels_router
from .oauth import router as oauth_router
from .v3_api import router as v3_router
from .hybrid_api import router as hybrid_router
from .operator_api import router as operator_router
from . import obs
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from . import errors


@asynccontextmanager
async def lifespan(app):
    settings.validate()
    cols = {c["name"] for c in inspect(engine).get_columns("jobs")} if inspect(engine).has_table("jobs") else set()
    ins = inspect(engine)
    conv_cols = {c["name"] for c in ins.get_columns("conversations")} if ins.has_table("conversations") else set()
    if "locked_until" not in cols or not ins.has_table("channel_inbox") or "summary" not in conv_cols \
            or not ins.has_table("memories"):
        raise RuntimeError("Database is not migrated. Run: alembic upgrade head")
    if not ins.has_table("workspace_snapshots"):
        # Additive migration 0007. Dora still runs; server-side snapshot storage reports snapshot_store_unavailable.
        print("[dora] WARNING: run `alembic upgrade head` to enable server-side snapshot storage (0007)", flush=True)
    if not ins.has_table("environments"):
        # Additive migration 0008. Legacy flows keep working; /api/op/* reports operator_store_unavailable.
        print("[dora] WARNING: run `alembic upgrade head` to enable operator features (0008)", flush=True)
    yield


app = FastAPI(title="Dora", lifespan=lifespan)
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
app.include_router(operator_router)
obs.install(app)
_STATIC = os.path.join(os.path.dirname(__file__), "static")


app.mount("/static", StaticFiles(directory=_STATIC), name="static")


@app.get("/health")
def health():
    """Liveness: the process is up. Does not touch the database."""
    return {"ok": True}


@app.get("/ready")
def ready():
    """Readiness: database reachable, schema at the expected revision, required settings present."""
    return obs.readiness()


@app.get("/")
def index():
    return FileResponse(os.path.join(_STATIC, "index.html"))


@app.get("/sw.js")
def service_worker():
    # Served from the root so it can cache the whole app for offline mode.
    return FileResponse(os.path.join(_STATIC, "sw.js"), media_type="text/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(os.path.join(_STATIC, "manifest.webmanifest"), media_type="application/manifest+json")
