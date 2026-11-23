"""Object storage (S3 + KMS). Holds uploaded files, plan files, generated build files and outputs.
Everything is addressed by an opaque key under org/<org_id>/; callers never build raw bucket paths from user input."""
import uuid
from .config import settings

_client = None


class StorageError(RuntimeError):
    pass


def enabled() -> bool:
    return bool(settings.s3_bucket)


def require():
    if not enabled():
        raise StorageError("File storage is not configured on this server (S3_BUCKET is empty). "
                           "Ask the administrator to set up the Dora S3 bucket (see infra/README.md).")


def _c():
    global _client
    if _client is None:
        import boto3
        from botocore.config import Config
        kw = {"region_name": settings.s3_region,
              "config": Config(signature_version="s3v4", retries={"max_attempts": 5, "mode": "standard"},
                               s3={"addressing_style": "path"} if settings.s3_endpoint_url else {})}
        if settings.s3_endpoint_url:
            kw["endpoint_url"] = settings.s3_endpoint_url
        if settings.s3_access_key_id:
            kw.update(aws_access_key_id=settings.s3_access_key_id, aws_secret_access_key=settings.s3_secret_access_key)
        _client = boto3.client("s3", **kw)
    return _client


def new_key(org_id: int, kind: str) -> str:
    if not kind.isalnum():
        raise ValueError("bad kind")
    return f"org/{int(org_id)}/{kind}/{uuid.uuid4().hex}"


def _sse() -> dict:
    mode = settings.s3_sse or ("kms" if settings.s3_kms_key_id else "s3")
    if mode == "kms":
        if not settings.s3_kms_key_id:
            raise StorageError("S3_SSE=kms needs S3_KMS_KEY_ID")
        return {"ServerSideEncryption": "aws:kms", "SSEKMSKeyId": settings.s3_kms_key_id}
    if mode == "s3":
        return {"ServerSideEncryption": "AES256"}
    return {}


def put(key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
    require()
    try:
        _c().put_object(Bucket=settings.s3_bucket, Key=key, Body=data, ContentType=content_type, **_sse())
    except Exception as e:
        raise StorageError(f"could not write to storage: {type(e).__name__}: {str(e)[:200]}")
    return key


def get(key: str) -> bytes:
    require()
    try:
        return _c().get_object(Bucket=settings.s3_bucket, Key=key)["Body"].read()
    except Exception as e:
        raise StorageError(f"could not read from storage: {type(e).__name__}: {str(e)[:200]}")


def delete(key: str):
    if enabled() and key:
        try:
            _c().delete_object(Bucket=settings.s3_bucket, Key=key)
        except Exception:
            pass
