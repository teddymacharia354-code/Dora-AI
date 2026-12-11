from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import models, operations_api


def test_jobs_and_automation_runs_keep_distinct_records():
    engine = create_engine("sqlite://")
    models.Base.metadata.create_all(engine)
    with Session(engine) as db:
        org = models.Org(name="Engineering", is_personal=False)
        db.add(org)
        db.flush()
        user = models.User(org_id=org.id, email="owner@example.invalid", password_hash="test", role="admin")
        account = models.CloudAccount(org_id=org.id, name="Account", provider="aws", region="us-east-1")
        db.add_all([user, account])
        db.flush()
        plan = models.Plan(org_id=org.id, account_id=account.id, created_by=user.id, title="OpenTofu plan",
                           actions=[], plan_hash="synthetic")
        automation = models.Automation(org_id=org.id, account_id=account.id, name="Inventory automation")
        db.add_all([plan, automation])
        db.flush()
        db.add_all([models.Job(plan_id=plan.id, status="completed"),
                    models.AutomationRun(org_id=org.id, account_id=account.id, automation_id=automation.id,
                                         status="failed")])
        db.flush()
        all_runs = operations_api.executions(None, "all", "", 1, user, db)
        assert {row["kind"] for row in all_runs["items"]} == {"job", "automation"}
        failed = operations_api.executions(None, "automation", "failed", 1, user, db)
        assert [row["parent_id"] for row in failed["items"]] == [automation.id]
