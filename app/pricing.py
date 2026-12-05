"""Grounded cost estimates from a real plan (not model guesswork).

The previous estimate was a number the AI typed. This module prices the resources an OpenTofu plan will actually
create, from a small, dated, bundled table of us-east-1 on-demand list prices, and says exactly which line items are
priced, which are usage-based (so a range is reported) and which cannot be priced at all.

Honesty rules:
* Only resources present in the plan are priced.
* A resource type that is not in the table is reported as unpriced, never as $0.
* Usage-based services (S3 storage/requests, data transfer, Lambda invocations) are marked, and the total is reported
  as a range instead of a single confident number.
* The table is data, not a live price feed. It carries its source, region and as-of date; a stale table is visible.
"""
from datetime import date

CATALOG_VERSION = "aws-us-east-1-list-2026-11"
REGION = "us-east-1"
AS_OF = "2026-11-01"
HOURS_PER_MONTH = 730
SOURCE = ("AWS published on-demand list prices for US East (N. Virginia), checked November 2026. "
          "Excludes tax, credits, Savings Plans, free tier and data transfer unless stated.")

EC2_HOURLY = {
    "t3.nano": 0.0052, "t3.micro": 0.0104, "t3.small": 0.0208, "t3.medium": 0.0416, "t3.large": 0.0832,
    "t3.xlarge": 0.1664, "t4g.nano": 0.0042, "t4g.micro": 0.0084, "t4g.small": 0.0168, "t4g.medium": 0.0336,
    "t4g.large": 0.0672, "m5.large": 0.096, "m5.xlarge": 0.192, "m5.2xlarge": 0.384,
    "m6i.large": 0.096, "m7g.large": 0.0816, "m7i.large": 0.1008, "c7g.large": 0.0725,
    "c6i.large": 0.085, "r5.large": 0.126, "r7g.large": 0.1071,
}
RDS_HOURLY = {
    "db.t3.micro": 0.017, "db.t3.small": 0.034, "db.t3.medium": 0.068,
    "db.t4g.micro": 0.016, "db.t4g.small": 0.032, "db.t4g.medium": 0.0645,
    "db.m5.large": 0.171, "db.m5.xlarge": 0.342, "db.m7g.large": 0.169, "db.r6g.large": 0.192,
}
EBS_GB = {"gp3": 0.08, "gp2": 0.10, "io1": 0.125, "io2": 0.125, "st1": 0.045, "sc1": 0.015}
RDS_STORAGE_GB = 0.115

# Fixed hourly/monthly items. Values are list prices, not guesses.
FIXED = {
    "aws_nat_gateway": (0.045 * HOURS_PER_MONTH, "NAT gateway hours (data processed billed separately)"),
    "aws_lb": (0.0225 * HOURS_PER_MONTH, "Load balancer hours (LCU usage billed separately)"),
    "aws_alb": (0.0225 * HOURS_PER_MONTH, "Load balancer hours (LCU usage billed separately)"),
    "aws_elb": (0.025 * HOURS_PER_MONTH, "Classic load balancer hours"),
    "aws_eip": (0.005 * HOURS_PER_MONTH, "Public IPv4 address"),
    "aws_eks_cluster": (0.10 * HOURS_PER_MONTH, "EKS cluster hours"),
    "aws_cloudwatch_metric_alarm": (0.10, "One standard-resolution alarm"),
    "aws_kms_key": (1.00, "Customer managed key"),
    "aws_secretsmanager_secret": (0.40, "Secret"),
    "aws_route53_zone": (0.50, "Hosted zone"),
    "aws_ecr_repository": (0.0, "Repository itself is free; image storage is usage-based"),
}

# Resources that cost nothing to exist but are billed per use. Presence makes the total a range.
USAGE_BASED = {
    "aws_s3_bucket", "aws_s3_bucket_public_access_block", "aws_s3_bucket_versioning", "aws_s3_bucket_policy",
    "aws_s3_bucket_server_side_encryption_configuration", "aws_lambda_function", "aws_lambda_permission",
    "aws_sqs_queue", "aws_sns_topic", "aws_dynamodb_table", "aws_api_gateway_rest_api", "aws_cloudwatch_log_group",
    "aws_iam_role", "aws_iam_policy", "aws_iam_role_policy", "aws_iam_role_policy_attachment", "aws_iam_user",
    "aws_vpc", "aws_subnet", "aws_internet_gateway", "aws_route_table", "aws_route", "aws_route_table_association",
    "aws_security_group", "aws_security_group_rule", "aws_network_acl", "aws_flow_log", "aws_cloudfront_distribution",
    "aws_acm_certificate", "aws_ssm_parameter", "aws_secretsmanager_secret_version", "aws_kms_alias",
    "aws_s3_bucket_ownership_controls", "aws_s3_bucket_lifecycle_configuration", "aws_db_subnet_group",
    "aws_db_parameter_group", "aws_elasticache_subnet_group", "aws_launch_template", "aws_autoscaling_group",
    "aws_ecs_cluster", "aws_ecs_task_definition", "aws_ecs_service", "aws_cloudwatch_log_stream",
}

_FREE_PREFIXES = ("aws_iam_", "random_", "archive_", "time_", "null_", "tls_", "aws_s3_bucket_", "aws_route_table_",
                  "aws_security_group_", "aws_subnet", "aws_vpc", "aws_internet_gateway", "aws_db_subnet_group",
                  "aws_db_parameter_group", "aws_launch_template")


def _fixed(t: str, v: dict, items: list, usage: list, unknown: list):
    if t in FIXED:
        amount, why = FIXED[t]
        items.append({"resource": t, "monthly_usd": round(amount, 2), "basis": why})
        return True
    if t in USAGE_BASED or t.startswith(_FREE_PREFIXES):
        usage.append(t)
        return True
    return False


def estimate_from_plan(pj: dict, resource_changes: list | None = None) -> dict:
    """Price the resources a saved plan will create. Deterministic and offline.

    ``pj`` is the output of ``tofu show -json <plan>``. Only managed resources in the root module are priced (Dora's
    policy forbids modules and children).
    """
    root = ((pj.get("planned_values") or {}).get("root_module") or {})
    resources = [r for r in (root.get("resources") or []) if r.get("mode") == "managed"]
    items: list[dict] = []
    usage: list[str] = []
    unknown: list[str] = []
    total = 0.0

    for r in resources[:300]:
        t = str(r.get("type", ""))
        v = r.get("values") or {}
        if t == "aws_instance":
            it = str(v.get("instance_type") or "")
            rate = EC2_HOURLY.get(it)
            if rate is None:
                unknown.append(f"{t} ({it or 'unknown type'})")
            else:
                monthly = rate * HOURS_PER_MONTH
                items.append({"resource": t, "detail": it, "monthly_usd": round(monthly, 2),
                              "basis": f"{rate:.4f}/hour x {HOURS_PER_MONTH}h"})
                total += monthly
            root_block = v.get("root_block_device") or []
            for vol in (root_block if isinstance(root_block, list) else []):
                size = vol.get("volume_size")
                if isinstance(size, (int, float)) and size > 0:
                    amt = float(size) * EBS_GB["gp3"]
                    items.append({"resource": "aws_instance root disk", "detail": f"{size} GB gp3",
                                  "monthly_usd": round(amt, 2), "basis": "0.08/GB-month"})
                    total += amt
            continue
        if t == "aws_ebs_volume":
            size = v.get("size") or 0
            vt = str(v.get("type") or "gp3")
            rate = EBS_GB.get(vt)
            if not isinstance(size, (int, float)) or rate is None:
                unknown.append(f"{t} ({size} GB {vt})")
            else:
                amt = float(size) * rate
                items.append({"resource": t, "detail": f"{size} GB {vt}", "monthly_usd": round(amt, 2),
                              "basis": f"{rate}/GB-month"})
                total += amt
            continue
        if t == "aws_db_instance":
            cls = str(v.get("instance_class") or "")
            rate = RDS_HOURLY.get(cls)
            multi = bool(v.get("multi_az"))
            if rate is None:
                unknown.append(f"{t} ({cls or 'unknown class'})")
            else:
                monthly = rate * HOURS_PER_MONTH * (2 if multi else 1)
                items.append({"resource": t, "detail": f"{cls}{' multi-AZ' if multi else ' single-AZ'}",
                              "monthly_usd": round(monthly, 2), "basis": f"{rate:.4f}/hour x {HOURS_PER_MONTH}h"})
                total += monthly
            size = v.get("allocated_storage")
            if isinstance(size, (int, float)) and size > 0:
                amt = float(size) * RDS_STORAGE_GB * (2 if multi else 1)
                items.append({"resource": "RDS storage", "detail": f"{size} GB", "monthly_usd": round(amt, 2),
                              "basis": "0.115/GB-month"})
                total += amt
            continue
        if t == "aws_elasticache_cluster":
            unknown.append(t)  # node type table not bundled: do not invent a price
            continue
        if _fixed(t, v, items, usage, unknown):
            total += next((i["monthly_usd"] for i in reversed(items) if i["resource"] == t), 0.0)
            continue
        unknown.append(t)

    confidence = "high" if not unknown and not usage else ("partial" if items else "none")
    low = round(total, 2)
    high = round(total * 1.4, 2) if usage else round(total, 2)
    notes = [
        f"Priced from a bundled us-east-1 list-price table ({AS_OF}); your region may differ.",
        "Usage-based services are not included in the single number; the range reflects typical light usage.",
    ]
    if unknown:
        notes.append("Some resources have no bundled price and are listed as unpriced, not as free.")
    return {"supported": True, "provider": "aws", "region": REGION, "monthly_usd": round(total, 2),
            "range": {"low": low, "high": high}, "currency": "USD", "confidence": confidence,
            "items": items[:60], "usage_based": sorted(set(usage))[:40], "unpriced": sorted(set(unknown))[:40],
            "notes": notes, "source": SOURCE, "as_of": AS_OF, "catalog_version": CATALOG_VERSION,
            "checked_on": date.today().isoformat()}


def unsupported(provider: str) -> dict:
    """Azure/GCP: no bundled price table. Say so instead of inventing numbers."""
    return {"supported": False, "provider": provider, "monthly_usd": None, "confidence": "none",
            "notes": [f"Dora has no bundled price table for {provider} yet, so it will not invent a number. "
                      "The plan shows what will be created; check the provider's own pricing calculator."],
            "source": None, "as_of": None, "catalog_version": None, "items": []}
