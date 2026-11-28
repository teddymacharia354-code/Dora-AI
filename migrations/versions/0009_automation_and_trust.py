"""Automation engine, trust controls and state durability.

Revision ID: 0009
Revises: 0008
Additive only: existing installations keep working; every new table is new, nothing is altered destructively.
"""
from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def _ts(name):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def upgrade():
    # ---- trust: state backups and multi-approver decisions ----
    op.create_table(
        "tf_state_backups",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("serial", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(20), nullable=False, server_default="apply"),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("key", sa.String(300), nullable=True),
        sa.Column("data_enc", sa.Text(), nullable=True),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tf_state_backups_org_id", "tf_state_backups", ["org_id"])
    op.create_index("ix_tf_state_backups_workspace_id", "tf_state_backups", ["workspace_id"])
    op.create_index("ix_tf_state_backups_sha256", "tf_state_backups", ["sha256"])
    op.create_table(
        "plan_approvals",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plan_id", sa.Integer(), sa.ForeignKey("plans.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False, server_default="approved"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_plan_approvals_plan_id", "plan_approvals", ["plan_id"])
    op.create_index("ix_plan_approvals_user_id", "plan_approvals", ["user_id"])

    # ---- automation ----
    op.create_table(
        "automation_templates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("key", sa.String(60), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("category", sa.String(40), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("provider", sa.String(20), nullable=False, server_default="aws"),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("read_only", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("can_plan", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("requires_approval", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sort", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_automation_templates_key", "automation_templates", ["key"], unique=True)
    op.create_index("ix_automation_templates_category", "automation_templates", ["category"])

    op.create_table(
        "automations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=True),
        sa.Column("account_id", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("permission_level", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        _ts("next_run_at"),
        _ts("last_run_at"),
        _ts("last_success_at"),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("active_run_id", sa.Integer(), nullable=True),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated", sa.DateTime(timezone=True), nullable=False),
    )
    for name, cols in (("ix_automations_org_id", ["org_id"]), ("ix_automations_workspace_id", ["workspace_id"]),
                       ("ix_automations_account_id", ["account_id"]), ("ix_automations_status", ["status"]),
                       ("ix_automations_next_run_at", ["next_run_at"])):
        op.create_index(name, "automations", cols)

    op.create_table(
        "automation_versions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("automation_id", sa.Integer(), sa.ForeignKey("automations.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("definition", sa.JSON(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_automation_versions_automation_id", "automation_versions", ["automation_id"])

    op.create_table(
        "automation_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("automation_id", sa.Integer(), sa.ForeignKey("automations.id"), nullable=False),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=True),
        sa.Column("account_id", sa.Integer(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("trigger", sa.String(20), nullable=False, server_default="schedule"),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        _ts("started"),
        _ts("finished"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_by", sa.String(80), nullable=True),
        _ts("locked_until"),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("report", sa.Text(), nullable=False, server_default=""),
        sa.Column("findings", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("plan_id", sa.Integer(), nullable=True),
        sa.Column("notifications", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    for name, cols in (("ix_automation_runs_automation_id", ["automation_id"]), ("ix_automation_runs_org_id", ["org_id"]),
                       ("ix_automation_runs_status", ["status"])):
        op.create_index(name, "automation_runs", cols)

    op.create_table(
        "automation_steps",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("automation_runs.id"), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("type", sa.String(40), nullable=False),
        sa.Column("title", sa.String(160), nullable=False, server_default=""),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("output", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        _ts("started"),
        _ts("finished"),
    )
    op.create_index("ix_automation_steps_run_id", "automation_steps", ["run_id"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("body", sa.Text(), nullable=False, server_default=""),
        sa.Column("meta", sa.JSON(), nullable=False),
        sa.Column("read", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_notifications_org_id", "notifications", ["org_id"])
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])


def downgrade():
    op.drop_table("notifications")
    op.drop_table("automation_steps")
    op.drop_table("automation_runs")
    op.drop_table("automation_versions")
    op.drop_table("automations")
    op.drop_table("automation_templates")
    op.drop_table("plan_approvals")
    op.drop_table("tf_state_backups")
