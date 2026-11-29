"""Run lease recovery: heartbeat timestamp and recovery counter.

Revision ID: 0010
Revises: 0009
Additive only. Existing automation runs keep working: ``recovered`` defaults to 0 and ``heartbeat_at`` is nullable.
"""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("automation_runs") as b:
        b.add_column(sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("recovered", sa.Integer(), nullable=False, server_default="0"))


def downgrade():
    with op.batch_alter_table("automation_runs") as b:
        b.drop_column("recovered")
        b.drop_column("heartbeat_at")
