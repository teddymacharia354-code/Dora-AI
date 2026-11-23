import os
os.environ.setdefault("JWT_SECRET", "x" * 40)
os.environ.setdefault("FERNET_KEY", "MDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDE=")
import pytest
from app.actions import validate_actions, any_needs_confirm, CATALOG, EXEC


def test_every_action_has_exec_and_provider():
    for k, v in CATALOG.items():
        assert v["provider"] in ("aws", "azure", "gcp") and k in EXEC
    assert {v["provider"] for v in CATALOG.values()} == {"aws", "azure", "gcp"}


def test_provider_mismatch_rejected():
    a = [{"type": "gcp_create_bucket", "params": {"bucket": "my-bkt-123", "gcp_location": "US"}}]
    assert validate_actions(a, "gcp")
    with pytest.raises(ValueError):
        validate_actions(a, "aws")


GOOD = [
    {"type": "azure_create_resource_group", "params": {"resource_group": "rg-dora-1", "az_location": "westeurope"}},
    {"type": "azure_create_storage_account", "params": {"resource_group": "rg-dora-1", "account_name": "doradata123", "az_location": "westeurope"}},
    {"type": "gcp_create_instance", "params": {"instance_name": "web-1", "zone": "europe-west1-b", "machine_type": "e2-micro"}},
]


def test_valid_new_actions():
    for a in GOOD:
        validate_actions([a], CATALOG[a["type"]]["provider"])


@pytest.mark.parametrize("bad", [
    {"type": "azure_create_storage_account", "params": {"resource_group": "rg", "account_name": "Bad_Name", "az_location": "westeurope"}},
    {"type": "gcp_create_instance", "params": {"instance_name": "Web_1", "zone": "europe-west1-b", "machine_type": "e2-micro"}},
    {"type": "gcp_create_instance", "params": {"instance_name": "web-1", "zone": "zone-x", "machine_type": "e2-micro"}},
    {"type": "gcp_create_bucket", "params": {"bucket": "ok-bucket-1", "gcp_location": "US", "acl": "public"}},
])
def test_rejects_bad_new_actions(bad):
    with pytest.raises(ValueError):
        validate_actions([bad])


def test_destructive_need_confirm():
    for t in ("azure_delete_resource_group", "azure_deallocate_vm", "gcp_delete_instance", "gcp_stop_instance"):
        assert any_needs_confirm([{"type": t}])
