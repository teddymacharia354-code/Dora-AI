"""Least-privilege derivation for plans.

Dora asks the model for ``required_permissions`` but previously did three things with them: show them, best-effort
simulate them before apply, and nothing else. This module makes them load-bearing:

1. ``derive`` turns the plan's actual resources into the cloud actions the plan needs (declared permissions plus a
   curated resource-type map), so the permission set is derived from what will really be created instead of only from
   what the model remembered to declare.
2. ``policy_document`` produces a ready-to-paste, scoped policy for that exact action set, so a customer (or Dora's
   own role) can grant only what this plan needs.
3. ``assert_allowed`` enforces an organization allowlist (``allowed_actions`` policy). An empty allowlist means the
   organization has not restricted Dora; a non-empty one is a hard backend gate applied before a plan is created and
   again before it is approved, so a model cannot talk its way past it.

This is Dora-layer enforcement. It narrows what Dora will *attempt*; the cloud account's own IAM remains the final
authority, which is why the pre-apply simulation stays in place.
"""
import fnmatch
import json
import re
from .regions import label

# Curated map: terraform resource type -> AWS actions. Deliberately explicit, so an unknown type is reported as
# underivable instead of silently treated as harmless.
AWS_ACTIONS = {
    "aws_s3_bucket": ["s3:CreateBucket", "s3:PutBucketPublicAccessBlock", "s3:PutBucketEncryption",
                      "s3:PutBucketVersioning", "s3:PutBucketTagging", "s3:ListBucket"],
    "aws_s3_bucket_public_access_block": ["s3:PutBucketPublicAccessBlock", "s3:GetBucketPublicAccessBlock"],
    "aws_s3_bucket_versioning": ["s3:PutBucketVersioning", "s3:GetBucketVersioning"],
    "aws_s3_bucket_server_side_encryption_configuration": ["s3:PutBucketEncryption", "s3:GetBucketEncryption"],
    "aws_s3_bucket_policy": ["s3:PutBucketPolicy", "s3:GetBucketPolicy"],
    "aws_s3_bucket_lifecycle_configuration": ["s3:PutLifecycleConfiguration"],
    "aws_s3_object": ["s3:PutObject", "s3:GetObject"],
    "aws_instance": ["ec2:RunInstances", "ec2:CreateTags", "ec2:DescribeInstances"],
    "aws_ebs_volume": ["ec2:CreateVolume", "ec2:DescribeVolumes", "ec2:CreateTags"],
    "aws_security_group": ["ec2:CreateSecurityGroup", "ec2:AuthorizeSecurityGroupIngress",
                           "ec2:AuthorizeSecurityGroupEgress", "ec2:CreateTags"],
    "aws_vpc": ["ec2:CreateVpc", "ec2:CreateTags"],
    "aws_subnet": ["ec2:CreateSubnet", "ec2:CreateTags"],
    "aws_internet_gateway": ["ec2:CreateInternetGateway", "ec2:AttachInternetGateway"],
    "aws_nat_gateway": ["ec2:CreateNatGateway", "ec2:AllocateAddress"],
    "aws_eip": ["ec2:AllocateAddress", "ec2:AssociateAddress"],
    "aws_route_table": ["ec2:CreateRouteTable", "ec2:CreateRoute", "ec2:AssociateRouteTable"],
    "aws_lb": ["elasticloadbalancing:CreateLoadBalancer", "elasticloadbalancing:DescribeLoadBalancers",
               "elasticloadbalancing:AddTags"],
    "aws_lb_target_group": ["elasticloadbalancing:CreateTargetGroup"],
    "aws_lb_listener": ["elasticloadbalancing:CreateListener"],
    "aws_db_instance": ["rds:CreateDBInstance", "rds:DescribeDBInstances", "rds:AddTagsToResource"],
    "aws_db_subnet_group": ["rds:CreateDBSubnetGroup"],
    "aws_dynamodb_table": ["dynamodb:CreateTable", "dynamodb:DescribeTable", "dynamodb:TagResource"],
    "aws_lambda_function": ["lambda:CreateFunction", "lambda:GetFunction", "iam:PassRole"],
    "aws_lambda_permission": ["lambda:AddPermission"],
    "aws_sqs_queue": ["sqs:CreateQueue", "sqs:GetQueueAttributes"],
    "aws_sns_topic": ["sns:CreateTopic"],
    "aws_cloudwatch_log_group": ["logs:CreateLogGroup", "logs:PutRetentionPolicy"],
    "aws_cloudwatch_metric_alarm": ["cloudwatch:PutMetricAlarm"],
    "aws_route53_zone": ["route53:CreateHostedZone"],
    "aws_acm_certificate": ["acm:RequestCertificate"],
    "aws_cloudfront_distribution": ["cloudfront:CreateDistribution"],
    "aws_eks_cluster": ["eks:CreateCluster", "iam:PassRole"],
    "aws_ecs_cluster": ["ecs:CreateCluster"],
    "aws_ecr_repository": ["ecr:CreateRepository"],
    "aws_secretsmanager_secret": ["secretsmanager:CreateSecret"],
    "aws_kms_key": ["kms:CreateKey", "kms:CreateAlias"],
    "aws_iam_role": ["iam:CreateRole", "iam:AttachRolePolicy", "iam:PassRole"],
    "aws_iam_policy": ["iam:CreatePolicy"],
    "aws_iam_role_policy_attachment": ["iam:AttachRolePolicy"],
    "aws_elasticache_cluster": ["elasticache:CreateCacheCluster"],
}

_RESOURCE_RX = re.compile(r'resource\s+"([a-z0-9_]+)"\s+"([A-Za-z0-9_-]+)"')
_ACTION_RX = re.compile(r"^[A-Za-z0-9-]+:[A-Za-z0-9*]+$")
_DESTRUCTIVE = re.compile(r"(Delete|Terminate|Remove|Revoke|Detach|Disable|Purge)", re.I)


def derive_files(files: dict, declared: list[str] | None = None) -> dict:
    """From HCL source (the proposal) -> {actions, types, underivable, provider}. Used before a plan exists."""
    types = []
    for _name, content in (files or {}).items():
        if not isinstance(content, str):
            continue
        for m in _RESOURCE_RX.finditer(content):
            types.append(m.group(1))
    types = list(dict.fromkeys(types))
    actions: list[str] = []
    underivable: list[str] = []
    for t in types:
        acts = AWS_ACTIONS.get(t)
        if acts:
            actions.extend(acts)
        else:
            underivable.append(t)
    actions.extend(a for a in (declared or []) if isinstance(a, str) and _ACTION_RX.match(a))
    return {"actions": sorted(dict.fromkeys(actions)), "types": types, "underivable": sorted(set(underivable)),
            "provider": "aws"}


def derive_plan(pj: dict, declared: list[str] | None = None) -> dict:
    """From a saved plan JSON -> the same shape, based on resources that will actually exist."""
    root = ((pj.get("planned_values") or {}).get("root_module") or {})
    types = [str(r.get("type")) for r in (root.get("resources") or []) if r.get("mode") == "managed"]
    types = list(dict.fromkeys(types))
    actions: list[str] = []
    underivable: list[str] = []
    for t in types:
        acts = AWS_ACTIONS.get(t)
        if acts:
            actions.extend(acts)
        else:
            underivable.append(t)
    actions.extend(a for a in (declared or []) if isinstance(a, str) and _ACTION_RX.match(a))
    return {"actions": sorted(dict.fromkeys(actions)), "types": types, "underivable": sorted(set(underivable)),
            "provider": "aws"}


def destructive(actions: list[str]) -> list[str]:
    return sorted(a for a in actions if _DESTRUCTIVE.search(a.split(":", 1)[-1]))


def policy_document(actions: list[str], *, region: str = "", account_id: str = "") -> dict:
    """A minimal statement set for exactly these actions.

    Resource scoping is only applied where it is provably safe; otherwise ``*`` is used and the document says so,
    because a wrong resource ARN would produce a policy that silently fails at apply time.
    """
    actions = [a for a in dict.fromkeys(actions) if _ACTION_RX.match(a)]
    return {"Version": "2012-10-17",
            "Statement": [{"Sid": "DoraPlanLeastPrivilege", "Effect": "Allow", "Action": actions,
                           "Resource": "*"}]}


def review(provider: str, derived: dict) -> dict:
    """What the review screen shows about permissions. Never claims more than was derived."""
    return {"provider": provider, "provider_label": label(provider), "actions": derived.get("actions", []),
            "resource_types": derived.get("types", []), "underivable_types": derived.get("underivable", []),
            "destructive_actions": destructive(derived.get("actions", [])),
            "policy": policy_document(derived.get("actions", [])) if provider == "aws" else None,
            "note": ("Derived from the resources in this plan plus the permissions the model declared. "
                     "Unknown resource types are listed as underivable rather than assumed harmless.")}


def outside(actions: list[str], allowlist: list[str]) -> list[str]:
    """Actions not matched by any allowlist glob (fnmatch, case-insensitive on the action part)."""
    if not allowlist:
        return []
    bad = []
    for a in actions:
        if not any(fnmatch.fnmatch(a.lower(), str(pat).lower()) for pat in allowlist):
            bad.append(a)
    return bad


class PolicyError(ValueError):
    pass


def assert_allowed(actions: list[str], allowlist: list[str]) -> None:
    bad = outside(actions, allowlist)
    if bad:
        raise PolicyError(
            "This organization's policy does not allow the plan to use: " + ", ".join(bad[:8])
            + (" and more." if len(bad) > 8 else ".") + " Narrow the plan or ask an owner to update the policy.")


def describe_allowlist(allowlist: list[str]) -> str:
    if not allowlist:
        return "No action allowlist is set: Dora may attempt any action the cloud account itself permits."
    return "Allowed cloud actions: " + ", ".join(allowlist[:20]) + (" …" if len(allowlist) > 20 else "")


def policy_json_text(policy: dict) -> str:
    return json.dumps(policy, indent=2, sort_keys=False)
