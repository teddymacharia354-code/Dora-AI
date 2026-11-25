"""Cost intelligence over billed cost records.

Three kinds of output, always labelled:
* fact       - sums of imported billed cost records (what the bill says)
* estimate   - forecasts and projected savings, with method, assumptions and confidence
* recommendation - links to findings; never auto-executed

No number is produced without records behind it. With no data the answer is "unknown" plus what to import.
Currencies are never converted or mixed.

Data source in v1: CSV import (FOCUS 1.x column names or a simple date,service,resource_id,cost,currency,tags format).
Live billing APIs (AWS Cost Explorer / CUR, Azure Cost Management, GCP BigQuery billing export) are designed but not
implemented; see docs/ROADMAP.md.
"""
import csv
import hashlib
import io
import json
import statistics
from collections import defaultdict
from datetime import date, timedelta
from . import models

MAX_ROWS = 50_000
ALLOCATION_KEYS = ("owner", "team", "env", "environment", "project", "cost-center", "costcenter")
COLUMNS = {
    "day": ("ChargePeriodStart", "date", "usage_date", "Date", "UsageDate"),
    "service": ("ServiceName", "service", "Service", "product"),
    "resource": ("ResourceId", "resource_id", "ResourceID", "resource"),
    "amount": ("BilledCost", "cost", "Cost", "amount", "EffectiveCost"),
    "currency": ("BillingCurrency", "currency", "Currency"),
    "tags": ("Tags", "tags"),
}


def _pick(row: dict, key: str):
    for c in COLUMNS[key]:
        if c in row and row[c] not in (None, ""):
            return row[c]
    return None


def _tags(v) -> dict:
    if not v:
        return {}
    v = str(v).strip()
    if v.startswith("{"):
        try:
            d = json.loads(v)
            return {str(k).lower(): str(x)[:200] for k, x in d.items()} if isinstance(d, dict) else {}
        except ValueError:
            return {}
    out = {}
    for part in v.replace(",", ";").split(";"):
        if "=" in part:
            k, x = part.split("=", 1)
            out[k.strip().lower()] = x.strip()[:200]
    return out


def parse_csv(text: str) -> list[dict]:
    """Strictly validate and normalize. Raises ValueError with the first bad row number."""
    rdr = csv.DictReader(io.StringIO(text))
    if not rdr.fieldnames:
        raise ValueError("empty CSV")
    out = []
    for n, row in enumerate(rdr, start=2):
        if len(out) >= MAX_ROWS:
            raise ValueError(f"more than {MAX_ROWS} rows; split the file")
        d, a = _pick(row, "day"), _pick(row, "amount")
        if d is None or a is None:
            raise ValueError(f"row {n}: needs a date column ({COLUMNS['day'][0]} or date) and a cost column "
                             f"({COLUMNS['amount'][0]} or cost)")
        try:
            day = date.fromisoformat(str(d)[:10]).isoformat()
            amount = float(a)
        except ValueError:
            raise ValueError(f"row {n}: invalid date or cost")
        if abs(amount) > 1e9:
            raise ValueError(f"row {n}: implausible cost value")
        cur = (_pick(row, "currency") or "USD").upper()[:3]
        if not cur.isalpha() or len(cur) != 3:
            raise ValueError(f"row {n}: invalid currency")
        out.append({"day": day, "service": str(_pick(row, "service") or "unknown")[:120],
                    "resource_native_id": str(_pick(row, "resource") or "")[:400], "amount": amount,
                    "currency": cur, "tags": _tags(_pick(row, "tags"))})
    if not out:
        raise ValueError("no rows")
    return out


def import_records(db, user, account, text: str, source: str = "import") -> dict:
    import_id = hashlib.sha256(text.encode()).hexdigest()
    if db.query(models.CostRecord).filter_by(org_id=account.org_id, account_id=account.id, import_id=import_id).first():
        return {"import_id": import_id, "rows": 0, "duplicate": True}
    rows = parse_csv(text)
    for r in rows:
        db.add(models.CostRecord(org_id=account.org_id, account_id=account.id, source=source, import_id=import_id, **r))
    models.audit(db, account.org_id, user.id if user else None, "costs.imported", account_id=account.id,
                 rows=len(rows), import_id=import_id, source=source)
    db.commit()
    return {"import_id": import_id, "rows": len(rows), "duplicate": False}


def _records(db, org_id, account_ids, days: int, end: date | None = None):
    end = end or latest_day(db, org_id, account_ids) or models.now().date()
    start = (end - timedelta(days=days - 1)).isoformat()
    q = db.query(models.CostRecord).filter(models.CostRecord.org_id == org_id,
                                           models.CostRecord.account_id.in_(account_ids),
                                           models.CostRecord.day >= start, models.CostRecord.day <= end.isoformat())
    return q.all(), start, end.isoformat()


def latest_day(db, org_id, account_ids) -> date | None:
    r = db.query(models.CostRecord.day).filter(models.CostRecord.org_id == org_id,
                                               models.CostRecord.account_id.in_(account_ids)) \
        .order_by(models.CostRecord.day.desc()).first()
    return date.fromisoformat(r[0]) if r else None


def summary(db, org_id: int, account_ids: list[int], days: int = 30) -> dict:
    rows, start, end = _records(db, org_id, account_ids, days)
    if not rows:
        return {"kind": "fact", "available": False, "reason": "No billed cost records imported for these accounts. "
                "Import a FOCUS or simple CSV export from your provider's billing console.", "window": None}
    total, by_service, by_account, daily = defaultdict(float), defaultdict(lambda: defaultdict(float)), \
        defaultdict(lambda: defaultdict(float)), defaultdict(lambda: defaultdict(float))
    alloc = {k: defaultdict(lambda: defaultdict(float)) for k in ("owner", "team", "env")}
    untagged = defaultdict(float)
    for r in rows:
        total[r.currency] += r.amount
        by_service[r.currency][r.service] += r.amount
        by_account[r.currency][r.account_id] += r.amount
        daily[r.currency][r.day] += r.amount
        t = r.tags or {}
        tagged = False
        for k in alloc:
            v = t.get(k) or (t.get("environment") if k == "env" else None)
            if v:
                alloc[k][r.currency][v] += r.amount
                tagged = True
        if not tagged:
            untagged[r.currency] += r.amount
    rnd = lambda d: {k: round(v, 2) for k, v in sorted(d.items(), key=lambda kv: -kv[1])}  # noqa: E731
    return {"kind": "fact", "available": True, "window": {"start": start, "end": end, "days": days},
            "currencies": sorted(total), "total": rnd(total),
            "by_service": {c: rnd(v) for c, v in by_service.items()},
            "by_account": {c: {str(k): round(x, 2) for k, x in v.items()} for c, v in by_account.items()},
            "daily": {c: [{"day": d, "amount": round(v[d], 2)} for d in sorted(v)] for c, v in daily.items()},
            "allocation": {k: {c: rnd(v) for c, v in a.items()} for k, a in alloc.items()},
            "unallocated": rnd(untagged),
            "basis": f"{len(rows)} imported billed cost records"}


def anomalies(db, org_id: int, account_ids: list[int], k: float = 3.0, min_points: int = 7,
              min_delta: float = 10.0) -> dict:
    """Per service and currency: the latest day vs the trailing 14 days. Flags spend above mean + k*stdev and at least
    `min_delta` above the mean. Statistical signal only; a human decides whether it is a problem."""
    rows, start, end = _records(db, org_id, account_ids, 15)
    series = defaultdict(lambda: defaultdict(float))
    for r in rows:
        series[(r.currency, r.service)][r.day] += r.amount
    out = []
    for (cur, svc), days in series.items():
        if end not in days:
            continue
        hist = [v for d, v in days.items() if d != end]
        if len(hist) < min_points:
            continue
        mean, sd = statistics.fmean(hist), statistics.pstdev(hist)
        today = days[end]
        if today > mean + k * sd and today - mean >= min_delta:
            out.append({"service": svc, "currency": cur, "day": end, "amount": round(today, 2),
                        "baseline_mean": round(mean, 2), "baseline_stdev": round(sd, 2),
                        "delta": round(today - mean, 2), "kind": "estimate",
                        "method": f"latest day > mean + {k}σ of previous {len(hist)} days and ≥ {min_delta} above mean",
                        "confidence": "medium" if len(hist) >= 10 else "low"})
    return {"anomalies": sorted(out, key=lambda x: -x["delta"]), "window_end": end if rows else None,
            "note": "Statistical anomalies, not confirmed problems. Credits, refunds and late billing data cause "
                    "false positives."}


def forecast(db, org_id: int, account_ids: list[int]) -> dict:
    rows, start, end = _records(db, org_id, account_ids, 14)
    if not rows:
        return {"kind": "estimate", "available": False, "reason": "no cost records"}
    end_d = date.fromisoformat(end)
    per = defaultdict(lambda: defaultdict(float))
    for r in rows:
        per[r.currency][r.day] += r.amount
    month_start = end_d.replace(day=1)
    nxt = (month_start + timedelta(days=32)).replace(day=1)
    remaining = (nxt - end_d).days - 1
    mtd_rows = db.query(models.CostRecord).filter(models.CostRecord.org_id == org_id,
                                                  models.CostRecord.account_id.in_(account_ids),
                                                  models.CostRecord.day >= month_start.isoformat(),
                                                  models.CostRecord.day <= end).all()
    mtd = defaultdict(float)
    for r in mtd_rows:
        mtd[r.currency] += r.amount
    out = {}
    for cur, days in per.items():
        n = len(days)
        if n < 7:
            out[cur] = {"available": False, "reason": f"only {n} day(s) of data; need 7"}
            continue
        avg = sum(days.values()) / n
        out[cur] = {"available": True, "month_to_date": round(mtd[cur], 2),
                    "projected_month_end": round(mtd[cur] + avg * remaining, 2),
                    "daily_run_rate": round(avg, 2), "remaining_days": remaining,
                    "confidence": "medium" if n >= 14 else "low"}
    return {"kind": "estimate", "available": True, "as_of": end, "by_currency": out,
            "method": "month-to-date billed cost + average daily cost of the last 14 days × remaining days",
            "assumptions": ["usage stays flat", "no commitments, credits or price changes", "billing data is complete "
                            "through the as-of date (provider data is often 24-48h late)"]}


def waste(db, org_id: int, account_ids: list[int]) -> dict:
    """Cost findings with their evidence plus spend on resource ids Dora does not observe."""
    fs = db.query(models.Finding).filter(models.Finding.org_id == org_id, models.Finding.account_id.in_(account_ids),
                                         models.Finding.category == "cost", models.Finding.status == "open").all()
    known, unknown = defaultdict(float), 0
    items = []
    for f in fs:
        est = (f.evidence or {}).get("estimate") or {}
        val = est.get("monthly_savings_if_removed")
        if isinstance(val, dict):
            for c, v in val.items():
                known[c] += v
        else:
            unknown += 1
        items.append({"finding_id": f.id, "title": f.title, "estimate": est})
    rows, start, end = _records(db, org_id, account_ids, 30)
    observed = {r.native_id for r in db.query(models.InventoryResource.native_id).filter(
        models.InventoryResource.org_id == org_id, models.InventoryResource.account_id.in_(account_ids)).all()}
    unseen = defaultdict(lambda: defaultdict(float))
    for r in rows:
        if r.resource_native_id and r.resource_native_id not in observed:
            unseen[r.currency][r.resource_native_id] += r.amount
    top_unseen = {c: [{"resource_id": k, "billed_30d": round(v, 2)} for k, v in sorted(d.items(), key=lambda x: -x[1])[:20]]
                  for c, d in unseen.items()}
    return {"recommendations": items,
            "potential_monthly_savings": {"kind": "estimate", "known": {c: round(v, 2) for c, v in known.items()},
                                          "findings_with_unknown_savings": unknown,
                                          "note": "Only findings with matching billed records contribute a number."},
            "spend_outside_inventory": {"kind": "fact", "items": top_unseen,
                                        "note": "Billed resource ids Dora's inspectors do not cover or have not seen. "
                                                "Not necessarily waste."}}
