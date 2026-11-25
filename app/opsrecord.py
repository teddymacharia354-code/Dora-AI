"""Structured operation records: what Dora planned, built, changed or failed to build, in customer terms.

Everything here is derived from data Dora already stores (Plan, Job, TfWorkspace state, Resource). No new tables.
Two jobs:
  1. Turn OpenTofu JSON (plan or state) into customer-facing resources: the REAL cloud name (e.g. the bucket
     "moses-demo-12"), not the IaC label from the resource address ("aws_s3_bucket.demo" -> "demo").
  2. Build one record per plan (status, resources, security settings, verification, error) for the model's working
     memory, the plan card and the operation_history tool.

The functions that take JSON are pure (no DB) so they can be unit-tested; the record builders read the DB."""
import json
import re
from . import secretscan

# ---------------------------------------------------------------- names
# Attributes that carry a resource's customer-facing name, in priority order. Provider-agnostic: AWS, Azure and GCP
# resources all use one of these. "bucket" first so S3 children (which carry the parent's name) group correctly.
NAME_KEYS = ("bucket", "name", "function_name", "cluster_identifier", "identifier", "cluster_name", "table_name",
             "repository_name", "queue_name", "topic_name", "db_name", "domain_name", "display_name", "account_id",
             "role_name", "user_name", "group_name", "alias", "fqdn")
IDENT_KEYS = ("arn", "self_link", "id", "website_endpoint", "domain_name", "url")
_SKIP_TYPES = ("random_", "archive_", "time_", "null_", "tls_")
_PROVIDER_PREFIX = re.compile(r"^(aws|azurerm|azuread|google|google_beta|random|archive)_")
_ACRONYMS = re.compile(r"\b(s3|ec2|vpc|iam|rds|acm|kms|sns|sqs|ebs|efs|alb|elb|ssm|nat|dns|waf|api|vm|db|cdn|nsg|sql|vpn|"
                       r"ecr|ecs|eks|gke|aks|ip|tls|ssl|url|arn|id)\b", re.I)


def friendly_type(t: str) -> str:
    """aws_s3_bucket -> 'S3 bucket'; azurerm_storage_account -> 'Storage account'."""
    s = _PROVIDER_PREFIX.sub("", str(t or "")).replace("_", " ").strip()
    s = _ACRONYMS.sub(lambda m: m.group(0).upper(), s)
    return (s[:1].upper() + s[1:]) if s else "Resource"


def base_address(addr: str) -> str:
    """module.x.aws_s3_bucket.demo["a"] -> aws_s3_bucket.demo; also aws_s3_bucket.demo.id (a reference) ->
    aws_s3_bucket.demo. Index keys and module paths are removed."""
    parts = re.sub(r"\[[^\]]*\]", "", str(addr or "")).split(".")
    while len(parts) >= 2 and parts[0] == "module":
        parts = parts[2:]
    if parts and parts[0] == "data":
        return ".".join(parts[:3])
    return ".".join(parts[:2])


def iac_label(addr: str) -> str:
    """The internal label from a resource address. NEVER show it as a cloud name."""
    return (base_address(addr).split(".") + [""])[1]


def _scalar(v):
    return v if isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip() else None


def own_name(values: dict) -> str | None:
    """The real name a resource carries in its attributes (None when unknown, e.g. computed at apply time)."""
    v = values or {}
    for k in NAME_KEYS:
        x = _scalar(v.get(k))
        if x is not None:
            return str(x)[:200]
    tags = v.get("tags") or v.get("labels") or {}
    if isinstance(tags, dict):
        for k in ("Name", "name"):
            if _scalar(tags.get(k)):
                return str(tags[k])[:200]
    return None


def identifier(values: dict) -> str:
    v = values or {}
    for k in IDENT_KEYS:
        x = _scalar(v.get(k))
        if x is not None:
            return str(x)[:500]
    return ""


def _scrub(v):
    if isinstance(v, str):
        return secretscan.redact(v)[0]
    if isinstance(v, dict):
        return {k: _scrub(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_scrub(x) for x in v]
    return v


def scrub_outputs(outs: dict) -> dict:
    """Outputs that were not marked sensitive can still contain a secret; redact before storing or showing."""
    return _scrub(dict(outs or {}))


# ---------------------------------------------------------------- security facts (read from attributes)
def _first(v):
    return v[0] if isinstance(v, list) and v else (v if isinstance(v, dict) else {})


def security_facts(rtype: str, v: dict) -> list[str]:
    """Short, factual security settings read from a resource's attributes. Empty when nothing is known.
    These are only what the IaC state/plan says; whether they were VERIFIED is decided by the job's verification."""
    v, t, out = v or {}, str(rtype or ""), []
    if t == "aws_s3_bucket_public_access_block":
        flags = ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets")
        known = [f for f in flags if isinstance(v.get(f), bool)]
        if known:
            off = [f for f in known if not v.get(f)]
            out.append("public access blocked (all 4 settings on)" if len(known) == 4 and not off
                       else "public access NOT fully blocked: " + ", ".join(f.replace("_", " ") for f in off) + " off")
    elif t == "aws_s3_bucket_server_side_encryption_configuration":
        alg = _first(_first(v.get("rule")).get("apply_server_side_encryption_by_default")).get("sse_algorithm")
        if alg:
            out.append(f"default encryption {alg}")
    elif t == "aws_s3_bucket_versioning":
        st = _first(v.get("versioning_configuration")).get("status")
        if st:
            out.append(f"versioning {st}")
    elif t == "azurerm_storage_account":
        if v.get("min_tls_version"):
            out.append(f"minimum TLS {v['min_tls_version']}")
        for k, label in (("https_traffic_only_enabled", "HTTPS only"), ("enable_https_traffic_only", "HTTPS only")):
            if isinstance(v.get(k), bool):
                out.append(label + (" on" if v[k] else " off"))
                break
        if isinstance(v.get("allow_nested_items_to_be_public"), bool):
            out.append("public blob access " + ("allowed" if v["allow_nested_items_to_be_public"] else "disabled"))
        if isinstance(v.get("public_network_access_enabled"), bool):
            out.append("public network access " + ("enabled" if v["public_network_access_enabled"] else "disabled"))
    elif t == "google_storage_bucket":
        if v.get("public_access_prevention"):
            out.append(f"public access prevention {v['public_access_prevention']}")
        if isinstance(v.get("uniform_bucket_level_access"), bool):
            out.append("uniform bucket-level access " + ("on" if v["uniform_bucket_level_access"] else "off"))
    # generic flags many resources share (RDS, EBS, Cloud SQL, ...)
    for k, yes, no in (("storage_encrypted", "storage encrypted", "storage NOT encrypted"),
                       ("encrypted", "encrypted", "NOT encrypted"),
                       ("publicly_accessible", "publicly accessible", "not publicly accessible")):
        if isinstance(v.get(k), bool):
            out.append(yes if v[k] else no)
    return out[:6]


# ---------------------------------------------------------------- plan / state -> customer resources
def _config_refs(pj: dict) -> dict:
    """address -> [referenced resource addresses] from the configuration block of `tofu show -json`."""
    out = {}

    def walk(mod):
        for r in (mod or {}).get("resources") or []:
            refs = []
            for expr in (r.get("expressions") or {}).values():
                if isinstance(expr, dict):
                    refs += [x for x in expr.get("references") or [] if isinstance(x, str)]
            out[r.get("address", "")] = [base_address(x) for x in refs if x.count(".") >= 1 and not x.startswith("var.")]
        for mc in ((mod or {}).get("module_calls") or {}).values():
            walk(mc.get("module"))

    walk(((pj or {}).get("configuration") or {}).get("root_module"))
    return out


def _attach_parents(items: list[dict], refs: dict) -> list[dict]:
    """Group child resources (public access block, encryption config, policy attachment...) under the resource they
    belong to. Rules, in order: the config references a resource of a type that prefixes this one; or this one's
    name equals a resource of a prefix type. Generic for any provider."""
    by_base = {base_address(i["address"]): i for i in items}
    for i in items:
        if i.get("parent"):
            continue
        cand = None
        for ref in refs.get(base_address(i["address"]), []):
            p = by_base.get(ref)
            if p and p is not i and i["type"].startswith(p["type"] + "_"):
                cand = p
                break
        if not cand and i.get("name"):
            cand = next((p for p in items if p is not i and i["type"].startswith(p["type"] + "_")
                         and p.get("name") == i["name"]), None)
        if cand:
            i["parent"] = cand["address"]
    for i in items:
        p = next((x for x in items if x["address"] == i.get("parent")), None)
        if p:
            i["parent_name"] = p.get("name")
            i["parent_type"] = p["type"]
            # a child that only carries its parent's name is labelled by what it is, under the parent
            if i.get("name") == p.get("name"):
                i["name"] = None
            i["label"] = friendly_type(i["type"][len(p["type"]) + 1:]) if i["type"].startswith(p["type"] + "_") else friendly_type(i["type"])
    return items


def plan_resources(pj: dict) -> list[dict]:
    """`tofu show -json tfplan` -> planned changes with real names when they are known at plan time."""
    items = []
    for rc in (pj or {}).get("resource_changes") or []:
        ch = rc.get("change") or {}
        acts = ch.get("actions") or []
        if not any(a in acts for a in ("create", "update", "delete")):
            continue
        typ = rc.get("type", "")
        vals = ch.get("after") if "delete" not in acts or "create" in acts else ch.get("before")
        k = "replace" if "create" in acts and "delete" in acts else "create" if "create" in acts else \
            "delete" if "delete" in acts else "update"
        items.append({"address": rc.get("address", "?"), "type": typ, "action": k, "name": own_name(vals or {}),
                      "friendly_type": friendly_type(typ), "security": security_facts(typ, vals or {}),
                      "internal": typ.startswith(_SKIP_TYPES)})
    return _attach_parents(items, _config_refs(pj))[:300]


def state_resources(sj: dict) -> list[dict]:
    """`tofu show -json` (state) -> managed resources that exist now, with real names, identifiers and settings."""
    items = []

    def walk(mod):
        for r in (mod or {}).get("resources") or []:
            if r.get("mode") != "managed":
                continue
            v = r.get("values") or {}
            typ = r.get("type", "")
            items.append({"address": r.get("address", "?"), "type": typ, "name": own_name(v),
                          "identifier": identifier(v), "friendly_type": friendly_type(typ),
                          "security": security_facts(typ, v), "internal": typ.startswith(_SKIP_TYPES)})
        for c in (mod or {}).get("child_modules") or []:
            walk(c)

    walk(((sj or {}).get("values") or {}).get("root_module"))
    return _attach_parents(items, {})[:500]


def display_name(r: dict) -> str:
    """One customer-facing line for a resource: never the IaC label."""
    if r.get("parent") and r.get("parent_name"):
        return f"{r.get('label') or r['friendly_type']} for {r['parent_name']}"
    if r.get("name"):
        return f"{r['friendly_type']} \"{r['name']}\""
    return r.get("friendly_type") or friendly_type(r.get("type"))


_ERR_RE = re.compile(r"(?:^|[│|]\s*)Error:\s*(.+)")


def error_lines(log: list, limit: int = 3) -> list[str]:
    """The real failure reasons from a job log: OpenTofu `Error:` diagnostics (streamed at info level) and
    Dora's own error entries, newest last, redacted."""
    out = []
    for l in log or []:
        msg = str(l.get("msg", ""))
        m = _ERR_RE.search(msg)
        if m:
            out.append(m.group(1).strip())
        elif l.get("level") == "error" and not msg.startswith("verify:"):
            out.append(msg.strip())
    seen, uniq = set(), []
    for x in out:
        if x and x not in seen:
            seen.add(x)
            uniq.append(secretscan.redact(x[:300])[0])
    return uniq[-limit:]


# ---------------------------------------------------------------- stages (customer-facing progress)
STAGES = {
    "understanding": "Understanding your request",
    "access": "Checking cloud access",
    "preparing": "Preparing your deployment",
    "approval": "Waiting for your approval",
    "queued": "Starting your deployment",
    "building": "Building your infrastructure",
    "verifying": "Verifying your setup",
    "ready": "Infrastructure ready",
    "no_changes": "Nothing needed to change",
    "partial": "Partly finished",
    "failed": "Did not finish",
    "blocked": "Needs more cloud access",
    "cancelled": "Cancelled",
    "rejected": "Rejected",
    "expired": "Expired",
}

CUSTOMER_STATUS = {"planning": "planning", "proposed": "awaiting approval", "approved": "approved",
                   "executing": "executing", "completed": "successful", "partial": "partially successful",
                   "failed": "failed", "blocked": "blocked (missing permissions)", "cancelled": "cancelled",
                   "rejected": "rejected", "expired": "expired"}


def last_stage(log: list) -> str | None:
    for l in reversed(log or []):
        if l.get("level") == "stage":
            return l.get("msg")
    return None


def stage(plan_status: str, job_phase: str | None, job_status: str | None, log: list, no_changes=False) -> str:
    """The stage the deployment is REALLY in, from the plan status and the stage markers the worker writes.
    A stage is only reported once the worker has reached it (no optimistic 'verifying')."""
    mark = last_stage(log)
    if plan_status == "planning":
        if job_status in (None, "queued"):
            return "understanding"
        return mark if mark in ("access", "preparing") else "preparing"
    if plan_status == "proposed":
        return "approval"
    if plan_status in ("approved", "executing"):
        if job_phase == "tf_apply" and job_status == "running":
            return mark if mark in ("building", "verifying") else "building"
        return "queued"
    if plan_status == "completed":
        return "no_changes" if no_changes else "ready"
    return plan_status if plan_status in STAGES else "failed"


def is_no_changes(plan, job) -> bool:
    t = plan.tf or {}
    return bool(t.get("no_changes")) or (plan.status == "completed" and job is not None and job.phase == "tf_plan")


def technical_log(log: list, n: int = 80) -> list[str]:
    """Raw OpenTofu/worker lines for the optional Technical details section (stage markers removed)."""
    return [str(l.get("msg", "")) for l in (log or []) if l.get("level") != "stage"][-n:]


# ---------------------------------------------------------------- DB-side records
def _latest_job(db, plan):
    from .models import Job
    return db.query(Job).filter_by(plan_id=plan.id).order_by(Job.id.desc()).first()


def resources_for(plan) -> list[dict]:
    """Best known resource list for a plan: what exists after apply (tf.resources), else what was planned."""
    t = plan.tf or {}
    if t.get("resources"):
        return t["resources"]
    return [a for a in (plan.actions or []) if isinstance(a, dict) and a.get("address")]


def record(db, plan, account=None, job=None) -> dict:
    """One structured, customer-facing record of an infrastructure operation."""
    from .models import CloudAccount
    job = job if job is not None else _latest_job(db, plan)
    acct = account if account is not None else db.get(CloudAccount, plan.account_id)
    t = plan.tf or {}
    no_ch = is_no_changes(plan, job)
    ver = (job.verification or []) if job else []
    applied = bool(job and job.phase == "tf_apply")
    verified = applied and any(v.get("verified") for v in ver)
    res = [r for r in resources_for(plan) if not r.get("internal")]
    after_apply = bool(t.get("resources"))
    rows = []
    for r in res[:40]:
        rows.append({"name": display_name(r), "type": r.get("type"), "real_name": r.get("name") or r.get("parent_name"),
                     "action": r.get("action") or ("exists" if after_apply else "planned"),
                     "identifier": r.get("identifier") or "", "security": r.get("security") or [],
                     "address": r.get("address")})
    return {
        "plan_id": plan.id, "title": plan.title, "operation": (t.get("mode") or "apply"),
        "status": "no changes needed" if no_ch else CUSTOMER_STATUS.get(plan.status, plan.status),
        "raw_status": plan.status, "provider": plan.provider or (acct.provider if acct else None),
        "account": acct.name if acct else None, "region": plan.region, "counts": t.get("counts"),
        "resources": rows, "resources_source": "after apply (state)" if after_apply else "planned",
        "not_created": t.get("not_created") or [],
        "verified": verified, "verification": [v.get("detail") for v in ver if v.get("detail")][:3],
        "errors": t.get("errors") or (error_lines(job.log) if job and plan.status in ("failed", "partial") else []),
        "permission_fix": (t.get("permission_fix") or {}).get("title"),
        "outputs": scrub_outputs(t.get("outputs") or {}),
        "created": plan.created.isoformat() if plan.created else None,
        "finished": job.finished.isoformat() if job and job.finished else None,
        "retry_of": plan.retry_of,
    }


def record_text(r: dict) -> str:
    """Compact text of one record for the model. States plainly what was and was not verified."""
    head = (f"- Plan #{r['plan_id']} \"{r['title']}\" ({r['operation']}): {r['status'].upper()} on {r['account'] or '?'} "
            f"({r['provider'] or '?'}, {r['region'] or '?'})")
    if r.get("finished"):
        head += f", finished {r['finished'][:16].replace('T', ' ')} UTC"
    if r.get("retry_of"):
        head += f", retry of Plan #{r['retry_of']}"
    lines = [head]
    if r["resources"]:
        lines.append(f"  resources ({r['resources_source']}):")
        for x in r["resources"][:20]:
            s = f"    * {x['name']}"
            if x.get("identifier") and x["identifier"] not in s:
                s += f" [{x['identifier'][:120]}]"
            if x["action"] not in ("exists", "planned", "create"):
                s += f" ({x['action']})"
            if x.get("security"):
                s += " | settings: " + "; ".join(x["security"])
            lines.append(s)
    if r.get("not_created"):
        lines.append("  NOT created: " + ", ".join(r["not_created"][:10]))
    if r["raw_status"] == "completed" and r["status"] != "no changes needed":
        lines.append("  verification: " + ("PASSED - " if r["verified"] else "NOT verified - ") + " ".join(r["verification"])[:200])
    elif r["verification"] and r["raw_status"] in ("partial", "failed"):
        lines.append("  verification: FAILED - " + " ".join(r["verification"])[:200])
    if r.get("errors"):
        lines.append("  failure reason: " + " | ".join(r["errors"])[:400])
    if r.get("permission_fix"):
        lines.append("  blocked: " + r["permission_fix"])
    if r.get("outputs"):
        lines.append("  outputs: " + json.dumps(r["outputs"], default=str)[:400])
    return "\n".join(lines)


def resource_name(r: dict) -> str:
    """Name column for the Resource table / Library: the real name, or '<what> for <parent>', or a friendly type."""
    if r.get("name"):
        return str(r["name"])
    if r.get("parent_name"):
        return f"{r.get('label') or r.get('friendly_type')} for {r['parent_name']}"
    return r.get("friendly_type") or friendly_type(r.get("type"))
