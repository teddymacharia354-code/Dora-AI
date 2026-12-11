from functools import cache
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from .config import settings

_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
if settings.production and not settings.database_url.startswith("sqlite"):
    _args["connect_timeout"] = 4
engine = create_engine(settings.database_url, pool_pre_ping=True, connect_args=_args, hide_parameters=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


@cache
def expected_revisions():
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))
    return frozenset(ScriptDirectory.from_config(config).get_heads())


def require_schema():
    with engine.connect() as connection:
        current = frozenset(MigrationContext.configure(connection).get_current_heads())
    if current != expected_revisions():
        raise RuntimeError("Production database schema does not match the release")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
