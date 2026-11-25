"""Alert intake, deduplication, incident timeline, correlation and triage hints.

Dora triages; it does not remediate incidents. Hypotheses are rule-based and carry a confidence and the evidence they
rest on. "Unknown" is a valid and frequent answer. There is no autonomous remediation of any incident in v1.

Supported payloads: generic JSON, Prometheus Alertmanager webhook, Amazon CloudWatch alarm delivered through SNS
(Notification messages only; SubscriptionConfirmation is refused, because following the SubscribeURL from an
unauthenticated request would be server-side request forgery; confirm subscriptions manually in the AWS console).
"""
import hashlib
import json
from datetime import timedelta
from . import models, risk, secretscan

SEVERITIES = ("critical", "high", "medium", "low", "info")
_SEV_MAP = {"critical": "critical", "page": "critical", "p1": "critical", "error": "high", "high": "high", "p2": "high",
            "warning": "medium", "warn": "medium", "medium": "medium", "p3": "medium", "low": "low", "p4": "low",
            "info": "info", "none": "info"}
DEDUP_WINDOW = timedelta(hours=24)
RUNBOOKS = {
    "cpu": ["Check recent deploys and traffic for the resource.", "Compare CPU with request rate; a rise without "
            "traffic suggests a runaway process.", "Scale out only through a reviewed plan."],
    "memory": ["Look for a memory leak after the most recent deploy.", "Check OOM kills in system logs."],
    "disk": ["Find the largest growing paths (logs, temp files).", "Extend the volume or rotate logs through a plan."],
    "5xx": ["Check upstream dependencies and recent config changes.", "Compare error rate with the deploy timeline."],
    "latency": ["Check database and dependency latency.", "Look for saturation (CPU, connections, queue depth)."],
    "down": ["Confirm from a second vantage point before acting.", "Check the provider status page and recent changes."],
    "certificate": ["Check certificate expiry and the renewal job."],
}


MAX_PAYLOAD_CHARS = 20000


def _redact(obj):
    """Store a redacted copy of the alert payload, capped in size.

    Oversized payloads are not cut mid-JSON (that would not parse); a redacted text excerpt is kept instead."""
    s = json.dumps(obj, default=str)
    if len(s) > MAX_PAYLOAD_CHARS:
        return {"truncated": True, "original_chars": len(s), "excerpt": secretscan.redact(s[:MAX_PAYLOAD_CHARS])[0]}
    red = secretscan.redact(s)[0]
    try:
        out = json.loads(red)
    except ValueError:
        return {"truncated": False, "excerpt": red}
    return out if isinstance(out, (dict, list)) else {}


def _sev(v) -> str:
    return _SEV_MAP.get(str(v or "").lower(), "medium")


def _fp(*parts) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()


def normalize(source: str, payload: dict) -> list[dict]:
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    if source == "alertmanager":
        out = []
        for a in (payload.get("alerts") or [])[:100]:
            lab, ann = a.get("labels") or {}, a.get("annotations") or {}
            name = lab.get("alertname", "alert")
            hint = lab.get("instance") or lab.get("pod") or lab.get("service") or lab.get("job") or ""
            out.append({"title": (ann.get("summary") or name)[:300], "severity": _sev(lab.get("severity")),
                        "status": "resolved" if a.get("status") == "resolved" else "firing",
                        "resource_hint": str(hint)[:400], "external_id": a.get("fingerprint", ""),
                        "fingerprint": _fp("am", name, hint), "payload": a})
        return out
    if source == "cloudwatch":
        if payload.get("Type") == "SubscriptionConfirmation":
            raise ValueError("SNS subscription confirmations are not followed automatically; confirm in the AWS console")
        msg = payload.get("Message", payload)
        if isinstance(msg, str):
            try:
                msg = json.loads(msg)
            except ValueError:
                raise ValueError("SNS Message is not CloudWatch alarm JSON")
        name = msg.get("AlarmName") or "cloudwatch-alarm"
        dims = (msg.get("Trigger") or {}).get("Dimensions") or []
        hint = next((d.get("value") for d in dims if d.get("value")), "")
        state = msg.get("NewStateValue", "ALARM")
        return [{"title": (msg.get("AlarmDescription") or name)[:300],
                 "severity": "high" if state == "ALARM" else "info",
                 "status": "resolved" if state == "OK" else "firing", "resource_hint": str(hint)[:400],
                 "external_id": msg.get("AlarmArn", ""), "fingerprint": _fp("cw", name, hint), "payload": msg}]
    if source == "generic":
        title = str(payload.get("title") or "").strip()
        if not title:
            raise ValueError("generic alert needs a title")
        hint = str(payload.get("resource") or "")[:400]
        return [{"title": title[:300], "severity": _sev(payload.get("severity")),
                 "status": "resolved" if str(payload.get("status", "")).lower() == "resolved" else "firing",
                 "resource_hint": hint, "external_id": str(payload.get("id") or "")[:200],
                 "fingerprint": payload.get("fingerprint") and _fp("g", payload["fingerprint"]) or _fp("g", title, hint),
                 "payload": payload}]
    raise ValueError("source must be generic, alertmanager or cloudwatch")


def _event(db, inc, kind, actor=None, **detail):
    db.add(models.IncidentEvent(org_id=inc.org_id, incident_id=inc.id, kind=kind, actor_user_id=actor, detail=detail))


def correlate(db, org_id: int, hint: str) -> dict:
    """Match the alert's resource hint to observed inventory (exact id or name only) and collect recent changes."""
    matched = []
    if hint:
        q = db.query(models.InventoryResource).filter(models.InventoryResource.org_id == org_id,
                                                      (models.InventoryResource.native_id == hint) |
                                                      (models.InventoryResource.name == hint))
        matched = q.limit(5).all()
    since = models.now() - timedelta(hours=24)
    inv_changes = []
    for r in matched:
        for c in db.query(models.InventoryChange).filter(models.InventoryChange.resource_id == r.id,
                                                         models.InventoryChange.ts >= since).limit(10).all():
            inv_changes.append({"resource": r.name, "kind": c.kind, "ts": c.ts.isoformat(), "diff_keys": sorted(c.diff)})
    acct = matched[0].account_id if matched else None
    plans = risk.recent_changes(db, org_id, acct, hours=24)
    return {"matched_resources": [{"id": r.id, "name": r.name, "type": r.rtype, "account_id": r.account_id,
                                   "region": r.region} for r in matched],
            "match_basis": "exact native id or name" if matched else ("no inventory match for the alert's resource"
                                                                       if hint else "alert names no resource"),
            "recent_inventory_changes": inv_changes, "recent_plans": plans,
            "recent_plans_scope": "same account" if acct else "whole organization (no resource match)"}


def hypotheses(title: str, ctx: dict) -> list[dict]:
    out = []
    if ctx["recent_plans"]:
        p = ctx["recent_plans"][0]
        out.append({"text": f"A change Dora executed recently (plan #{p['plan_id']} '{p['title']}', {p['status']}) "
                            "may be related.", "confidence": "medium" if ctx["matched_resources"] else "low",
                    "evidence": {"plan_id": p["plan_id"], "approved_at": p["approved_at"]}})
    if ctx["recent_inventory_changes"]:
        c = ctx["recent_inventory_changes"][0]
        what = "first observed" if c["kind"] == "created" else ("no longer observed" if c["kind"] == "deleted"
                                                                 else "observed with a configuration change")
        out.append({"text": f"Discovery recorded {c['resource']} as {what} at {c['ts'][:16]} UTC (within 24h).",
                    "confidence": "medium",
                    "evidence": c})
    if not out:
        out.append({"text": "No recent change in Dora's records explains this. Cause unknown; changes made outside "
                            "Dora are not visible here.", "confidence": "low", "evidence": {}})
    return out


def runbook(title: str) -> list[str]:
    t = title.lower()
    steps = []
    for k, v in RUNBOOKS.items():
        if k in t or (k == "5xx" and ("500" in t or "error rate" in t)) or (k == "down" and "unreachable" in t):
            steps += v
    return steps or ["Confirm the alert is real (second signal or vantage point).", "Check what changed recently.",
                     "Assign an owner and record actions in the timeline."]


def ingest(db, org_id: int, source: str, payload: dict) -> list[dict]:
    out = []
    for a in normalize(source, payload):
        since = models.now() - DEDUP_WINDOW
        inc = db.query(models.Incident).filter(models.Incident.org_id == org_id,
                                               models.Incident.fingerprint == a["fingerprint"],
                                               models.Incident.status != "resolved",
                                               models.Incident.opened >= since).first()
        if inc is None and a["status"] == "resolved":
            out.append({"incident_id": None, "deduplicated": False, "ignored": "resolved alert with no open incident"})
            continue
        new = inc is None
        if new:
            ctx = correlate(db, org_id, a["resource_hint"])
            inc = models.Incident(org_id=org_id, fingerprint=a["fingerprint"], title=a["title"], severity=a["severity"],
                                  status="open", context=ctx, hypotheses=hypotheses(a["title"], ctx), alert_count=0)
            db.add(inc)
            db.flush()
            _event(db, inc, "opened", source=source, severity=a["severity"])
            models.audit(db, org_id, None, "incident.opened", incident_id=inc.id, source=source, severity=a["severity"])
        al = models.Alert(org_id=org_id, source=source, external_id=a["external_id"], fingerprint=a["fingerprint"],
                          severity=a["severity"], status=a["status"], title=a["title"],
                          resource_hint=a["resource_hint"], payload=_redact(a["payload"]), incident_id=inc.id)
        db.add(al)
        inc.alert_count = (inc.alert_count or 0) + 1
        if SEVERITIES.index(a["severity"]) < SEVERITIES.index(inc.severity):
            inc.severity = a["severity"]
        _event(db, inc, "alert", source=source, status=a["status"], title=a["title"])
        if a["status"] == "resolved":
            # Never auto-resolve: the source says it recovered; a human confirms and closes.
            _event(db, inc, "note", text="Source reports the alert resolved. A human must confirm and resolve.")
        db.commit()
        out.append({"incident_id": inc.id, "deduplicated": not new})
    return out


TRANSITIONS = {"open": {"acknowledged", "mitigated", "resolved"}, "acknowledged": {"mitigated", "resolved"},
               "mitigated": {"resolved", "acknowledged"}, "resolved": {"open"}}


def set_status(db, user, inc, status: str, note: str = ""):
    if status not in TRANSITIONS.get(inc.status, set()):
        raise ValueError(f"cannot go from {inc.status} to {status}")
    prev, inc.status = inc.status, status
    if status == "acknowledged" and not inc.acknowledged_at:
        inc.acknowledged_at = models.now()
        inc.owner_user_id = inc.owner_user_id or user.id
    if status == "resolved":
        inc.resolved_at = models.now()
    elif status == "open":
        inc.resolved_at = None
    _event(db, inc, "status", user.id, before=prev, after=status, note=note[:2000])
    models.audit(db, inc.org_id, user.id, "incident.status", incident_id=inc.id, before=prev, after=status)
    db.commit()


def postmortem_draft(db, inc) -> str:
    ev = db.query(models.IncidentEvent).filter_by(incident_id=inc.id).order_by(models.IncidentEvent.id).all()
    lines = [f"# Postmortem draft: {inc.title}", "", "Status: DRAFT generated from Dora's records. Edit before sharing.",
             "", f"- Severity: {inc.severity}", f"- Opened: {inc.opened.isoformat()}",
             f"- Resolved: {inc.resolved_at.isoformat() if inc.resolved_at else 'not resolved'}", "", "## Timeline", ""]
    for e in ev:
        d = e.detail or {}
        lines.append(f"- {e.ts.isoformat()} {e.kind}: " + ", ".join(f"{k}={v}" for k, v in d.items())[:300])
    lines += ["", "## Hypotheses considered", ""] + [f"- ({h['confidence']}) {h['text']}" for h in inc.hypotheses or []]
    lines += ["", "## Root cause", "", "To be written by the incident owner.", "", "## Action items", "", "- "]
    return "\n".join(lines)


def serialize(inc, events=None, alerts=None) -> dict:
    d = {"id": inc.id, "title": inc.title, "severity": inc.severity, "status": inc.status,
         "owner_user_id": inc.owner_user_id, "alert_count": inc.alert_count, "opened": inc.opened.isoformat(),
         "acknowledged_at": inc.acknowledged_at.isoformat() if inc.acknowledged_at else None,
         "resolved_at": inc.resolved_at.isoformat() if inc.resolved_at else None,
         "context": inc.context, "hypotheses": inc.hypotheses, "runbook": runbook(inc.title),
         "autonomous_remediation": False}
    if events is not None:
        d["timeline"] = [{"ts": e.ts.isoformat(), "kind": e.kind, "actor_user_id": e.actor_user_id, "detail": e.detail}
                         for e in events]
    if alerts is not None:
        d["alerts"] = [{"id": a.id, "source": a.source, "status": a.status, "severity": a.severity, "title": a.title,
                        "resource_hint": a.resource_hint, "received": a.received.isoformat()} for a in alerts]
    return d
