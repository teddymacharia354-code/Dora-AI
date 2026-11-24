"""Atomic per-turn tool-call budget.

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "hybrid_turn_usage",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("conversation_id", sa.Integer, sa.ForeignKey("conversations.id"), nullable=False),
        sa.Column("calls", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_hybrid_turn_usage_user_id", "hybrid_turn_usage", ["user_id"])
    op.create_index("ix_hybrid_turn_usage_conversation_id", "hybrid_turn_usage", ["conversation_id"])


def downgrade():
    op.drop_index("ix_hybrid_turn_usage_conversation_id", table_name="hybrid_turn_usage")
    op.drop_index("ix_hybrid_turn_usage_user_id", table_name="hybrid_turn_usage")
    op.drop_table("hybrid_turn_usage")
