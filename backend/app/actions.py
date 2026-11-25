"""Dashboard action panel: follow-ups due and upcoming interviews. Pure functions over rows with `display_status`."""
from datetime import date, datetime, timedelta, timezone
from typing import Any


def _d(v: Any) -> date | None:
    return date.fromisoformat(str(v)[:10]) if v else None


def follow_ups_due(rows: list[dict[str, Any]], today: date, after_days: int) -> list[dict[str, Any]]:
    """Direct Email applications still Waiting for Reply whose last contact (the application or the latest follow-up)
    is at least `after_days` old. Most overdue first."""
    out = []
    for r in rows:
        if r.get("platform") != "Direct Email" or r.get("status") != "Waiting for Reply":
            continue
        last = max(d for d in (_d(r.get("date_applied")), _d(r.get("last_follow_up_date"))) if d)
        days = (today - last).days
        if days >= after_days:
            out.append({
                "app_code": r["app_code"], "company": r["company"], "role": r["role"], "contact": r.get("contact"),
                "last_contact": last.isoformat(), "days_since": days, "follow_up_count": r.get("follow_up_count") or 0,
                "updated_at": r["updated_at"], "is_ghosted": r.get("is_ghosted", False),
            })
    return sorted(out, key=lambda x: (-x["days_since"], x["app_code"]))


def upcoming_interviews(rows: list[dict[str, Any]], now: datetime) -> dict[str, list[dict[str, Any]]]:
    """Interviews with a time from an hour ago onwards (soonest first), and Interview Scheduled rows with no time yet."""
    timed, untimed = [], []
    for r in rows:
        when = r.get("interview_at")
        if when:
            dt = datetime.fromisoformat(str(when).replace("Z", "+00:00"))
            if dt >= now - timedelta(hours=1) and r.get("status") not in ("Rejected", "Withdrawn"):
                timed.append({"app_code": r["app_code"], "company": r["company"], "role": r["role"], "interview_at": dt.isoformat()})
        elif r.get("status") == "Interview Scheduled":
            untimed.append({"app_code": r["app_code"], "company": r["company"], "role": r["role"]})
    return {"timed": sorted(timed, key=lambda x: x["interview_at"]), "untimed": sorted(untimed, key=lambda x: x["app_code"])}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
