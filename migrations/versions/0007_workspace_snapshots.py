"""Latest offline snapshot per user (stable key, replaced in place). Additive only.

Revision ID: 0007
Revises: 0006
"""
from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workspace_snapshots",
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("content_hash", sa.String(64), nullable=False),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stored_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("location", sa.String(10), nullable=False),
        sa.Column("s3_key", sa.String(300), nullable=True),
        sa.Column("data_enc", sa.Text, nullable=True),
        sa.Column("size", sa.Integer, nullable=False, server_default="0"),
        sa.Column("reason", sa.String(20), nullable=False, server_default="interval"),
    )
    op.create_index("ix_workspace_snapshots_org_id", "workspace_snapshots", ["org_id"])


def downgrade():
    op.drop_index("ix_workspace_snapshots_org_id", table_name="workspace_snapshots")
    op.drop_table("workspace_snapshots")
