"""v3 pure logic (no DB): secrets, permissions, regions, memory windows."""
import pytest
from app import memwindow, permissions, secretscan
from app.regions import normalize_region


def test_secretscan_finds_and_redacts_without_leaking():
    t = 'export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\ndb_password = "Zx9!kQ2mPw8sLd"\npassword = var.db_password\n'
    f = secretscan.scan(t)
    assert {x["kind"] for x in f} == {"AWS access key id", "hard-coded secret"}
    assert all("AKIA" not in str(x) and "Zx9" not in str(x) for x in f)
    clean, _ = secretscan.redact(t)
    assert "AKIAIOSFODNN7EXAMPLE" not in clean and "Zx9!kQ2mPw8sLd" not in clean and "var.db_password" in clean


def test_secretscan_ignores_normal_config():
    assert secretscan.scan('resource "aws_s3_bucket" "b" {\n bucket = "my-site"\n}\npassword = "changeme123"\nx = random_password.db.result') == []


def test_permissions_parse_and_fix_card():
    e = "api error AccessDenied: User: arn:aws:iam::123456789012:user/dora-bot is not authorized to perform: s3:CreateBucket on resource"
    assert permissions.looks_denied(e, "aws") and permissions.parse_denied(e, "aws") == ["s3:CreateBucket"]
    f = permissions.fix_card("aws", ["s3:CreateBucket"], principal="dora-bot")
    assert f["title"] == "Missing s3:CreateBucket" and "s3:CreateBucket" in f["policy"] and "AccessDenied" not in str(f)
    assert permissions.parse_denied("does not have authorization to perform action 'Microsoft.Storage/storageAccounts/write' over scope", "azure")
    assert permissions.parse_denied("Permission 'storage.buckets.create' denied on resource", "gcp") == ["storage.buckets.create"]


def test_regions():
    assert normalize_region("aws", "EU-West-1") == "eu-west-1"
    assert normalize_region("azure", "West Europe") == "westeurope"
    with pytest.raises(ValueError):
        normalize_region("aws", "prod")


def test_memory_windows():
    ids = list(range(1, 31))
    assert len(memwindow.fold_range(ids, 0, 10, 4)) == 20 and memwindow.fold_range(ids, 18, 10, 4) == []
    pend, rec = memwindow.context_split(ids, 20, 10)
    assert rec == ids[-10:] and pend == []
