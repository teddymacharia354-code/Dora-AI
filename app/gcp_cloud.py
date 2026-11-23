"""Google Cloud provider: service-account key auth, read-only inspection, allowlisted actions.
Creds: {service_account_info: <key json dict>}. SDK imports are lazy."""
import time
from .config import settings

CATALOG = {
    "gcp_create_bucket": {
        "required": {"bucket", "gcp_location"}, "optional": set(), "needs_confirm": False,
        "desc": "Create a private Cloud Storage bucket (uniform access, public access prevention enforced, versioning, label managed-by=dora)."},
    "gcp_create_instance": {
        "required": {"instance_name", "zone", "machine_type"}, "optional": set(), "needs_confirm": False,
        "desc": "Create a Compute Engine VM (Debian 12, 10GB disk, default network, NO external IP, shielded VM, label managed-by=dora). Incurs cost."},
    "gcp_stop_instance": {
        "required": {"instance_name", "zone"}, "optional": set(), "needs_confirm": True,
        "desc": "Stop a VM (service interruption)."},
    "gcp_delete_instance": {
        "required": {"instance_name", "zone"}, "optional": set(), "needs_confirm": True,
        "desc": "PERMANENTLY delete a VM and its auto-delete disks. Only VMs labelled managed-by=dora."},
}
SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]


def _cr(c):
    from google.oauth2 import service_account
    return service_account.Credentials.from_service_account_info(c["service_account_info"], scopes=SCOPES)


def _pid(c):
    return c["service_account_info"]["project_id"]


def validate(c: dict) -> dict:
    info = c["service_account_info"]
    for k in ("type", "private_key", "client_email", "project_id"):
        if k not in info:
            raise ValueError(f"service account JSON missing '{k}'")
    if info["type"] != "service_account":
        raise ValueError("JSON is not a service account key")
    from google.auth.transport.requests import Request
    cr = _cr(c)
    cr.refresh(Request())  # proves the key is valid and not revoked
    return {"project_id": info["project_id"], "client_email": info["client_email"]}


def _storage(c):
    from google.cloud import storage
    return storage.Client(project=_pid(c), credentials=_cr(c))


def _ic(c):
    from google.cloud import compute_v1
    return compute_v1.InstancesClient(credentials=_cr(c))


def inspect(c: dict, what: str) -> dict:
    if what == "identity":
        v = validate(c)
        return {"project_id": v["project_id"], "service_account": v["client_email"]}
    if what == "buckets":
        out = []
        for b in list(_storage(c).list_buckets())[:100]:
            out.append({"bucket": b.name, "location": b.location,
                        "uniform_access": b.iam_configuration.uniform_bucket_level_access_enabled,
                        "public_access_prevention": b.iam_configuration.public_access_prevention,
                        "versioning": b.versioning_enabled})
        return {"buckets": out}
    if what == "instances":
        out = []
        for zone, scoped in _ic(c).aggregated_list(project=_pid(c)):
            for i in scoped.instances:
                out.append({"name": i.name, "zone": zone.split("/")[-1], "status": i.status,
                            "machine_type": i.machine_type.split("/")[-1],
                            "external_ip": any(ac.nat_i_p for n in i.network_interfaces for ac in n.access_configs),
                            "managed_by_dora": dict(i.labels).get("managed-by") == "dora"})
        return {"instances": out[:100]}
    if what == "firewalls":
        from google.cloud import compute_v1
        risky = []
        for f in compute_v1.FirewallsClient(credentials=_cr(c)).list(project=_pid(c)):
            if f.direction == "INGRESS" and not f.disabled and "0.0.0.0/0" in list(f.source_ranges):
                risky.append({"rule": f.name, "network": f.network.split("/")[-1],
                              "allowed": [{"protocol": a.I_p_protocol, "ports": list(a.ports)} for a in f.allowed]})
        return {"world_open_ingress_rules": risky[:100]}
    raise ValueError(f"unsupported gcp inspect target: {what}")


# ---------- actions ----------
def _bucket_create(c, p, ctx):
    from google.api_core.exceptions import Conflict
    cl = _storage(c)
    note = "created"
    b = cl.bucket(p["bucket"])
    b.iam_configuration.uniform_bucket_level_access_enabled = True
    b.iam_configuration.public_access_prevention = "enforced"
    b.versioning_enabled = True
    b.labels = {"managed-by": "dora"}
    try:
        cl.create_bucket(b, location=p["gcp_location"])
    except Conflict:
        ex = cl.get_bucket(p["bucket"])  # raises Forbidden if it belongs to someone else
        if (ex.labels or {}).get("managed-by") != "dora":
            raise PermissionError("bucket exists and is not managed by Dora")
        note = "already existed (managed by Dora); settings re-applied"
        ex.iam_configuration.uniform_bucket_level_access_enabled = True
        ex.iam_configuration.public_access_prevention = "enforced"
        ex.versioning_enabled = True
        ex.patch()
    return {"bucket": p["bucket"], "note": note}


def _bucket_verify(c, p, res):
    b = _storage(c).get_bucket(p["bucket"])
    if not b.iam_configuration.uniform_bucket_level_access_enabled:
        return False, "uniform bucket-level access off"
    if b.iam_configuration.public_access_prevention != "enforced":
        return False, f"public access prevention is {b.iam_configuration.public_access_prevention}"
    if not b.versioning_enabled:
        return False, "versioning off"
    return True, "bucket private (PAP enforced), uniform access, versioned"


def _wait_status(c, p, want, timeout=180):
    ic = _ic(c)
    for _ in range(timeout // 5):
        s = ic.get(project=_pid(c), zone=p["zone"], instance=p["instance_name"]).status
        if s == want:
            return True, s
        time.sleep(5)
    return False, s


def _vm_create(c, p, ctx):
    from google.api_core.exceptions import Conflict
    from google.cloud import compute_v1
    pid, ic = _pid(c), _ic(c)
    inst = compute_v1.Instance(
        name=p["instance_name"], machine_type=f"zones/{p['zone']}/machineTypes/{p['machine_type']}",
        labels={"managed-by": "dora"},
        disks=[compute_v1.AttachedDisk(boot=True, auto_delete=True, initialize_params=compute_v1.AttachedDiskInitializeParams(
            source_image="projects/debian-cloud/global/images/family/debian-12", disk_size_gb=10))],
        network_interfaces=[compute_v1.NetworkInterface(network=f"projects/{pid}/global/networks/default")],
        shielded_instance_config=compute_v1.ShieldedInstanceConfig(
            enable_secure_boot=True, enable_vtpm=True, enable_integrity_monitoring=True))
    try:
        ic.insert(project=pid, zone=p["zone"], instance_resource=inst).result(timeout=300)
        return {"instance": p["instance_name"], "note": "created"}
    except Conflict:
        ex = ic.get(project=pid, zone=p["zone"], instance=p["instance_name"])
        if dict(ex.labels).get("managed-by") != "dora":
            raise PermissionError("instance exists and is not managed by Dora")
        return {"instance": p["instance_name"], "note": "already existed (resume)"}


def _vm_create_verify(c, p, res):
    ok, s = _wait_status(c, p, "RUNNING")
    if not ok:
        return False, f"status is {s}"
    i = _ic(c).get(project=_pid(c), zone=p["zone"], instance=p["instance_name"])
    if any(n.access_configs for n in i.network_interfaces):
        return False, "instance has an external IP"
    if not i.shielded_instance_config.enable_secure_boot:
        return False, "secure boot not enabled"
    return True, "RUNNING, no external IP, shielded VM"


def _vm_stop(c, p, ctx):
    _ic(c).stop(project=_pid(c), zone=p["zone"], instance=p["instance_name"]).result(timeout=300)
    return {"instance": p["instance_name"]}


def _vm_stop_verify(c, p, res):
    ok, s = _wait_status(c, p, "TERMINATED")
    return ok, f"status {s}"


def _vm_delete(c, p, ctx):
    from google.api_core.exceptions import NotFound
    ic = _ic(c)
    try:
        ex = ic.get(project=_pid(c), zone=p["zone"], instance=p["instance_name"])
    except NotFound:
        return {"note": "already absent"}
    if not settings.allow_terminate_unmanaged and dict(ex.labels).get("managed-by") != "dora":
        raise PermissionError("refusing: instance is not labelled managed-by=dora")
    ic.delete(project=_pid(c), zone=p["zone"], instance=p["instance_name"]).result(timeout=300)
    return {"deleted": p["instance_name"]}


def _vm_delete_verify(c, p, res):
    from google.api_core.exceptions import NotFound
    for _ in range(12):
        try:
            _ic(c).get(project=_pid(c), zone=p["zone"], instance=p["instance_name"])
        except NotFound:
            return True, "instance no longer exists"
        time.sleep(5)
    return False, "instance still exists"


EXEC = {
    "gcp_create_bucket": (_bucket_create, _bucket_verify),
    "gcp_create_instance": (_vm_create, _vm_create_verify),
    "gcp_stop_instance": (_vm_stop, _vm_stop_verify),
    "gcp_delete_instance": (_vm_delete, _vm_delete_verify),
}
