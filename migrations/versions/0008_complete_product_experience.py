"""Complete product experience: contexts, organizations, cloud connections, Terms, teams, workspaces, policies.

Revision ID: 0008
Revises: 0007
Additive only: existing installations keep working; new columns are nullable or have defaults.
"""
from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    # ---- organizations ----
    with op.batch_alter_table("orgs") as b:
        b.add_column(sa.Column("slug", sa.String(60), nullable=True))
        b.add_column(sa.Column("description", sa.Text(), nullable=False, server_default=""))
        b.add_column(sa.Column("is_personal", sa.Boolean(), nullable=False, server_default=sa.true()))
        b.add_column(sa.Column("owner_user_id", sa.Integer(), nullable=True))
        b.add_column(sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_orgs_slug", "orgs", ["slug"], unique=True)
    # ---- users ----
    with op.batch_alter_table("users") as b:
        b.add_column(sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()))
        b.add_column(sa.Column("verify_sent_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("account_type", sa.String(20), nullable=False, server_default="personal"))
        b.add_column(sa.Column("personal_org_id", sa.Integer(), nullable=True))
        b.add_column(sa.Column("onboarding_step", sa.String(30), nullable=False, server_default="choose_context"))
        b.add_column(sa.Column("terms_version", sa.String(20), nullable=True))
        b.add_column(sa.Column("deletion_requested_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("deletion_due_at", sa.DateTime(timezone=True), nullable=True))
    # Existing accounts are treated as verified (they predate verification) and their org is personal.
    op.execute("UPDATE users SET email_verified = TRUE WHERE auth_provider != 'email'")
    # ---- cloud accounts ----
    with op.batch_alter_table("cloud_accounts") as b:
        b.add_column(sa.Column("connection_method", sa.String(20), nullable=False, server_default="credentials"))
        b.add_column(sa.Column("connection_state", sa.String(20), nullable=True))
        b.add_column(sa.Column("permissions", sa.JSON(), nullable=True))
        b.add_column(sa.Column("permission_summary", sa.Text(), nullable=False, server_default=""))
        b.add_column(sa.Column("permission_meta", sa.JSON(), nullable=True))
        b.add_column(sa.Column("connection_meta", sa.JSON(), nullable=True))
        b.add_column(sa.Column("scope", sa.JSON(), nullable=True))
        b.add_column(sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("verified_identity", sa.JSON(), nullable=True))
        b.add_column(sa.Column("last_checked", sa.DateTime(timezone=True), nullable=True))
        b.add_column(sa.Column("terms_acceptance_id", sa.Integer(), nullable=True))
        b.add_column(sa.Column("workspace_id", sa.Integer(), nullable=True))
    op.execute("UPDATE cloud_accounts SET connection_state = 'connected' WHERE status = 'active'")
    op.create_index("ix_cloud_accounts_workspace_id", "cloud_accounts", ["workspace_id"])
    # ---- conversations / attachments / memories ----
    with op.batch_alter_table("conversations") as b:
        b.add_column(sa.Column("provider", sa.String(20), nullable=True))
        b.add_column(sa.Column("workspace_id", sa.Integer(), nullable=True))
    op.create_index("ix_conversations_provider", "conversations", ["provider"])
    op.create_index("ix_conversations_workspace_id", "conversations", ["workspace_id"])
    with op.batch_alter_table("attachments") as b:
        b.add_column(sa.Column("workspace_id", sa.Integer(), nullable=True))
    op.create_index("ix_attachments_workspace_id", "attachments", ["workspace_id"])
    with op.batch_alter_table("memories") as b:
        b.add_column(sa.Column("workspace_id", sa.Integer(), nullable=True))
    op.create_index("ix_memories_workspace_id", "memories", ["workspace_id"])

    # ---- memberships and invitations ----
    op.create_table(
        "memberships",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("role", sa.String(20), nullable=False, server_default="developer"),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_memberships_user_id", "memberships", ["user_id"])
    op.create_index("ix_memberships_org_id", "memberships", ["org_id"])
    op.create_table(
        "email_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False, server_default="verify"),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_email_tokens_user_id", "email_tokens", ["user_id"])
    op.create_index("ix_email_tokens_token_hash", "email_tokens", ["token_hash"])
    op.create_table(
        "invitations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("role", sa.String(20), nullable=False, server_default="developer"),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("invited_by", sa.Integer(), nullable=True),
        sa.Column("accepted_by", sa.Integer(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_invitations_org_id", "invitations", ["org_id"])
    op.create_index("ix_invitations_email", "invitations", ["email"])
    op.create_index("ix_invitations_status", "invitations", ["status"])
    op.create_index("ix_invitations_token_hash", "invitations", ["token_hash"])

    # ---- teams and workspaces ----
    op.create_table(
        "teams",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_teams_org_id", "teams", ["org_id"])
    op.create_table(
        "team_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("team_id", sa.Integer(), sa.ForeignKey("teams.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_team_members_team_id", "team_members", ["team_id"])
    op.create_index("ix_team_members_user_id", "team_members", ["user_id"])
    op.create_table(
        "workspaces",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("slug", sa.String(60), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("is_production", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_workspaces_org_id", "workspaces", ["org_id"])
    op.create_table(
        "workspace_members",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("workspace_id", sa.Integer(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("role", sa.String(20), nullable=False, server_default="developer"),
        sa.Column("created", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_workspace_members_workspace_id", "workspace_members", ["workspace_id"])
    op.create_index("ix_workspace_members_user_id", "workspace_members", ["user_id"])

    # ---- policies, Terms, integrations ----
    op.create_table(
        "policies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=True),
        sa.Column("key", sa.String(60), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_policies_org_id", "policies", ["org_id"])
    op.create_index("ix_policies_workspace_id", "policies", ["workspace_id"])
    op.create_table(
        "terms_acceptances",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("org_id", sa.Integer(), nullable=True),
        sa.Column("context_type", sa.String(20), nullable=False, server_default="personal"),
        sa.Column("terms_version", sa.String(20), nullable=False),
        sa.Column("event", sa.String(40), nullable=False, server_default="signup"),
        sa.Column("scope", sa.String(40), nullable=False, server_default="general"),
        sa.Column("connection_id", sa.Integer(), nullable=True),
        sa.Column("permission_config_hash", sa.String(64), nullable=True),
        sa.Column("ip", sa.String(64), nullable=False, server_default=""),
        sa.Column("user_agent", sa.String(300), nullable=False, server_default=""),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_terms_acceptances_user_id", "terms_acceptances", ["user_id"])
    op.create_index("ix_terms_acceptances_org_id", "terms_acceptances", ["org_id"])
    op.create_index("ix_terms_acceptances_terms_version", "terms_acceptances", ["terms_version"])
    op.create_table(
        "integrations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("org_id", sa.Integer(), sa.ForeignKey("orgs.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="disconnected"),
        sa.Column("external_account", sa.String(200), nullable=False, server_default=""),
        sa.Column("meta", sa.JSON(), nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_integrations_org_id", "integrations", ["org_id"])
    op.create_index("ix_integrations_user_id", "integrations", ["user_id"])
    op.create_index("ix_integrations_provider", "integrations", ["provider"])


def downgrade():
    # Indexes first: SQLite's batch table recreation would otherwise try to recreate an index on a dropped column.
    for name in ("ix_memories_workspace_id", "ix_attachments_workspace_id", "ix_conversations_workspace_id",
                 "ix_conversations_provider", "ix_cloud_accounts_workspace_id"):
        op.drop_index(name)
    op.drop_table("integrations")
    op.drop_table("terms_acceptances")
    op.drop_table("policies")
    op.drop_table("workspace_members")
    op.drop_table("workspaces")
    op.drop_table("team_members")
    op.drop_table("teams")
    op.drop_table("invitations")
    op.drop_table("email_tokens")
    op.drop_table("memberships")
    with op.batch_alter_table("memories") as b:
        b.drop_column("workspace_id")
    with op.batch_alter_table("attachments") as b:
        b.drop_column("workspace_id")
    with op.batch_alter_table("conversations") as b:
        b.drop_column("workspace_id")
        b.drop_column("provider")
    with op.batch_alter_table("cloud_accounts") as b:
        for c in ("workspace_id", "terms_acceptance_id", "last_checked", "verified_identity", "verified_at",
                  "scope", "connection_meta", "permission_meta", "permission_summary", "permissions",
                  "connection_state", "connection_method"):
            b.drop_column(c)
    with op.batch_alter_table("users") as b:
        for c in ("deletion_due_at", "deletion_requested_at", "terms_version", "onboarding_step",
                  "personal_org_id", "account_type", "verify_sent_at", "email_verified"):
            b.drop_column(c)
    op.drop_index("ix_orgs_slug")
    with op.batch_alter_table("orgs") as b:
        for c in ("deleted_at", "owner_user_id", "is_personal", "description", "slug"):
            b.drop_column(c)
