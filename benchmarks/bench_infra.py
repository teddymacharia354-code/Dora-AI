"""Infrastructure pipeline benchmark (run: python benchmarks/bench_infra.py).

Exercises Dora's REAL plan -> approval -> apply -> verify job pipeline, including the OpenTofu subprocess calls,
artifact persistence, approval-digest checks and stage timing instrumentation.

OpenTofu is replaced by a deterministic fake binary (init/plan/apply/show/state/output) that writes a minimal plan
and state, because this environment has no cloud credentials and must never touch real infrastructure. The code
path, database writes and subprocess overhead are real; the provider work is simulated. The script exits non-zero if
the pipeline itself fails.
"""
import json
import os
import stat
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


def _tofu_binary():
    p = Path(TMP, "tofu")
    p.write_text(FAKE_TOFU)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


def _seed():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as s:
        org = models.Org(name="Bench", is_personal=True)
        s.add(org)
        s.flush()
        u = models.User(email="bench@example.com", password_hash="x", org_id=org.id, role="admin",
                        email_verified=True, personal_org_id=org.id)
        s.add(u)
        s.flush()
        org.owner_user_id = u.id
        acct = models.CloudAccount(org_id=org.id, provider="aws", name="Bench AWS", region="us-east-1",
                                   provider_account_id="111111111111", status="active", shared=True,
                                   connection_state="connected", owner_user_id=None,
                                   creds_enc=encrypt_json({"access_key_id": "AKIAFAKE", "secret_access_key": "fake",
                                                           "region": "us-east-1"}))
        s.add(acct)
        s.flush()
        s.commit()
        return u.id, org.id, acct.id


def _run_plan(user_id, acct_id, org_id, label):
    t0 = time.monotonic()
    with SessionLocal() as s:
        u = s.get(models.User, user_id)
        acct = s.get(models.CloudAccount, acct_id)
        plan = tfservice.propose_bound(s, u, None, {"account": acct, "region": "us-east-1"}, "bench-" + label,
                                       {"main.tf": HCL}, None, "apply", "Bench bucket", "A disposable bucket")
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


def main():
    terraform.TF_BIN = _tofu_binary()  # the module reads TERRAFORM_BIN once, at import
    user_id, org_id, acct_id = _seed()
    print("simulated OpenTofu: init=150ms plan=350ms apply=500ms verify=200ms\n")

    plan, plan_id = _run_plan(user_id, acct_id, org_id, "one")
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


if __name__ == "__main__":
    main()
