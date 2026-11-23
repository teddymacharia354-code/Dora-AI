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
from fastapi.staticfiles import StaticFiles


@asynccontextmanager
async def lifespan(app):
    settings.validate()
    cols = {c["name"] for c in inspect(engine).get_columns("jobs")} if inspect(engine).has_table("jobs") else set()
    ins = inspect(engine)
    conv_cols = {c["name"] for c in ins.get_columns("conversations")} if ins.has_table("conversations") else set()
    if "locked_until" not in cols or not ins.has_table("channel_inbox") or "summary" not in conv_cols \
            or not ins.has_table("memories"):
        raise RuntimeError("Database is not migrated. Run: alembic upgrade head")
    yield


app = FastAPI(title="Dora", lifespan=lifespan)
app.include_router(router)
app.include_router(channels_router)
app.include_router(oauth_router)
app.include_router(v3_router)
_STATIC = os.path.join(os.path.dirname(__file__), "static")


app.mount("/static", StaticFiles(directory=_STATIC), name="static")


@app.get("/service-worker.js")
def service_worker():
    return FileResponse(
        os.path.join(_STATIC, "service-worker.js"),
        media_type="application/javascript",
        headers={
            "Service-Worker-Allowed": "/",
            "Cache-Control": "no-cache",
        },
    )


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(os.path.join(_STATIC, "index.html"))
