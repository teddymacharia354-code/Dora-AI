"""The template library: real, backend-executable automation definitions.

Templates are data, not frontend cards. Each one is a validated definition the same engine runs, so a template cannot
claim a capability the backend does not have. Descriptions state exactly what is read, and where a provider API is not
yet wired (billing data, cloud event history, CloudWatch metrics), the text says so instead of implying it.
"""
from . import models
from .automation_spec import validate_definition

# key, category, title, description, level, targets, steps, schedule
_T = [
    {
        "key": "infra-health-daily", "category": "Infrastructure health", "sort": 10,
        "title": "Daily infrastructure health check",
        "description": ("Reads EC2 instances and security groups, investigates what looks unhealthy or risky, and "
                        "writes a report. Read-only: nothing is changed."),
        "level": 1, "targets": ["ec2", "security_groups"],
        "schedule": {"kind": "daily", "time": "08:00", "timezone": "UTC"},
        "steps": [
            {"type": "inspect", "target": "ec2"},
            {"type": "inspect", "target": "security_groups"},
            {"type": "analyze", "focus": "unhealthy instances, unusual states and risky network exposure"},
            {"type": "report"}, {"type": "notify"},
        ],
    },
    {
        "key": "security-posture-daily", "category": "Security", "sort": 20,
        "title": "Security posture review",
        "description": ("Checks bucket privacy and encryption, security groups open to the world and the account "
                        "identity, then investigates the findings. Read-only."),
        "level": 1, "targets": ["identity", "s3", "security_groups"],
        "schedule": {"kind": "daily", "time": "07:00", "timezone": "UTC"},
        "steps": [
            {"type": "inspect", "target": "identity"},
            {"type": "inspect", "target": "s3"},
            {"type": "inspect", "target": "security_groups"},
            {"type": "analyze", "focus": "public exposure, missing encryption and overly permissive rules"},
            {"type": "report"}, {"type": "notify"},
        ],
    },
    {
        "key": "public-exposure-watch", "category": "Security", "sort": 21,
        "title": "Public exposure watch",
        "description": ("Every six hours, looks for storage buckets without a full public-access block and security "
                        "groups open to 0.0.0.0/0 or ::/0. Notifies you. Read-only."),
        "level": 1, "targets": ["s3", "security_groups"],
        "schedule": {"kind": "interval", "minutes": 360, "timezone": "UTC"},
        "steps": [
            {"type": "inspect", "target": "s3"},
            {"type": "inspect", "target": "security_groups"},
            {"type": "analyze", "focus": "anything reachable from the public internet"},
            {"type": "report"}, {"type": "notify", "message": "Public exposure check finished"},
        ],
    },
    {
        "key": "resource-inventory-weekly", "category": "Reporting", "sort": 30,
        "title": "Weekly resource inventory",
        "description": ("Lists buckets, instances, databases and their regions so you have a stable inventory. "
                        "Read-only and does not need an AI provider."),
        "level": 1, "targets": ["s3", "ec2", "rds"],
        "schedule": {"kind": "weekly", "weekday": 1, "time": "08:00", "timezone": "UTC"},
        "steps": [{"type": "inspect", "target": "s3"}, {"type": "inspect", "target": "ec2"},
                  {"type": "inspect", "target": "rds"}, {"type": "report"}],
    },
    {
        "key": "cost-review-weekly", "category": "Cost", "sort": 40,
        "title": "Weekly cost review",
        "description": ("Reviews your resource inventory for likely waste: stopped instances still attached to "
                        "storage, databases without backups, oversized classes. It does NOT read your AWS bill — no "
                        "billing API is connected yet, so cost figures are always labelled as estimates."),
        "level": 1, "targets": ["ec2", "rds", "s3"],
        "schedule": {"kind": "weekly", "weekday": 1, "time": "09:00", "timezone": "UTC"},
        "steps": [
            {"type": "inspect", "target": "ec2"}, {"type": "inspect", "target": "rds"},
            {"type": "analyze", "focus": "likely cost waste, idle or duplicated resources, right-sizing"},
            {"type": "report"}, {"type": "notify"},
        ],
    },
    {
        "key": "backup-verification-daily", "category": "Backups and recovery", "sort": 50,
        "title": "Backup verification",
        "description": ("Reads RDS backup retention and the latest restorable time, and lists AWS Backup vaults with "
                        "their most recent recovery points. Reports databases with no usable backup. Read-only."),
        "level": 1, "targets": ["rds", "backups"],
        "schedule": {"kind": "daily", "time": "06:00", "timezone": "UTC"},
        "steps": [
            {"type": "inspect", "target": "rds"}, {"type": "inspect", "target": "backups"},
            {"type": "analyze", "focus": "missing, failed or too-short backup retention"},
            {"type": "report"}, {"type": "notify"},
        ],
    },
    {
        "key": "idle-resources-weekly", "category": "Cost", "sort": 41,
        "title": "Idle resource investigation",
        "description": ("Finds instances that are stopped, untagged or appear unused and explains what it can see. It "
                        "does not read CloudWatch metrics yet, so utilisation claims are limited to instance state "
                        "and tags. Never terminates anything."),
        "level": 1, "targets": ["ec2"],
        "schedule": {"kind": "weekly", "weekday": 5, "time": "15:00", "timezone": "UTC"},
        "steps": [
            {"type": "inspect", "target": "ec2"},
            {"type": "analyze", "focus": "idle, stopped or untagged instances and what to check before acting"},
            {"type": "report"}, {"type": "notify"},
        ],
    },
    {
        "key": "weekly-cloud-report", "category": "Reporting", "sort": 31,
        "title": "Weekly cloud report",
        "description": ("One weekly digest: identity, buckets, instances, databases, security groups, findings and "
                        "recommendations. Read-only."),
        "level": 1, "targets": ["identity", "s3", "ec2", "rds", "security_groups"],
        "schedule": {"kind": "weekly", "weekday": 1, "time": "07:30", "timezone": "UTC"},
        "steps": [
            {"type": "inspect", "target": "identity"}, {"type": "inspect", "target": "s3"},
            {"type": "inspect", "target": "ec2"}, {"type": "inspect", "target": "rds"},
            {"type": "inspect", "target": "security_groups"},
            {"type": "analyze", "focus": "health, security, cost observations and outstanding recommendations"},
            {"type": "report"}, {"type": "notify"},
        ],
    },
    {
        "key": "change-review-daily", "category": "Operations", "sort": 60,
        "title": "Configuration change review",
        "description": ("Compares today's configuration with what it saw in previous reports and flags notable "
                        "differences. Dora does not receive cloud event streams, so this is a scheduled comparison, "
                        "not real-time change detection."),
        "level": 1, "targets": ["ec2", "security_groups", "rds"],
        "schedule": {"kind": "daily", "time": "18:00", "timezone": "UTC"},
        "steps": [
            {"type": "inspect", "target": "security_groups"}, {"type": "inspect", "target": "ec2"},
            {"type": "inspect", "target": "rds"},
            {"type": "analyze", "focus": "differences from the previous run and anything newly exposed"},
            {"type": "report"},
        ],
    },
    {
        "key": "remediation-plan", "category": "Operations", "sort": 70,
        "title": "Prepare a remediation plan",
        "description": ("Inspects bucket privacy, then asks Dora to draft an OpenTofu plan that fixes what it found. "
                        "The plan is only prepared: it waits for your approval in Plans and is never applied by the "
                        "automation. Needs an AI provider on the server."),
        "level": 2, "targets": ["s3"], "can_plan": True,
        "schedule": {"kind": "weekly", "weekday": 2, "time": "09:00", "timezone": "UTC"},
        "steps": [
            {"type": "inspect", "target": "s3"},
            {"type": "analyze", "focus": "which buckets lack public-access blocks or encryption"},
            {"type": "propose_plan", "workspace": "automation-remediation",
             "intent": "Private-by-default remediation for the S3 buckets identified in this run: block all public "
                       "access and enable default encryption. Do not delete or recreate any bucket."},
            {"type": "report"},
        ],
    },
]

CATEGORIES = ["Monitoring", "Security", "Cost", "Infrastructure health", "Backups and recovery", "Compliance",
              "Operations", "Reporting"]


def definitions() -> list[dict]:
    """The catalog as validated definitions (account and region are filled in when a user activates one)."""
    out = []
    for t in _T:
        raw = {"name": t["title"], "description": t["description"], "provider": "aws",
               "permission_level": t["level"], "scope": {"targets": t["targets"]},
               "trigger": {"kind": "schedule", "schedule": t["schedule"]},
               "steps": t["steps"], "approval": {"mode": "plan_requires_approval" if t["level"] >= 2 else "none"}}
        clean, errors = validate_definition(raw)
        if errors:  # a template that does not validate must never ship
            raise RuntimeError(f"automation template {t['key']} is invalid: {errors}")
        out.append({**t, "definition": clean, "read_only": t["level"] == 1, "requires_approval": t["level"] >= 2})
    return out


def ensure_seeded(db) -> int:
    """Insert or update template rows. Idempotent, so tests and existing installs both work."""
    n = 0
    for t in definitions():
        row = db.query(models.AutomationTemplate).filter_by(key=t["key"]).first()
        if row is None:
            row = models.AutomationTemplate(key=t["key"], category=t["category"], title=t["title"],
                                            description=t["description"], provider="aws",
                                            definition=t["definition"], sort=t["sort"])
            db.add(row)
        row.version = 1
        row.category, row.title, row.description = t["category"], t["title"], t["description"]
        row.definition, row.sort = t["definition"], t["sort"]
        row.read_only, row.can_plan = bool(t["read_only"]), bool(t.get("can_plan"))
        row.requires_approval = bool(t["requires_approval"])
        row.updated = models.now()
        n += 1
    db.commit()
    return n
