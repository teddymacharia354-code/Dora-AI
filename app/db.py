from functools import cache
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from .config import settings

settings.validate_database()
_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
if settings.production:
    _args["connect_timeout"] = 4
engine = create_engine(settings.database_url, pool_pre_ping=True, hide_parameters=True, connect_args=_args)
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
        if settings.production:
            connection.exec_driver_sql("SET LOCAL statement_timeout = '4s'")
        current = frozenset(MigrationContext.configure(connection).get_current_heads())
    if current != expected_revisions():
        raise RuntimeError("Database schema revision differs from this release. Run the release migration.")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
