"""Allowlisted, executable AWS actions. The agent can only PROPOSE these; the executor runs
them only after a human approves the exact plan. Each action has execute() and verify()."""
import re
from botocore.exceptions import ClientError
from .aws import session
from .config import settings

BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
INSTANCE_RE = re.compile(r"^i-[0-9a-f]{8,17}$")
AMI_RE = re.compile(r"^ami-[0-9a-f]{8,17}$")
TYPE_RE = re.compile(r"^[a-z0-9]+\.[a-z0-9]+$")
NAME_RE = re.compile(r"^[A-Za-z0-9 _.:/=+@-]{1,100}$")
REGION_RE = re.compile(r"^[a-z]{2}-[a-z]+-\d$")

CATALOG = {
    "s3_create_bucket": {
        "required": {"bucket"}, "optional": {"region"}, "needs_confirm": False,
        "desc": "Create a PRIVATE S3 bucket (public access blocked, AES256 encryption, versioning on).",
    },
    "ec2_launch_instance": {
        "required": {"ami_id", "instance_type", "name"}, "optional": set(), "needs_confirm": False,
        "desc": "Launch one EC2 instance in the account's default VPC/security group (IMDSv2 required, tagged ManagedBy=Dora). Incurs cost.",
    },
    "ec2_stop_instance": {
        "required": {"instance_id"}, "optional": set(), "needs_confirm": True,
        "desc": "Stop an EC2 instance (service interruption).",
    },
    "ec2_terminate_instance": {
        "required": {"instance_id"}, "optional": set(), "needs_confirm": True,
        "desc": "PERMANENTLY terminate an EC2 instance (data loss). Only instances tagged ManagedBy=Dora unless server allows otherwise.",
    },
    # Operator v1 remediation for finding AWS-S3-NO-PUBLIC-ACCESS-BLOCK. Records the prior configuration so the change
    # can be reverted by a NEW approved plan. Requires real-cloud validation (tested with a fake S3 client only).
    "s3_block_public_access": {
        "required": {"bucket"}, "optional": set(), "needs_confirm": False,
        "desc": "Turn on all four S3 Block Public Access settings for one existing bucket. May break anything that "
                "relies on public reads of that bucket.",
    },
}

# Rollback metadata shown at approval time. reversible = a later approved plan can restore the prior state.
# safe_auto_rollback is False for every action in v1: Dora never reverts anything without a new human approval.
ROLLBACK = {
    "s3_create_bucket": {"reversible": True, "strategy": "Delete the bucket if it is still empty.",
                         "data_loss_risk": "none while empty"},
    "ec2_launch_instance": {"reversible": True, "strategy": "Terminate the launched instance (tagged ManagedBy=Dora).",
                            "data_loss_risk": "instance-local data"},
    "ec2_stop_instance": {"reversible": True, "strategy": "Start the instance again. Public IP may change; instance "
                          "store data is lost on stop.", "data_loss_risk": "instance store volumes"},
    "ec2_terminate_instance": {"reversible": False, "strategy": "None. Restore only from your own backups/AMIs.",
                               "data_loss_risk": "permanent"},
    "s3_block_public_access": {"reversible": True, "strategy": "Re-apply the previous Block Public Access settings "
                               "recorded in the job result, through a new approved plan.", "data_loss_risk": "none"},
}
for _k in ROLLBACK:
    ROLLBACK[_k]["safe_auto_rollback"] = False


for _v in CATALOG.values():
    _v["provider"] = "aws"

CHECKS = {
    "bucket": BUCKET_RE, "instance_id": INSTANCE_RE, "ami_id": AMI_RE, "instance_type": TYPE_RE,
    "name": NAME_RE, "region": REGION_RE,
    "resource_group": re.compile(r"^[A-Za-z0-9_().-]{1,89}[A-Za-z0-9_()-]$"),
    "account_name": re.compile(r"^[a-z0-9]{3,24}$"),
    "az_location": re.compile(r"^[a-z0-9]{3,30}$"),
    "vm_name": re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}[A-Za-z0-9_]$"),
    "gcp_location": re.compile(r"^[A-Za-z]+(-[a-z]+[0-9])?$"),
    "zone": re.compile(r"^[a-z]+-[a-z]+[0-9]-[a-z]$"),
    "machine_type": re.compile(r"^[a-z0-9-]{2,40}$"),
    "instance_name": re.compile(r"^[a-z]([-a-z0-9]{0,61}[a-z0-9])?$"),
}


def validate_actions(actions, provider: str | None = None) -> list[dict]:
    if not isinstance(actions, list) or not 1 <= len(actions) <= 20:
        raise ValueError("actions must be a list of 1-20 items")
    out = []
    for a in actions:
        t = a.get("type") if isinstance(a, dict) else None
        spec = CATALOG.get(t)
        if not spec:
            raise ValueError(f"unsupported action type: {t!r}. Supported: {sorted(CATALOG)}")
        if provider and spec["provider"] != provider:
            raise ValueError(f"{t} is a {spec['provider']} action but the account is {provider}")
        p = a.get("params") or {}
        if not isinstance(p, dict):
            raise ValueError("params must be an object")
        missing = spec["required"] - p.keys()
        extra = p.keys() - spec["required"] - spec["optional"]
        if missing:
            raise ValueError(f"{t}: missing params {sorted(missing)}")
        if extra:
            raise ValueError(f"{t}: unknown params {sorted(extra)}")
        checks = CHECKS
        for k, v in p.items():
            if not isinstance(v, str) or not checks[k].match(v):
                raise ValueError(f"{t}: invalid value for {k}")
        out.append({"type": t, "params": dict(sorted(p.items()))})
    return out


def any_needs_confirm(actions) -> bool:
    return any(CATALOG[a["type"]]["needs_confirm"] for a in actions)


# ---------- execution ----------
def _s3_create(sess, region, p, ctx):
    region = p.get("region") or region
    c = sess.client("s3", region_name=region)
    note = "created"
    try:
        kw = {"Bucket": p["bucket"]}
        if region != "us-east-1":
            kw["CreateBucketConfiguration"] = {"LocationConstraint": region}
        c.create_bucket(**kw)
    except ClientError as e:
        if e.response["Error"]["Code"] == "BucketAlreadyOwnedByYou":
            note = "already existed (owned by you); settings re-applied"
        else:
            raise
    c.put_public_access_block(Bucket=p["bucket"], PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True,
        "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    c.put_bucket_encryption(Bucket=p["bucket"], ServerSideEncryptionConfiguration={
        "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]})
    c.put_bucket_versioning(Bucket=p["bucket"], VersioningConfiguration={"Status": "Enabled"})
    return {"bucket": p["bucket"], "region": region, "note": note}


def _s3_verify(sess, region, p, res):
    c = sess.client("s3", region_name=res["region"])
    c.head_bucket(Bucket=p["bucket"])
    cfg = c.get_public_access_block(Bucket=p["bucket"])["PublicAccessBlockConfiguration"]
    if not all(cfg.values()):
        return False, f"public access block incomplete: {cfg}"
    rules = c.get_bucket_encryption(Bucket=p["bucket"])["ServerSideEncryptionConfiguration"]["Rules"]
    if not rules:
        return False, "encryption not enabled"
    if c.get_bucket_versioning(Bucket=p["bucket"]).get("Status") != "Enabled":
        return False, "versioning not enabled"
    return True, "bucket exists, private, encrypted, versioned"


def _ec2_launch(sess, region, p, ctx):
    c = sess.client("ec2", region_name=region)
    r = c.run_instances(
        ImageId=p["ami_id"], InstanceType=p["instance_type"], MinCount=1, MaxCount=1,
        ClientToken=f"dora-{ctx['plan_id']}-{ctx['index']}",  # idempotent on retry
        MetadataOptions={"HttpTokens": "required"},
        TagSpecifications=[{"ResourceType": "instance", "Tags": [
            {"Key": "Name", "Value": p["name"]}, {"Key": "ManagedBy", "Value": "Dora"}]}])
    return {"instance_id": r["Instances"][0]["InstanceId"], "region": region}


def _wait(c, waiter, iid, attempts=40):
    c.get_waiter(waiter).wait(InstanceIds=[iid], WaiterConfig={"Delay": 5, "MaxAttempts": attempts})


def _ec2_launch_verify(sess, region, p, res):
    c = sess.client("ec2", region_name=res["region"])
    _wait(c, "instance_running", res["instance_id"])
    i = c.describe_instances(InstanceIds=[res["instance_id"]])["Reservations"][0]["Instances"][0]
    if i["State"]["Name"] != "running":
        return False, f"state is {i['State']['Name']}"
    if i.get("MetadataOptions", {}).get("HttpTokens") != "required":
        return False, "IMDSv2 not enforced"
    return True, f"{res['instance_id']} running, IMDSv2 enforced"


def _managed(c, iid):
    i = c.describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]
    return any(t["Key"] == "ManagedBy" and t["Value"] == "Dora" for t in i.get("Tags", []))


def _ec2_stop(sess, region, p, ctx):
    c = sess.client("ec2", region_name=region)
    c.stop_instances(InstanceIds=[p["instance_id"]])
    return {"instance_id": p["instance_id"], "region": region}


def _ec2_stop_verify(sess, region, p, res):
    c = sess.client("ec2", region_name=res["region"])
    _wait(c, "instance_stopped", p["instance_id"])
    return True, "instance stopped"


def _ec2_term(sess, region, p, ctx):
    c = sess.client("ec2", region_name=region)
    if not settings.allow_terminate_unmanaged and not _managed(c, p["instance_id"]):
        raise PermissionError("refusing: instance is not tagged ManagedBy=Dora")
    c.terminate_instances(InstanceIds=[p["instance_id"]])
    return {"instance_id": p["instance_id"], "region": region}


def _ec2_term_verify(sess, region, p, res):
    c = sess.client("ec2", region_name=res["region"])
    _wait(c, "instance_terminated", p["instance_id"], attempts=60)
    return True, "instance terminated"


def _s3_block_public(sess, region, p, ctx):
    c = sess.client("s3", region_name=region)
    try:
        prior = c.get_public_access_block(Bucket=p["bucket"])["PublicAccessBlockConfiguration"]
    except ClientError as e:
        if e.response["Error"]["Code"] != "NoSuchPublicAccessBlockConfiguration":
            raise
        prior = None  # nothing configured before
    c.put_public_access_block(Bucket=p["bucket"], PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})
    return {"bucket": p["bucket"], "region": region, "prior_public_access_block": prior}


def _s3_block_public_verify(sess, region, p, res):
    c = sess.client("s3", region_name=res["region"])
    cfg = c.get_public_access_block(Bucket=p["bucket"])["PublicAccessBlockConfiguration"]
    keys = ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")
    if not all(cfg.get(k) for k in keys):
        return False, f"public access block incomplete after change: {cfg}"
    return True, "all four Block Public Access settings are on (read back from S3)"


EXEC = {
    "s3_create_bucket": (_s3_create, _s3_verify),
    "s3_block_public_access": (_s3_block_public, _s3_block_public_verify),
    "ec2_launch_instance": (_ec2_launch, _ec2_launch_verify),
    "ec2_stop_instance": (_ec2_stop, _ec2_stop_verify),
    "ec2_terminate_instance": (_ec2_term, _ec2_term_verify),
}


def _wrap(fn):
    return lambda creds, p, ctx: fn(session(creds), creds.get("region", "us-east-1"), p, ctx)


EXEC = {k: (_wrap(f), _wrap(v)) for k, (f, v) in EXEC.items()}  # AWS: adapt to (creds, params, x)

from . import azure_cloud, gcp_cloud  # noqa: E402

for _mod, _prov in ((azure_cloud, "azure"), (gcp_cloud, "gcp")):
    for _k, _v in _mod.CATALOG.items():
        CATALOG[_k] = {**_v, "provider": _prov}
    EXEC.update(_mod.EXEC)


def run_action(creds, action, ctx):
    return EXEC[action["type"]][0](creds, action["params"], ctx)


def verify_action(creds, action, result):
    return EXEC[action["type"]][1](creds, action["params"], result)
