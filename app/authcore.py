"""Shared authentication rules: validation, user-facing error codes and login rate limiting.

One place defines what a valid email and password are, so the register, login and team endpoints (and the
browser, which mirrors PASSWORD_MIN/PASSWORD_MAX in index.html) always agree.

Errors use Dora's existing structured shape: HTTPException(detail={"code": ..., "message": ...}). The browser
translates `code` (locales: "auth.<code>"); `message` is a safe English fallback. Neither ever contains internal
details.
"""
import os
import re
import threading
import time
from collections import OrderedDict, deque

from fastapi import HTTPException

PASSWORD_MIN = 10
PASSWORD_MAX = 200
EMAIL_MAX = 254
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
RATE_LIMIT_MAX_KEYS = 50_000

MESSAGES = {
    "missing_fields": "Please complete all required fields.",
    "email_required": "Please enter your email address.",
    "email_invalid": "Please enter a valid email address.",
    "password_required": "Please enter your password.",
    "password_too_short": f"Your password must contain at least {PASSWORD_MIN} characters.",
    "password_too_long": f"Your password must be {PASSWORD_MAX} characters or fewer.",
    "confirm_required": "Please confirm your password.",
    "password_mismatch": "Your passwords don't match. Please try again.",
    "invalid_credentials": ("We couldn't sign you in with those details. Check your email and password, "
                            "or create an account if you're new to Dora."),
    # Registration cannot be fully enumeration-proof without email verification (see docs/AUTHENTICATION.md),
    # but the message never confirms *whose* account exists and steers the user to the safe next step.
    "account_exists": ("We couldn't create an account with those details. If you already use Dora, "
                       "sign in instead."),
    "workspace_name_too_long": "Your workspace name must be 100 characters or fewer.",
    "rate_limited": "Too many attempts. Please wait a minute and try again.",
    "session_expired": "Your session has expired. Please sign in again.",
    "not_authenticated": "Please sign in to continue.",
    "forbidden": "You don't have permission to do that.",
}


def auth_error(status: int, code: str, message: str | None = None, **extra) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message or MESSAGES.get(code, code), **extra})


def normalize_email(v: str | None) -> str:
    """Return the canonical email or raise a user-facing 422."""
    v = (v or "").strip().lower()
    if not v:
        raise auth_error(422, "email_required", field="email")
    if len(v) > EMAIL_MAX or not EMAIL_RE.match(v):
        raise auth_error(422, "email_invalid", field="email")
    return v


def check_new_password(password: str | None, confirm: str | None = None, *, require_confirm: bool = False) -> str:
    """Validate a password chosen by the user. `confirm` is compared and then discarded; it is never stored."""
    p = password or ""
    if not p:
        raise auth_error(422, "password_required", field="password")
    if len(p) < PASSWORD_MIN:
        raise auth_error(422, "password_too_short", field="password", min=PASSWORD_MIN)
    if len(p) > PASSWORD_MAX:
        raise auth_error(422, "password_too_long", field="password", max=PASSWORD_MAX)
    if require_confirm and not confirm:
        raise auth_error(422, "confirm_required", field="password_confirm")
    if confirm is not None and confirm != p:
        raise auth_error(422, "password_mismatch", field="password_confirm")
    return p


class RateLimiter:
    """Sliding-window limiter kept in process memory.

    Good enough to slow down online password guessing on a single API process. With several API replicas each
    process keeps its own window, so the effective limit is multiplied by the replica count; put a shared limiter
    (load balancer / WAF rule) in front for stronger guarantees. Documented in docs/AUTHENTICATION.md.
    """

    def __init__(self, limit: int, window_s: float):
        self.limit, self.window = limit, window_s
        self._hits: OrderedDict[str, deque] = OrderedDict()
        self._lock = threading.Lock()

    def hit(self, key: str) -> bool:
        """Record an attempt. Returns False when the key is over the limit."""
        if self.limit <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            q = self._hits.get(key)
            if q is None:
                while len(self._hits) >= RATE_LIMIT_MAX_KEYS:
                    oldest = next(iter(self._hits.values()))
                    if now - oldest[-1] <= self.window:
                        return False
                    self._hits.popitem(last=False)
                q = self._hits[key] = deque()
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            self._hits.move_to_end(key)
            return True

    def reset(self):
        with self._lock:
            self._hits.clear()


def _limit(env: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(env, "") or default))
    except ValueError:
        return default


# Defaults: 10 attempts per minute per (client, email) and 30 per minute per client address. Many users can share
# one address (offices, schools, mobile carrier NAT), so the per-address limit is configurable; 0 turns a limit off.
login_limiter = RateLimiter(_limit("AUTH_RATE_LIMIT_PER_EMAIL", 10), 60)
ip_limiter = RateLimiter(_limit("AUTH_RATE_LIMIT_PER_IP", 30), 60)


def client_ip(request) -> str:
    return (request.client.host if request and request.client else "") or "unknown"


def enforce_rate_limit(request, email: str = ""):
    ip = client_ip(request)
    if not ip_limiter.hit(ip) or (email and not login_limiter.hit(f"{ip}|{email}")):
        raise HTTPException(429, {"code": "rate_limited", "message": MESSAGES["rate_limited"]},
                            headers={"Retry-After": "60"})
