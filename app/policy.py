"""Environment-aware approval policy.

Rules (enforced in app/approvals.py, the single approval code path for web and chat):

* An account mapped to an Environment uses that environment's policy. Tier defaults:
    dev      1 approval, self-approval allowed
    staging  1 approval, self-approval allowed
    prod     2 distinct approvers, self-approval NOT allowed, typed confirmation always, web app only
* An account with no environment mapping keeps the legacy behaviour exactly (one admin, self-approval allowed), so
  existing installs do not change behaviour until an admin classifies their accounts. The UI labels such accounts
  "Unclassified" so the weaker policy is visible, never implied.
* change_freeze blocks every approval in that environment.
* Who may approve: role admin or approver. Members propose and read. (A read-only "viewer" role is designed, not
  implemented; see docs/ROADMAP.md.)

The policy is data, not prompt text: nothing a model says can change it.
"""
from dataclasses import dataclass, asdict
from sqlalchemy import inspect as sa_inspect
from . import models

ROLES = ("admin", "approver", "member")
APPROVER_ROLES = ("admin", "approver")
TIERS = ("dev", "staging", "prod")
TIER_DEFAULTS = {
    "dev": {"required_approvals": 1, "allow_self_approval": True},
    "staging": {"required_approvals": 1, "allow_self_approval": True},
    "prod": {"required_approvals": 2, "allow_self_approval": False},
}


@dataclass(frozen=True)
class Policy:
    environment_id: int | None
    environment: str
    tier: str  # dev | staging | prod | unclassified
    required_approvals: int
    allow_self_approval: bool
    change_freeze: bool
    typed_confirm_always: bool
    web_only: bool
    auto_rollback: bool

    def as_dict(self):
        return asdict(self)


LEGACY = Policy(None, "Unclassified", "unclassified", 1, True, False, False, False, False)


def store_available(db) -> bool:
    """True when migration 0008 is applied. Every operator feature degrades to legacy behaviour without it."""
    try:
        return sa_inspect(db.get_bind()).has_table("environments")
    except Exception:
        return False


def environment_for(db, account_id: int):
    if not store_available(db):
        return None
    m = db.get(models.AccountEnvironment, account_id)
    if not m:
        return None
    env = db.get(models.Environment, m.environment_id)
    acct = db.get(models.CloudAccount, account_id)
    if not env or not acct or env.org_id != acct.org_id or m.org_id != acct.org_id:
        return None  # never apply another org's policy
    return env


def for_account(db, account_id: int) -> Policy:
    env = environment_for(db, account_id)
    if env is None:
        return LEGACY
    prod = env.tier == "prod"
    # prod can never be configured below two approvers or with self-approval: the floor is code, not configuration.
    req = max(int(env.required_approvals or 1), 2 if prod else 1)
    return Policy(env.id, env.name, env.tier, req, bool(env.allow_self_approval) and not prod, bool(env.change_freeze),
                  prod, prod, bool(env.auto_rollback) and not prod)


def can_approve_role(user) -> bool:
    return user.role in APPROVER_ROLES


def new_environment(org_id: int, name: str, tier: str, **overrides) -> models.Environment:
    if tier not in TIERS:
        raise ValueError(f"tier must be one of {TIERS}")
    name = (name or "").strip()
    if not 1 <= len(name) <= 60:
        raise ValueError("environment name must be 1-60 characters")
    d = {**TIER_DEFAULTS[tier], **{k: v for k, v in overrides.items() if v is not None}}
    if tier == "prod":
        d["required_approvals"] = max(2, int(d["required_approvals"]))
        d["allow_self_approval"] = False
    if not 1 <= int(d["required_approvals"]) <= 5:
        raise ValueError("required_approvals must be 1-5")
    return models.Environment(org_id=org_id, name=name, tier=tier, required_approvals=int(d["required_approvals"]),
                              allow_self_approval=bool(d["allow_self_approval"]),
                              change_freeze=bool(d.get("change_freeze", False)),
                              auto_rollback=bool(d.get("auto_rollback", False)) and tier != "prod",
                              notes=str(d.get("notes", ""))[:2000])
