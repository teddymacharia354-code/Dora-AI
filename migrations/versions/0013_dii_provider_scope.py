"""Fence inventory against a cloud connection being rebound to another native account.

Revision ID: 0013
Revises: 0012
"""
from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("graph_observed_resources", sa.Column("native_account_key", sa.String(64), nullable=True))


def downgrade():
    op.drop_column("graph_observed_resources", "native_account_key")
