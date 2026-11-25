"""Risk score, blast radius and rollback plan for a plan, computed from facts Dora holds.

Everything here is derived from the plan itself, the environment policy and the inventory. When Dora does not know
something (for example which running services depend on a Terraform address), the result says "unknown" with a
reason instead of guessing. The score is a review aid, not a safety guarantee; the approval gate is the control.
"""
from datetime import timedelta
from . import models, policy
from .actions import CATALOG, ROLLBACK

LEVELS = ((70, "critical"), (45, "high"), (20, "medium"), (0, "low"))
_IAM_HINTS = ("iam", "role_assignment", "_policy", "service_account", "_binding", "_member")
_DATA_HINTS = ("db_instance", "rds", "sql", "dynamodb", "bucket", "storage_account", "disk", "volume", "ebs",
               "s3_bucket", "kms", "key_vault", "secret")
_NET_HINTS = ("security_group", "network_security", "firewall", "route", "vpc", "subnet", "lb", "load_balancer",
              "dns", "route53")


def _level(score: int) -> str:
    return next(name for floor, name in LEVELS if score >= floor)


def _changes(plan) -> list[dict]:
    """Normalized [{target, type, op}] for both plan kinds."""
    out = []
    if plan.kind == "terraform":
        for c in plan.actions or []:
            acts = c.get("actions") or []
            op = ("replace" if "create" in acts and "delete" in acts else "delete" if "delete" in acts
                  else "create" if "create" in acts else "update")
            out.append({"target": c.get("address", "?"), "type": c.get("type", ""), "op": op})
    else:
        for a in plan.actions or []:
            t = a.get("type", "")
            op = {"ec2_terminate_instance": "delete", "ec2_stop_instance": "update", "s3_block_public_access": "update"
                  }.get(t, "create")
            p = a.get("params") or {}
            target = p.get("instance_id") or p.get("bucket") or p.get("name") or p.get("vm_name") or \
                p.get("instance_name") or p.get("resource_group") or t
            out.append({"target": target, "type": t, "op": op})
    return out


def _dependents(db, plan, changes) -> dict:
    if not policy.store_available(db):
        return {"known": False, "reason": "inventory not available (run alembic upgrade head)", "items": []}
    targets = {c["target"] for c in changes}
    rows = db.query(models.InventoryResource).filter_by(org_id=plan.org_id, account_id=plan.account_id,
                                                        deleted_at=None).all()
    if not rows:
        return {"known": False, "reason": "no inventory for this account yet; run discovery", "items": []}
    by_native = {r.native_id: r for r in rows}
    by_name = {r.name: r for r in rows if r.name}
    hit = {by_native.get(t) or by_name.get(t) for t in targets} - {None}
    items = []
    for r in rows:
        for rel in r.relationships or []:
            tgt = rel.get("target")
            if any(tgt in (h.native_id, h.name) for h in hit):
                items.append({"resource": r.name or r.native_id, "type": r.rtype, "relationship": rel.get("type"),
                              "confidence": rel.get("confidence", "low")})
    if plan.kind == "terraform" and not hit:
        return {"known": False, "items": [], "reason": "Terraform addresses could not be matched to observed "
                "resources; dependency impact unknown. Inventory relationships are partial."}
    return {"known": True, "items": items[:50], "matched_resources": len(hit),
            "reason": "from observed relationships only; unobserved dependencies (DNS, clients, other accounts) "
                      "are not included"}


def _rollback(plan, changes, counts) -> dict:
    if plan.kind == "terraform":
        mode = (plan.tf or {}).get("mode")
        irreversible = counts["delete"] + counts["replace"]
        steps = ["The state before apply is snapshotted (encrypted).",
                 "To undo, ask Dora for a new plan that restores the previous configuration; it needs approval again."]
        if mode == "destroy" or irreversible:
            steps.append(f"{irreversible} resource(s) are destroyed or replaced: their data is NOT restored by a "
                         "rollback plan. Take backups first.")
        return {"reversible": irreversible == 0, "strategy": "new approved plan from the previous configuration",
                "steps": steps, "automatic": False}
    per = []
    for a in plan.actions or []:
        rb = ROLLBACK.get(a.get("type"), {"reversible": False, "strategy": "No documented rollback; manual review.",
                                          "data_loss_risk": "unknown"})
        per.append({"type": a.get("type"), **rb})
    return {"reversible": all(x["reversible"] for x in per), "automatic": False, "per_action": per,
            "strategy": "each step below; every rollback is a new plan that needs approval"}


def assess(db, plan) -> dict:
    pol = policy.for_account(db, plan.account_id)
    acct = db.get(models.CloudAccount, plan.account_id)
    changes = _changes(plan)
    counts = {"create": 0, "update": 0, "delete": 0, "replace": 0}
    for c in changes:
        counts[c["op"]] += 1
    score, factors = 0, []

    def add(points, why):
        nonlocal score
        score += points
        factors.append({"points": points, "reason": why})

    tier_pts = {"prod": 25, "staging": 10, "dev": 0, "unclassified": 10}[pol.tier]
    if tier_pts:
        add(tier_pts, f"environment is {pol.environment} ({pol.tier})" +
            (" - not classified, so Dora cannot tell whether this is production" if pol.tier == "unclassified" else ""))
    if counts["delete"] or counts["replace"]:
        add(30, f"destroys {counts['delete']} and replaces {counts['replace']} resource(s)")
    if plan.kind == "terraform" and (plan.tf or {}).get("mode") == "destroy":
        add(15, "destroy mode: tears the project down")
    types = " ".join(c["type"] for c in changes).lower()
    if any(h in types for h in _IAM_HINTS):
        add(20, "changes identity or permissions")
    if any(h in types for h in _DATA_HINTS) and (counts["delete"] or counts["replace"] or counts["update"]):
        add(15, "modifies a data-bearing resource")
    if any(h in types for h in _NET_HINTS):
        add(10, "changes network exposure or routing")
    if any("public" in r.lower() for r in plan.risks or []):
        add(15, "plan analysis flagged public exposure")
    if len(changes) > 20:
        add(10, f"large change ({len(changes)} resources)")
    if plan.kind == "actions" and any(CATALOG.get(a.get("type"), {}).get("needs_confirm") for a in plan.actions or []):
        add(10, "includes a service-interrupting action")
    score = min(score, 100)
    deps = _dependents(db, plan, changes)
    return {
        "score": score, "level": _level(score), "factors": factors,
        "scope": {"provider": plan.provider or (acct.provider if acct else None),
                  "account": {"id": plan.account_id, "name": acct.name if acct else None,
                              "provider_account_id": acct.provider_account_id if acct else None},
                  "region": plan.region or (acct.region if acct else None),
                  "environment": pol.environment, "tier": pol.tier},
        "blast_radius": {"resources_changed": len(changes), "counts": counts, "targets": changes[:50],
                         "dependents": deps},
        "rollback": _rollback(plan, changes, counts),
        "destructive": bool(counts["delete"] or counts["replace"]),
        "note": "Risk is a review aid computed from the plan, policy and observed inventory. It is not a guarantee.",
    }


def recent_changes(db, org_id: int, account_id: int | None = None, hours: int = 24) -> list[dict]:
    """Plans that executed recently, newest first: input to incident correlation."""
    since = models.now() - timedelta(hours=hours)
    q = db.query(models.Plan).filter(models.Plan.org_id == org_id,
                                     models.Plan.status.in_(("completed", "partial", "failed", "executing")),
                                     models.Plan.approved_at.isnot(None), models.Plan.approved_at >= since)
    if account_id:
        q = q.filter(models.Plan.account_id == account_id)
    return [{"plan_id": p.id, "title": p.title, "status": p.status, "account_id": p.account_id,
             "approved_at": p.approved_at.isoformat() if p.approved_at else None}
            for p in q.order_by(models.Plan.approved_at.desc()).limit(20).all()]
