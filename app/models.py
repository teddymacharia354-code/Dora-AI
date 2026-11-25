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


# =====================================================================================================================
# Operator v1 (migration 0008). Every table below is NEW; no existing table changes, so a worker or API process that
# has not been migrated keeps running the legacy flows. Operator endpoints report `operator_store_unavailable`.
# =====================================================================================================================
from sqlalchemy import UniqueConstraint  # noqa: E402


class Environment(Base):
    """A named environment with an approval policy. tier drives the defaults (see app/policy.py)."""
    __tablename__ = "environments"
    __table_args__ = (UniqueConstraint("org_id", "name", name="uq_environments_org_name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(60))
    tier: Mapped[str] = mapped_column(String(20), default="dev")  # dev | staging | prod
    required_approvals: Mapped[int] = mapped_column(Integer, default=1)
    allow_self_approval: Mapped[bool] = mapped_column(Boolean, default=True)
    change_freeze: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_rollback: Mapped[bool] = mapped_column(Boolean, default=False)  # only for actions marked safe_auto_rollback
    notes: Mapped[str] = mapped_column(Text, default="")
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AccountEnvironment(Base):
    """Maps a cloud account to one environment. Unmapped accounts keep the legacy single-admin approval."""
    __tablename__ = "account_environments"
    account_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    environment_id: Mapped[int] = mapped_column(Integer, index=True)


class PlanApproval(Base):
    """One approver's signature on one exact plan digest. Multi-person approval counts distinct rows."""
    __tablename__ = "plan_approvals"
    __table_args__ = (UniqueConstraint("plan_id", "user_id", "plan_hash", name="uq_plan_approvals_once"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    plan_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int] = mapped_column(Integer)
    plan_hash: Mapped[str] = mapped_column(String(64))
    via: Mapped[str] = mapped_column(String(20), default="web")
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class DiscoveryRun(Base):
    __tablename__ = "discovery_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    account_id: Mapped[int] = mapped_column(Integer, index=True)
    source: Mapped[str] = mapped_column(String(30))  # provider_api | fixture
    status: Mapped[str] = mapped_column(String(20), default="running")  # running | completed | partial | failed
    counts: Mapped[dict] = mapped_column(JSON, default=dict)
    errors: Mapped[list] = mapped_column(JSON, default=list)
    started: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class InventoryResource(Base):
    """Normalized, observed resource. Facts come from `source`; `confidence` says how complete they are."""
    __tablename__ = "inventory_resources"
    __table_args__ = (UniqueConstraint("org_id", "account_id", "native_id", name="uq_inventory_native"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    account_id: Mapped[int] = mapped_column(Integer, index=True)
    provider: Mapped[str] = mapped_column(String(20))
    region: Mapped[str] = mapped_column(String(40), default="")
    rtype: Mapped[str] = mapped_column(String(60))  # normalized, e.g. object_storage, vm, firewall_rule
    native_type: Mapped[str] = mapped_column(String(100), default="")  # e.g. aws_s3_bucket
    native_id: Mapped[str] = mapped_column(String(400))
    name: Mapped[str] = mapped_column(String(200), default="")
    tags: Mapped[dict] = mapped_column(JSON, default=dict)
    owner: Mapped[str] = mapped_column(String(120), default="")  # from tags (owner/team), never guessed
    status: Mapped[str] = mapped_column(String(40), default="")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    relationships: Mapped[list] = mapped_column(JSON, default=list)  # [{type, target, confidence, basis}]
    managed_by: Mapped[str] = mapped_column(String(20), default="unknown")  # dora | iac | unknown
    source: Mapped[str] = mapped_column(String(30), default="provider_api")
    confidence: Mapped[str] = mapped_column(String(10), default="medium")  # high | medium | low
    config_hash: Mapped[str] = mapped_column(String(64), default="")
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class InventoryChange(Base):
    __tablename__ = "inventory_changes"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    account_id: Mapped[int] = mapped_column(Integer, index=True)
    resource_id: Mapped[int] = mapped_column(Integer, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(20))  # created | updated | deleted
    diff: Mapped[dict] = mapped_column(JSON, default=dict)
    attributed_plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # set only on a recorded match
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)


class Finding(Base):
    """A security or cost finding. Evidence is copied from observed config; estimates live in evidence['estimate']."""
    __tablename__ = "findings"
    __table_args__ = (UniqueConstraint("org_id", "fingerprint", name="uq_findings_fingerprint"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    account_id: Mapped[int] = mapped_column(Integer, index=True)
    resource_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    category: Mapped[str] = mapped_column(String(20))  # security | cost
    rule_id: Mapped[str] = mapped_column(String(60))
    severity: Mapped[str] = mapped_column(String(10))  # critical | high | medium | low | info
    title: Mapped[str] = mapped_column(String(300))
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)
    remediation: Mapped[str] = mapped_column(Text, default="")
    remediation_action: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # catalog action, never auto-run
    fingerprint: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | resolved | suppressed
    suppressed_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    suppress_reason: Mapped[str] = mapped_column(Text, default="")
    suppressed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    plan_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class CostRecord(Base):
    """One billed line, FOCUS-like (ChargePeriodStart, ServiceName, ResourceId, BilledCost, BillingCurrency, Tags)."""
    __tablename__ = "cost_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    account_id: Mapped[int] = mapped_column(Integer, index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)  # YYYY-MM-DD (charge period start)
    service: Mapped[str] = mapped_column(String(120), default="")
    resource_native_id: Mapped[str] = mapped_column(String(400), default="")
    amount: Mapped[float] = mapped_column(Float, default=0.0)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    tags: Mapped[dict] = mapped_column(JSON, default=dict)
    source: Mapped[str] = mapped_column(String(30), default="import")  # import | aws_cost_explorer | fixture
    import_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    source: Mapped[str] = mapped_column(String(30))  # generic | alertmanager | cloudwatch
    external_id: Mapped[str] = mapped_column(String(200), default="")
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    severity: Mapped[str] = mapped_column(String(10), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="firing")  # firing | resolved
    title: Mapped[str] = mapped_column(String(300))
    resource_hint: Mapped[str] = mapped_column(String(400), default="")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)  # redacted, truncated
    incident_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    received: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(300))
    severity: Mapped[str] = mapped_column(String(10), default="medium")
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | acknowledged | mitigated | resolved
    owner_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    context: Mapped[dict] = mapped_column(JSON, default=dict)  # correlated resources, recent changes, plans
    hypotheses: Mapped[list] = mapped_column(JSON, default=list)  # [{text, confidence, evidence}]
    postmortem: Mapped[str] = mapped_column(Text, default="")
    alert_count: Mapped[int] = mapped_column(Integer, default=0)
    opened: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class IncidentEvent(Base):
    __tablename__ = "incident_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    incident_id: Mapped[int] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(30))  # opened | alert | status | note | owner | hypothesis
    actor_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ApiToken(Base):
    """Scoped automation token. Only a SHA-256 of the secret is stored; the secret is shown once at creation."""
    __tablename__ = "api_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    user_id: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(80))
    prefix: Mapped[str] = mapped_column(String(16), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scopes: Mapped[list] = mapped_column(JSON, default=list)
    expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AuditSeal(Base):
    """Hash chain over the audit table, per org. entry_hash = sha256(prev_hash || canonical(audit row)).
    Sealing is deterministic, so two sealers racing compute identical values (idempotent)."""
    __tablename__ = "audit_seals"
    audit_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    org_id: Mapped[int] = mapped_column(Integer, index=True)
    seq: Mapped[int] = mapped_column(Integer)
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64))
    sealed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


OPERATOR_TABLES = ("environments", "account_environments", "plan_approvals", "discovery_runs", "inventory_resources",
                   "inventory_changes", "findings", "cost_records", "alerts", "incidents", "incident_events",
                   "api_tokens", "audit_seals")
