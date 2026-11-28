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
    if what == "rds":
        c = s.client("rds")
        out = []
        for db in c.describe_db_instances().get("DBInstances", [])[:50]:
            out.append({"id": db.get("DBInstanceIdentifier"), "engine": db.get("Engine"),
                        "class": db.get("DBInstanceClass"), "status": db.get("DBInstanceStatus"),
                        "multi_az": bool(db.get("MultiAZ")),
                        "backup_retention_days": db.get("BackupRetentionPeriod"),
                        "latest_restorable": (db.get("LatestRestorableTime").isoformat()
                                              if db.get("LatestRestorableTime") else None),
                        "storage_encrypted": bool(db.get("StorageEncrypted")),
                        "publicly_accessible": bool(db.get("PubliclyAccessible")),
                        "allocated_storage_gb": db.get("AllocatedStorage")})
        return {"databases": out}
    if what == "backups":
        c = s.client("backup")
        vaults = []
        for v in c.list_backup_vaults().get("BackupVaultList", [])[:20]:
            name = v.get("BackupVaultName")
            row = {"vault": name, "recovery_points": v.get("NumberOfRecoveryPoints")}
            try:
                pts = c.list_recovery_points_by_backup_vault(BackupVaultName=name, MaxResults=5)
                row["latest"] = [{"resource": p.get("ResourceType"), "status": p.get("Status"),
                                  "created": p.get("CreationDate").isoformat() if p.get("CreationDate") else None}
                                 for p in pts.get("RecoveryPoints", [])]
            except ClientError as e:
                row["latest"] = []
                row["note"] = f"cannot list recovery points: {e.response['Error']['Code']}"
            vaults.append(row)
        return {"vaults": vaults}
    raise ValueError(f"unsupported inspect target: {what}")
