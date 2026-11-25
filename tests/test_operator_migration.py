"""Migration 0008 applies and reverts cleanly on SQLite (PostgreSQL triggers are exercised in the real-DB plan)."""
import os
import subprocess
import sys
import tempfile

import sqlalchemy as sa

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _alembic(url, *args):
    env = dict(os.environ, DATABASE_URL=url)
    env.setdefault("JWT_SECRET", "x" * 40)
    env.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=ROOT, env=env, capture_output=True, text=True,
                       timeout=120)
    assert r.returncode == 0, r.stderr[-2000:]


def test_0008_upgrade_and_downgrade():
    url = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "mig.db")
    _alembic(url, "upgrade", "head")
    names = set(sa.inspect(sa.create_engine(url)).get_table_names())
    assert {"environments", "plan_approvals", "inventory_resources", "findings", "cost_records", "incidents",
            "api_tokens", "audit_seals"} <= names
    _alembic(url, "downgrade", "0007")
    names = set(sa.inspect(sa.create_engine(url)).get_table_names())
    assert "audit_seals" not in names and "plans" in names
