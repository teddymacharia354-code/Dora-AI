"""terraform engine: plan kinds, job phases, workspaces, artifacts

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None
TS = sa.DateTime(timezone=True)


def upgrade():
    op.add_column("plans", sa.Column("kind", sa.String(20), nullable=False, server_default="actions"))
    op.add_column("plans", sa.Column("workspace_id", sa.Integer, nullable=True))
    op.add_column("plans", sa.Column("tf", sa.JSON, nullable=True))
    op.add_column("jobs", sa.Column("phase", sa.String(20), nullable=False, server_default="execute"))
    op.drop_index("ix_jobs_plan_id", table_name="jobs")          # a plan may now have several jobs
    op.create_index("ix_jobs_plan_id", "jobs", ["plan_id"])
    op.create_table("tf_workspaces",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("account_id", sa.Integer, sa.ForeignKey("cloud_accounts.id"), nullable=False),
        sa.Column("name", sa.String(60), nullable=False),
        sa.Column("files", sa.JSON, nullable=False),
        sa.Column("state_enc", sa.Text, nullable=True),
        sa.Column("state_serial", sa.Integer, nullable=False),
        sa.Column("busy_job_id", sa.Integer, nullable=True),
        sa.Column("created", TS, nullable=False),
        sa.Column("updated", TS, nullable=False))
    op.create_index("ix_tf_workspaces_org_id", "tf_workspaces", ["org_id"])
    op.create_index("uq_tf_workspaces_org_name", "tf_workspaces", ["org_id", "name"], unique=True)
    op.create_table("tf_artifacts",
        sa.Column("plan_id", sa.Integer, sa.ForeignKey("plans.id"), primary_key=True),
        sa.Column("files", sa.JSON, nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("plan_enc", sa.Text, nullable=True),
        sa.Column("lock_file", sa.Text, nullable=True),
        sa.Column("created", TS, nullable=False))


def downgrade():
    op.drop_table("tf_artifacts")
    op.drop_table("tf_workspaces")
    op.drop_index("ix_jobs_plan_id", table_name="jobs")
    op.create_index("ix_jobs_plan_id", "jobs", ["plan_id"], unique=True)
    op.drop_column("jobs", "phase")
    op.drop_column("plans", "tf")
    op.drop_column("plans", "workspace_id")
    op.drop_column("plans", "kind")
