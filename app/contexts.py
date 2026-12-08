"""Contexts, roles and effective permissions (spec PART 11, 12, 14).

Two different policy systems exist and must never be confused:

* the cloud permission catalog (app/catalogs.py) decides what Dora may do in AWS/GCP/Azure;
* the organization policy controls here decide what a *member* may do inside Dora.

Effective permissions are calculated, not merely displayed: role, workspace membership, organization policies and
workspace policies are combined, and a lower level can only make access narrower. Nothing in the UI is trusted.
"""
import re
from fastapi import HTTPException
from sqlalchemy.orm import Session

from . import models, windows

ROLES = ("owner", "admin", "developer", "viewer")
LEGACY_ROLE = {"member": "developer"}  # old rows used admin|member

# Workspaces have their own role vocabulary. They must never be normalized with the organization roles: doing so
# turned a workspace lead into a viewer and silently removed approve, use_cloud and connect_cloud.
WORKSPACE_ROLES = ("lead", "developer", "viewer")
WORKSPACE_LEGACY_ROLE = {"owner": "lead", "admin": "lead", "member": "developer"}

# Organization-level role capabilities. Owner is the accountable owner created with the organization.
ROLE_PERMS = {
    "owner": {"view", "chat", "use_cloud", "connect_cloud", "approve", "approve_production", "manage_members",
              "manage_teams", "manage_workspaces", "manage_policies", "manage_settings", "manage_billing",
              "view_audit", "manage_production", "delete_org", "manage_files", "manage_memory"},
    "admin": {"view", "chat", "use_cloud", "connect_cloud", "approve", "approve_production", "manage_members",
              "manage_teams", "manage_workspaces", "manage_policies", "manage_settings", "manage_billing",
              "view_audit", "manage_production", "manage_files", "manage_memory"},
    "developer": {"view", "chat", "use_cloud", "connect_cloud", "approve", "manage_files", "manage_memory"},
    "viewer": {"view", "chat", "manage_files", "manage_memory"},
}

WORKSPACE_ROLE_PERMS = {
    "lead": {"view", "chat", "use_cloud", "connect_cloud", "approve", "approve_production",
             "manage_files", "manage_memory"},
    "developer": {"view", "chat", "use_cloud", "approve", "manage_files", "manage_memory"},
    "viewer": {"view", "chat"},
}

# Organization policy defaults. Values are JSON so the policy page can render them without special cases.
POLICY_DEFAULTS = {
    "allow_member_cloud_connect": True,     # developers may connect cloud accounts
    "require_terms_for_elevated": True,     # elevated permissions need the Terms acknowledgement
    "production_approvals": "admins",       # admins | owners
    "block_production_changes": False,      # hard stop on production plans
    "allowed_providers": ["aws", "gcp", "azure"],
    "audit_visibility": "admins",           # admins | all
    "invite_default_role": "developer",
    "require_workspace_for_cloud_chat": False,
    "allow_data_plane_permissions": True,
    # ---- trust controls (plans) ----
    "allowed_actions": [],                 # cloud action globs a plan may use; empty = unrestricted
    "cost_budget_usd": 0,                  # monthly budget per plan; 0 = no limit
    "production_approvals_required": 1,    # distinct approvers for production workspaces
    "segregation_of_duties": False,        # the person who proposed a plan cannot approve it
    "change_window": dict(windows.DEFAULT),
    "automation_enabled": True,            # organizations may switch Automation off entirely
    "automation_max_per_workspace": 30,
}

POLICY_LABELS = {
    "allow_member_cloud_connect": ("Members may connect cloud accounts", "boolean",
                                   "When off, only owners and admins can connect a cloud account."),
    "require_terms_for_elevated": ("Require Terms acceptance for elevated permissions", "boolean",
                                   "Blocks broad administrative selections until the Terms are accepted."),
    "production_approvals": ("Who may approve production changes", "choice:admins,owners",
                             "Owners-only approval is the stricter setting."),
    "block_production_changes": ("Block all production changes", "boolean",
                                 "A hard organization-wide stop. Workspace or user permissions cannot override it."),
    "allowed_providers": ("Allowed cloud providers", "list:aws,gcp,azure",
                          "Connections to a provider that is not allowed are refused by the backend."),
    "audit_visibility": ("Who may read the audit log", "choice:admins,all",
                         "Viewers never see technical details of infrastructure operations."),
    "invite_default_role": ("Default role for invitations", "choice:admin,developer,viewer",
                            "Used when an invitation does not name a role."),
    "require_workspace_for_cloud_chat": ("Require a workspace for cloud chats", "boolean",
                                         "Cloud chats must be created inside a workspace."),
    "allow_data_plane_permissions": ("Allow data-plane permissions", "boolean",
                                     "Azure data-plane roles (for example blob data) can be selected."),
    "allowed_actions": ("Allowed cloud actions (comma separated globs)", "csv",
                        "When set, Dora refuses any plan that needs a cloud action outside this list."),
    "cost_budget_usd": ("Monthly cost budget per plan (USD)", "number",
                        "0 means no limit. A plan above the budget needs an explicit over-budget confirmation."),
    "production_approvals_required": ("Approvers required for production", "number",
                                      "How many different people must approve a plan in a production workspace."),
    "segregation_of_duties": ("Proposer cannot approve their own plan", "boolean",
                              "When on, a plan needs approval from someone other than the person who proposed it."),
    "change_window": ("Change window for production", "json",
                      "When enabled, production plans can only be approved inside these days and hours."),
    "automation_enabled": ("Allow Automation", "boolean",
                          "When off, no automation can be created, activated or run in this context."),
    "automation_max_per_workspace": ("Maximum automations per workspace", "number",
                                     "A hard cap so one workspace cannot exhaust the worker."),
}


class ContextError(HTTPException):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(status, {"code": code, "message": message})


def norm_role(role: str | None) -> str:
    r = (role or "").strip().lower()
    return LEGACY_ROLE.get(r, r if r in ROLES else "viewer")


def norm_workspace_role(role: str | None) -> str:
    r = (role or "").strip().lower()
    if r in WORKSPACE_ROLES:
        return r
    return WORKSPACE_LEGACY_ROLE.get(r, "viewer")


def org_id(user) -> int:
    return int(getattr(user, "org_id", 0) or 0)


def role_of(db: Session, user, org: int | None = None) -> str | None:
    org = org or org_id(user)
    organization = db.get(models.Org, org)
    if not organization or organization.deleted_at:
        return None
    m = db.query(models.Membership).filter_by(user_id=user.id, org_id=org).first()
    if m:
        return norm_role(m.role) if m.status == "active" else None
    if org == user.org_id:
        return norm_role(user.role)
    return None


def ensure_personal_org(db: Session, user) -> models.Org:
    """Every user always has a personal context, separate from any organization they belong to."""
    org = db.get(models.Org, user.personal_org_id) if user.personal_org_id else None
    if org is None:
        org = models.Org(name=(f"{user.name or user.email.split('@')[0]}'s personal space")[:100], is_personal=True,
                         owner_user_id=user.id)
        db.add(org)
        db.flush()
        user.personal_org_id = org.id
    if not user.org_id:
        user.org_id = org.id
    if db.query(models.Membership).filter_by(user_id=user.id, org_id=org.id).first() is None:
        db.add(models.Membership(user_id=user.id, org_id=org.id, role="owner"))
    db.flush()
    return org


def contexts(db: Session, user) -> list[dict]:
    """Every context this person can enter: their personal space plus each active organization membership."""
    ensure_personal_org(db, user)
    rows = (db.query(models.Membership, models.Org).join(models.Org, models.Org.id == models.Membership.org_id)
            .filter(models.Membership.user_id == user.id, models.Membership.status == "active").all())
    out = []
    for m, o in rows:
        if o.deleted_at:
            continue
        out.append({"org_id": o.id, "name": o.name, "slug": o.slug, "is_personal": bool(o.is_personal),
                    "role": norm_role(m.role), "account_type": "personal" if o.is_personal else "organization",
                    "description": o.description or ""})
    out.sort(key=lambda x: (not x["is_personal"], x["name"].lower()))
    return out


def context(db: Session, user, requested: int | None = None) -> models.Org:
    ensure_personal_org(db, user)
    target = int(requested or org_id(user))
    org = db.get(models.Org, target)
    if not org or org.deleted_at:
        raise ContextError(404, "context_not_found", "That context is not available.")
    if role_of(db, user, org.id) is None:
        raise ContextError(403, "context_forbidden", "You are not a member of that organization.")
    return org


def policies(db: Session, org: int, workspace_id: int | None = None) -> dict:
    """Organization baseline merged with an optional workspace override."""
    out = dict(POLICY_DEFAULTS)
    rows = db.query(models.Policy).filter_by(org_id=org, workspace_id=None).all()
    for r in rows:
        if r.key in out and isinstance(r.value, dict) and "value" in r.value:
            out[r.key] = r.value["value"]
    if workspace_id:
        baseline = out.copy()
        for r in db.query(models.Policy).filter_by(org_id=org, workspace_id=workspace_id).all():
            if r.key in out and isinstance(r.value, dict) and "value" in r.value:
                out[r.key] = r.value["value"]
        for key in ("block_production_changes", "segregation_of_duties"):
            out[key] = baseline[key] or out[key]
        if baseline["production_approvals"] == "owners":
            out["production_approvals"] = "owners"
        counts = (baseline["production_approvals_required"], out["production_approvals_required"])
        out["production_approvals_required"] = max(
            (value for value in counts if isinstance(value, (int, float))), default=1)
    return out


def workspace(db: Session, user, workspace_id: int, *, org: int | None = None) -> models.Workspace:
    w = db.get(models.Workspace, int(workspace_id))
    if not w or (org is not None and w.org_id != org) or not can_see_workspace(db, user, w):
        raise ContextError(404, "workspace_not_found", "That workspace is not available.")
    return w


def workspace_role(db: Session, user, workspace_id: int) -> str | None:
    wm = db.query(models.WorkspaceMember).filter_by(workspace_id=int(workspace_id), user_id=user.id).first()
    return norm_workspace_role(wm.role) if wm else None


def can_see_workspace(db: Session, user, w: models.Workspace) -> bool:
    r = role_of(db, user, w.org_id)
    if r is None:
        return False
    if r in ("owner", "admin"):
        return True
    if db.query(models.WorkspaceMember).filter_by(workspace_id=w.id, user_id=user.id).first():
        return True
    # A workspace with no explicit members is visible to the whole organization.
    return db.query(models.WorkspaceMember).filter_by(workspace_id=w.id).first() is None


def plan_workspace_id(db: Session, plan) -> int | None:
    """Resolve the organization workspace separately from an OpenTofu state workspace."""
    metadata = plan.tf or {}
    if "organization_workspace_id" in metadata:
        return metadata["organization_workspace_id"]
    if plan.workspace_id is not None and (plan.kind != "terraform" or not db.get(models.TfArtifact, plan.id)):
        return plan.workspace_id
    if plan.conversation_id:
        chat = db.get(models.Conversation, plan.conversation_id)
        if chat and chat.org_id == plan.org_id and chat.workspace_id is not None:
            return chat.workspace_id
    run_id = (metadata.get("origin") or {}).get("run_id")
    if run_id:
        run = db.get(models.AutomationRun, run_id)
        if run and run.org_id == plan.org_id:
            return run.workspace_id
    account = db.get(models.CloudAccount, plan.account_id) if plan.account_id else None
    return account.workspace_id if account and account.org_id == plan.org_id else None


def can_see_plan(db: Session, user, plan) -> bool:
    if not plan or plan.org_id != user.org_id:
        return False
    scope = plan_workspace_id(db, plan)
    if scope is None:
        return role_of(db, user, plan.org_id) is not None
    w = db.get(models.Workspace, scope)
    return bool(w and w.org_id == plan.org_id and can_see_workspace(db, user, w))


def can_see_plan_logs(db: Session, user, plan) -> bool:
    return can_see_plan(db, user, plan) and (
        user.id == plan.created_by or allows(db, user, "view_audit", org=plan.org_id,
                                             workspace_id=plan_workspace_id(db, plan)))


def state_plans(db: Session, state):
    return (db.query(models.Plan).filter_by(org_id=state.org_id, account_id=state.account_id,
                                           workspace_id=state.id, kind="terraform")
            .order_by(models.Plan.id.desc()))


def effective(db: Session, user, org: int | None = None, workspace_id: int | None = None) -> dict:
    """The permissions that actually apply, after organizations, workspaces and policies are combined."""
    org = org or org_id(user)
    p = policies(db, org, workspace_id)
    role = role_of(db, user, org)
    perms = set(ROLE_PERMS.get(role, ()))
    org_obj = db.get(models.Org, org)
    if role and org_obj and org_obj.is_personal and (org_obj.owner_user_id == user.id or (
            org_obj.owner_user_id is None and role in ("owner", "admin"))):
        perms |= ROLE_PERMS["owner"]  # you are always the owner of your personal context
    if workspace_id:
        w = db.get(models.Workspace, int(workspace_id))
        if not w or w.org_id != org:
            raise ContextError(404, "workspace_not_found", "That workspace is not available.")
        wm = db.query(models.WorkspaceMember).filter_by(workspace_id=w.id, user_id=user.id).first()
        if wm and role:
            perms &= set(WORKSPACE_ROLE_PERMS.get(norm_workspace_role(wm.role), WORKSPACE_ROLE_PERMS["viewer"]))
            perms |= {"view", "chat"}
        elif role not in ("owner", "admin"):
            perms &= {"view", "chat", "manage_files", "manage_memory"}
    # Organization policies can only narrow, never widen.
    if not p["allow_member_cloud_connect"] and role not in ("owner", "admin"):
        perms.discard("connect_cloud")
    if p["production_approvals"] == "owners" and role != "owner":
        perms.discard("approve_production")
    if p["audit_visibility"] == "admins" and role not in ("owner", "admin"):
        perms.discard("view_audit")
    if p["block_production_changes"]:
        perms.discard("approve_production")
    return {"org_id": org, "workspace_id": int(workspace_id) if workspace_id else None, "role": role,
            "permissions": sorted(perms), "policies": p,
            "is_personal": bool(org_obj and org_obj.is_personal)}


def allows(db: Session, user, perm: str, *, org: int | None = None, workspace_id: int | None = None) -> bool:
    return perm in effective(db, user, org, workspace_id)["permissions"]


def require(db: Session, user, perm: str, *, org: int | None = None, workspace_id: int | None = None,
            message: str | None = None):
    e = effective(db, user, org, workspace_id)
    if perm not in e["permissions"]:
        raise ContextError(403, "forbidden",
                           message or f"Your role in this context ({e['role']}) cannot do that.")
    return e


def can_approve(db: Session, user, plan) -> tuple[bool, str]:
    """Approval is separate from proposing. Production adds its own restriction."""
    scope = plan_workspace_id(db, plan)
    try:
        e = effective(db, user, plan.org_id, scope)
    except ContextError:
        return False, "This plan's workspace is no longer available."
    if "approve" not in e["permissions"]:
        return False, "Only an admin, owner or workspace lead can approve plans."
    if scope:
        w = db.get(models.Workspace, scope)
        if w and w.is_production:
            if e["policies"]["block_production_changes"]:
                return False, "This organization blocks production changes."
            if "approve_production" not in e["permissions"]:
                return False, "Production changes need an organization owner or admin approval."
    return True, ""


def provider_allowed(db: Session, org: int, provider: str, workspace_id: int | None = None) -> bool:
    """A workspace policy may narrow the organization's allowed providers; it can never widen it."""
    return provider in policies(db, org, workspace_id)["allowed_providers"]


def slugify(value: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (value or "").strip().lower()).strip("-")
    return s[:60] or "org"


def unique_slug(db: Session, name: str) -> str:
    base = slugify(name)
    candidate, n = base, 2
    while db.query(models.Org).filter_by(slug=candidate).first() is not None:
        candidate = f"{base[:55]}-{n}"
        n += 1
    return candidate


def display_role(role: str) -> str:
    return {"owner": "Owner", "admin": "Admin", "developer": "Developer", "viewer": "Viewer"}.get(role, role.title())
