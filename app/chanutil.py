"""Pure helpers for chat channels (stdlib only, unit-tested)."""
import hashlib
import hmac
import re
import secrets
import time

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
LIMITS = {"telegram": 4000, "slack": 3500, "whatsapp": 3800}


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(10))


def hash_code(code: str) -> str:
    return hashlib.sha256(code.strip().upper().replace("-", "").encode()).hexdigest()


def verify_slack(secret: str, ts: str, body: bytes, sig: str | None, now: float | None = None) -> bool:
    try:
        t = int(ts)
    except (TypeError, ValueError):
        return False
    if abs((now or time.time()) - t) > 300:  # replay window
        return False
    exp = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(exp, sig or "")


def verify_whatsapp(app_secret: str, body: bytes, sig: str | None) -> bool:
    exp = "sha256=" + hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(exp, sig or "")


def verify_telegram(secret: str, header: str | None) -> bool:
    return hmac.compare_digest(secret.encode(), (header or "").encode())


def split_text(text: str, limit: int) -> list[str]:
    out, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                out.append(cur); cur = ""
            out.append(line[:limit]); line = line[limit:]
        if len(cur) + len(line) + 1 > limit and cur:
            out.append(cur); cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        out.append(cur)
    return out or [""]


_SIMPLE = re.compile(r"^(help|new|plans|unlink)$", re.I)
_WITH_ARG = re.compile(r"^(approve|reject|status|link)\s+\S+", re.I)


def parse_command(text: str):
    """Slash commands always count. Bare words only for exact short commands, so normal sentences
    like 'plans for next week' still go to the AI."""
    t = (text or "").strip()
    if not t:
        return None, []
    parts = t.split()
    if t.startswith("/"):
        return parts[0][1:].split("@")[0].lower(), parts[1:]
    if _SIMPLE.match(t) or _WITH_ARG.match(t):
        return parts[0].lower(), parts[1:]
    return None, []
