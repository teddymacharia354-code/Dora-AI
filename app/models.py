from datetime import datetime, timezone
from sqlalchemy import String, Integer, Text, JSON, DateTime, ForeignKey, Boolean, Float
from sqlalchemy.orm import Mapped, mapped_column
from .db import Base


def now():
    return datetime.now(timezone.utc)


class Org(Base):
    __tablename__ = "orgs"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    chat_approvals: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(100))
    org_id: Mapped[int] = mapped_column(ForeignKey("orgs.id"), index=True)
    role: Mapped[str] = mapped_column(String(20), default="member")  # admin | member
    name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    auth_provider: Mapped[str] = mapped_column(String(20), default="email", server_default="email")
    default_account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # user's default (per-chat can override)
    default_region: Mapped[str | None] = mapped_column(String(40), nullable=True)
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


def audit(db, org_id, user_id, event, **detail):
    db.add(Audit(org_id=org_id, user_id=user_id, event=event, detail=detail))
