"""Dashboard statistics. Pure functions over rows that already carry `display_status` (see logic.with_computed).

Definitions (until Gmail sync populates `emails`, replies are inferred from status):
- replied   = a human has responded: Under Review, Moved to Next Stage, Interview Scheduled, Offer or Rejected.
              Waiting for Reply, Ghosted (explicit or computed) and Withdrawn do not count.
- ghosted   = computed in logic.is_ghosted (Waiting for Reply with no reply for GHOSTED_AFTER_DAYS).
- weeks     = Monday-start weeks; `today` is in the person's own zone (app/zone.py).
"""
from collections import Counter
from datetime import date, timedelta
from typing import Any

from .constants import PLATFORMS, STATUSES

REPLIED = {"Under Review", "Moved to Next Stage", "Interview Scheduled", "Offer", "Rejected"}
IN_PROGRESS = {"Under Review", "Moved to Next Stage", "Interview Scheduled"}
INTERVIEW_OR_BETTER = {"Interview Scheduled", "Offer"}


def _d(v: Any) -> date | None:
    return date.fromisoformat(str(v)[:10]) if v else None


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _rate(part: int, whole: int) -> float:
    return round(part / whole, 4) if whole else 0.0


def overview(rows: list[dict[str, Any]], today: date) -> dict[str, Any]:
    total = len(rows)
    c = Counter(r["display_status"] for r in rows)
    replies = sum(c[s] for s in REPLIED)
    monday = week_start(today)
    this_week = sum(1 for r in rows if (d := _d(r.get("date_applied"))) and d >= monday)
    return {
        "total": total,
        "this_week": this_week,
        "waiting": c["Waiting for Reply"],
        "replies": replies,
        "response_rate": _rate(replies, total),
        "in_progress": sum(c[s] for s in IN_PROGRESS),
        "rejected": c["Rejected"],
        "ghosted": c["Ghosted"],
        "offers": c["Offer"],
        "as_of": today.isoformat(),
    }


def applications_per_week(rows: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    dates = [d for r in rows if (d := _d(r.get("date_applied")))]
    if not dates:
        return []
    counts = Counter(week_start(d) for d in dates)
    out, w, last = [], week_start(min(dates)), week_start(today)
    while w <= last:
        out.append({"week_start": w.isoformat(), "count": counts.get(w, 0)})
        w += timedelta(days=7)
    return out


def funnel(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    c = Counter(r["display_status"] for r in rows)
    return [
        {"stage": "Applied", "count": len(rows)},
        {"stage": "Replied", "count": sum(c[s] for s in REPLIED)},
        {"stage": "Interview", "count": sum(c[s] for s in INTERVIEW_OR_BETTER)},
        {"stage": "Offer", "count": c["Offer"]},
    ]


def by_platform(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for p in PLATFORMS:
        group = [r for r in rows if r.get("platform") == p]
        if not group:
            continue
        replied = sum(1 for r in group if r["display_status"] in REPLIED)
        out.append({"platform": p, "total": len(group), "replied": replied, "rate": _rate(replied, len(group))})
    return sorted(out, key=lambda x: (-x["rate"], -x["total"], x["platform"]))


def status_breakdown(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    c = Counter(r["display_status"] for r in rows)
    return [{"status": s, "count": c[s]} for s in STATUSES if c[s]]


def avg_days_to_first_reply(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Estimate: days from date_applied to last_update_date for replied applications.

    Replaced by real email timestamps once Gmail sync fills `emails` (build step 5).
    """
    days = []
    for r in rows:
        if r["display_status"] not in REPLIED:
            continue
        a, u = _d(r.get("date_applied")), _d(r.get("last_update_date"))
        if a and u:
            days.append(max(0, (u - a).days))
    days.sort()
    n = len(days)
    return {
        "average": round(sum(days) / n, 1) if n else None,
        "median": (days[n // 2] if n % 2 else (days[n // 2 - 1] + days[n // 2]) / 2) if n else None,
        "sample": n,
        "source": "status_estimate",
    }


def charts(rows: list[dict[str, Any]], today: date) -> dict[str, Any]:
    return {
        "per_week": applications_per_week(rows, today),
        "funnel": funnel(rows),
        "by_platform": by_platform(rows),
        "status_breakdown": status_breakdown(rows),
        "days_to_first_reply": avg_days_to_first_reply(rows),
    }
