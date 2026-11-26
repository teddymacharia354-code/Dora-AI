"""Read-only AWS inspection. Every function here only calls Describe/List/Get APIs."""
import boto3
from botocore.exceptions import ClientError


def session(creds: dict):
    from . import cloudauth
    creds = cloudauth.aws(creds)  # role-based connections are assumed here; no long-lived key is stored
    return boto3.Session(
        aws_access_key_id=creds["access_key_id"],
        aws_secret_access_key=creds["secret_access_key"],
        aws_session_token=creds.get("session_token") or None,
        region_name=creds.get("region", "us-east-1"),
    )


def whoami(creds: dict) -> dict:
    return session(creds).client("sts").get_caller_identity()


def inspect(creds: dict, what: str) -> dict:
    s = session(creds)
    if what == "identity":
        i = s.client("sts").get_caller_identity()
        return {"account": i["Account"], "arn": i["Arn"], "region": creds.get("region")}
    if what == "s3":
        c = s.client("s3")
        out = []
        for b in c.list_buckets().get("Buckets", [])[:50]:
            name = b["Name"]
            row = {"bucket": name, "public_access_block": "unknown", "encryption": "unknown"}
            try:
                cfg = c.get_public_access_block(Bucket=name)["PublicAccessBlockConfiguration"]
                row["public_access_block"] = "all_blocked" if all(cfg.values()) else cfg
            except ClientError as e:
                code = e.response["Error"]["Code"]
                row["public_access_block"] = ("NOT_CONFIGURED" if code == "NoSuchPublicAccessBlockConfiguration"
                                              else f"cannot_read:{code}")
            try:
                c.get_bucket_encryption(Bucket=name)
                row["encryption"] = "enabled"
            except ClientError as e:
                code = e.response["Error"]["Code"]
                row["encryption"] = ("NOT_CONFIGURED" if code == "ServerSideEncryptionConfigurationNotFoundError"
                                     else f"cannot_read:{code}")
            out.append(row)
        return {"buckets": out}
    if what == "ec2":
        c = s.client("ec2")
        out = []
        for r in c.describe_instances()["Reservations"]:
            for i in r["Instances"]:
                tags = {t["Key"]: t["Value"] for t in i.get("Tags", [])}
                out.append({"id": i["InstanceId"], "type": i["InstanceType"], "state": i["State"]["Name"],
                            "public_ip": i.get("PublicIpAddress"), "name": tags.get("Name"),
                            "managed_by_dora": tags.get("ManagedBy") == "Dora"})
        return {"instances": out[:100]}
    if what == "security_groups":
        c = s.client("ec2")
        risky = []
        for g in c.describe_security_groups()["SecurityGroups"]:
            for p in g.get("IpPermissions", []):
                open_v4 = any(r.get("CidrIp") == "0.0.0.0/0" for r in p.get("IpRanges", []))
                open_v6 = any(r.get("CidrIpv6") == "::/0" for r in p.get("Ipv6Ranges", []))
                if open_v4 or open_v6:
                    risky.append({"group": g["GroupId"], "name": g["GroupName"],
                                  "protocol": p.get("IpProtocol"),
                                  "from": p.get("FromPort"), "to": p.get("ToPort")})
        return {"world_open_ingress_rules": risky[:100]}
    raise ValueError(f"unsupported inspect target: {what}")
