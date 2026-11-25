"""Security exposure and cost findings over the observed inventory.

Each rule reads only observed configuration (InventoryResource.config) and copies the evidence it used into the
finding. Severity is a fixed property of the rule plus port context; it is not model output. Where a check depends on
data the inspector did not read (for example bucket policies), the finding says so in `evidence.limits`.

Cost findings never contain a savings number unless matching billed cost records exist; otherwise the estimate is
explicitly `unknown`.
"""
import hashlib
from datetime import timedelta
from . import bindings, models
from .actions import validate_actions
from .planning import plan_digest

SENSITIVE_PORTS = {22: "SSH", 3389: "RDP", 3306: "MySQL", 5432: "PostgreSQL", 1433: "SQL Server", 27017: "MongoDB",
                   6379: "Redis", 9200: "Elasticsearch", 5601: "Kibana", 2375: "Docker API", 23: "Telnet", 445: "SMB"}
WEB_PORTS = {80, 443}
SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}

RULES = {
    "AWS-S3-NO-PUBLIC-ACCESS-BLOCK": "S3 bucket does not have all four Block Public Access settings on",
    "AWS-S3-NO-DEFAULT-ENCRYPTION": "S3 bucket default encryption could not be confirmed",
    "AZ-STORAGE-BLOB-PUBLIC": "Azure storage account allows public blob access",
    "AZ-STORAGE-HTTP": "Azure storage account accepts plain HTTP",
    "AZ-STORAGE-OLD-TLS": "Azure storage account allows TLS older than 1.2",
    "GCP-BUCKET-PAP-OFF": "Cloud Storage bucket does not enforce public access prevention",
    "GCP-BUCKET-ACL-MODE": "Cloud Storage bucket uses fine-grained ACLs (uniform access off)",
    "NET-WORLD-OPEN-SENSITIVE": "Sensitive port open to the internet",
    "NET-WORLD-OPEN-ALL": "All ports open to the internet",
    "NET-WORLD-OPEN-WEB": "Web port open to the internet",
    "NET-WORLD-OPEN-OTHER": "Port open to the internet",
    "VM-PUBLIC-IP": "VM has a public IP address",
    "COST-STOPPED-VM": "Stopped VM may still incur disk/IP costs",
}


def _fp(org_id, account_id, rule, native_id) -> str:
    return hashlib.sha256(f"{org_id}|{account_id}|{rule}|{native_id}".encode()).hexdigest()


def _ports(cfg: dict) -> list[tuple[int | None, int | None]]:
    """-> list of (from, to) ranges. None means 'all'."""
    if "from_port" in cfg or "to_port" in cfg:  # aws
        if cfg.get("protocol") in ("-1", -1, "all"):
            return [(None, None)]
        return [(cfg.get("from_port"), cfg.get("to_port"))]
    if "ports" in cfg:  # azure: "22" | "*" | "1000-2000" | [..]
        vals = cfg["ports"] if isinstance(cfg["ports"], list) else [cfg["ports"]]
        out = []
        for v in vals:
            v = str(v)
            if v in ("*", ""):
                out.append((None, None))
            elif "-" in v:
                a, b = v.split("-", 1)
                out.append((int(a), int(b)))
            elif v.isdigit():
                out.append((int(v), int(v)))
        return out
    if "allowed" in cfg:  # gcp
        out = []
        for a in cfg.get("allowed") or []:
            if a.get("protocol") == "all" or not a.get("ports"):
                out.append((None, None))
            for v in a.get("ports") or []:
                v = str(v)
                if "-" in v:
                    x, y = v.split("-", 1)
                    out.append((int(x), int(y)))
                elif v.isdigit():
                    out.append((int(v), int(v)))
        return out
    return [(None, None)]


def _network_rule(r) -> tuple[str, str, dict] | None:
    ranges = _ports(r.config or {})
    exposed = []
    for a, b in ranges:
        if a is None or b is None or (a <= 0 and b >= 65535):
            return "NET-WORLD-OPEN-ALL", "critical", {"ports": "all"}
        exposed += [f"{p} ({n})" for p, n in SENSITIVE_PORTS.items() if a <= p <= b]
    if exposed:
        return "NET-WORLD-OPEN-SENSITIVE", "critical" if any(x.split()[0] in ("22", "3389", "2375") for x in exposed) \
            else "high", {"sensitive_ports": exposed}
    flat = {p for a, b in ranges for p in range(a, min(b, a + 1000) + 1)}
    if flat and flat <= WEB_PORTS:
        return "NET-WORLD-OPEN-WEB", "info", {"ports": sorted(flat)}
    return "NET-WORLD-OPEN-OTHER", "medium", {"ranges": ranges}


def evaluate_resource(r: models.InventoryResource) -> list[dict]:
    """Pure rule evaluation for one resource -> [{rule_id, severity, evidence, remediation, action}]."""
    c, out = r.config or {}, []

    def add(rule, sev, evidence, remediation, action=None, category="security"):
        out.append({"rule_id": rule, "severity": sev, "category": category, "evidence": evidence,
                    "remediation": remediation, "action": action})

    if r.native_type == "aws_s3_bucket":
        pab = c.get("public_access_block")
        if pab != "all_blocked" and not (isinstance(pab, str) and pab.startswith("cannot_read")):
            add("AWS-S3-NO-PUBLIC-ACCESS-BLOCK", "high" if pab == "NOT_CONFIGURED" else "medium",
                {"public_access_block": pab, "limits": "Bucket policy and ACLs were not read; this finding means the "
                 "bucket is not protected by Block Public Access, not that it is proven public."},
                "Turn on all four Block Public Access settings unless the bucket intentionally serves public content.",
                {"type": "s3_block_public_access", "params": {"bucket": r.name}})
        if c.get("encryption") == "NOT_CONFIGURED":
            add("AWS-S3-NO-DEFAULT-ENCRYPTION", "low", {"encryption": c.get("encryption"),
                "limits": "AWS applies SSE-S3 to new objects by default since January 2023; verify in the console."},
                "Set default encryption (SSE-S3 or SSE-KMS) explicitly.")
    elif r.native_type == "azurerm_storage_account":
        if c.get("allow_blob_public_access") is True:
            add("AZ-STORAGE-BLOB-PUBLIC", "high", {"allow_blob_public_access": True},
                "Set allowBlobPublicAccess=false unless a container must be anonymous.")
        if c.get("https_only") is False:
            add("AZ-STORAGE-HTTP", "medium", {"https_only": False}, "Enable 'Secure transfer required'.")
        if c.get("min_tls") and c.get("min_tls") not in ("TLS1_2", "TLS1_3"):
            add("AZ-STORAGE-OLD-TLS", "medium", {"min_tls": c.get("min_tls")}, "Set minimum TLS version to 1.2.")
    elif r.native_type == "google_storage_bucket":
        if c.get("public_access_prevention") not in ("enforced",):
            add("GCP-BUCKET-PAP-OFF", "medium", {"public_access_prevention": c.get("public_access_prevention"),
                "limits": "IAM bindings were not read; 'inherited' means public access is possible, not proven."},
                "Set public access prevention to 'enforced' unless the bucket is intentionally public.")
        if c.get("uniform_access") is False:
            add("GCP-BUCKET-ACL-MODE", "low", {"uniform_access": False}, "Enable uniform bucket-level access.")
    elif r.rtype == "firewall_rule":
        rule, sev, ev = _network_rule(r)
        add(rule, sev, {**ev, "rule": r.name, "source": "internet (0.0.0.0/0, ::/0, * or Internet)"},
            "Restrict the source to known CIDRs, a VPN or a bastion; use a load balancer for web traffic.")
    elif r.rtype == "vm":
        if c.get("public_ip") or c.get("external_ip"):
            add("VM-PUBLIC-IP", "low", {"public_ip": c.get("public_ip") or c.get("external_ip")},
                "Confirm the VM must be reachable directly; prefer a load balancer or private access.")
        st = (r.status or "").lower()
        if st in ("stopped", "terminated", "powerstate/deallocated", "powerstate/stopped"):
            add("COST-STOPPED-VM", "low", {"status": r.status}, "If the VM is no longer needed, snapshot its disks and "
                "delete it through a reviewed plan; otherwise ignore.", category="cost")
    return out


def _cost_for(db, org_id, account_id, native_id, days=30):
    since = (models.now() - timedelta(days=days)).date().isoformat()
    rows = db.query(models.CostRecord).filter(models.CostRecord.org_id == org_id,
                                              models.CostRecord.account_id == account_id,
                                              models.CostRecord.resource_native_id == native_id,
                                              models.CostRecord.day >= since).all()
    if not rows:
        return None
    by_cur = {}
    for x in rows:
        by_cur[x.currency] = by_cur.get(x.currency, 0.0) + x.amount
    return {"billed_last_30d": {k: round(v, 2) for k, v in by_cur.items()}, "records": len(rows),
            "basis": "sum of imported billed cost records for this resource id"}


def evaluate(db, org_id: int, account_id: int) -> dict:
    """Re-evaluate an account. Opens new findings, refreshes existing ones and resolves those no longer reproduced.
    Suppressed findings stay suppressed until their expiry."""
    now = models.now()
    res = db.query(models.InventoryResource).filter_by(org_id=org_id, account_id=account_id).all()
    current = {}
    for r in res:
        if r.deleted_at is not None:
            continue
        for f in evaluate_resource(r):
            fp = _fp(org_id, account_id, f["rule_id"], r.native_id)
            if f["category"] == "cost":
                cost = _cost_for(db, org_id, account_id, r.native_id)
                f["evidence"]["estimate"] = ({"monthly_savings_if_removed": cost["billed_last_30d"],
                                              "confidence": "medium", "basis": cost["basis"] +
                                              "; assumes the next 30 days resemble the last 30"} if cost else
                                             {"monthly_savings_if_removed": "unknown",
                                              "reason": "no billed cost records for this resource; import billing data"})
            current[fp] = (r, f)
    existing = {f.fingerprint: f for f in db.query(models.Finding).filter_by(org_id=org_id, account_id=account_id).all()}
    opened = resolved = 0
    for fp, (r, f) in current.items():
        row = existing.get(fp)
        if row is None:
            row = models.Finding(org_id=org_id, account_id=account_id, fingerprint=fp, first_seen=now, status="open")
            db.add(row)
            opened += 1
        elif row.status == "resolved":
            row.status, row.resolved_at = "open", None
            opened += 1
        elif row.status == "suppressed" and row.suppressed_until:
            su = row.suppressed_until if row.suppressed_until.tzinfo else row.suppressed_until.replace(tzinfo=now.tzinfo)
            if su <= now:
                row.status = "open"
        row.resource_id, row.category, row.rule_id, row.severity = r.id, f["category"], f["rule_id"], f["severity"]
        row.title = f"{RULES[f['rule_id']]}: {r.name}"[:300]
        row.evidence, row.remediation, row.remediation_action = f["evidence"], f["remediation"], f["action"]
        row.last_seen = now
    for fp, row in existing.items():
        if fp not in current and row.status in ("open", "suppressed") and row.rule_id in RULES:
            row.status, row.resolved_at = "resolved", now
            resolved += 1
    models.audit(db, org_id, None, "findings.evaluated", account_id=account_id, open=len(current), opened=opened,
                 resolved=resolved)
    db.commit()
    return {"open": len(current), "opened": opened, "resolved": resolved}


def serialize(f: models.Finding, resource: models.InventoryResource | None = None) -> dict:
    return {"id": f.id, "account_id": f.account_id, "resource_id": f.resource_id, "category": f.category,
            "rule_id": f.rule_id, "severity": f.severity, "title": f.title, "evidence": f.evidence,
            "remediation": f.remediation, "has_remediation_plan": bool(f.remediation_action), "status": f.status,
            "suppress_reason": f.suppress_reason, "plan_id": f.plan_id, "first_seen": f.first_seen.isoformat(),
            "last_seen": f.last_seen.isoformat(),
            "resource": {"name": resource.name, "type": resource.rtype, "region": resource.region,
                         "native_id": resource.native_id} if resource else None}


class RemediationError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def propose_remediation(db, user, f: models.Finding) -> models.Plan:
    """Create a PROPOSED catalog-action plan from a finding. Shared by the web API and the agent tool. The plan is
    bound (hash v2) to the finding's own account and its region; the caller cannot choose another target."""
    if not f.remediation_action:
        raise RemediationError(409, "no automated remediation for this rule; follow the written guidance")
    if f.status != "open":
        raise RemediationError(409, f"finding is {f.status}")
    a = bindings.get_account(db, user, f.account_id)
    if not a:
        raise RemediationError(409, "remediation needs an active connected account you may use (demo data cannot run)")
    try:
        actions = validate_actions([f.remediation_action], a.provider)
    except ValueError as e:
        raise RemediationError(422, str(e))
    p = models.Plan(org_id=user.org_id, account_id=a.id, created_by=user.id, title=f"Remediate: {f.title}"[:200],
                    summary=f"{f.remediation}\n\nEvidence: {f.evidence}", actions=actions,
                    risks=["Anything relying on the current exposure (for example public reads) will stop working."],
                    needs_confirm=False, plan_hash="pending", status="proposed", provider=a.provider, region=a.region,
                    hash_v=2, kind="actions")
    db.add(p)
    db.flush()
    p.plan_hash = plan_digest(p)
    f.plan_id = p.id
    models.audit(db, user.org_id, user.id, "plan.proposed", plan_id=p.id, source="finding", finding_id=f.id,
                 hash=p.plan_hash)
    db.commit()
    return p
