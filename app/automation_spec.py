"""Automation definitions: validation, normalization and scheduling.

An automation is a *typed* workflow, never generated code. The AI may propose a definition, but this module decides
what is valid: which step types exist, what parameters they take, which permission level they need, which cloud
targets a provider supports, and what schedule means in a real timezone. Nothing here talks to a model or a cloud.
"""
import re
from datetime import datetime, time as dtime, timedelta, timezone, date
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

SCHEMA = 1
NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.:&()'/-]{1,118}$")
WORKSPACE_NAME_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{1,58}[a-z0-9]$")
STEP_TYPES = ("inspect", "analyze", "report", "notify", "propose_plan")
PROVIDERS = ("aws", "azure", "gcp")

TARGETS = {
    "aws": ("identity", "s3", "ec2", "security_groups", "rds", "backups"),
    "azure": ("identity", "resource_groups", "storage_accounts", "vms", "nsgs"),
    "gcp": ("identity", "buckets", "instances", "firewalls"),
}
TARGETS = {provider: (*targets, "dii_observations") for provider, targets in TARGETS.items()}
TARGET_LABEL = {
    "dii_observations": "Cached infrastructure observations",
    "identity": "Account identity", "s3": "S3 buckets", "ec2": "EC2 instances",
    "security_groups": "Security groups", "rds": "RDS databases", "backups": "Backup vaults and recovery points",
    "resource_groups": "Resource groups", "storage_accounts": "Storage accounts", "vms": "Virtual machines",
    "nsgs": "Network security groups", "buckets": "Cloud Storage buckets", "instances": "Compute instances",
    "firewalls": "Firewall rules",
}

# A step type's minimum permission level. Read-only automations can never plan; plan-only can; execution needs level 3.
STEP_LEVEL = {"inspect": 1, "analyze": 1, "report": 1, "notify": 1, "propose_plan": 2}

LEVEL_LABEL = {1: "Read-only", 2: "Plan-only", 3: "Approval-gated execution"}
LEVEL_DESC = {
    1: "Inspects your cloud and reports. It cannot change anything.",
    2: "Inspects and prepares change plans for your review. It cannot apply them.",
    3: "Inspects, prepares plans and asks for your approval. Nothing runs without that approval.",
}

SCHEDULE_KINDS = ("daily", "weekly", "monthly", "interval", "once")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
LIMITS = {"max_steps": (1, 20, 12), "timeout_seconds": (60, 3600, 900), "max_runs_per_day": (1, 96, 24)}
TRIGGER_KINDS = ("schedule", "manual")


class SpecError(ValueError):
    pass


def _clamp(value, lo, hi, default):
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _time(value, default="08:00") -> str:
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(value or "").strip())
    if not m:
        return default
    h, mi = int(m.group(1)), int(m.group(2))
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return default
    return f"{h:02d}:{mi:02d}"


def tz(name) -> ZoneInfo:
    try:
        return ZoneInfo(str(name or "UTC"))
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def normalize_schedule(raw: dict | None) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    kind = str(raw.get("kind") or "daily").lower()
    if kind not in SCHEDULE_KINDS:
        kind = "daily"
    out = {"kind": kind, "timezone": str(raw.get("timezone") or "UTC")[:64]}
    tz(out["timezone"])  # resolves the fallback; a bogus name becomes UTC
    if kind in ("daily", "weekly", "monthly"):
        out["time"] = _time(raw.get("time"))
    if kind == "weekly":
        out["weekday"] = _clamp(raw.get("weekday"), 1, 7, 1)
    if kind == "monthly":
        out["day"] = _clamp(raw.get("day"), 1, 28, 1)
    if kind == "interval":
        out["minutes"] = _clamp(raw.get("minutes"), 15, 10080, 60)
    if kind == "once":
        at = str(raw.get("at") or "")
        try:
            out["at"] = datetime.fromisoformat(at.replace("Z", "+00:00")).isoformat()
        except ValueError:
            out["at"] = ""
    return out


def describe_schedule(schedule: dict) -> str:
    s = normalize_schedule(schedule)
    zone = s["timezone"]
    if s["kind"] == "daily":
        return f"Every day at {s['time']} ({zone})"
    if s["kind"] == "weekly":
        return f"Every {WEEKDAYS[s['weekday'] - 1]} at {s['time']} ({zone})"
    if s["kind"] == "monthly":
        return f"Every month on day {s['day']} at {s['time']} ({zone})"
    if s["kind"] == "interval":
        m = s["minutes"]
        return f"Every {m} minutes" if m < 60 else f"Every {m // 60} hour{'s' if m >= 120 else ''}"
    if s["kind"] == "once":
        return f"Once, at {s.get('at') or 'a time that still needs setting'} ({zone})"
    return "Manual only"


def next_run(schedule: dict, after: datetime | None = None) -> datetime | None:
    """The next UTC datetime this schedule fires, computed in its own timezone.

    Deterministic and DST-safe: the local wall-clock time is resolved by zoneinfo, so a daily 08:00 automation stays
    at 08:00 local across a DST change instead of drifting by an hour.
    """
    s = normalize_schedule(schedule)
    zone = tz(s["timezone"])
    now = (after or datetime.now(timezone.utc))
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(zone)
    if s["kind"] == "once":
        try:
            at = datetime.fromisoformat(s["at"])
        except (ValueError, TypeError):
            return None
        if at.tzinfo is None:
            at = at.replace(tzinfo=zone)
        return at.astimezone(timezone.utc) if at > now else None
    if s["kind"] == "interval":
        return now + timedelta(minutes=int(s["minutes"]))
    h, mi = (int(x) for x in s["time"].split(":"))
    target = dtime(h, mi)
    if s["kind"] == "daily":
        cand = datetime.combine(local.date(), target, tzinfo=zone)
        if cand <= local:
            cand = datetime.combine(local.date() + timedelta(days=1), target, tzinfo=zone)
        return cand.astimezone(timezone.utc)
    if s["kind"] == "weekly":
        delta = (int(s["weekday"]) - local.isoweekday()) % 7
        cand = datetime.combine(local.date() + timedelta(days=delta), target, tzinfo=zone)
        if cand <= local:
            cand = cand + timedelta(days=7)
        return cand.astimezone(timezone.utc)
    # monthly: day 1..28 is deliberate, so every month has that day
    day = int(s["day"])
    year, month = local.year, local.month
    cand = datetime.combine(date(year, month, day), target, tzinfo=zone)
    if cand <= local:
        month += 1
        if month == 13:
            year, month = year + 1, 1
        cand = datetime.combine(date(year, month, day), target, tzinfo=zone)
    return cand.astimezone(timezone.utc)


def _step(raw, provider: str, level: int, idx: int) -> tuple[dict | None, str | None]:
    if not isinstance(raw, dict):
        return None, f"step {idx + 1}: must be an object"
    t = str(raw.get("type") or "").lower()
    if t not in STEP_TYPES:
        return None, f"step {idx + 1}: unsupported type {t!r}. Supported: {', '.join(STEP_TYPES)}"
    if STEP_LEVEL[t] > level:
        return None, f"step {idx + 1} ({t}) needs permission level {STEP_LEVEL[t]}, but this automation is level {level}"
    title = str(raw.get("title") or "")[:160]
    if t == "inspect":
        target = str(raw.get("target") or "").lower()
        if target not in TARGETS.get(provider, ()):
            return None, (f"step {idx + 1}: {provider} does not support inspecting {target!r}. "
                          f"Supported: {', '.join(TARGETS.get(provider, ()))}")
        return {"type": t, "title": title or f"Inspect {TARGET_LABEL.get(target, target)}", "target": target}, None
    if t == "analyze":
        focus = str(raw.get("focus") or "health, security and cost")[:240]
        return {"type": t, "title": title or "Investigate findings", "focus": focus}, None
    if t == "report":
        return {"type": t, "title": title or "Write the report"}, None
    if t == "notify":
        return {"type": t, "title": title or "Notify me", "message": str(raw.get("message") or "")[:400]}, None
    # propose_plan
    intent = str(raw.get("intent") or "").strip()[:1200]
    workspace = str(raw.get("workspace") or "").strip()[:60]
    if len(intent) < 10:
        return None, f"step {idx + 1}: a plan step needs an intent describing the change"
    if not WORKSPACE_NAME_RX.match(workspace):
        return None, (f"step {idx + 1}: plan steps need a project name (3-60 chars, lowercase letters, digits, - _)")
    return {"type": t, "title": title or "Prepare a change plan", "intent": intent, "workspace": workspace}, None


def validate_definition(raw: dict, *, provider: str | None = None, level: int | None = None,
                        account_id: int | None = None, workspace_id: int | None = None) -> tuple[dict, list[str]]:
    """Normalize a definition and return ``(clean, errors)``. Any error means it cannot be saved as-is."""
    errors: list[str] = []
    raw = raw if isinstance(raw, dict) else {}
    prov = str(provider or raw.get("provider") or "aws").lower()
    if prov not in PROVIDERS:
        errors.append(f"unsupported provider {prov!r}")
        prov = "aws"
    name = str(raw.get("name") or "").strip()
    if not NAME_RX.match(name):
        errors.append("give the automation a name of 2-120 characters (letters, digits, spaces and simple punctuation)")
    try:
        lvl = int(level if level is not None else raw.get("permission_level") or 1)
    except (TypeError, ValueError):
        lvl = 1
    if lvl not in (1, 2, 3):
        errors.append("permission level must be 1 (read-only), 2 (plan-only) or 3 (approval-gated execution)")
        lvl = 1
    scope = raw.get("scope") if isinstance(raw.get("scope"), dict) else {}
    targets = [str(t).lower() for t in (scope.get("targets") or []) if str(t).lower() in TARGETS.get(prov, ())]
    trigger_raw = raw.get("trigger") if isinstance(raw.get("trigger"), dict) else {"kind": "schedule"}
    trigger_kind = str(trigger_raw.get("kind") or "schedule").lower()
    if trigger_kind not in TRIGGER_KINDS:
        errors.append("trigger must be 'schedule' or 'manual'")
        trigger_kind = "manual"
    schedule = normalize_schedule(trigger_raw.get("schedule")) if trigger_kind == "schedule" else None
    if trigger_kind == "schedule" and schedule["kind"] == "once" and not schedule.get("at"):
        errors.append("a one-time automation needs a valid date and time")
    raw_steps = raw.get("steps") if isinstance(raw.get("steps"), list) else []
    if not raw_steps:
        errors.append("an automation needs at least one step")
    steps: list[dict] = []
    for i, s in enumerate(raw_steps[:20]):
        step, err = _step(s, prov, lvl, i)
        if err:
            errors.append(err)
        elif step:
            steps.append(step)
    has_plan = any(s["type"] == "propose_plan" for s in steps)
    if has_plan and lvl < 2:
        errors.append("a plan step needs at least level 2 (plan-only)")
    inspected = {s["target"] for s in steps if s["type"] == "inspect"}
    if has_plan and not targets:
        # scope.targets is what the plan may be based on; without it there is nothing to enforce at planning time.
        errors.append("a plan step needs a declared scope: choose the resources this automation may read")
    elif inspected and not targets:
        # The declared scope is the read boundary the console shows, so a read-only automation must declare it too.
        errors.append("these steps read your cloud but the automation declares no scope: choose the resources it "
                      "may read")
    elif inspected:
        outside = sorted(inspected - set(targets))
        if outside:
            errors.append(f"these steps read {', '.join(outside)}, which is outside the declared scope "
                          f"({', '.join(targets)}); add them to the scope or remove the steps")
    if not any(s["type"] in ("report", "notify", "propose_plan") for s in steps):
        errors.append("add a report, notification or plan step: otherwise the run produces nothing you can read")
    limits_raw = raw.get("limits") if isinstance(raw.get("limits"), dict) else {}
    limits = {k: _clamp(limits_raw.get(k), lo, hi, default) for k, (lo, hi, default) in LIMITS.items()}
    if len(steps) > limits["max_steps"]:
        errors.append(f"this automation has {len(steps)} steps but its limit is {limits['max_steps']}")
    retry_raw = raw.get("retry") if isinstance(raw.get("retry"), dict) else {}
    retry = {"max_attempts": _clamp(retry_raw.get("max_attempts"), 1, 5, 2),
             "backoff_seconds": _clamp(retry_raw.get("backoff_seconds"), 0, 3600, 120)}
    notes_raw = raw.get("notifications") if isinstance(raw.get("notifications"), dict) else {}
    on = [str(x) for x in (notes_raw.get("on") or ["completed", "failed", "issue"]) if str(x) in
          ("completed", "failed", "issue", "approval_required")]
    approval_raw = raw.get("approval") if isinstance(raw.get("approval"), dict) else {}
    approval_mode = str(approval_raw.get("mode") or ("plan_requires_approval" if lvl >= 2 else "none"))
    if approval_mode not in ("none", "plan_requires_approval"):
        approval_mode = "plan_requires_approval" if lvl >= 2 else "none"
    clean = {
        "schema": SCHEMA, "name": name[:120], "description": str(raw.get("description") or "")[:1200],
        "provider": prov, "account_id": account_id or raw.get("account_id"),
        "workspace_id": workspace_id or raw.get("workspace_id"),
        "region": raw.get("region") or None,
        "permission_level": lvl,
        "scope": {"targets": targets},
        "trigger": {"kind": trigger_kind, **({"schedule": schedule} if schedule else {})},
        "steps": steps, "limits": limits, "retry": retry,
        "notifications": {"on": on or ["completed", "failed"]},
        "approval": {"mode": approval_mode},
        "notice": str(raw.get("notice") or "")[:400],
    }
    return clean, errors


def level_for(definition: dict) -> int:
    return max([STEP_LEVEL.get(s.get("type"), 1) for s in definition.get("steps") or []] or [1])


def summary_text(definition: dict) -> str:
    """One paragraph a non-engineer can review before activating."""
    prov = (definition.get("provider") or "").upper()
    targets = definition.get("scope", {}).get("targets") or []
    steps = definition.get("steps") or []
    sched = (definition.get("trigger") or {}).get("schedule")
    when = describe_schedule(sched) if sched else "only when you run it"
    level = definition.get("permission_level", 1)
    reads = ", ".join(TARGET_LABEL.get(t, t) for t in targets) or "no specific resources"
    does = []
    if any(s["type"] == "inspect" for s in steps):
        does.append("reads your cloud configuration")
    if any(s["type"] == "analyze" for s in steps):
        does.append("investigates what it finds")
    if any(s["type"] == "report" for s in steps):
        does.append("writes a report you can open later")
    if any(s["type"] == "notify" for s in steps):
        does.append("notifies you in Dora")
    if any(s["type"] == "propose_plan" for s in steps):
        does.append("prepares change plans for your approval (it never applies them)")
    return (f"Runs {when.lower()}. It works on {prov} ({reads}) and {', '.join(does) or 'does nothing yet'}. "
            f"Permission level: {LEVEL_LABEL[level]} — {LEVEL_DESC[level]}")


def public(definition: dict) -> dict:
    """Shape returned to the browser. Definitions contain no credentials by construction."""
    d = dict(definition or {})
    d["level_label"] = LEVEL_LABEL.get(d.get("permission_level"), "Read-only")
    d["schedule_text"] = (describe_schedule(d["trigger"]["schedule"])
                          if (d.get("trigger") or {}).get("schedule") else "Manual only")
    d["summary_text"] = summary_text(d)
    d["targets"] = [{"key": t, "label": TARGET_LABEL.get(t, t)} for t in (d.get("scope") or {}).get("targets") or []]
    return d
