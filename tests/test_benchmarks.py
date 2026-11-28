"""Regression tests for benchmark safety guards (no AWS credentials or OpenTofu binary are used)."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "benchmarks" / "bench_infra.py"


def run_bench(*args):
    # Real mode must only ever read explicitly configured credentials: never inherit a developer's AWS_* env.
    env = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}
    return subprocess.run([sys.executable, str(BENCH), *args], capture_output=True, text=True, cwd=ROOT,
                          env=env, timeout=300)


def test_real_mode_refuses_without_explicit_test_account_flag():
    r = run_bench("--real-aws")
    assert r.returncode != 0, r.stdout
    assert "--aws-test-account" in r.stderr, r.stderr


def test_real_mode_refuses_a_non_account_identifier():
    r = run_bench("--real-aws", "--aws-test-account", "us-east-1")
    assert r.returncode != 0
    assert "12-digit" in r.stderr, r.stderr


def test_test_account_flag_requires_real_mode():
    r = run_bench("--aws-test-account", "123456789012")
    assert r.returncode != 0
    assert "--real-aws" in r.stderr, r.stderr


def test_real_mode_refuses_without_explicit_credentials():
    r = run_bench("--real-aws", "--aws-test-account", "123456789012")
    assert r.returncode != 0
    assert "AWS_ACCESS_KEY_ID" in r.stderr, r.stderr


def test_simulated_mode_is_still_the_default():
    r = run_bench()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "simulated OpenTofu" in r.stdout, r.stdout
