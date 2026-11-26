"""Turn a connection's stored configuration into usable credentials.

Fast Connect stores encrypted long-lived credentials (as before). Secure/Organization Connect stores only a role
ARN or an identity reference: credentials are obtained when needed and expire, so no long-lived cloud key is kept.
Called from every place that uses a connection (provider SDK calls, exercise executor, OpenTofu runner).
"""
from .config import settings


class CredentialError(RuntimeError):
    pass


def _dora_aws_session():
    import boto3
    if settings.dora_aws_access_key_id:
        return boto3.Session(aws_access_key_id=settings.dora_aws_access_key_id,
                             aws_secret_access_key=settings.dora_aws_secret_access_key)
    return boto3.Session()


def assume_role(role_arn: str, external_id: str = "", region: str = "us-east-1", session_name: str = "dora-session") -> dict:
    try:
        sts = _dora_aws_session().client("sts", region_name=region)
        kw = {"RoleArn": role_arn, "RoleSessionName": session_name[:64], "DurationSeconds": 3600}
        if external_id:
            kw["ExternalId"] = external_id
        r = sts.assume_role(**kw)["Credentials"]
        return {"access_key_id": r["AccessKeyId"], "secret_access_key": r["SecretAccessKey"],
                "session_token": r["SessionToken"], "region": region, "expires": r["Expiration"].isoformat()}
    except Exception as e:
        raise CredentialError(f"could not assume {role_arn}: {type(e).__name__}: {str(e)[:160]}")


def aws(creds: dict) -> dict:
    creds = dict(creds or {})
    if creds.get("role_arn"):
        out = assume_role(creds["role_arn"], creds.get("external_id", ""), creds.get("region") or "us-east-1")
        out["role_arn"] = creds["role_arn"]
        return out
    return creds


def resolve(provider: str, creds: dict) -> dict:
    """-> credentials the provider SDK/runner can use. Raises CredentialError with a user-safe message."""
    creds = dict(creds or {})
    if provider == "aws":
        return aws(creds)
    if provider == "azure" and creds.get("federated") and not creds.get("client_secret"):
        raise CredentialError("This Azure connection uses federation; the worker needs its federated identity to be "
                              "configured before it can execute. Reconnect with Fast Connect or configure the worker.")
    return creds
