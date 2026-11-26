"""Single approval code path shared by the web API and chat channels."""
from sqlalchemy import update
from . import contexts, models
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


def approve(db, user, pid: int, plan_hash: str, confirm: str = "", via: str = "web") -> int:
    p = _plan(db, user, pid)
    ok, why = contexts.can_approve(db, user, p)
    if not ok:
        raise ApprovalError(403, why)
    if p.status != "proposed":
        raise ApprovalError(409, f"plan is {p.status}, not awaiting approval")
    if is_expired(p):
        p.status = "expired"
        db.commit()
        raise ApprovalError(409, "plan expired; ask Dora to propose it again")
    if plan_hash != p.plan_hash or plan_digest(p) != p.plan_hash:
        raise ApprovalError(409, "plan changed since you reviewed it; reload and review again")
    if p.needs_confirm and confirm.strip() != f"APPROVE {p.id}":
        raise ApprovalError(400, f"high-impact plan: type exactly 'APPROVE {p.id}' to confirm")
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
    models.audit(db, user.org_id, user.id, "plan.approved", plan_id=p.id, hash=p.plan_hash, job_id=job.id, via=via)
    db.commit()
    return job.id


def reject(db, user, pid: int, via: str = "web"):
    p = _plan(db, user, pid)
    ok, why = contexts.can_approve(db, user, p)
    if not ok:
        raise ApprovalError(403, why)
    if p.status != "proposed":
        raise ApprovalError(409, f"plan is {p.status}")
    p.status = "rejected"
    models.audit(db, user.org_id, user.id, "plan.rejected", plan_id=p.id, via=via)
    db.commit()
