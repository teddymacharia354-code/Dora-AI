"""v3: persistent chat memory, attachments, resources, per-user/per-chat binding, plan hash v2, assets

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None
TS = sa.DateTime(timezone=True)

SEED = [
    ("Static portfolio website", "Private bucket + CDN + HTTPS", "Build a static portfolio website for me", None, 1),
    ("S3 bucket for photos", "Private, encrypted, versioned", "Create a private S3 bucket for photo uploads", "aws", 2),
    ("RDS Postgres for app", "Managed database, private subnets", "Create a small Postgres database for my app, private, with backups", None, 3),
    ("VPC with 2 subnets", "Public + private subnet", "Create a VPC with 2 subnets (one public, one private)", None, 4),
    ("Web server from user-data", "Paste your user-data or describe it", "Launch a small web server that shows a hello page", None, 5),
    ("Serverless function", "Describe it, I write and deploy the code", "Create a serverless function that returns the current time as JSON", None, 6),
]


def upgrade():
    bind = op.get_bind()
    pg = bind.dialect.name == "postgresql"
    # users
    op.add_column("users", sa.Column("name", sa.String(120), nullable=True))
    op.add_column("users", sa.Column("auth_provider", sa.String(20), nullable=False, server_default="email"))
    op.add_column("users", sa.Column("default_account_id", sa.Integer, nullable=True))
    op.add_column("users", sa.Column("default_region", sa.String(40), nullable=True))
    # accounts: existing accounts stay usable org-wide (shared=true); new ones default to private (set in code)
    op.add_column("cloud_accounts", sa.Column("owner_user_id", sa.Integer, nullable=True))
    op.add_column("cloud_accounts", sa.Column("shared", sa.Boolean, nullable=False, server_default=sa.true()))
    # conversations
    for c in (sa.Column("title", sa.String(200), nullable=True),
              sa.Column("pinned", sa.Boolean, nullable=False, server_default=sa.false()),
              sa.Column("archived", sa.Boolean, nullable=False, server_default=sa.false()),
              sa.Column("channel", sa.String(20), nullable=False, server_default="web"),
              sa.Column("account_id", sa.Integer, nullable=True),
              sa.Column("region", sa.String(40), nullable=True),
              sa.Column("summary", sa.Text, nullable=False, server_default=""),
              sa.Column("summary_through", sa.Integer, nullable=False, server_default="0"),
              sa.Column("updated", TS, nullable=True)):
        op.add_column("conversations", c)
    op.execute("UPDATE conversations SET updated = created")
    op.add_column("messages", sa.Column("meta", sa.JSON, nullable=True))
    # plans (hash v2 binding)
    op.add_column("plans", sa.Column("provider", sa.String(20), nullable=True))
    op.add_column("plans", sa.Column("region", sa.String(40), nullable=True))
    op.add_column("plans", sa.Column("hash_v", sa.Integer, nullable=False, server_default="1"))
    op.add_column("plans", sa.Column("retry_of", sa.Integer, nullable=True))
    op.add_column("tf_workspaces", sa.Column("region", sa.String(40), nullable=True))
    # artifacts
    op.add_column("tf_artifacts", sa.Column("assets", sa.JSON, nullable=True))
    op.add_column("tf_artifacts", sa.Column("plan_key", sa.String(300), nullable=True))
    op.add_column("tf_artifacts", sa.Column("gen_key", sa.String(300), nullable=True))
    # new tables
    op.create_table("attachments",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False), sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column("conversation_id", sa.Integer, nullable=True),
        sa.Column("name", sa.String(200), nullable=False), sa.Column("size", sa.Integer, nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False), sa.Column("s3_key", sa.String(300), nullable=True),
        sa.Column("is_text", sa.Boolean, nullable=False), sa.Column("status", sa.String(20), nullable=False),
        sa.Column("findings", sa.JSON, nullable=False), sa.Column("preview", sa.Text, nullable=False),
        sa.Column("created", TS, nullable=False))
    op.create_index("ix_attachments_org_id", "attachments", ["org_id"])
    op.create_index("ix_attachments_user_id", "attachments", ["user_id"])
    op.create_index("ix_attachments_conversation_id", "attachments", ["conversation_id"])
    op.create_table("memories",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False), sa.Column("user_id", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(20), nullable=False), sa.Column("key", sa.String(120), nullable=False),
        sa.Column("value", sa.Text, nullable=False), sa.Column("conversation_id", sa.Integer, nullable=True),
        sa.Column("plan_id", sa.Integer, nullable=True), sa.Column("created", TS, nullable=False),
        sa.Column("updated", TS, nullable=False))
    op.create_index("ix_memories_org_id", "memories", ["org_id"])
    op.create_index("ix_memories_user_id", "memories", ["user_id"])
    op.create_table("resources",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("org_id", sa.Integer, nullable=False), sa.Column("user_id", sa.Integer, nullable=True),
        sa.Column("account_id", sa.Integer, nullable=False), sa.Column("workspace_id", sa.Integer, nullable=True),
        sa.Column("plan_id", sa.Integer, nullable=True), sa.Column("conversation_id", sa.Integer, nullable=True),
        sa.Column("provider", sa.String(20), nullable=False), sa.Column("region", sa.String(40), nullable=False),
        sa.Column("type", sa.String(100), nullable=False), sa.Column("name", sa.String(200), nullable=False),
        sa.Column("identifier", sa.Text, nullable=False), sa.Column("created", TS, nullable=False))
    for col in ("org_id", "user_id", "account_id", "workspace_id"):
        op.create_index(f"ix_resources_{col}", "resources", [col])
    t = op.create_table("templates",
        sa.Column("id", sa.Integer, primary_key=True), sa.Column("title", sa.String(120), nullable=False),
        sa.Column("subtitle", sa.String(200), nullable=False), sa.Column("prompt", sa.Text, nullable=False),
        sa.Column("provider", sa.String(20), nullable=True), sa.Column("sort", sa.Integer, nullable=False))
    op.bulk_insert(t, [{"title": a, "subtitle": b, "prompt": c, "provider": d, "sort": e} for a, b, c, d, e in SEED])
    # list / search indexes
    op.create_index("ix_conversations_user_updated", "conversations", ["user_id", "updated"])
    op.create_index("ix_messages_conv_id", "messages", ["conversation_id", "id"])
    if pg:  # trigram indexes make sidebar search (ILIKE) fast at scale; needs rds_superuser or the extension pre-created
        try:
            with bind.begin_nested():  # savepoint: a failure here must not abort the whole migration
                op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
                op.execute("CREATE INDEX ix_messages_content_trgm ON messages USING gin (content gin_trgm_ops)")
                op.execute("CREATE INDEX ix_conversations_title_trgm ON conversations USING gin (title gin_trgm_ops)")
                op.execute("CREATE INDEX ix_memories_value_trgm ON memories USING gin (value gin_trgm_ops)")
        except Exception as e:  # pragma: no cover
            print(f"[migration 0005] trigram indexes skipped: {e}")


def downgrade():
    raise RuntimeError("0005 is not reversible (it adds user data tables). Restore from a backup instead.")
