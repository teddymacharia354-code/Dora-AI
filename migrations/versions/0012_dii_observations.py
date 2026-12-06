"""Add canonical provider observations for DII.

Revision ID: 0012
Revises: 0011
"""
from alembic import op
import sqlalchemy as sa

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "graph_observed_resources",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("cloud_accounts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("workspace_id", sa.Integer()),
        sa.Column("graph_key", sa.String(64), nullable=False),
        sa.Column("identity", sa.String(64), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("region", sa.String(80), nullable=False),
        sa.Column("type", sa.String(100), nullable=False),
        sa.Column("identifier", sa.String(512), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("org_id", "graph_key", name="uq_graph_observed_key"),
    )
    op.create_index("ix_graph_observed_resources_account_id", "graph_observed_resources", ["account_id"])


def downgrade():
    op.drop_index("ix_graph_observed_resources_account_id", table_name="graph_observed_resources")
    op.drop_table("graph_observed_resources")
