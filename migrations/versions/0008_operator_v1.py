"""Operator v1: environments and approval policy, multi-person approvals, estate inventory, findings, cost records,
alerts and incidents, scoped API tokens, and a hash chain over the audit log. Additive only: no existing table changes.

On PostgreSQL it also installs a trigger that rejects UPDATE and DELETE on `audit` and `audit_seals`, making the audit
log append-only at the database level (SQLite has no equivalent here; the hash chain still detects tampering).

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

APPEND_ONLY = """
CREATE OR REPLACE FUNCTION dora_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'dora: % on % is not allowed (append-only audit log)', TG_OP, TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;
"""


def upgrade():
    op.create_table(
        "environments",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("tier", sa.String(20), nullable=False),
        sa.Column("required_approvals", sa.Integer, nullable=False),
        sa.Column("allow_self_approval", sa.Boolean, nullable=False),
        sa.Column("change_freeze", sa.Boolean, nullable=False),
        sa.Column("auto_rollback", sa.Boolean, nullable=False),
        sa.Column("notes", sa.Text, nullable=False),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("org_id", "name", name="uq_environments_org_name"),
    )
    op.create_index("ix_environments_org_id", "environments", ["org_id"], unique=False)
    op.create_table(
        "account_environments",
        sa.Column("account_id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("environment_id", sa.Integer, nullable=False),
    )
    op.create_index("ix_account_environments_org_id", "account_environments", ["org_id"], unique=False)
    op.create_index("ix_account_environments_environment_id", "account_environments", ["environment_id"], unique=False)
    op.create_table(
        "plan_approvals",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("plan_id", sa.Integer, nullable=False),
        sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column("plan_hash", sa.String(64), nullable=False),
        sa.Column("via", sa.String(20), nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("plan_id", "user_id", "plan_hash", name="uq_plan_approvals_once"),
    )
    op.create_index("ix_plan_approvals_org_id", "plan_approvals", ["org_id"], unique=False)
    op.create_index("ix_plan_approvals_plan_id", "plan_approvals", ["plan_id"], unique=False)
    op.create_table(
        "discovery_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("account_id", sa.Integer, nullable=False),
        sa.Column("source", sa.String(30), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("counts", sa.JSON, nullable=False),
        sa.Column("errors", sa.JSON, nullable=False),
        sa.Column("started", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_discovery_runs_account_id", "discovery_runs", ["account_id"], unique=False)
    op.create_index("ix_discovery_runs_org_id", "discovery_runs", ["org_id"], unique=False)
    op.create_table(
        "inventory_resources",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("account_id", sa.Integer, nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("region", sa.String(40), nullable=False),
        sa.Column("rtype", sa.String(60), nullable=False),
        sa.Column("native_type", sa.String(100), nullable=False),
        sa.Column("native_id", sa.String(400), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("tags", sa.JSON, nullable=False),
        sa.Column("owner", sa.String(120), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("config", sa.JSON, nullable=False),
        sa.Column("relationships", sa.JSON, nullable=False),
        sa.Column("managed_by", sa.String(20), nullable=False),
        sa.Column("source", sa.String(30), nullable=False),
        sa.Column("confidence", sa.String(10), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("org_id", "account_id", "native_id", name="uq_inventory_native"),
    )
    op.create_index("ix_inventory_resources_account_id", "inventory_resources", ["account_id"], unique=False)
    op.create_index("ix_inventory_resources_org_id", "inventory_resources", ["org_id"], unique=False)
    op.create_table(
        "inventory_changes",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("account_id", sa.Integer, nullable=False),
        sa.Column("resource_id", sa.Integer, nullable=False),
        sa.Column("run_id", sa.Integer, nullable=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("diff", sa.JSON, nullable=False),
        sa.Column("attributed_plan_id", sa.Integer, nullable=True),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_inventory_changes_ts", "inventory_changes", ["ts"], unique=False)
    op.create_index("ix_inventory_changes_resource_id", "inventory_changes", ["resource_id"], unique=False)
    op.create_index("ix_inventory_changes_account_id", "inventory_changes", ["account_id"], unique=False)
    op.create_index("ix_inventory_changes_org_id", "inventory_changes", ["org_id"], unique=False)
    op.create_table(
        "findings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("account_id", sa.Integer, nullable=False),
        sa.Column("resource_id", sa.Integer, nullable=True),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("rule_id", sa.String(60), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("evidence", sa.JSON, nullable=False),
        sa.Column("remediation", sa.Text, nullable=False),
        sa.Column("remediation_action", sa.JSON, nullable=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("suppressed_by", sa.Integer, nullable=True),
        sa.Column("suppress_reason", sa.Text, nullable=False),
        sa.Column("suppressed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("plan_id", sa.Integer, nullable=True),
        sa.Column("first_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("org_id", "fingerprint", name="uq_findings_fingerprint"),
    )
    op.create_index("ix_findings_account_id", "findings", ["account_id"], unique=False)
    op.create_index("ix_findings_org_id", "findings", ["org_id"], unique=False)
    op.create_index("ix_findings_resource_id", "findings", ["resource_id"], unique=False)
    op.create_table(
        "cost_records",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("account_id", sa.Integer, nullable=False),
        sa.Column("day", sa.String(10), nullable=False),
        sa.Column("service", sa.String(120), nullable=False),
        sa.Column("resource_native_id", sa.String(400), nullable=False),
        sa.Column("amount", sa.Float, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("tags", sa.JSON, nullable=False),
        sa.Column("source", sa.String(30), nullable=False),
        sa.Column("import_id", sa.String(64), nullable=False),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_cost_records_import_id", "cost_records", ["import_id"], unique=False)
    op.create_index("ix_cost_records_day", "cost_records", ["day"], unique=False)
    op.create_index("ix_cost_records_account_id", "cost_records", ["account_id"], unique=False)
    op.create_index("ix_cost_records_org_id", "cost_records", ["org_id"], unique=False)
    op.create_table(
        "alerts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("source", sa.String(30), nullable=False),
        sa.Column("external_id", sa.String(200), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("resource_hint", sa.String(400), nullable=False),
        sa.Column("payload", sa.JSON, nullable=False),
        sa.Column("incident_id", sa.Integer, nullable=True),
        sa.Column("received", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_alerts_incident_id", "alerts", ["incident_id"], unique=False)
    op.create_index("ix_alerts_fingerprint", "alerts", ["fingerprint"], unique=False)
    op.create_index("ix_alerts_org_id", "alerts", ["org_id"], unique=False)
    op.create_table(
        "incidents",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("owner_user_id", sa.Integer, nullable=True),
        sa.Column("context", sa.JSON, nullable=False),
        sa.Column("hypotheses", sa.JSON, nullable=False),
        sa.Column("postmortem", sa.Text, nullable=False),
        sa.Column("alert_count", sa.Integer, nullable=False),
        sa.Column("opened", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_incidents_org_id", "incidents", ["org_id"], unique=False)
    op.create_index("ix_incidents_fingerprint", "incidents", ["fingerprint"], unique=False)
    op.create_table(
        "incident_events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("incident_id", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("actor_user_id", sa.Integer, nullable=True),
        sa.Column("detail", sa.JSON, nullable=False),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_incident_events_org_id", "incident_events", ["org_id"], unique=False)
    op.create_index("ix_incident_events_incident_id", "incident_events", ["incident_id"], unique=False)
    op.create_table(
        "api_tokens",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("prefix", sa.String(16), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("scopes", sa.JSON, nullable=False),
        sa.Column("expires", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked", sa.Boolean, nullable=False),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("token_hash", name="None"),
    )
    op.create_index("ix_api_tokens_prefix", "api_tokens", ["prefix"], unique=False)
    op.create_index("ix_api_tokens_org_id", "api_tokens", ["org_id"], unique=False)
    op.create_table(
        "audit_seals",
        sa.Column("audit_id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("seq", sa.Integer, nullable=False),
        sa.Column("prev_hash", sa.String(64), nullable=False),
        sa.Column("entry_hash", sa.String(64), nullable=False),
        sa.Column("sealed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_seals_org_id", "audit_seals", ["org_id"], unique=False)
    if op.get_bind().dialect.name == "postgresql":
        op.execute(APPEND_ONLY)
        for t in ("audit", "audit_seals"):
            op.execute(f"CREATE TRIGGER dora_{t}_append_only BEFORE UPDATE OR DELETE ON {t} "
                       f"FOR EACH ROW EXECUTE FUNCTION dora_append_only()")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        for t in ("audit", "audit_seals"):
            op.execute(f"DROP TRIGGER IF EXISTS dora_{t}_append_only ON {t}")
        op.execute("DROP FUNCTION IF EXISTS dora_append_only()")
    for t in reversed(OPERATOR_TABLES):
        op.drop_table(t)


OPERATOR_TABLES = ("environments", "account_environments", "plan_approvals", "discovery_runs", "inventory_resources",
                   "inventory_changes", "findings", "cost_records", "alerts", "incidents", "incident_events",
                   "api_tokens", "audit_seals")
