import os
os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
import pytest
from app.actions import validate_actions, any_needs_confirm
from app.planning import compute_hash


def test_valid_bucket():
    a = validate_actions([{"type": "s3_create_bucket", "params": {"bucket": "my-test-bucket-123"}}])
    assert a[0]["type"] == "s3_create_bucket"


@pytest.mark.parametrize("bad", [
    {"type": "iam_attach_admin", "params": {}},
    {"type": "s3_create_bucket", "params": {"bucket": "UPPER_bad"}},
    {"type": "s3_create_bucket", "params": {"bucket": "ok-bucket-1", "acl": "public-read"}},
    {"type": "ec2_stop_instance", "params": {}},
])
def test_rejects_bad(bad):
    with pytest.raises(ValueError):
        validate_actions([bad])


def test_hash_changes_with_actions_or_account():
    a = [{"type": "ec2_stop_instance", "params": {"instance_id": "i-0123456789abcdef0"}}]
    b = [{"type": "ec2_terminate_instance", "params": {"instance_id": "i-0123456789abcdef0"}}]
    assert compute_hash(1, a) != compute_hash(1, b)
    assert compute_hash(1, a) != compute_hash(2, a)
    assert compute_hash(1, a) == compute_hash(1, a)


def test_confirm_flag():
    assert any_needs_confirm([{"type": "ec2_terminate_instance", "params": {}}])
    assert not any_needs_confirm([{"type": "s3_create_bucket", "params": {}}])
