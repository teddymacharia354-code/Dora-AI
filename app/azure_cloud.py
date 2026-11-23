"""Azure provider: service-principal auth, read-only inspection, allowlisted actions.
Creds: {tenant_id, client_id, client_secret, subscription_id}. SDK imports are lazy."""
import time
from .config import settings

CATALOG = {
    "azure_create_resource_group": {
        "required": {"resource_group", "az_location"}, "optional": set(), "needs_confirm": False,
        "desc": "Create a NEW resource group tagged ManagedBy=Dora (refuses to adopt an existing one)."},
    "azure_create_storage_account": {
        "required": {"resource_group", "account_name", "az_location"}, "optional": set(), "needs_confirm": False,
        "desc": "Create a secure StorageV2 account (Standard_LRS, public blob access off, HTTPS only, TLS1.2) in an existing resource group. Incurs small cost."},
    "azure_deallocate_vm": {
        "required": {"resource_group", "vm_name"}, "optional": set(), "needs_confirm": True,
        "desc": "Stop and deallocate a VM (service interruption)."},
    "azure_delete_resource_group": {
        "required": {"resource_group"}, "optional": set(), "needs_confirm": True,
        "desc": "PERMANENTLY delete a resource group and EVERYTHING in it. Only groups tagged ManagedBy=Dora."},
}


def _cred(c):
    from azure.identity import ClientSecretCredential
    return ClientSecretCredential(c["tenant_id"], c["client_id"], c["client_secret"])


def _rm(c):
    from azure.mgmt.resource import ResourceManagementClient
    return ResourceManagementClient(_cred(c), c["subscription_id"])


def _st(c):
    from azure.mgmt.storage import StorageManagementClient
    return StorageManagementClient(_cred(c), c["subscription_id"])


def _cm(c):
    from azure.mgmt.compute import ComputeManagementClient
    return ComputeManagementClient(_cred(c), c["subscription_id"])


def validate(c: dict) -> dict:
    from azure.mgmt.resource import SubscriptionClient
    sub = SubscriptionClient(_cred(c)).subscriptions.get(c["subscription_id"])
    return {"id": sub.subscription_id, "name": sub.display_name}


def inspect(c: dict, what: str) -> dict:
    if what == "identity":
        v = validate(c)
        return {"subscription_id": v["id"], "subscription_name": v["name"], "tenant_id": c["tenant_id"]}
    if what == "resource_groups":
        return {"resource_groups": [{"name": g.name, "location": g.location, "tags": g.tags or {}}
                                    for g in _rm(c).resource_groups.list()][:100]}
    if what == "storage_accounts":
        out = []
        for a in list(_st(c).storage_accounts.list())[:100]:
            out.append({"name": a.name, "location": a.location, "sku": a.sku.name if a.sku else None,
                        "allow_blob_public_access": a.allow_blob_public_access,
                        "https_only": a.enable_https_traffic_only, "min_tls": a.minimum_tls_version})
        return {"storage_accounts": out}
    if what == "vms":
        cm, out = _cm(c), []
        for v in list(cm.virtual_machines.list_all())[:50]:
            rg = v.id.split("/")[4]
            try:
                iv = cm.virtual_machines.instance_view(rg, v.name)
                power = next((s.code for s in iv.statuses if s.code.startswith("PowerState/")), "unknown")
            except Exception:
                power = "unknown"
            out.append({"name": v.name, "resource_group": rg, "location": v.location,
                        "size": v.hardware_profile.vm_size, "power_state": power})
        return {"vms": out}
    if what == "nsgs":
        from azure.mgmt.network import NetworkManagementClient
        nc, risky = NetworkManagementClient(_cred(c), c["subscription_id"]), []
        for g in nc.network_security_groups.list_all():
            for r in g.security_rules or []:
                srcs = [r.source_address_prefix] + list(r.source_address_prefixes or [])
                if r.direction == "Inbound" and r.access == "Allow" and any(
                        s in ("*", "0.0.0.0/0", "Internet", "Any") for s in srcs):
                    risky.append({"nsg": g.name, "rule": r.name, "protocol": r.protocol,
                                  "ports": r.destination_port_range or list(r.destination_port_ranges or []),
                                  "priority": r.priority})
        return {"internet_open_inbound_rules": risky[:100]}
    raise ValueError(f"unsupported azure inspect target: {what}")


# ---------- actions: fn(creds, params, ctx) -> result ; verify(creds, params, result) -> (ok, detail) ----------
def _not_found():
    from azure.core.exceptions import ResourceNotFoundError
    return ResourceNotFoundError


def _managed(tags):
    return (tags or {}).get("ManagedBy") == "Dora"


def _rg_create(c, p, ctx):
    rm = _rm(c)
    if rm.resource_groups.check_existence(p["resource_group"]):
        g = rm.resource_groups.get(p["resource_group"])
        if _managed(g.tags) and (g.tags or {}).get("DoraPlan") == str(ctx["plan_id"]):
            return {"resource_group": g.name, "note": "already created by this plan (resume)"}
        raise PermissionError("resource group already exists; Dora does not adopt existing groups")
    g = rm.resource_groups.create_or_update(p["resource_group"], {
        "location": p["az_location"], "tags": {"ManagedBy": "Dora", "DoraPlan": str(ctx["plan_id"])}})
    return {"resource_group": g.name, "location": g.location}


def _rg_verify(c, p, res):
    g = _rm(c).resource_groups.get(p["resource_group"])
    if not _managed(g.tags):
        return False, "tag ManagedBy=Dora missing"
    return True, f"resource group {g.name} exists in {g.location}"


def _st_create(c, p, ctx):
    from azure.mgmt.storage.models import StorageAccountCreateParameters, Sku
    sc = _st(c)
    try:
        ex = sc.storage_accounts.get_properties(p["resource_group"], p["account_name"])
        if not _managed(ex.tags):
            raise PermissionError("storage account exists and is not managed by Dora; refusing to modify it")
    except _not_found():
        pass
    params = StorageAccountCreateParameters(
        sku=Sku(name="Standard_LRS"), kind="StorageV2", location=p["az_location"],
        allow_blob_public_access=False, enable_https_traffic_only=True, minimum_tls_version="TLS1_2",
        tags={"ManagedBy": "Dora", "DoraPlan": str(ctx["plan_id"])})
    a = sc.storage_accounts.begin_create(p["resource_group"], p["account_name"], params).result()
    return {"account": a.name, "location": a.location}


def _st_verify(c, p, res):
    a = _st(c).storage_accounts.get_properties(p["resource_group"], p["account_name"])
    if a.allow_blob_public_access:
        return False, "public blob access is enabled"
    if not a.enable_https_traffic_only:
        return False, "HTTPS-only not enforced"
    if a.minimum_tls_version != "TLS1_2":
        return False, f"min TLS is {a.minimum_tls_version}"
    if str(a.provisioning_state) not in ("Succeeded", "ProvisioningState.SUCCEEDED"):
        return False, f"provisioning state {a.provisioning_state}"
    return True, "storage account private, HTTPS-only, TLS1.2"


def _vm_dealloc(c, p, ctx):
    _cm(c).virtual_machines.begin_deallocate(p["resource_group"], p["vm_name"]).result()
    return {"vm": p["vm_name"]}


def _vm_verify(c, p, res):
    iv = _cm(c).virtual_machines.instance_view(p["resource_group"], p["vm_name"])
    codes = [s.code for s in iv.statuses]
    return ("PowerState/deallocated" in codes), f"statuses: {codes}"


def _rg_delete(c, p, ctx):
    rm = _rm(c)
    if not rm.resource_groups.check_existence(p["resource_group"]):
        return {"note": "already absent"}
    g = rm.resource_groups.get(p["resource_group"])
    if not settings.allow_terminate_unmanaged and not _managed(g.tags):
        raise PermissionError("refusing: resource group is not tagged ManagedBy=Dora")
    rm.resource_groups.begin_delete(p["resource_group"]).result()
    return {"deleted": p["resource_group"]}


def _rg_delete_verify(c, p, res):
    for _ in range(12):
        if not _rm(c).resource_groups.check_existence(p["resource_group"]):
            return True, "resource group no longer exists"
        time.sleep(5)
    return False, "resource group still exists"


EXEC = {
    "azure_create_resource_group": (_rg_create, _rg_verify),
    "azure_create_storage_account": (_st_create, _st_verify),
    "azure_deallocate_vm": (_vm_dealloc, _vm_verify),
    "azure_delete_resource_group": (_rg_delete, _rg_delete_verify),
}
