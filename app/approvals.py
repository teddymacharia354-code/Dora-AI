"""Single approval code path shared by the web API and chat channels.

Legacy behaviour (account not mapped to an environment, or migration 0008 not applied) is unchanged: one admin
approves, a job is queued. With an environment the policy in app/policy.py applies: approver role, change freeze,
self-approval rule, N distinct approvers bound to the same plan digest, typed confirmation and web-only approval for
production. Approvals are recorded per digest, so if the plan changes every earlier signature stops counting.
"""
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from . import models, policy
from .planning import is_expired, plan_digest


class ApprovalError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status, self.msg = status, msg


def _plan(db, user, pid):
    p = db.get(models.Plan, pid)
    if not p or p.org_id != user.org_id:
        raise ApprovalError(404, "plan not found")
    return p


def _signatures(db, p) -> list[int]:
    if not policy.store_available(db):
        return []
    rows = db.query(models.PlanApproval.user_id).filter_by(plan_id=p.id, plan_hash=p.plan_hash).all()
    return sorted({r[0] for r in rows})


def status(db, p) -> dict:
    """What the UI shows next to Approve: policy, who signed this exact digest, how many more are needed."""
    pol = policy.for_account(db, p.account_id)
    signed = _signatures(db, p)
    if not signed and p.status != "proposed" and p.approved_by:
        signed = [p.approved_by]  # legacy single-admin approval
    return {"policy": pol.as_dict(), "approved_by": signed, "required": pol.required_approvals,
            "remaining": max(0, pol.required_approvals - len(signed)) if p.status == "proposed" else 0,
            "proposer_may_approve": pol.allow_self_approval}


def _queue(db, user, p, via, approvers):
    r = db.execute(update(models.Plan).where(models.Plan.id == p.id, models.Plan.status == "proposed")
                   .values(status="approved", approved_by=user.id, approved_hash=p.plan_hash,
                           approved_at=models.now()))
    if r.rowcount != 1:
        db.rollback()
        return None
    job = models.Job(plan_id=p.id, status="queued", log=[], verification=[],
                     phase="tf_apply" if p.kind == "terraform" else "execute")
    db.add(job)
    db.flush()
    models.audit(db, user.org_id, user.id, "plan.approved", plan_id=p.id, hash=p.plan_hash, job_id=job.id, via=via,
                 **({"approvers": approvers} if approvers else {}))
    db.commit()
    return job.id


def approve(db, user, pid: int, plan_hash: str, confirm: str = "", via: str = "web") -> int | None:
    """Returns the queued job id, or None when this signature was recorded but more approvers are required."""
    p = _plan(db, user, pid)
    pol = policy.for_account(db, p.account_id)
    if pol.tier == "unclassified":
        if user.role != "admin":
            raise ApprovalError(403, "Admin role required")
    elif not policy.can_approve_role(user):
        raise ApprovalError(403, "Admin or approver role required")
    if p.status != "proposed":
        raise ApprovalError(409, f"plan is {p.status}, not awaiting approval")
    if is_expired(p):
        p.status = "expired"
        models.audit(db, p.org_id, user.id, "plan.expired", plan_id=p.id)
        db.commit()
        raise ApprovalError(409, "plan expired; ask Dora to propose it again")
    if plan_hash != p.plan_hash or plan_digest(p) != p.plan_hash:
        raise ApprovalError(409, "plan changed since you reviewed it; reload and review again")
    if pol.change_freeze:
        models.audit(db, p.org_id, user.id, "plan.approval_blocked", plan_id=p.id, reason="change_freeze",
                     environment=pol.environment)
        db.commit()
        raise ApprovalError(423, f"{pol.environment} is in a change freeze; no plan can be approved there")
    if pol.web_only and via != "web":
        raise ApprovalError(403, f"{pol.environment} is production: approve it in the Dora web app, not in chat")
    if not pol.allow_self_approval and user.id == p.created_by:
        raise ApprovalError(403, f"{pol.environment} needs someone other than the requester to approve")
    if (p.needs_confirm or pol.typed_confirm_always) and confirm.strip() != f"APPROVE {p.id}":
        what = "production plan" if pol.typed_confirm_always and not p.needs_confirm else "high-impact plan"
        raise ApprovalError(400, f"{what}: type exactly 'APPROVE {p.id}' to confirm")

    if pol.tier == "unclassified" or not policy.store_available(db):
        job_id = _queue(db, user, p, via, None)
        if job_id is None:
            raise ApprovalError(409, "plan was already actioned")
        return job_id

    # Policy path: record this person's signature on this exact digest (unique per plan+user+digest).
    try:
        db.add(models.PlanApproval(org_id=p.org_id, plan_id=p.id, user_id=user.id, plan_hash=p.plan_hash, via=via))
        models.audit(db, p.org_id, user.id, "plan.signed", plan_id=p.id, hash=p.plan_hash, via=via,
                     environment=pol.environment, tier=pol.tier)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApprovalError(409, "you already approved this exact plan; another approver is needed")
    # Count in a fresh transaction so two approvers committing at the same time both see each other.
    n = db.query(func.count(func.distinct(models.PlanApproval.user_id))).filter(
        models.PlanApproval.plan_id == p.id, models.PlanApproval.plan_hash == p.plan_hash).scalar()
    if n < pol.required_approvals:
        return None
    job_id = _queue(db, user, p, via, _signatures(db, p))
    if job_id is None:  # the other approver's request queued it first: report that job, do not queue twice
        j = db.query(models.Job).filter_by(plan_id=p.id).order_by(models.Job.id.desc()).first()
        if j:
            return j.id
        raise ApprovalError(409, "plan was already actioned")
    return job_id


def reject(db, user, pid: int, via: str = "web"):
    p = _plan(db, user, pid)
    pol = policy.for_account(db, p.account_id)
    if pol.tier == "unclassified":
        if user.role != "admin":
            raise ApprovalError(403, "Admin role required")
    elif not policy.can_approve_role(user):
        raise ApprovalError(403, "Admin or approver role required")
    if p.status != "proposed":
        raise ApprovalError(409, f"plan is {p.status}")
    p.status = "rejected"
    models.audit(db, user.org_id, user.id, "plan.rejected", plan_id=p.id, via=via)
    db.commit()
