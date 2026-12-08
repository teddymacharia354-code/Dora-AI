"""Single approval code path shared by the web API, chat channels and automations.

An approval is bound to the exact plan digest, and now also enforces the trust controls an organization can set:

* a production change window (``windows.check``),
* a monthly cost budget (a plan above it needs an explicit over-budget phrase),
* several distinct approvers for production,
* segregation of duties (the proposer cannot approve their own plan).

Every decision is recorded in ``plan_approvals``, so a multi-approver plan keeps its audit trail. The plan row still
carries only the final approver, which is what the executor checks.
"""
from sqlalchemy import select, update
from . import contexts, leastprivilege, models, windows
from .config import settings
from .planning import is_expired, plan_digest


class ApprovalError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status, self.msg = status, msg


def _plan(db, user, pid):
    p = db.scalar(select(models.Plan).where(models.Plan.id == pid, models.Plan.org_id == user.org_id)
                  .with_for_update().execution_options(populate_existing=True))
    if not contexts.can_see_plan(db, user, p):
        raise ApprovalError(404, "plan not found")
    return p


def _required_approvers(db, plan) -> int:
    scope = contexts.plan_workspace_id(db, plan)
    ws = db.get(models.Workspace, scope) if scope else None
    if not ws or not ws.is_production:
        return 1
    n = contexts.policies(db, plan.org_id, scope).get("production_approvals_required") or 1
    try:
        return max(1, min(3, int(n)))
    except (TypeError, ValueError):
        return 1


def _budget(db, plan) -> tuple[float, float | None]:
    limit = contexts.policies(db, plan.org_id, contexts.plan_workspace_id(db, plan)).get("cost_budget_usd") or 0
    try:
        limit = float(limit)
    except (TypeError, ValueError):
        limit = 0.0
    est = ((plan.tf or {}).get("cost") or {}).get("monthly_usd")
    if est is None:
        est = plan.est_monthly_cost
    return limit, (float(est) if isinstance(est, (int, float)) else None)


def _approved_voters(db, plan, *, segregated: bool) -> set[int]:
    users = db.scalars(select(models.User).join(models.PlanApproval, models.User.id == models.PlanApproval.user_id)
                       .where(models.PlanApproval.plan_id == plan.id, models.PlanApproval.decision == "approved"))
    return {user.id for user in users if (not segregated or user.id != plan.created_by)
            and contexts.can_approve(db, user, plan)[0]}


def require_execution_approval(db, plan):
    if settings.infra_execution_paused:
        raise RuntimeError("Infrastructure execution is paused on this deployment.")
    if not plan.approved_by or not plan.approved_hash or plan_digest(plan) != plan.approved_hash:
        raise RuntimeError("Plan content does not match an explicit approval")
    approver = db.get(models.User, plan.approved_by)
    if not approver or not contexts.can_approve(db, approver, plan)[0]:
        raise RuntimeError("Plan approver no longer has permission to approve this change")
    details = checks(db, plan)
    if (details["segregation_of_duties"] and approver.id == plan.created_by
            or (details["approvers_required"] > 1 and details["approvers_so_far"] < details["approvers_required"])):
        raise RuntimeError("Plan no longer meets the approval requirements")


def checks(db, plan) -> dict:
    """What this plan needs before it can run. Used by the UI so the requirements are visible before clicking."""
    scope = contexts.plan_workspace_id(db, plan)
    ws = db.get(models.Workspace, scope) if scope else None
    limit, est = _budget(db, plan)
    over = bool(limit and est and est > limit)
    phrase = f"APPROVE {plan.id}" + (" OVER BUDGET" if over else "")
    policy = contexts.policies(db, plan.org_id, scope)
    window_cfg = policy.get("change_window")
    win_ok, win_reason = windows.check(window_cfg) if (ws and ws.is_production) else (True, "")
    segregated = bool(policy.get("segregation_of_duties"))
    approved = _approved_voters(db, plan, segregated=segregated)
    required = _required_approvers(db, plan)
    return {"phrase": phrase, "over_budget": over, "budget_usd": limit or None, "estimated_usd": est,
            "change_window_ok": win_ok, "change_window_reason": win_reason,
            "approvers_required": required, "approvers_so_far": len(approved),
            "change_window": windows.describe(window_cfg),
            "segregation_of_duties": segregated,
            "production": bool(ws and ws.is_production)}


def approve(db, user, pid: int, plan_hash: str, confirm: str = "", via: str = "web") -> dict:
    p = _plan(db, user, pid)
    ok, why = contexts.can_approve(db, user, p)
    if not ok:
        raise ApprovalError(403, why)
    if settings.infra_execution_paused:
        raise ApprovalError(503, "Infrastructure execution is paused on this deployment.")
    if p.status != "proposed":
        raise ApprovalError(409, f"plan is {p.status}, not awaiting approval")
    if is_expired(p):
        p.status = "expired"
        db.commit()
        raise ApprovalError(409, "plan expired; ask Dora to propose it again")
    if plan_hash != p.plan_hash or plan_digest(p) != p.plan_hash:
        raise ApprovalError(409, "plan changed since you reviewed it; reload and review again")

    # The allowlist is checked when a plan is proposed and again here: an owner who tightens it after a plan was
    # drafted must not end up with that plan approved and applied under the old, wider policy.
    derived = (p.tf or {}).get("least_privilege")
    if isinstance(derived, dict) and isinstance(derived.get("actions"), list):
        allow = contexts.policies(db, p.org_id, contexts.plan_workspace_id(db, p)).get("allowed_actions") or []
        try:
            leastprivilege.assert_allowed(derived["actions"], allow)
        except leastprivilege.PolicyError as e:
            raise ApprovalError(409, str(e))

    info = checks(db, p)
    if not info["change_window_ok"]:
        raise ApprovalError(409, info["change_window_reason"] + " You can approve it once the window opens.")
    if info["over_budget"] and confirm.strip().upper() != info["phrase"].upper():
        raise ApprovalError(400, f"This plan is estimated at ${info['estimated_usd']:.2f}/month, above this "
                                 f"workspace's ${info['budget_usd']:.0f} budget. Type exactly "
                                 f"'{info['phrase']}' to approve it anyway.")
    if p.needs_confirm and confirm.strip().upper() != info["phrase"].upper():
        raise ApprovalError(400, f"high-impact plan: type exactly '{info['phrase']}' to confirm")

    existing = (db.query(models.PlanApproval).filter_by(plan_id=p.id, decision="approved").all())
    if any(a.user_id == user.id for a in existing):
        raise ApprovalError(409, "you already approved this plan; it is waiting for another approver"
                            if info["approvers_required"] > len(existing) else "you already approved this plan")
    if info["segregation_of_duties"] and user.id == p.created_by:
        raise ApprovalError(403, "segregation of duties: this plan must be approved by someone else")
    db.add(models.PlanApproval(plan_id=p.id, user_id=user.id, decision="approved"))
    db.flush()
    needed = info["approvers_required"]
    so_far = info["approvers_so_far"] + 1
    models.audit(db, user.org_id, user.id, "plan.approval_recorded", plan_id=p.id, via=via,
                 approvals=so_far, required=needed)
    if so_far < needed:
        db.commit()
        return {"pending": True, "approvals": so_far, "required": needed, "job_id": None,
                "message": f"Recorded. This production plan needs {needed} approvers; {so_far} so far."}

    r = db.execute(update(models.Plan).where(models.Plan.id == p.id, models.Plan.status == "proposed")
                   .values(status="approved", approved_by=user.id, approved_hash=p.plan_hash,
                           approved_at=models.now()))
    if r.rowcount != 1:
        db.rollback()
        raise ApprovalError(409, "plan was already actioned")
    job = models.Job(plan_id=p.id, status="queued", log=[], verification=[],
                     phase="tf_apply" if p.kind == "terraform" else "execute")
    db.add(job)
    db.flush()
    models.audit(db, user.org_id, user.id, "plan.approved", plan_id=p.id, hash=p.plan_hash, job_id=job.id, via=via,
                 approvals=so_far, required=needed)
    db.commit()
    return {"pending": False, "approvals": so_far, "required": needed, "job_id": job.id}


def reject(db, user, pid: int, via: str = "web"):
    p = _plan(db, user, pid)
    ok, why = contexts.can_approve(db, user, p)
    if not ok:
        raise ApprovalError(403, why)
    if p.status != "proposed":
        raise ApprovalError(409, f"plan is {p.status}")
    p.status = "rejected"
    db.add(models.PlanApproval(plan_id=p.id, user_id=user.id, decision="rejected"))
    models.audit(db, user.org_id, user.id, "plan.rejected", plan_id=p.id, via=via)
    db.commit()
