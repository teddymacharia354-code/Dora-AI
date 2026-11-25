"""DEMO DATA. Synthetic estate for reviewing the operator UI without a cloud account.

Enabled only when DORA_DEMO_DATA=true. It creates a cloud account with status "demo" (no credentials; bindings only
use status "active", so nothing can ever be planned or executed against it), fixture inventory, cost records and
alerts. Every row has source "fixture" and the UI shows a DEMO DATA banner. All identifiers are fake.
"""
import csv
import io
from datetime import timedelta
from . import findings, incidents, inventory, models

AWS = {
    "s3": {"buckets": [
        {"bucket": "acme-demo-logs", "public_access_block": "all_blocked", "encryption": "enabled"},
        {"bucket": "acme-demo-public-assets", "public_access_block": "NOT_CONFIGURED", "encryption": "enabled"},
        {"bucket": "acme-demo-exports", "public_access_block": {"BlockPublicAcls": True, "IgnorePublicAcls": True,
                                                               "BlockPublicPolicy": False,
                                                               "RestrictPublicBuckets": False},
         "encryption": "NOT_CONFIGURED"}]},
    "ec2": {"instances": [
        {"id": "i-0demo00000000001", "type": "t3.medium", "state": "running", "public_ip": "198.51.100.10",
         "name": "web-1", "managed_by_dora": False},
        {"id": "i-0demo00000000002", "type": "m5.xlarge", "state": "stopped", "public_ip": None,
         "name": "old-batch", "managed_by_dora": False},
        {"id": "i-0demo00000000003", "type": "t3.small", "state": "running", "public_ip": None,
         "name": "api-1", "managed_by_dora": True}]},
    "security_groups": {"world_open_ingress_rules": [
        {"group": "sg-0demo0000000001", "name": "web", "protocol": "tcp", "from": 443, "to": 443},
        {"group": "sg-0demo0000000002", "name": "legacy-admin", "protocol": "tcp", "from": 22, "to": 22},
        {"group": "sg-0demo0000000003", "name": "db-temp", "protocol": "tcp", "from": 5432, "to": 5432}]},
}


def _costs_csv(end) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["ChargePeriodStart", "ServiceName", "ResourceId", "BilledCost", "BillingCurrency", "Tags"])
    for i in range(30):
        d = (end - timedelta(days=29 - i)).isoformat()
        w.writerow([d, "Amazon EC2", "i-0demo00000000001", "2.40", "USD", "team=web;env=prod"])
        w.writerow([d, "Amazon EC2", "i-0demo00000000002", "0.80", "USD", ""])  # stopped: EBS only
        w.writerow([d, "Amazon EC2", "i-0demo00000000003", "0.50", "USD", "team=api;env=prod"])
        w.writerow([d, "Amazon S3", "arn:aws:s3:::acme-demo-logs", "0.30", "USD", "team=platform"])
        w.writerow([d, "Amazon RDS", "db-demo-unknown", "4.10" if i < 29 else "19.50", "USD", ""])
    return buf.getvalue()


def load(db, user) -> dict:
    acct = db.query(models.CloudAccount).filter_by(org_id=user.org_id, status="demo").first()
    if not acct:
        acct = models.CloudAccount(org_id=user.org_id, provider="aws", name="DEMO DATA (fixture)", region="us-east-1",
                                   provider_account_id="000000000000", creds_enc=None, status="demo",
                                   owner_user_id=user.id, shared=True)
        db.add(acct)
        db.commit()
    run = inventory.discover(db, acct, fetch=lambda what: AWS[what], source="fixture")
    from . import costs
    c = costs.import_records(db, user, acct, _costs_csv(models.now().date()), source="fixture")
    f = findings.evaluate(db, user.org_id, acct.id)
    inc = incidents.ingest(db, user.org_id, "generic", {"title": "High CPU on web-1", "severity": "warning",
                                                        "resource": "i-0demo00000000001", "id": "demo-1"})
    models.audit(db, user.org_id, user.id, "demo.loaded", account_id=acct.id)
    db.commit()
    return {"account_id": acct.id, "discovery": run.status, "costs": c, "findings": f, "incidents": inc}
