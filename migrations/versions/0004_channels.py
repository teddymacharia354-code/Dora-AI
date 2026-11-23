"""chat channels: links, link codes, inbox, notifications, org chat-approval setting

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None
TS = sa.DateTime(timezone=True)


def upgrade():
    op.add_column("orgs", sa.Column("chat_approvals", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("plans", sa.Column("notify_status", sa.String(20), nullable=True))
    op.execute("UPDATE plans SET notify_status = status")  # do not blast notifications for historical plans
    op.create_table("channel_links",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("external_id", sa.String(120), nullable=False),
        sa.Column("meta", sa.JSON, nullable=False),
        sa.Column("conversation_id", sa.Integer, nullable=True),
        sa.Column("created", TS, nullable=False))
    op.create_index("ix_channel_links_org_id", "channel_links", ["org_id"])
    op.create_index("ix_channel_links_user_id", "channel_links", ["user_id"])
    op.create_index("uq_channel_links_identity", "channel_links", ["channel", "external_id"], unique=True)
    op.create_table("channel_link_codes",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("expires", TS, nullable=False),
        sa.Column("used", sa.Boolean, nullable=False))
    op.create_index("ix_channel_link_codes_code_hash", "channel_link_codes", ["code_hash"])
    op.create_table("channel_inbox",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("external_id", sa.String(120), nullable=False),
        sa.Column("event_key", sa.String(160), nullable=False, unique=True),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("meta", sa.JSON, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("locked_until", TS, nullable=True),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created", TS, nullable=False))
    op.create_index("ix_channel_inbox_status", "channel_inbox", ["status"])


def downgrade():
    for t in ("channel_inbox", "channel_link_codes", "channel_links"):
        op.drop_table(t)
    op.drop_column("plans", "notify_status")
    op.drop_column("orgs", "chat_approvals")
