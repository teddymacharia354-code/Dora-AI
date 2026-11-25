"""Approval policy: legacy behaviour unchanged, environment tiers, two-person production rule, freeze, digest binding,
concurrent approvers, risk/blast radius/rollback and partial-failure reporting."""
import os
import tempfile
os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + os.path.join(tempfile.mkdtemp(), "op.db"))
import pytest
from app import approvals, models, policy, risk
from app.db import Base, SessionLocal, engine
from app.planning import plan_digest
from app.security import encrypt_json


@pytest.fixture()
def env():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    s = SessionLocal()
    org = models.Org(name="o")
    s.add(org)
    s.flush()
    mk = lambda e, r: models.User(email=e, password_hash="x", org_id=org.id, role=r)  # noqa: E731
    admin, admin2, appr, member = mk("a@x.io", "admin"), mk("b@x.io", "admin"), mk("c@x.io", "approver"), mk("d@x.io", "member")
    s.add_all([admin, admin2, appr, member])
    s.flush()
    acct = models.CloudAccount(org_id=org.id, provider="aws", name="prod", region="us-east-1", owner_user_id=admin.id,
                               shared=True, creds_enc=encrypt_json({"access_key_id": "k", "secret_access_key": "s"}))
    s.add(acct)
    s.commit()
    yield s, org, admin, admin2, appr, member, acct
    s.close()


def _plan(s, org, acct, user, actions=None, kind="actions", **kw):
    p = models.Plan(org_id=org.id, account_id=acct.id, created_by=user.id, title="t",
                    actions=actions or [{"type": "s3_create_bucket", "params": {"bucket": "my-test-bucket-1"}}],
                    plan_hash="pending", status="proposed", provider="aws", region="us-east-1", hash_v=2, kind=kind, **kw)
    s.add(p)
    s.flush()
    p.plan_hash = plan_digest(p)
    s.commit()
    return p


def _map(s, org, acct, tier, **kw):
    e = policy.new_environment(org.id, tier.title(), tier, **kw)
    s.add(e)
    s.flush()
    s.add(models.AccountEnvironment(account_id=acct.id, org_id=org.id, environment_id=e.id))
    s.commit()
    return e


def _jobs(s, p):
    return s.query(models.Job).filter_by(plan_id=p.id).count()


def test_unclassified_account_keeps_legacy_single_admin_flow(env):
    s, org, admin, admin2, appr, member, acct = env
    assert policy.for_account(s, acct.id).tier == "unclassified"
    p = _plan(s, org, acct, admin)
    with pytest.raises(approvals.ApprovalError) as e:
        approvals.approve(s, appr, p.id, p.plan_hash)   # approver role is not enough without an environment
    assert e.value.status == 403
    assert approvals.approve(s, admin, p.id, p.plan_hash) is not None  # self-approval allowed, as before
    assert _jobs(s, p) == 1


def test_prod_needs_two_distinct_people_not_the_requester(env):
    s, org, admin, admin2, appr, member, acct = env
    _map(s, org, acct, "prod")
    p = _plan(s, org, acct, admin)
    phrase = f"APPROVE {p.id}"
    with pytest.raises(approvals.ApprovalError, match="someone other than the requester"):
        approvals.approve(s, admin, p.id, p.plan_hash, phrase)
    with pytest.raises(approvals.ApprovalError, match="type exactly"):
        approvals.approve(s, admin2, p.id, p.plan_hash, "")          # prod always needs typed confirmation
    assert approvals.approve(s, admin2, p.id, p.plan_hash, phrase) is None   # 1 of 2: recorded, nothing queued
    assert _jobs(s, p) == 0 and s.get(models.Plan, p.id).status == "proposed"
    with pytest.raises(approvals.ApprovalError, match="already approved"):
        approvals.approve(s, admin2, p.id, p.plan_hash, phrase)      # same person twice does not count
    job = approvals.approve(s, appr, p.id, p.plan_hash, phrase)
    assert job is not None and _jobs(s, p) == 1
    s.refresh(p)
    assert p.status == "approved" and p.approved_hash == p.plan_hash
    ev = s.query(models.Audit).filter_by(event="plan.approved").one()
    assert sorted(ev.detail["approvers"]) == sorted([admin2.id, appr.id])


def test_prod_rejects_chat_approval_and_member_role(env):
    s, org, admin, admin2, appr, member, acct = env
    _map(s, org, acct, "prod")
    p = _plan(s, org, acct, admin)
    with pytest.raises(approvals.ApprovalError, match="web app"):
        approvals.approve(s, admin2, p.id, p.plan_hash, f"APPROVE {p.id}", via="chat")
    with pytest.raises(approvals.ApprovalError) as e:
        approvals.approve(s, member, p.id, p.plan_hash, f"APPROVE {p.id}")
    assert e.value.status == 403


def test_prod_floor_cannot_be_configured_away(env):
    s, org, admin, admin2, appr, member, acct = env
    e = _map(s, org, acct, "prod", required_approvals=1, allow_self_approval=True)
    e.required_approvals, e.allow_self_approval = 1, True   # even a direct DB edit cannot lower the floor
    s.commit()
    pol = policy.for_account(s, acct.id)
    assert pol.required_approvals == 2 and not pol.allow_self_approval and pol.web_only


def test_dev_allows_single_self_approval_by_approver(env):
    s, org, admin, admin2, appr, member, acct = env
    _map(s, org, acct, "dev")
    p = _plan(s, org, acct, appr)
    assert approvals.approve(s, appr, p.id, p.plan_hash) is not None


def test_change_freeze_blocks_and_is_audited(env):
    s, org, admin, admin2, appr, member, acct = env
    _map(s, org, acct, "staging", change_freeze=True)
    p = _plan(s, org, acct, admin)
    with pytest.raises(approvals.ApprovalError) as e:
        approvals.approve(s, admin, p.id, p.plan_hash)
    assert e.value.status == 423 and _jobs(s, p) == 0
    assert s.query(models.Audit).filter_by(event="plan.approval_blocked").count() == 1


def test_signature_on_old_digest_does_not_count_after_plan_changes(env):
    s, org, admin, admin2, appr, member, acct = env
    _map(s, org, acct, "prod")
    p = _plan(s, org, acct, member)
    phrase = f"APPROVE {p.id}"
    assert approvals.approve(s, admin, p.id, p.plan_hash, phrase) is None
    # The plan content changes (e.g. re-planned): digest changes, the earlier signature no longer applies.
    p.actions = [{"type": "s3_create_bucket", "params": {"bucket": "other-bucket-22"}}]
    p.plan_hash = plan_digest(p)
    s.commit()
    assert approvals.approve(s, admin2, p.id, p.plan_hash, phrase) is None
    assert _jobs(s, p) == 0
    assert approvals.approve(s, appr, p.id, p.plan_hash, phrase) is not None


def test_stale_digest_rejected(env):
    s, org, admin, admin2, appr, member, acct = env
    _map(s, org, acct, "dev")
    p = _plan(s, org, acct, admin)
    with pytest.raises(approvals.ApprovalError, match="changed since you reviewed"):
        approvals.approve(s, admin, p.id, "0" * 64)


def test_concurrent_final_approvals_queue_exactly_one_job(env):
    s, org, admin, admin2, appr, member, acct = env
    _map(s, org, acct, "prod")
    p = _plan(s, org, acct, member)
    phrase = f"APPROVE {p.id}"
    # Both approvers sign before either counts (simulates two requests interleaving).
    for u in (admin, admin2):
        s.add(models.PlanApproval(org_id=org.id, plan_id=p.id, user_id=u.id, plan_hash=p.plan_hash))
    s.commit()
    s2 = SessionLocal()
    try:
        j1 = approvals._queue(s, admin, s.get(models.Plan, p.id), "web", [admin.id, admin2.id])
        j2 = approvals._queue(s2, admin2, s2.get(models.Plan, p.id), "web", [admin.id, admin2.id])
    finally:
        s2.close()
    assert (j1 is None) != (j2 is None)
    assert _jobs(s, p) == 1


def test_expired_plan_cannot_be_approved(env, monkeypatch):
    s, org, admin, admin2, appr, member, acct = env
    p = _plan(s, org, acct, admin)
    monkeypatch.setattr(approvals, "is_expired", lambda plan: True)
    with pytest.raises(approvals.ApprovalError, match="expired"):
        approvals.approve(s, admin, p.id, p.plan_hash)
    assert s.get(models.Plan, p.id).status == "expired"


# ---------- risk ----------
def test_risk_for_destructive_terraform_in_prod(env):
    s, org, admin, admin2, appr, member, acct = env
    _map(s, org, acct, "prod")
    changes = [{"address": "aws_db_instance.main", "type": "aws_db_instance", "actions": ["delete", "create"]},
               {"address": "aws_iam_role.r", "type": "aws_iam_role", "actions": ["update"]}]
    p = _plan(s, org, acct, admin, actions=changes, kind="terraform", tf={"mode": "apply"})
    r = risk.assess(s, p)
    assert r["level"] == "critical" and r["destructive"]
    assert r["blast_radius"]["counts"]["replace"] == 1
    assert r["rollback"]["reversible"] is False and r["rollback"]["automatic"] is False
    assert r["scope"]["tier"] == "prod" and r["scope"]["region"] == "us-east-1"
    assert r["blast_radius"]["dependents"]["known"] is False   # no inventory: says unknown, does not guess


def test_risk_for_reversible_action_in_dev_is_low(env):
    s, org, admin, admin2, appr, member, acct = env
    _map(s, org, acct, "dev")
    p = _plan(s, org, acct, admin)
    r = risk.assess(s, p)
    assert r["level"] == "low" and r["rollback"]["reversible"] is True
    assert all(not x["safe_auto_rollback"] for x in r["rollback"]["per_action"])


def test_unclassified_account_flags_unknown_environment(env):
    s, org, admin, admin2, appr, member, acct = env
    p = _plan(s, org, acct, admin)
    r = risk.assess(s, p)
    assert any("not classified" in f["reason"] for f in r["factors"])


# ---------- executor: new action and partial failure ----------
class _FakeS3:
    def __init__(self, fail_verify=False):
        self.pab = None
        self.fail_verify = fail_verify

    def get_public_access_block(self, Bucket):
        from botocore.exceptions import ClientError
        if self.pab is None:
            raise ClientError({"Error": {"Code": "NoSuchPublicAccessBlockConfiguration"}}, "GetPublicAccessBlock")
        cfg = dict(self.pab)
        if self.fail_verify:
            cfg["BlockPublicPolicy"] = False
        return {"PublicAccessBlockConfiguration": cfg}

    def put_public_access_block(self, Bucket, PublicAccessBlockConfiguration):
        self.pab = PublicAccessBlockConfiguration


class _Sess:
    def __init__(self, c):
        self.c = c

    def client(self, *_a, **_k):
        return self.c


def _run(s, org, acct, admin, monkeypatch, fake):
    from app import actions, executor
    monkeypatch.setattr(actions, "session", lambda creds: _Sess(fake))
    p = _plan(s, org, acct, admin, actions=[{"type": "s3_block_public_access", "params": {"bucket": "my-test-bucket-1"}},
                                             {"type": "s3_block_public_access", "params": {"bucket": "my-test-bucket-2"}}])
    jid = approvals.approve(s, admin, p.id, p.plan_hash)
    j = s.get(models.Job, jid)
    j.attempts = 1
    s.commit()
    executor.run_job(jid)
    s.expire_all()
    return s.get(models.Plan, p.id), s.get(models.Job, jid)


def test_block_public_access_records_prior_state_and_verifies(env, monkeypatch):
    s, org, admin, admin2, appr, member, acct = env
    fake = _FakeS3()
    p, j = _run(s, org, acct, admin, monkeypatch, fake)
    assert p.status == "completed" and all(v["verified"] for v in j.verification)
    assert any("prior_public_access_block" in l["msg"] for l in j.log)


def test_verification_failure_is_partial_and_reports_rollback_without_running_it(env, monkeypatch):
    s, org, admin, admin2, appr, member, acct = env
    fake = _FakeS3(fail_verify=True)
    p, j = _run(s, org, acct, admin, monkeypatch, fake)
    assert p.status == "failed" and j.verification[0]["verified"] is False
    assert j.verification[1]["detail"] == "skipped"
    rb = s.query(models.Audit).filter_by(event="job.rollback_required").one()
    assert rb.detail["actions"][0]["type"] == "s3_block_public_access"
    assert "new approved plan" in rb.detail["actions"][0]["rollback"]
