"""Infrastructure pipeline benchmark.

Default (simulated, no credentials):
    python benchmarks/bench_infra.py
Runs Dora's REAL plan -> approval -> apply -> verify job pipeline, including the OpenTofu subprocess calls, artifact
persistence, approval-digest checks and stage timing instrumentation. OpenTofu is replaced by a deterministic fake
binary (init/plan/apply/show/state/output) that writes a minimal plan and state, so provider work is simulated and
nothing real is created. The code path, database writes and subprocess overhead are real.

Real AWS mode (opt-in, explicit disposable test account required):
    AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... \
        python benchmarks/bench_infra.py --real-aws --aws-test-account 123456789012 [--aws-region us-east-1]
Uses the real `tofu` binary and AWS provider to create ONE disposable S3 bucket (force_destroy = true), measures the
real init/plan/apply/verify timings, then plans and applies a destroy and removes the bucket. It refuses to run unless
--aws-test-account is a 12-digit account id, the environment credentials belong to exactly that account (checked with
STS before anything is created), and AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY are set explicitly (no profile or
instance-role fallback). Never point it at production: the account you name is the account that is modified.
"""
import argparse
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TMP = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{TMP}/infra.db"
os.environ["JWT_SECRET"] = "x" * 48
os.environ["FERNET_KEY"] = "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE="
os.environ.pop("S3_BUCKET", None)
os.environ.setdefault("TF_PLUGIN_CACHE_DIR", "")

from app import models, terraform, tfservice  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.planning import plan_digest  # noqa: E402
from app.security import encrypt_json  # noqa: E402
from app.terraform import run_tf_job  # noqa: E402

FAKE_TOFU = """#!/usr/bin/env bash
set -eu
cmd="${1:-}"
shift || true
case "$cmd" in
  init) sleep ${FAKE_INIT_SLEEP:-0.15}; exit 0 ;;
  plan)
    for a in "$@"; do if [ "$a" = "-out=tfplan" ]; then
      sleep ${FAKE_PLAN_SLEEP:-0.35}
      echo '{"format_version":"1.2","resource_changes":[{"address":"aws_s3_bucket.bench","mode":"managed","type":"aws_s3_bucket","name":"bench","provider_name":"registry.terraform.io/hashicorp/aws","change":{"actions":["create"],"after":{"bucket":"dora-bench"}}}],"planned_values":{"root_module":{"resources":[]}}}' > tfplan
      exit 2
    fi; done
    sleep ${FAKE_VERIFY_SLEEP:-0.2}; exit 0 ;;
  show)
    if [ "${3:-}" = "tfplan" ]; then
      echo '{"format_version":"1.2","resource_changes":[{"address":"aws_s3_bucket.bench","mode":"managed","type":"aws_s3_bucket","name":"bench","change":{"actions":["create"],"after":{"bucket":"dora-bench"}}}]}'
    else
      echo '{"serial":1,"values":{"root_module":{"resources":[{"mode":"managed","type":"aws_s3_bucket","name":"bench","values":{"id":"dora-bench","arn":"arn:aws:s3:::dora-bench","bucket":"dora-bench"}}]}}}'
    fi
    exit 0 ;;
  apply)
    sleep ${FAKE_APPLY_SLEEP:-0.5}
    echo '{"version":4,"terraform_version":"1.9.0","serial":1,"lineage":"bench","outputs":{},"resources":[{"mode":"managed","type":"aws_s3_bucket","name":"bench","provider":"provider[\\"registry.terraform.io/hashicorp/aws\\"]","instances":[{"schema_version":0,"attributes":{"id":"dora-bench","arn":"arn:aws:s3:::dora-bench","bucket":"dora-bench"}}]}]}' > terraform.tfstate
    exit 0 ;;
  state) echo "aws_s3_bucket.bench"; exit 0 ;;
  output) echo '{"bucket":{"value":"dora-bench","type":"string","sensitive":false}}'; exit 0 ;;
  *) exit 0 ;;
esac
"""

HCL = """terraform {
  required_providers {
    aws = { source = "hashicorp/aws" }
  }
}

variable "dora_region" { type = string }

provider "aws" { region = var.dora_region }

resource "aws_s3_bucket" "bench" {
  bucket = "dora-bench"
}
"""

REAL_HCL = """terraform {
  required_providers {
    aws = { source = "hashicorp/aws" }
  }
}

variable "dora_region" { type = string }

provider "aws" { region = var.dora_region }

# One cheap, disposable resource. force_destroy lets the destroy plan remove it even if an object appears in it.
resource "aws_s3_bucket" "bench" {
  bucket        = "{bucket}"
  force_destroy = true
}
"""

ACCOUNT_RE = re.compile(r"^\d{12}$")
PROVIDERS = ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")


def _refuse(message):
    print(f"refusing to run: {message}", file=sys.stderr)
    raise SystemExit(2)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Dora infrastructure pipeline benchmark (simulated by default).")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--simulated", action="store_true", help="use the local fake OpenTofu binary (default)")
    mode.add_argument("--real-aws", action="store_true",
                      help="opt in to real OpenTofu init/plan/apply against a disposable AWS test account")
    p.add_argument("--aws-test-account", metavar="ACCOUNT_ID",
                   help="12-digit id of the disposable AWS test account these credentials belong to "
                        "(required with --real-aws)")
    p.add_argument("--aws-region", default=os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION") or "us-east-1",
                   help="region for the benchmark bucket (default: AWS_REGION or us-east-1)")
    return p.parse_args(argv)


# ---------- real AWS mode guards ----------
def real_aws_config(args):
    """Validate the opt-in flags and return (creds, account_id, region), or refuse to run.

    Called before any app or AWS work so a missing test-account flag can never create anything.
    """
    if args.aws_test_account and not args.real_aws:
        _refuse("--aws-test-account is only used with --real-aws; pass --real-aws to opt in")
    if not args.real_aws:
        _refuse("--real-aws was not requested")
    if not args.aws_test_account:
        _refuse("--real-aws requires --aws-test-account <12-digit id> naming the disposable test account to modify")
    if not ACCOUNT_RE.match(args.aws_test_account):
        _refuse(f"--aws-test-account must be a 12-digit AWS account id, not {args.aws_test_account!r}")
    region = (args.aws_region or "").strip()
    if not region:
        _refuse("--aws-region is empty")
    missing = [name for name in PROVIDERS if not os.getenv(name)]
    if missing:
        _refuse("real mode needs explicit credentials: set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY (and "
                "AWS_SESSION_TOKEN for temporary credentials) in the environment; profiles and instance roles are "
                "deliberately not used")
    creds = {"access_key_id": os.environ["AWS_ACCESS_KEY_ID"],
             "secret_access_key": os.environ["AWS_SECRET_ACCESS_KEY"],
             "region": region}
    if os.getenv("AWS_SESSION_TOKEN"):
        creds["session_token"] = os.environ["AWS_SESSION_TOKEN"]
    return creds, args.aws_test_account, region


def _boto_kw(creds, region):
    kw = {"aws_access_key_id": creds["access_key_id"], "aws_secret_access_key": creds["secret_access_key"],
          "region_name": region}
    if creds.get("session_token"):
        kw["aws_session_token"] = creds["session_token"]
    return kw


def assert_test_account(creds, account_id, region):
    """Confirm the credentials really belong to the declared test account, before creating anything."""
    try:
        import boto3
    except ImportError:
        _refuse("boto3 is required to verify the AWS identity; install the project requirements")
    try:
        ident = boto3.client("sts", **_boto_kw(creds, region)).get_caller_identity()
    except Exception as e:
        _refuse(f"could not verify the AWS identity ({type(e).__name__}); check the credentials and network")
    actual = str(ident.get("Account") or "")
    if actual != account_id:
        _refuse(f"these credentials belong to account {actual or 'unknown'}, not the declared test account "
                f"{account_id}; refusing to modify an account that was not named")
    print(f"verified AWS identity {ident.get('Arn', 'unknown')} in disposable test account {account_id}")


def _check_tofu():
    binary = shutil.which(os.getenv("TERRAFORM_BIN", "tofu"))
    if not binary:
        _refuse("OpenTofu is not installed: install `tofu` or set TERRAFORM_BIN to its path")
    try:
        r = subprocess.run([binary, "version"], capture_output=True, text=True, timeout=60)
        first = (r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr).strip() else binary
    except Exception as e:
        _refuse(f"could not run {binary} version ({type(e).__name__})")
    print(f"using {binary}: {first}")
    return binary


# ---------- pipeline helpers ----------
def _tofu_binary():
    p = Path(TMP, "tofu")
    p.write_text(FAKE_TOFU)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


def _seed(creds=None, account_id="111111111111", region="us-east-1"):
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    real = creds is not None
    with SessionLocal() as s:
        org = models.Org(name="Bench", is_personal=True)
        s.add(org)
        s.flush()
        u = models.User(email="bench@example.com", password_hash="x", org_id=org.id, role="admin",
                        email_verified=True, personal_org_id=org.id)
        s.add(u)
        s.flush()
        org.owner_user_id = u.id
        acct = models.CloudAccount(
            org_id=org.id, provider="aws", name="Bench AWS test account" if real else "Bench AWS", region=region,
            provider_account_id=account_id, status="active", shared=True, connection_state="connected",
            owner_user_id=None,
            creds_enc=encrypt_json(creds or {"access_key_id": "AKIAFAKE", "secret_access_key": "fake",
                                              "region": region}))
        s.add(acct)
        s.flush()
        s.commit()
        return u.id, org.id, acct.id


def _run_plan(user_id, acct_id, ws_name, region, files):
    t0 = time.monotonic()
    with SessionLocal() as s:
        u = s.get(models.User, user_id)
        acct = s.get(models.CloudAccount, acct_id)
        plan = tfservice.propose_bound(s, u, None, {"account": acct, "region": region}, ws_name, files,
                                       None, "apply", "Bench bucket", "A disposable benchmark bucket")
        plan_id, job_id = plan.id, s.query(models.Job).filter_by(plan_id=plan.id).one().id
    queued_ms = (time.monotonic() - t0) * 1000
    t1 = time.monotonic()
    run_tf_job(job_id, threading.Event())
    job_ms = (time.monotonic() - t1) * 1000
    with SessionLocal() as s:
        p = s.get(models.Plan, plan_id)
        result = {"queued_ms": round(queued_ms, 1), "plan_job_ms": round(job_ms, 1),
                  "status": p.status, "timings": (p.tf or {}).get("timings"), "plan_id": plan_id}
        assert p.status == "proposed", f"plan failed: {p.status} {(s.query(models.Job).filter_by(plan_id=plan_id).one().log or [])[-5:]}"
        return result, plan_id


def _run_apply(user_id, plan_id):
    t0 = time.monotonic()
    with SessionLocal() as s:
        p = s.get(models.Plan, plan_id)
        p.status, p.approved_by, p.approved_at = "approved", user_id, models.now()
        p.approved_hash = plan_digest(p)
        job = models.Job(plan_id=p.id, phase="tf_apply", status="queued", log=[], verification=[])
        s.add(job)
        s.commit()
        job_id = job.id
    t1 = time.monotonic()
    run_tf_job(job_id, threading.Event())
    apply_ms = (time.monotonic() - t1) * 1000
    with SessionLocal() as s:
        p = s.get(models.Plan, plan_id)
        job = s.get(models.Job, job_id)
        return {"approve_api_ms": round((t1 - t0) * 1000, 1), "apply_job_ms": round(apply_ms, 1),
                "status": p.status, "verified": (job.verification or [{}])[0].get("verified"),
                "timings": (p.tf or {}).get("timings"), "job_status": job.status}


def _destroy(user_id, acct_id, ws_name, region):
    """Plan -> approve -> apply a destroy of the benchmark workspace (the real cleanup path)."""
    with SessionLocal() as s:
        u = s.get(models.User, user_id)
        acct = s.get(models.CloudAccount, acct_id)
        plan = tfservice.propose_bound(s, u, None, {"account": acct, "region": region}, ws_name, {}, None, "destroy",
                                       "destroy benchmark workspace", "Remove the disposable benchmark bucket")
        plan_id, job_id = plan.id, s.query(models.Job).filter_by(plan_id=plan.id).one().id
    run_tf_job(job_id, threading.Event())
    with SessionLocal() as s:
        p = s.get(models.Plan, plan_id)
        if p.status != "proposed":
            return {"status": p.status, "verified": False, "plan_id": plan_id,
                    "timings": (p.tf or {}).get("timings")}
    return {**_run_apply(user_id, plan_id), "plan_id": plan_id}


def _delete_bucket_direct(creds, region, bucket):
    """Last resort if the destroy pipeline fails: empty and delete the one benchmark bucket via the API."""
    try:
        import boto3
        from botocore.exceptions import ClientError
        s3 = boto3.client("s3", **_boto_kw(creds, region))
        try:
            pages = s3.get_paginator("list_object_versions").paginate(Bucket=bucket)
            for page in pages:
                objs = [{"Key": o["Key"], "VersionId": o["VersionId"]}
                        for o in (page.get("Versions") or []) + (page.get("DeleteMarkers") or [])]
                if objs:
                    s3.delete_objects(Bucket=bucket, Delete={"Objects": objs[:1000]})
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") not in ("NoSuchBucket", "404"):
                raise
        try:
            s3.delete_bucket(Bucket=bucket)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") not in ("NoSuchBucket", "404"):
                raise
        return True
    except Exception as e:
        print(f"WARNING: could not remove s3://{bucket} ({type(e).__name__}); remove it manually", file=sys.stderr)
        return False


# ---------- modes ----------
def run_simulated():
    terraform.TF_BIN = _tofu_binary()  # the module reads TERRAFORM_BIN once, at import
    user_id, org_id, acct_id = _seed()
    print("simulated OpenTofu: init=150ms plan=350ms apply=500ms verify=200ms\n")

    plan, plan_id = _run_plan(user_id, acct_id, "bench-one", "us-east-1", {"main.tf": HCL})
    print("1. request -> plan (1 bucket)")
    print(json.dumps(plan, indent=2))
    assert plan["timings"] and {"init", "plan", "plan_save"} <= set(plan["timings"]), plan["timings"]

    applied = _run_apply(user_id, plan_id)
    print("\n2. approval -> apply -> verify")
    print(json.dumps(applied, indent=2))
    assert applied["status"] == "completed" and applied["verified"] is True, applied
    timings = applied["timings"] or {}
    assert {"init_apply", "apply", "verify", "approval_wait"} <= set(timings), timings

    total = (plan["queued_ms"] + plan["plan_job_ms"] + applied["approve_api_ms"] + applied["apply_job_ms"])
    print(f"\nTotal measured (excluding human approval): {total:.0f} ms")
    print("OpenTofu work is simulated by a local fake binary; the pipeline, database and subprocess overhead are real.")


def run_real_aws(args):
    creds, account_id, region = real_aws_config(args)
    assert_test_account(creds, account_id, region)  # before any resource exists
    terraform.TF_BIN = _check_tofu()

    suffix = str(int(time.time()))
    bucket = f"dora-bench-{account_id}-{suffix}"
    ws_name = f"dora-bench-{suffix}"
    print(f"\nREAL AWS MODE: account {account_id}, region {region}, bucket s3://{bucket}")
    print("This creates one disposable S3 bucket and destroys it at the end; it is not a production run.\n")

    user_id, _, acct_id = _seed(creds, account_id, region)
    plan = applied = destroyed = None
    failures = []
    try:
        plan, plan_id = _run_plan(user_id, acct_id, ws_name, region,
                                 {"main.tf": REAL_HCL.format(bucket=bucket)})
        print("1. real tofu init -> plan (1 bucket)")
        print(json.dumps(plan, indent=2))
        timings = plan["timings"] or {}
        assert {"init", "plan", "plan_save"} <= set(timings), timings

        applied = _run_apply(user_id, plan_id)
        print("\n2. real approval -> apply -> verify")
        print(json.dumps(applied, indent=2))
        if applied["status"] != "completed" or applied["verified"] is not True:
            failures.append(f"apply did not complete and verify: {applied['status']} verified={applied['verified']}")
    finally:
        # Cleanup always runs, even if the measured phases failed: the account is a test account we must leave clean.
        try:
            destroyed = _destroy(user_id, acct_id, ws_name, region)
            print("\n3. cleanup: destroy plan -> apply -> verify")
            print(json.dumps(destroyed, indent=2))
        except Exception as e:
            print(f"\ncleanup through Dora failed: {type(e).__name__}: {e}", file=sys.stderr)
        if not (destroyed and destroyed.get("status") == "completed" and destroyed.get("verified") is True):
            print("falling back to a direct bucket deletion", file=sys.stderr)
            _delete_bucket_direct(creds, region, bucket)

    if failures:
        print("\nFAILED: " + "; ".join(failures), file=sys.stderr)
        raise SystemExit(1)
    total = (plan["queued_ms"] + plan["plan_job_ms"] + applied["approve_api_ms"] + applied["apply_job_ms"])
    print(f"\nTotal measured (excluding human approval): {total:.0f} ms")
    print("These are real OpenTofu init/plan/apply/verify timings against the disposable AWS test account; "
          "provider-side latency and AWS API response times vary between runs.")


def main(argv=None):
    args = parse_args(argv)
    if args.aws_test_account and not args.real_aws:
        _refuse("--aws-test-account is only used with --real-aws; pass --real-aws to opt in")
    if args.real_aws:
        run_real_aws(args)
    else:
        run_simulated()


if __name__ == "__main__":
    main()
