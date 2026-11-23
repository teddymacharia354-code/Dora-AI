"""Pure helpers: provider labels and region validation (no DB, no cloud calls)."""
import re

LABEL = {"aws": "AWS", "azure": "Azure", "gcp": "Google Cloud"}
_RX = {
    "aws": re.compile(r"^[a-z]{2}(?:-gov|-iso[a-z]?)?-[a-z]+-\d$"),   # us-east-1, eu-west-1, ap-southeast-2, us-gov-west-1
    "azure": re.compile(r"^[a-z]{3,}[a-z0-9]{0,24}$"),                 # eastus, westeurope, southeastasia
    "gcp": re.compile(r"^[a-z]+-[a-z]+\d+$"),                          # us-central1, europe-west1, northamerica-northeast1
}


def label(provider: str) -> str:
    return LABEL.get(provider, provider)


def normalize_region(provider: str, region: str) -> str:
    """Canonical region string, or ValueError with a plain-language message."""
    if provider not in _RX:
        raise ValueError(f"unknown provider {provider!r}")
    r = (region or "").strip().lower()
    if provider == "azure":
        r = r.replace(" ", "")
    if not _RX[provider].match(r):
        ex = {"aws": "us-east-1 or eu-west-1", "azure": "eastus or westeurope", "gcp": "us-central1 or europe-west1"}[provider]
        raise ValueError(f"'{region}' is not a valid {label(provider)} region (examples: {ex})")
    return r


def is_real_region(region: str | None) -> bool:
    return bool(region) and region not in ("global", "")
