"""Estate system of record: normalize read-only inspector output into inventory rows, track changes and drift.

What it knows, honestly:
* Coverage is limited to what the existing read-only inspectors return (AWS: S3 buckets, EC2 instances, world-open
  security-group rules; Azure: resource groups, storage accounts, VMs, internet-open NSG rules; GCP: buckets,
  instances, world-open firewall rules). Everything else in the account is invisible to Dora and the UI says so.
* Security-group / NSG / firewall inspectors only return OPEN rules, so a rule row disappearing means "no longer
  observed as open", not "deleted". Confidence on those rows is "partial".
* Relationships are recorded only when the provider data states them (Azure resource-group membership from the
  resource id, GCP firewall -> network). Nothing is inferred from names.
* A resource is marked deleted only when the inspector for its type succeeded in this run and did not return it.
"""
import hashlib
import json
from datetime import timedelta
from . import aws, azure_cloud, gcp_cloud, models, secretscan
from .security import decrypt_json

TARGETS = {"aws": ("s3", "ec2", "security_groups"),
           "azure": ("resource_groups", "storage_accounts", "vms", "nsgs"),
           "gcp": ("buckets", "instances", "firewalls")}
INSPECTORS = {"aws": aws.inspect, "azure": azure_cloud.inspect, "gcp": gcp_cloud.inspect}
COVERAGE = {
    "aws": "S3 buckets (first 50), EC2 instances in the account's default region (first 100), world-open security "
           "group rules. Not covered: RDS, Lambda, IAM, VPC topology, other regions.",
    "azure": "Resource groups, storage accounts, VMs (first 50), internet-open NSG rules. Not covered: databases, "
             "App Service, AKS, identity.",
    "gcp": "Cloud Storage buckets, Compute Engine instances, world-open firewall rules. Not covered: Cloud SQL, "
           "GKE, IAM.",
}
STALE_AFTER = timedelta(hours=24)


def _clean(text: str) -> str:
    """Redact anything that looks like a secret before it is stored or shown (names and errors are untrusted)."""
    return secretscan.redact(text)[0]


def _owner(tags: dict) -> str:
    for k in ("owner", "Owner", "team", "Team", "owner-email", "OwnerEmail"):
        if tags.get(k):
            return str(tags[k])[:120]
    return ""


def _managed(tags: dict) -> str:
    t = {str(k).lower(): str(v).lower() for k, v in (tags or {}).items()}
    if t.get("managedby") == "dora" or t.get("managed-by") == "dora":
        return "dora"
    if any(k in t for k in ("terraform", "pulumi", "cloudformation", "aws:cloudformation:stack-name")) or \
            t.get("managedby") in ("terraform", "opentofu", "pulumi") or t.get("managed-by") in ("terraform", "opentofu"):
        return "iac"
    return "unknown"


def normalize(provider: str, what: str, data: dict, account) -> list[dict]:
    """Inspector output -> list of resource dicts. Pure; unit-tested against fixtures."""
    r = []
    reg = account.region or ""
    if provider == "aws" and what == "s3":
        for b in data.get("buckets", []):
            r.append(dict(rtype="object_storage", native_type="aws_s3_bucket", native_id=f"arn:aws:s3:::{b['bucket']}",
                          name=b["bucket"], region="", tags={}, status="exists",
                          config={"public_access_block": b.get("public_access_block"),
                                  "encryption": b.get("encryption")},
                          confidence="medium"))  # tags and region not read by the inspector
    elif provider == "aws" and what == "ec2":
        for i in data.get("instances", []):
            tags = {"Name": i["name"]} if i.get("name") else {}
            if i.get("managed_by_dora"):
                tags["ManagedBy"] = "Dora"
            r.append(dict(rtype="vm", native_type="aws_instance", native_id=i["id"], name=i.get("name") or i["id"],
                          region=reg, tags=tags, status=i.get("state", ""),
                          config={"instance_type": i.get("type"), "public_ip": i.get("public_ip")},
                          confidence="medium"))
    elif provider == "aws" and what == "security_groups":
        for g in data.get("world_open_ingress_rules", []):
            nid = f"{g['group']}:{g.get('protocol')}:{g.get('from')}-{g.get('to')}:world"
            r.append(dict(rtype="firewall_rule", native_type="aws_security_group_rule", native_id=nid,
                          name=f"{g.get('name')} {g.get('protocol')} {g.get('from')}-{g.get('to')}", region=reg,
                          tags={}, status="open_to_internet",
                          config={"group_id": g["group"], "protocol": g.get("protocol"), "from_port": g.get("from"),
                                  "to_port": g.get("to"), "source": "0.0.0.0/0 or ::/0"},
                          relationships=[{"type": "rule_of", "target": g["group"], "confidence": "high",
                                          "basis": "security group id in the rule"}],
                          confidence="partial"))
    elif provider == "azure" and what == "resource_groups":
        for g in data.get("resource_groups", []):
            r.append(dict(rtype="resource_group", native_type="azurerm_resource_group", native_id=f"rg:{g['name']}",
                          name=g["name"], region=g.get("location", ""), tags=g.get("tags") or {}, status="exists",
                          config={}, confidence="high"))
    elif provider == "azure" and what == "storage_accounts":
        for a in data.get("storage_accounts", []):
            r.append(dict(rtype="object_storage", native_type="azurerm_storage_account", native_id=f"sa:{a['name']}",
                          name=a["name"], region=a.get("location", ""), tags={}, status="exists",
                          config={k: a.get(k) for k in ("sku", "allow_blob_public_access", "https_only", "min_tls")},
                          confidence="medium"))
    elif provider == "azure" and what == "vms":
        for v in data.get("vms", []):
            r.append(dict(rtype="vm", native_type="azurerm_virtual_machine", native_id=f"vm:{v['resource_group']}/{v['name']}",
                          name=v["name"], region=v.get("location", ""), tags={}, status=v.get("power_state", ""),
                          config={"size": v.get("size"), "resource_group": v.get("resource_group")},
                          relationships=[{"type": "member_of", "target": f"rg:{v['resource_group']}", "confidence": "high",
                                          "basis": "resource id path"}], confidence="medium"))
    elif provider == "azure" and what == "nsgs":
        for x in data.get("internet_open_inbound_rules", []):
            r.append(dict(rtype="firewall_rule", native_type="azurerm_network_security_rule",
                          native_id=f"nsg:{x['nsg']}/{x['rule']}", name=f"{x['nsg']}/{x['rule']}", region="", tags={},
                          status="open_to_internet",
                          config={"protocol": x.get("protocol"), "ports": x.get("ports"), "priority": x.get("priority")},
                          relationships=[{"type": "rule_of", "target": f"nsg:{x['nsg']}", "confidence": "high",
                                          "basis": "NSG name"}], confidence="partial"))
    elif provider == "gcp" and what == "buckets":
        for b in data.get("buckets", []):
            r.append(dict(rtype="object_storage", native_type="google_storage_bucket", native_id=f"gs://{b['bucket']}",
                          name=b["bucket"], region=(b.get("location") or "").lower(), tags={}, status="exists",
                          config={k: b.get(k) for k in ("uniform_access", "public_access_prevention", "versioning")},
                          confidence="medium"))
    elif provider == "gcp" and what == "instances":
        for i in data.get("instances", []):
            tags = {"managed-by": "dora"} if i.get("managed_by_dora") else {}
            r.append(dict(rtype="vm", native_type="google_compute_instance", native_id=f"gce:{i['zone']}/{i['name']}",
                          name=i["name"], region=i.get("zone", ""), tags=tags, status=i.get("status", ""),
                          config={"machine_type": i.get("machine_type"), "external_ip": i.get("external_ip")},
                          confidence="medium"))
    elif provider == "gcp" and what == "firewalls":
        for f in data.get("world_open_ingress_rules", []):
            r.append(dict(rtype="firewall_rule", native_type="google_compute_firewall", native_id=f"fw:{f['rule']}",
                          name=f["rule"], region="global", tags={}, status="open_to_internet",
                          config={"network": f.get("network"), "allowed": f.get("allowed")},
                          relationships=[{"type": "applies_to_network", "target": f"net:{f.get('network')}",
                                          "confidence": "high", "basis": "firewall network field"}],
                          confidence="partial"))
    for x in r:
        x.setdefault("relationships", [])
        x["name"] = _clean(str(x["name"]))[:200]
    return r


def _cfg_hash(d: dict) -> str:
    blob = {k: d.get(k) for k in ("rtype", "name", "region", "tags", "status", "config", "relationships")}
    return hashlib.sha256(json.dumps(blob, sort_keys=True, default=str).encode()).hexdigest()


def _diff(old: models.InventoryResource, new: dict) -> dict:
    out = {}
    for k in ("name", "region", "tags", "status", "config", "relationships"):
        if getattr(old, k) != new.get(k):
            out[k] = {"before": getattr(old, k), "after": new.get(k)}
    return out


def record(db, account, what: str, items: list[dict], run_id: int | None, source: str) -> dict:
    """Upsert observed items for one inspector target; mark unseen rows of the SAME native types deleted."""
    now = models.now()
    counts = {"created": 0, "updated": 0, "unchanged": 0, "deleted": 0}
    native_types = {i["native_type"] for i in items} | set(_TYPES_FOR.get((account.provider, what), ()))
    existing = {r.native_id: r for r in db.query(models.InventoryResource).filter(
        models.InventoryResource.org_id == account.org_id, models.InventoryResource.account_id == account.id,
        models.InventoryResource.native_type.in_(native_types)).all()} if native_types else {}
    dora_ids = {x.identifier for x in db.query(models.Resource).filter_by(org_id=account.org_id,
                                                                          account_id=account.id).all()}
    seen = set()
    for it in items:
        seen.add(it["native_id"])
        managed = "dora" if it["native_id"] in dora_ids or it["name"] in dora_ids else _managed(it["tags"])
        h = _cfg_hash(it)
        row = existing.get(it["native_id"])
        if row is None:
            row = models.InventoryResource(org_id=account.org_id, account_id=account.id, provider=account.provider,
                                           native_id=it["native_id"], first_seen=now)
            db.add(row)
            kind = "created"
        elif row.deleted_at is not None:
            kind = "created"  # reappeared
        elif row.config_hash != h:
            kind = "updated"
        else:
            kind = None
        diff = _diff(row, it) if kind == "updated" else {}
        for k in ("rtype", "native_type", "name", "region", "tags", "status", "config", "relationships", "confidence"):
            setattr(row, k, it[k])
        row.owner, row.managed_by, row.source, row.config_hash = _owner(it["tags"]), managed, source, h
        row.last_seen, row.deleted_at = now, None
        db.flush()
        if kind:
            counts[kind] += 1
            db.add(models.InventoryChange(org_id=account.org_id, account_id=account.id, resource_id=row.id,
                                          run_id=run_id, kind=kind, diff=diff, ts=now))
        else:
            counts["unchanged"] += 1
    for nid, row in existing.items():
        if nid not in seen and row.deleted_at is None:
            row.deleted_at = now
            counts["deleted"] += 1
            db.add(models.InventoryChange(org_id=account.org_id, account_id=account.id, resource_id=row.id,
                                          run_id=run_id, kind="deleted", diff={}, ts=now))
    return counts


_TYPES_FOR = {("aws", "s3"): ("aws_s3_bucket",), ("aws", "ec2"): ("aws_instance",),
              ("aws", "security_groups"): ("aws_security_group_rule",),
              ("azure", "resource_groups"): ("azurerm_resource_group",),
              ("azure", "storage_accounts"): ("azurerm_storage_account",),
              ("azure", "vms"): ("azurerm_virtual_machine",), ("azure", "nsgs"): ("azurerm_network_security_rule",),
              ("gcp", "buckets"): ("google_storage_bucket",), ("gcp", "instances"): ("google_compute_instance",),
              ("gcp", "firewalls"): ("google_compute_firewall",)}


def discover(db, account, fetch=None, source: str = "provider_api") -> models.DiscoveryRun:
    """Run every read-only inspector for the account. `fetch(what) -> dict` is injectable for tests and demo data.
    One failing target makes the run 'partial' and leaves that type's rows untouched (no false deletions)."""
    if fetch is None:
        creds = decrypt_json(account.creds_enc)
        fn = INSPECTORS[account.provider]
        fetch = lambda what: fn(creds, what)  # noqa: E731
    run = models.DiscoveryRun(org_id=account.org_id, account_id=account.id, source=source, counts={}, errors=[])
    db.add(run)
    db.commit()
    totals, errors = {"created": 0, "updated": 0, "unchanged": 0, "deleted": 0}, []
    for what in TARGETS[account.provider]:
        try:
            items = normalize(account.provider, what, fetch(what), account)
        except Exception as e:  # provider errors are data: report, never crash discovery
            errors.append({"target": what, "error": _clean(f"{type(e).__name__}: {e}")[:400]})
            continue
        c = record(db, account, what, items, run.id, source)
        for k in totals:
            totals[k] += c[k]
    run.counts, run.errors, run.finished = totals, errors, models.now()
    run.status = "completed" if not errors else ("partial" if len(errors) < len(TARGETS[account.provider]) else "failed")
    models.audit(db, account.org_id, None, "inventory.discovered", account_id=account.id, run_id=run.id,
                 status=run.status, counts=totals, errors=len(errors), source=source)
    db.commit()
    return run


def freshness(db, org_id: int, account_ids: list[int]) -> list[dict]:
    out = []
    for aid in account_ids:
        last = db.query(models.DiscoveryRun).filter_by(org_id=org_id, account_id=aid) \
            .order_by(models.DiscoveryRun.id.desc()).first()
        ok = db.query(models.DiscoveryRun).filter(models.DiscoveryRun.org_id == org_id,
                                                  models.DiscoveryRun.account_id == aid,
                                                  models.DiscoveryRun.status.in_(("completed", "partial"))) \
            .order_by(models.DiscoveryRun.id.desc()).first()
        state = "never"
        if ok and ok.finished:
            fin = ok.finished if ok.finished.tzinfo else ok.finished.replace(tzinfo=models.now().tzinfo)
            state = "stale" if models.now() - fin > STALE_AFTER else ("fresh" if ok.status == "completed" else "partial")
        out.append({"account_id": aid, "state": state,
                    "last_success": ok.finished.isoformat() if ok and ok.finished else None,
                    "last_run": {"id": last.id, "status": last.status, "errors": last.errors, "source": last.source}
                    if last else None})
    return out


def drift(db, org_id: int, account_ids: list[int]) -> dict:
    """Compare what Dora recorded creating (resources table) with what it currently observes."""
    observed = db.query(models.InventoryResource).filter(models.InventoryResource.org_id == org_id,
                                                         models.InventoryResource.account_id.in_(account_ids)).all()
    live = {r.native_id for r in observed if r.deleted_at is None} | {r.name for r in observed if r.deleted_at is None}
    recorded = db.query(models.Resource).filter(models.Resource.org_id == org_id,
                                                models.Resource.account_id.in_(account_ids)).all()
    covered_types = ("s3", "bucket", "instance", "storage_account", "virtual_machine", "resource_group")
    missing = [{"name": r.name, "type": r.type, "identifier": r.identifier, "account_id": r.account_id}
               for r in recorded if any(t in r.type for t in covered_types)
               and r.identifier not in live and r.name not in live]
    unmanaged = [{"id": r.id, "name": r.name, "type": r.rtype, "account_id": r.account_id}
                 for r in observed if r.deleted_at is None and r.managed_by == "unknown" and r.rtype != "firewall_rule"]
    return {"missing_dora_resources": missing[:200], "unmanaged_observed": unmanaged[:200],
            "note": "Only resource types the inspectors cover are compared. Attribute-level drift of Terraform-managed "
                    "resources is detected by OpenTofu re-plan, not here."}


def serialize(r: models.InventoryResource) -> dict:
    stale = False
    if r.last_seen:
        ls = r.last_seen if r.last_seen.tzinfo else r.last_seen.replace(tzinfo=models.now().tzinfo)
        stale = models.now() - ls > STALE_AFTER
    return {"id": r.id, "account_id": r.account_id, "provider": r.provider, "region": r.region, "type": r.rtype,
            "native_type": r.native_type, "native_id": r.native_id, "name": r.name, "tags": r.tags, "owner": r.owner,
            "status": r.status, "config": r.config, "relationships": r.relationships, "managed_by": r.managed_by,
            "source": r.source, "confidence": r.confidence, "first_seen": r.first_seen.isoformat(),
            "last_seen": r.last_seen.isoformat(), "stale": stale, "deleted": r.deleted_at is not None}
