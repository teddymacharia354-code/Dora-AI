"""Human-readable plan comprehension.

An approval is only meaningful if the person can see what will change. ``summarize_plan`` already produces counts and
addresses; this module turns a saved plan into a per-resource description a non-engineer can review:

* what happens to each resource (create / update / replace / delete),
* whether a change causes downtime (destroy-then-create) or is applied in place,
* which changes are likely to lose data,
* which attributes are sensitive (values are never copied into the summary).

Pure functions only: no DB, no cloud calls, no Terraform execution.
"""
_STATEFUL = ("db_instance", "rds", "s3_bucket", "efs", "elasticache", "dynamodb", "redshift", "volume", "snapshot",
             "fsx", "backup_vault", "storage_account", "sql_server", "disk", "bucket", "filestore", "memorystore",
             "spanner", "firestore")

_DOWNTIME_REPLACE = "delete_then_create"   # provider destroys first, the resource is unavailable in between


def _actions(change: dict) -> list[str]:
    a = change.get("actions")
    return [str(x) for x in a] if isinstance(a, list) else []


def _kind(acts: list[str]) -> str | None:
    if "create" in acts and "delete" in acts:
        return "replace"
    if "create" in acts:
        return "create"
    if "delete" in acts:
        return "delete"
    if "update" in acts:
        return "update"
    return None


def _stateful(type_: str) -> bool:
    return any(part in type_ for part in _STATEFUL)


def _sensitive_paths(value, prefix="") -> list[str]:
    """Attribute *names* that Terraform marks sensitive. Values are never included."""
    out: list[str] = []
    if isinstance(value, dict):
        for k, v in value.items():
            if v is True and k in ("sensitive", "sensitive_values"):
                continue
            p = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, bool):
                if v:
                    out.append(p)
            else:
                out.extend(_sensitive_paths(v, p))
    elif isinstance(value, list):
        for i, v in enumerate(value[:20]):
            out.extend(_sensitive_paths(v, f"{prefix}[{i}]"))
    return out


def describe(pj: dict) -> dict:
    """Structured diff for the approval screen. Deterministic; safe to store on the plan."""
    resources: list[dict] = []
    counts = {"create": 0, "update": 0, "replace": 0, "delete": 0}
    warnings: list[str] = []
    for rc in (pj.get("resource_changes") or [])[:400]:
        ch = rc.get("change") or {}
        acts = _actions(ch)
        kind = _kind(acts)
        if not kind:
            continue
        counts[kind] += 1
        type_ = str(rc.get("type") or "")
        address = str(rc.get("address") or "?")
        replace_reason = None
        downtime = False
        data_loss = False
        if kind == "replace":
            # ["delete", "create"] = destroy first (downtime). ["create", "delete"] = create_before_destroy.
            replace_reason = "configuration change forces a new resource"
            downtime = acts[0] == "delete"
            data_loss = _stateful(type_)
        if kind == "delete":
            downtime = True
            data_loss = _stateful(type_)
        sensitive = _sensitive_paths(ch.get("after_sensitive") or {})[:10]
        resources.append({"address": address, "type": type_, "action": kind, "actions": acts,
                          "downtime": downtime, "data_loss": data_loss, "replace_reason": replace_reason,
                          "sensitive_attributes": sensitive,
                          "module": rc.get("module_address") or None})
        if kind in ("delete", "replace") and data_loss:
            warnings.append(f"{address} ({type_}) holds data and will be destroyed or replaced.")
        if kind == "replace" and downtime:
            warnings.append(f"{address} is replaced by destroy-then-create: it is unavailable while that happens.")
    order = {"delete": 0, "replace": 1, "update": 2, "create": 3}
    resources.sort(key=lambda r: (order.get(r["action"], 9), r["address"]))
    if counts["delete"] or counts["replace"]:
        head = (f"This plan permanently removes {counts['delete']} resource(s) and replaces {counts['replace']}."
                if counts["delete"] or counts["replace"] else "")
        if head:
            warnings.insert(0, head)
    plain = _plain_summary(counts, resources)
    return {"counts": counts, "resources": resources, "warnings": list(dict.fromkeys(warnings))[:20],
            "plain_summary": plain,
            "irreversible": any(r["action"] in ("delete", "replace") and r["data_loss"] for r in resources)}


def _plain_summary(counts: dict, resources: list[dict]) -> str:
    parts = []
    if counts["create"]:
        parts.append(f"adds {counts['create']} new thing{'s' if counts['create'] != 1 else ''}")
    if counts["update"]:
        parts.append(f"changes {counts['update']} existing thing{'s' if counts['update'] != 1 else ''} in place")
    if counts["replace"]:
        parts.append(f"replaces {counts['replace']} thing{'s' if counts['replace'] != 1 else ''} "
                     "(destroyed and created again)")
    if counts["delete"]:
        parts.append(f"permanently deletes {counts['delete']} thing{'s' if counts['delete'] != 1 else ''}")
    if not parts:
        return "Nothing changes: what exists already matches the configuration."
    text = "This plan " + ", ".join(parts) + "."
    if any(r["downtime"] for r in resources):
        text += " Some services will be briefly unavailable while that happens."
    if any(r["data_loss"] for r in resources):
        text += " Data stored in the deleted or replaced resources is lost and cannot be undone."
    return text


def public_view(detail: dict | None) -> dict | None:
    """What the API may return: no sensitive values are ever stored, so this is just a shape guard."""
    if not isinstance(detail, dict):
        return None
    return {"counts": detail.get("counts") or {}, "resources": detail.get("resources") or [],
            "warnings": detail.get("warnings") or [], "plain_summary": detail.get("plain_summary") or "",
            "irreversible": bool(detail.get("irreversible"))}
