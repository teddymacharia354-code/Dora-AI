"""Bounded AWS inventory and provider-confirmed references."""

from itertools import islice

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from .. import aws
from .discovery import Observation, Relationship, Resource
from .schema import Edge

CLIENT_CONFIG = Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 1})
MAX_ROWS = 100
MAX_PAGES = 3

SOURCES = (
    ("ec2", "describe_vpcs", "Vpcs", "vpc", "VpcId", ()),
    ("ec2", "describe_subnets", "Subnets", "subnet", "SubnetId", (("VpcId", "vpc"),)),
    ("ec2", "describe_route_tables", "RouteTables", "route-table", "RouteTableId", (("VpcId", "vpc"),)),
    ("ec2", "describe_internet_gateways", "InternetGateways", "internet-gateway", "InternetGatewayId",
     (("Attachments.VpcId", "vpc"),)),
    ("ec2", "describe_nat_gateways", "NatGateways", "nat-gateway", "NatGatewayId",
     (("VpcId", "vpc"), ("SubnetId", "subnet"))),
    ("ec2", "describe_security_groups", "SecurityGroups", "security-group", "GroupId", (("VpcId", "vpc"),)),
    ("ec2", "describe_instances", "Reservations.Instances", "instance", "InstanceId",
     (("VpcId", "vpc"), ("SubnetId", "subnet"), ("SecurityGroups.GroupId", "security-group"))),
    ("elbv2", "describe_load_balancers", "LoadBalancers", "load-balancer", "LoadBalancerArn",
     (("VpcId", "vpc"), ("SecurityGroups.GroupId", "security-group"))),
    ("elbv2", "describe_target_groups", "TargetGroups", "target-group", "TargetGroupArn",
     (("VpcId", "vpc"), ("LoadBalancerArns", "load-balancer"))),
    ("autoscaling", "describe_auto_scaling_groups", "AutoScalingGroups", "autoscaling-group", "AutoScalingGroupARN",
     (("TargetGroupARNs", "target-group"),)),
    ("rds", "describe_db_instances", "DBInstances", "database", "DbiResourceId",
     (("DBSubnetGroup.VpcId", "vpc"), ("VpcSecurityGroups.VpcSecurityGroupId", "security-group"))),
    ("s3", "list_buckets", "Buckets", "bucket", "Name", ()),
    ("lambda", "list_functions", "Functions", "function", "FunctionArn",
     (("VpcConfig.VpcId", "vpc"), ("VpcConfig.SubnetIds", "subnet"),
      ("VpcConfig.SecurityGroupIds", "security-group"))),
)


def values(value, path):
    if isinstance(value, list):
        for item in value:
            yield from values(item, path)
    elif not path:
        yield value
    elif isinstance(value, dict) and path[0] in value:
        yield from values(value[path[0]], path[1:])


def discover(credentials, region, expected_account):
    session = aws.session({**credentials, "region": region})
    identity = session.client("sts", config=CLIENT_CONFIG).get_caller_identity()["Account"]
    if identity != expected_account:
        raise ValueError("Cloud account identity changed")
    result = Observation(identity)
    clients = {}
    for service, operation, response_key, kind, id_field, refs in SOURCES:
        if service not in clients:
            clients[service] = session.client(service, config=CLIENT_CONFIG)
        try:
            if not clients[service].can_paginate(operation):
                result.coverage[kind] = "unavailable_or_partial"
                continue
            pages = clients[service].get_paginator(operation).paginate(
                PaginationConfig={"MaxItems": MAX_ROWS, "PageSize": MAX_ROWS}
            )
            rows = (row for page in islice(pages, MAX_PAGES) for row in values(page, response_key.split(".")))
            for row in islice(rows, MAX_ROWS):
                if not row.get(id_field):
                    continue
                location = "global" if service == "s3" else region
                item = Resource(location, kind, row[id_field])
                result.resources.add(item)
                for field, target_kind in refs:
                    for target in values(row, field.split(".")):
                        if isinstance(target, str) and target:
                            result.relationships.add(Relationship(item, Resource(region, target_kind, target),
                                                                  Edge.ATTACHED_TO, field))
        except (BotoCoreError, ClientError):
            result.coverage[kind] = "unavailable_or_partial"
        else:
            result.coverage[kind] = "bounded_observation"
    return result
