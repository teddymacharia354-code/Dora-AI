from alembic import context
from sqlalchemy import engine_from_config, pool
from app.config import settings
from app.db import Base
from app import models  # noqa: F401

config = context.config
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
target_metadata = Base.metadata


def run_migrations_offline():
    context.configure(url=settings.database_url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    settings.validate_database()
    engine = engine_from_config(config.get_section(config.config_ini_section), prefix="sqlalchemy.",
                                poolclass=pool.NullPool, hide_parameters=True)
    with engine.connect() as conn:
        if conn.dialect.name == "postgresql":
            # Acquire before Alembic reads the version table. PostgreSQL releases the lock on commit or rollback.
            with conn.begin():
                conn.exec_driver_sql("SET LOCAL lock_timeout = '30s'")
                conn.exec_driver_sql("SELECT pg_advisory_xact_lock(651735125194526725)")
                context.configure(connection=conn, target_metadata=target_metadata)
                context.run_migrations()
            return
        context.configure(connection=conn, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
