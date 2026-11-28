"""Change windows for production workspaces.

Approving a production change at 03:00 on a Sunday is usually a mistake. A workspace's organization can define an
allowed window (days, hours, timezone). This module answers one question and nothing else: is ``now`` inside the
window? It is pure, so it is easy to test and impossible to bypass from the frontend.
"""
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
DEFAULT = {"enabled": False, "days": [1, 2, 3, 4, 5], "start": "09:00", "end": "17:00", "timezone": "UTC"}


def _parse_time(value: str, fallback: dtime) -> dtime:
    try:
        h, m = str(value or "").split(":")
        return dtime(int(h), int(m))
    except Exception:
        return fallback


def normalize(cfg: dict | None) -> dict:
    cfg = cfg if isinstance(cfg, dict) else {}
    out = dict(DEFAULT)
    out.update({k: cfg.get(k, v) for k, v in DEFAULT.items() if k in cfg or k in DEFAULT})
    days = [d for d in out.get("days") or [] if isinstance(d, int) and 1 <= d <= 7]
    out["days"] = days or list(DEFAULT["days"])
    out["enabled"] = bool(out.get("enabled"))
    return out


def check(cfg: dict | None, when: datetime | None = None) -> tuple[bool, str]:
    """-> (allowed, reason). Disabled window always allows."""
    c = normalize(cfg)
    if not c["enabled"]:
        return True, ""
    try:
        tz = ZoneInfo(c.get("timezone") or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return False, "The change window has an unknown timezone; a workspace admin must fix it."
    now = (when or datetime.now(tz)).astimezone(tz)
    start = _parse_time(c.get("start"), dtime(9, 0))
    end = _parse_time(c.get("end"), dtime(17, 0))
    weekday = now.isoweekday()  # 1 = Monday
    if weekday not in c["days"]:
        return False, f"Changes are only allowed on {_days(c['days'])} ({c['timezone']}); today is {now:%A}."
    if start <= end:
        inside = start <= now.time() <= end
    else:  # window crosses midnight
        inside = now.time() >= start or now.time() <= end
    if not inside:
        return False, (f"Changes are only allowed between {start:%H:%M} and {end:%H:%M} {c['timezone']}; "
                       f"it is {now:%H:%M} there now.")
    return True, ""


def _days(days: list[int]) -> str:
    names = list(WEEKDAY_NAMES)
    return ", ".join(names[d - 1] for d in sorted(days))


def describe(cfg: dict | None) -> str:
    c = normalize(cfg)
    if not c["enabled"]:
        return "No change window: production changes can be approved at any time."
    return (f"Production changes can be approved {_days(c['days'])} between "
            f"{c['start']} and {c['end']} {c['timezone']}.")
