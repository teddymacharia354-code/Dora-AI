import hashlib
import json
from datetime import timedelta
from .config import settings
from .models import now


def compute_hash(account_id: int, actions: list) -> str:
    blob = json.dumps({"account_id": account_id, "actions": actions}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def is_expired(plan) -> bool:
    created = plan.created if plan.created.tzinfo else plan.created.replace(tzinfo=now().tzinfo)
    return now() - created > timedelta(hours=settings.plan_ttl_hours)


def config_hash(files: dict, assets: dict | None = None) -> str:
    """Hash of the configuration. assets = {"assets/x": sha256}. Without assets this equals the v1 hash."""
    obj = files if not assets else {"files": files, "assets": dict(sorted(assets.items()))}
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def compute_hash_v2(plan) -> str:
    """v2 binds user + org + provider + account + region (and for IaC plans the config, assets, saved plan, state serial
    and generated files). The executor re-derives it, so a plan can never run for a different user/account/region."""
    t = plan.tf or {}
    blob = {"v": 2, "kind": plan.kind or "actions", "org_id": plan.org_id, "user_id": plan.created_by,
            "provider": plan.provider, "account_id": plan.account_id, "region": plan.region}
    if plan.kind == "terraform":
        blob.update(workspace_id=plan.workspace_id, mode=t.get("mode"), config_hash=t.get("config_hash"),
                    plan_sha256=t.get("plan_sha256"), state_serial=t.get("state_serial"), gen_sha256=t.get("gen_sha256"))
        if "organization_workspace_id" in t:
            blob["organization_workspace_id"] = t["organization_workspace_id"]
    else:
        blob["actions"] = plan.actions
    return hashlib.sha256(json.dumps(blob, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def plan_digest(plan) -> str:
    """The value a human approves. hash_v 1 (legacy plans) still verifies exactly as before; hash_v 2 is the new binding."""
    if (plan.hash_v or 1) == 2:
        return compute_hash_v2(plan)
    if plan.kind == "terraform":
        t = plan.tf or {}
        payload = {"kind": "terraform", "account_id": plan.account_id, "workspace_id": plan.workspace_id,
                   "mode": t.get("mode"), "config_hash": t.get("config_hash"),
                   "plan_sha256": t.get("plan_sha256"), "state_serial": t.get("state_serial")}
        if "organization_workspace_id" in t:
            payload["organization_workspace_id"] = t["organization_workspace_id"]
        blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(blob.encode()).hexdigest()
    return compute_hash(plan.account_id, plan.actions)
