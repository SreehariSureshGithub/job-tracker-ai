"""Dashboard action panel: follow-ups due and upcoming interviews. Pure functions over rows with `display_status`."""
from datetime import date, datetime, timedelta, timezone
from typing import Any


def _d(v: Any) -> date | None:
    return date.fromisoformat(str(v)[:10]) if v else None


# The scheduled follow-up task: two follow-ups at most, 2 working days after applying and 5 after the first, never once
# anything has come back. It covers applications from TASK_START; older ones keep the calendar-day rule.
TASK_START = date(2026, 11, 15)
MAX_FOLLOW_UPS = 2
FIRST_AFTER, SECOND_AFTER = 2, 5  # working days


def _working_days_after(day: date, n: int) -> date:
    """The n-th Monday-to-Friday day after `day`."""
    while n > 0:
        day += timedelta(days=1)
        n -= day.weekday() < 5
    return day


def follow_ups_due(rows: list[dict[str, Any]], today: date, after_days: int) -> list[dict[str, Any]]:
    """Direct Email applications the task would follow up by now and has not. Rows come from logic.with_computed, which
    says whether anything came back. `after_days` is the rule for applications older than the task. Most overdue first."""
    out = []
    for r in rows:
        if r.get("platform") != "Direct Email" or r.get("status") != "Waiting for Reply" or r.get("has_incoming"):
            continue
        count = r.get("follow_up_count") or 0
        if count >= MAX_FOLLOW_UPS:
            continue
        applied, followed = _d(r.get("date_applied")), _d(r.get("last_follow_up_date"))
        last = max(d for d in (applied, followed) if d)
        if (applied or last) < TASK_START:
            due_on = last + timedelta(days=after_days)
        else:
            due_on = _working_days_after(last, SECOND_AFTER if count or followed else FIRST_AFTER)
        if today >= due_on:
            out.append({
                "app_code": r["app_code"], "company": r["company"], "role": r["role"], "contact": r.get("contact"),
                "last_contact": last.isoformat(), "days_since": (today - last).days, "due_on": due_on.isoformat(),
                "follow_up_count": count, "updated_at": r["updated_at"], "is_ghosted": r.get("is_ghosted", False),
                "undelivered": r.get("undelivered", False),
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
