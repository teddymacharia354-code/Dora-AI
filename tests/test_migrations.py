"""Migration safety: upgrade a database that already holds 0007-era Dora data to 0008 and back.

Runs the real Alembic migrations in a subprocess (the migration environment reads DATABASE_URL from the app
settings), so this exercises the same path as a deployment. Production data is never touched.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(db_path: str, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db_path}", "JWT_SECRET": "x" * 40,
           "FERNET_KEY": "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE="}
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=str(ROOT), env=env,
                          capture_output=True, text=True, timeout=180)


def _insert(con, table, values):
    """Insert a legacy row, filling later NOT NULL columns with a harmless value (like a real rollout would)."""
    filled = {}
    for _cid, name, typ, notnull, dflt, pk in con.execute(f"PRAGMA table_info({table})").fetchall():
        if not (notnull and dflt is None and not pk) or name in values:
            continue
        t = (typ or "").upper()
        filled[name] = 0 if ("INT" in t or "BOOL" in t) else ("[]" if "JSON" in t else "")
    filled.update(values)
    names = ",".join(filled)
    marks = ",".join("?" for _ in filled)
    con.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", list(filled.values()))


def _insert_legacy(con):
    now = "2026-11-01 10:00:00"
    _insert(con, "orgs", {"id": 1, "name": "Legacy Org", "created": now})
    _insert(con, "users", {"id": 1, "email": "legacy@example.com", "password_hash": "hash", "org_id": 1,
                           "role": "admin", "created": now})
    _insert(con, "cloud_accounts", {"id": 1, "org_id": 1, "provider": "aws", "name": "Legacy AWS",
                                    "region": "eu-west-1", "provider_account_id": "123456789012",
                                    "creds_enc": "enc", "status": "active", "created": now})
    _insert(con, "conversations", {"id": 1, "org_id": 1, "user_id": 1, "title": "Legacy chat", "created": now})
    _insert(con, "messages", {"id": 1, "conversation_id": 1, "role": "user", "content": "keep me", "created": now})
    _insert(con, "plans", {"id": 1, "org_id": 1, "account_id": 1, "created_by": 1, "title": "Old plan",
                           "summary": "", "actions": "[]", "risks": "[]", "cost_assumptions": "",
                           "needs_confirm": 0, "plan_hash": "abc", "status": "proposed", "created": now})
    _insert(con, "jobs", {"id": 1, "plan_id": 1, "status": "completed", "log": "[]"})


def test_0008_preserves_existing_data_and_is_reversible():
    db = str(Path(tempfile.mkdtemp()) / "legacy.db")
    up = _run(db, "upgrade", "0007")
    assert up.returncode == 0, up.stderr[-2000:]

    con = sqlite3.connect(db)
    try:
        _insert_legacy(con)
        con.commit()
    finally:
        con.close()

    head = _run(db, "upgrade", "head")
    assert head.returncode == 0, head.stderr[-3000:]

    con = sqlite3.connect(db)
    try:
        assert con.execute("select email from users where id=1").fetchone()[0] == "legacy@example.com"
        assert con.execute("select content from messages where id=1").fetchone()[0] == "keep me"
        assert con.execute("select title from plans where id=1").fetchone()[0] == "Old plan"
        # Existing accounts keep working: they are reported as connected, with no invented verification.
        state = con.execute("select connection_state, verified_at from cloud_accounts where id=1").fetchone()
        assert state == ("connected", None)
        # Legacy users are not silently treated as verified.
        assert con.execute("select email_verified, is_personal from users join orgs on orgs.id=users.org_id"
                           " where users.id=1").fetchone()[0] == 0
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        assert {"memberships", "workspaces", "policies", "terms_acceptances", "integrations"} <= tables
        # The backfill made the legacy org personal (it predates organizations).
        assert con.execute("select is_personal from orgs where id=1").fetchone()[0] == 1
    finally:
        con.close()

    down = _run(db, "downgrade", "0007")
    assert down.returncode == 0, down.stderr[-3000:]
    con = sqlite3.connect(db)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(cloud_accounts)")}
        assert "connection_state" not in cols and "workspace_id" not in cols
        assert con.execute("select email from users where id=1").fetchone()[0] == "legacy@example.com"
        left = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        assert "workspaces" not in left and "memberships" not in left
    finally:
        con.close()


def test_0013_observation_provider_scope_and_downgrade(tmp_path):
    db = str(tmp_path / "observations.db")
    up = _run(db, "upgrade", "0012")
    assert up.returncode == 0, up.stderr[-3000:]
    con = sqlite3.connect(db)
    try:
        columns = {row[1] for row in con.execute("PRAGMA table_info(graph_observed_resources)")}
        assert "native_account_key" not in columns
        _insert(con, "cloud_accounts", {"id": 1, "org_id": 1, "provider": "aws", "name": "AWS",
                                        "provider_account_id": "123456789012", "status": "active"})
        _insert(con, "graph_observed_resources", {"id": 1, "org_id": 1, "account_id": 1, "workspace_id": None,
                                                   "graph_key": "a" * 64, "identity": "b" * 64, "provider": "aws",
                                                   "region": "us-east-1", "type": "vpc", "identifier": "vpc-1",
                                                   "observed_at": "2026-11-01 10:00:00"})
        con.commit()
    finally:
        con.close()

    up = _run(db, "upgrade", "0013")
    assert up.returncode == 0, up.stderr[-3000:]
    con = sqlite3.connect(db)
    try:
        columns = {row[1] for row in con.execute("PRAGMA table_info(graph_observed_resources)")}
        assert "native_account_key" in columns
        from app.graph.identity import native_account_key
        assert con.execute("select native_account_key from graph_observed_resources where id=1").fetchone()[0] \
            == native_account_key("aws", "123456789012")
    finally:
        con.close()

    down = _run(db, "downgrade", "0012")
    assert down.returncode == 0, down.stderr[-3000:]
    con = sqlite3.connect(db)
    try:
        columns = {row[1] for row in con.execute("PRAGMA table_info(graph_observed_resources)")}
        assert "native_account_key" not in columns
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "graph_observed_resources" in tables
    finally:
        con.close()


def test_0011_graph_tables_upgrade_and_downgrade(tmp_path):
    db = str(tmp_path / "graph.db")
    tables = {"graph_relationships", "graph_outbox", "graph_projection_state"}
    for command, revision, expected in (
        ("upgrade", "0010", set()),
        ("upgrade", "0011", tables),
        ("downgrade", "0010", set()),
    ):
        result = _run(db, command, revision)
        assert result.returncode == 0, result.stderr
        with sqlite3.connect(db) as con:
            actual = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            assert actual & tables == expected
            assert {"plans", "users", "resources"} <= actual
