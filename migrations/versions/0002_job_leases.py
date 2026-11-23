"""durable job queue: lease columns + queue index

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("jobs", sa.Column("attempts", sa.Integer, nullable=False, server_default="0"))
    op.add_column("jobs", sa.Column("locked_by", sa.String(80), nullable=True))
    op.add_column("jobs", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_jobs_status_locked", "jobs", ["status", "locked_until"])


def downgrade():
    op.drop_index("ix_jobs_status_locked", table_name="jobs")
    op.drop_column("jobs", "locked_until")
    op.drop_column("jobs", "locked_by")
    op.drop_column("jobs", "attempts")
