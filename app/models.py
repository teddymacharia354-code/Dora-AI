from datetime import datetime, timezone
from sqlalchemy import String, Integer, Text, JSON, DateTime, ForeignKey, Boolean, Float, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from .db import Base


def now():
    return datetime.now(timezone.utc)


def as_utc(dt):
    """SQLite returns naive datetimes even for timezone-aware columns; compare in UTC either way."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class Org(Base):
    __tablename__ = "orgs"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    chat_approvals: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    slug: Mapped[str | None] = mapped_column(String(60), unique=True, nullable=True)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    # A personal context is an organization row that only its owner can see. Organizations created through the
    # Organization signup path are is_personal=False and have real memberships.
    is_personal: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    owner_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    sessions_revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="member")  # admin | member
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    auth_provider: Mapped[str] = mapped_column(String(20), default="email", server_default="email")
    default_account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # user's default (per-chat can override)
    default_region: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # ---- accounts, verification and lifecycle ----
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    verify_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    account_type: Mapped[str] = mapped_column(String(20), default="personal", server_default="personal")  # personal|organization
    personal_org_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    onboarding_step: Mapped[str] = mapped_column(String(30), default="choose_context", server_default="choose_context")
    terms_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    deletion_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deletion_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class CloudAccount(Base):
    __tablename__ = "cloud_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    provider: Mapped[str] = mapped_column(String(20))
    name: Mapped[str] = mapped_column(String(100))
    region: Mapped[str] = mapped_column(String(40))
    provider_account_id: Mapped[str] = mapped_column(String(64), default="")
    creds_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | revoked
    owner_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # who connected it (NULL = legacy, org-wide)
    shared: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")  # False = only the owner may use it
    # ---- connection lifecycle (spec PART 3, 4, 5, 6, 13) ----
    connection_method: Mapped[str] = mapped_column(String(20), default="credentials", server_default="credentials")  # fast|secure|organization|credentials
    connection_state: Mapped[str | None] = mapped_column(String(20), nullable=True)  # connecting|connected|error|needs_attention|disconnected|revoked|pending_verification
    permissions: Mapped[list | None] = mapped_column(JSON, nullable=True)  # catalog keys selected by the user
    permission_summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    permission_meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # computed summary (services, risk, catalog version)
    connection_meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # public, non-secret setup data (role ARN, stack name, ...)
    scope: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # accounts/OUs, project, folder, subscription, tenant, projects
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_identity: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    last_checked: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    terms_acceptance_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    workspace_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    channel: Mapped[str] = mapped_column(String(20), default="web", server_default="web")
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)   # per-chat binding
    region: Mapped[str | None] = mapped_column(String(40), nullable=True)    # per-chat binding
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")  # rolling summary of OLD messages
    summary_through: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # last message id folded in
    # A cloud world: personal chats have provider=None, cloud chats belong to exactly one provider + workspace.
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    workspace_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    updated: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class HybridTurnUsage(Base):
    """Atomic server-side tool-call budget for one authenticated chat turn."""
    __tablename__ = "hybrid_turn_usage"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    calls: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WorkspaceSnapshot(Base):
    """The latest successful offline snapshot for one user (one row per user, replaced in place).
    The JSON lives at a STABLE object key in S3 (or encrypted in this row when S3 is not configured), so snapshots
    are replaced rather than accumulated. Never contains credentials, tokens or decrypted secrets."""
    __tablename__ = "workspace_snapshots"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    content_hash: Mapped[str] = mapped_column(String(64))
    taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    location: Mapped[str] = mapped_column(String(10))  # s3 | db
    s3_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    data_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    size: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str] = mapped_column(String(20), default="interval")


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {"plan_ids": [...], "attachment_ids": [...]}
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Plan(Base):
    __tablename__ = "plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("cloud_accounts.id"))
    conversation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text, default="")
    actions: Mapped[list] = mapped_column(JSON)
    risks: Mapped[list] = mapped_column(JSON, default=list)
    est_monthly_cost: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_assumptions: Mapped[str] = mapped_column(Text, default="")
    needs_confirm: Mapped[bool] = mapped_column(Boolean, default=False)
    plan_hash: Mapped[str] = mapped_column(String(64))
    # proposed|approved|rejected|executing|completed|partial|failed|cancelled|expired
    status: Mapped[str] = mapped_column(String(20), default="proposed", index=True)
    approved_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    approved_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kind: Mapped[str] = mapped_column(String(20), default="actions", server_default="actions")  # actions|terraform
    workspace_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tf: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    notify_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)   # binding (hash v2)
    region: Mapped[str | None] = mapped_column(String(40), nullable=True)     # binding (hash v2)
    hash_v: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    retry_of: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"), index=True)
    phase: Mapped[str] = mapped_column(String(20), default="execute", server_default="execute")  # execute|tf_plan|tf_apply
    status: Mapped[str] = mapped_column(String(20), default="queued")
    log: Mapped[list] = mapped_column(JSON, default=list)
    verification: Mapped[list] = mapped_column(JSON, default=list)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TfWorkspace(Base):
    __tablename__ = "tf_workspaces"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("cloud_accounts.id"))
    name: Mapped[str] = mapped_column(String(60))
    files: Mapped[dict] = mapped_column(JSON, default=dict)          # last APPLIED configuration
    state_enc: Mapped[str | None] = mapped_column(Text, nullable=True)  # Fernet-encrypted terraform.tfstate
    state_serial: Mapped[int] = mapped_column(Integer, default=0)
    busy_job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    region: Mapped[str | None] = mapped_column(String(40), nullable=True)  # a workspace lives in ONE region
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TfArtifact(Base):
    __tablename__ = "tf_artifacts"
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"), primary_key=True)
    files: Mapped[dict] = mapped_column(JSON)                       # configuration snapshot for THIS plan
    config_hash: Mapped[str] = mapped_column(String(64))
    plan_enc: Mapped[str | None] = mapped_column(Text, nullable=True)   # encrypted binary tfplan
    lock_file: Mapped[str | None] = mapped_column(Text, nullable=True)  # .terraform.lock.hcl (pins providers)
    assets: Mapped[dict | None] = mapped_column(JSON, nullable=True)    # {"assets/x": {"sha256","size","key"}} (bytes in S3)
    plan_key: Mapped[str | None] = mapped_column(String(300), nullable=True)  # S3 key of the (Fernet-encrypted) saved plan
    gen_key: Mapped[str | None] = mapped_column(String(300), nullable=True)   # S3 key of files generated during plan
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ChannelLink(Base):
    __tablename__ = "channel_links"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    channel: Mapped[str] = mapped_column(String(20))
    external_id: Mapped[str] = mapped_column(String(120))
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    conversation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ChannelLinkCode(Base):
    __tablename__ = "channel_link_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    code_hash: Mapped[str] = mapped_column(String(64), index=True)
    expires: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used: Mapped[bool] = mapped_column(Boolean, default=False)


class ChannelInbox(Base):
    __tablename__ = "channel_inbox"
    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(20))
    external_id: Mapped[str] = mapped_column(String(120))
    event_key: Mapped[str] = mapped_column(String(160), unique=True)
    text: Mapped[str] = mapped_column(Text)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)  # queued|processing|done|failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    conversation_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    size: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str] = mapped_column(String(64), default="")
    s3_key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    workspace_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    is_text: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default="ok")  # ok | blocked_secrets
    findings: Mapped[list] = mapped_column(JSON, default=list)     # [{"kind","line"}] never the secret itself
    preview: Mapped[str] = mapped_column(Text, default="")
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Memory(Base):
    __tablename__ = "memories"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(20), default="note")  # pref | deploy | note
    key: Mapped[str] = mapped_column(String(120), default="")
    value: Mapped[str] = mapped_column(Text, default="")
    conversation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    workspace_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Resource(Base):
    __tablename__ = "resources"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    account_id: Mapped[int] = mapped_column(Integer, index=True)
    workspace_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    conversation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider: Mapped[str] = mapped_column(String(20))
    region: Mapped[str] = mapped_column(String(40), default="")
    type: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200))
    identifier: Mapped[str] = mapped_column(Text, default="")  # ARN / resource id / URL
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Template(Base):
    __tablename__ = "templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(120))
    subtitle: Mapped[str] = mapped_column(String(200), default="")
    prompt: Mapped[str] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(String(20), nullable=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Audit(Base):
    __tablename__ = "audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    event: Mapped[str] = mapped_column(String(60))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Membership(Base):
    """A person's role in an organization. users.org_id stays the primary/legacy organization; this table is what
    makes personal + multiple organizations possible without mixing their data."""
    __tablename__ = "memberships"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="developer")  # owner|admin|developer|viewer
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")  # active|removed
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class EmailToken(Base):
    """Single-use, hashed email verification tokens. The raw token only ever travels in the verification link."""
    __tablename__ = "email_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="verify")
    token_hash: Mapped[str] = mapped_column(String(64), index=True)
    issued_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    expires: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Invitation(Base):
    __tablename__ = "invitations"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    role: Mapped[str] = mapped_column(String(20), default="developer")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending|accepted|expired|revoked
    token_hash: Mapped[str] = mapped_column(String(64), index=True)
    invited_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    accepted_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Team(Base):
    __tablename__ = "teams"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TeamMember(Base):
    __tablename__ = "team_members"
    id: Mapped[int] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Workspace(Base):
    """A working environment inside an organization (production, staging, development)."""
    __tablename__ = "workspaces"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    slug: Mapped[str] = mapped_column(String(60))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    is_production: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[int] = mapped_column(ForeignKey("workspaces.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="developer")  # lead|developer|viewer
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Policy(Base):
    """Organization-wide (workspace_id NULL) and workspace-level controls.

    These control what members may do inside Dora; they are deliberately separate from the cloud permission catalog,
    which controls what Dora may do in the cloud account."""
    __tablename__ = "policies"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    workspace_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    key: Mapped[str] = mapped_column(String(60))
    value: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TermsAcceptance(Base):
    """An immutable record of a specific person accepting a specific Terms version in a specific context."""
    __tablename__ = "terms_acceptances"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    org_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    context_type: Mapped[str] = mapped_column(String(20), default="personal")  # personal|organization
    terms_version: Mapped[str] = mapped_column(String(20), index=True)
    event: Mapped[str] = mapped_column(String(40), default="signup")  # signup|organization|elevated_cloud_access|renewal
    scope: Mapped[str] = mapped_column(String(40), default="general")
    connection_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    permission_config_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ip: Mapped[str] = mapped_column(String(64), default="", server_default="")
    user_agent: Mapped[str] = mapped_column(String(300), default="", server_default="")
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Integration(Base):
    __tablename__ = "integrations"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    user_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    provider: Mapped[str] = mapped_column(String(20), index=True)  # github|telegram|whatsapp|slack
    status: Mapped[str] = mapped_column(String(20), default="disconnected")  # disconnected|connecting|connected|needs_attention
    external_account: Mapped[str] = mapped_column(String(200), default="", server_default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TfStateBackup(Base):
    """A rolling copy of a workspace's Terraform state, so infrastructure stays manageable even if the live state row
    is lost. Stored in object storage when configured, otherwise as an encrypted column (never plaintext)."""
    __tablename__ = "tf_state_backups"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    workspace_id: Mapped[int] = mapped_column(Integer, index=True)
    serial: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    reason: Mapped[str] = mapped_column(String(20), default="apply", server_default="apply")
    size: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    key: Mapped[str | None] = mapped_column(String(300), nullable=True)
    data_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PlanApproval(Base):
    """One person's decision on a plan. Plans that need several approvers keep every decision here; the plan row
    only stores the final approver."""
    __tablename__ = "plan_approvals"
    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("plans.id"), index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    decision: Mapped[str] = mapped_column(String(20), default="approved")  # approved | rejected
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AutomationTemplate(Base):
    """A versioned, backend-executable automation definition. Templates are data: the engine runs the same
    definition a user-built automation would use."""
    __tablename__ = "automation_templates"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    category: Mapped[str] = mapped_column(String(40), index=True)
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    provider: Mapped[str] = mapped_column(String(20), default="aws", server_default="aws")
    definition: Mapped[dict] = mapped_column(JSON, default=dict)
    read_only: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    can_plan: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Automation(Base):
    __tablename__ = "automations"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    workspace_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    # draft | active | paused | needs_attention | failed | archived
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)
    # 1 read-only, 2 plan-only, 3 approval-gated execution. Never above 3 without a product decision.
    permission_level: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    definition: Mapped[dict] = mapped_column(JSON, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    active_run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AutomationVersion(Base):
    __tablename__ = "automation_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    automation_id: Mapped[int] = mapped_column(ForeignKey("automations.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    definition: Mapped[dict] = mapped_column(JSON, default=dict)
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AutomationRun(Base):
    __tablename__ = "automation_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    automation_id: Mapped[int] = mapped_column(ForeignKey("automations.id"), index=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    workspace_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    trigger: Mapped[str] = mapped_column(String(20), default="schedule", server_default="schedule")
    # queued | running | waiting_approval | completed | failed | cancelled | skipped
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    started: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_by: Mapped[str | None] = mapped_column(String(80), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    report: Mapped[str] = mapped_column(Text, default="", server_default="")
    findings: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notifications: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # how many times an expired lease was recovered by another worker (bounded, see automation_engine.MAX_RECOVERIES)
    recovered: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AutomationStep(Base):
    __tablename__ = "automation_steps"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("automation_runs.id"), index=True)
    idx: Mapped[int] = mapped_column(Integer, default=0)
    type: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(160), default="", server_default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|running|completed|failed|skipped
    output: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Notification(Base):
    __tablename__ = "notifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(Text, default="", server_default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    read: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


def audit(db, org_id, user_id, event, **detail):
    db.add(Audit(org_id=org_id, user_id=user_id, event=event, detail=detail))


class GraphRelationship(Base):
    """Canonical evidence for a directed relationship within a discovery scope."""

    __tablename__ = "graph_relationships"
    __table_args__ = (
        UniqueConstraint("org_id", "scope_key", "edge_key", name="uq_graph_relationship_scope_edge"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"))
    scope_key: Mapped[str] = mapped_column(String(64))
    edge_key: Mapped[str] = mapped_column(String(64))
    source_key: Mapped[str] = mapped_column(String(64))
    target_key: Mapped[str] = mapped_column(String(64))
    relationship: Mapped[str] = mapped_column(String(32))
    evidence: Mapped[dict] = mapped_column(JSON)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GraphOutbox(Base):
    __tablename__ = "graph_outbox"
    __table_args__ = (
        Index("ix_graph_outbox_org_status_id", "org_id", "status", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"))
    event_type: Mapped[str] = mapped_column(String(48))
    entity_key: Mapped[str] = mapped_column(String(128))
    payload: Mapped[dict] = mapped_column(JSON)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(128))


class GraphProjectionState(Base):
    __tablename__ = "graph_projection_state"

    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"), primary_key=True)
    schema_version: Mapped[int] = mapped_column(Integer)
    last_event_id: Mapped[int] = mapped_column(Integer)
    projected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GraphObservedResource(Base):
    """Canonical, allowlisted observations from cloud discovery."""

    __tablename__ = "graph_observed_resources"
    __table_args__ = (UniqueConstraint("org_id", "graph_key", name="uq_graph_observed_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id", ondelete="CASCADE"))
    account_id: Mapped[int] = mapped_column(ForeignKey("cloud_accounts.id", ondelete="CASCADE"), index=True)
    workspace_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    graph_key: Mapped[str] = mapped_column(String(64))
    identity: Mapped[str] = mapped_column(String(64))
    native_account_key: Mapped[str | None] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(20))
    region: Mapped[str] = mapped_column(String(80))
    type: Mapped[str] = mapped_column(String(100))
    identifier: Mapped[str] = mapped_column(String(512))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EngineeringProject(Base):
    """Engineering work context independent of infrastructure state."""

    __tablename__ = "engineering_projects"
    __table_args__ = (Index("ix_engineering_projects_scope", "org_id", "workspace_id", "owner_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"))
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(String(1000))
    kind: Mapped[str] = mapped_column(String(40))
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class KnowledgeItem(Base):
    __tablename__ = "knowledge_items"
    __table_args__ = (Index("ix_knowledge_items_scope", "org_id", "workspace_id", "owner_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"))
    workspace_id: Mapped[int | None] = mapped_column(ForeignKey("workspaces.id"))
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    status: Mapped[str] = mapped_column(String(16), default="draft")
    revision: Mapped[int] = mapped_column(Integer, default=1)


class KnowledgeRevision(Base):
    __tablename__ = "knowledge_revisions"

    item_id: Mapped[int] = mapped_column(ForeignKey("knowledge_items.id"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(String(140))
    kind: Mapped[str] = mapped_column(String(32))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
