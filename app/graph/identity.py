"""Stable identities independent of display names and discovery runs."""

import hashlib
import json


def resource_key(provider: str, account: str, location: str, kind: str, native_id: str) -> str:
    """Use the verified provider account and canonical provider-native identifier."""
    if provider not in {"aws", "azure", "gcp"}:
        raise ValueError("Unsupported cloud provider")
    for part in (account, location, kind, native_id):
        if not part or len(part) > 2048 or part != part.strip() or not part.isprintable():
            raise ValueError("Invalid resource identity component")
    if provider == "azure":
        account, native_id = account.lower(), native_id.lower()
    identity = json.dumps([1, provider, account, location.lower(), kind.lower(), native_id],
                          ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(identity.encode("ascii")).hexdigest()


def native_account_key(provider: str, account: str) -> str:
    normalized = account.lower() if provider == "azure" else account
    return hashlib.sha256(json.dumps([provider, normalized]).encode()).hexdigest()
