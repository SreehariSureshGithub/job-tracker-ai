from datetime import datetime, time as dtime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends

from ..ai import process_limiter
from ..ai_limiter import DUBAI, LA, la_date, next_reset_utc
from ..ai_usage_repo import SupabaseUsage
from ..auth import require_user
from ..config import get_settings
from ..db import get_client

router = APIRouter(prefix="/ai", tags=["ai"])

DAYS = 7


def usage_summary(rows: list[dict[str, Any]], now: datetime, *, rpd: int, rpm: int, model: str, configured: bool) -> dict:
    """Pure: today's meter and the last 7 Los Angeles days from ai_usage rows (called_at, success)."""
    today = la_date(now)
    days = [today - timedelta(days=i) for i in range(DAYS - 1, -1, -1)]
    calls = {d: 0 for d in days}
    failed = {d: 0 for d in days}
    tin = tout = 0
    last_error = None
    for r in rows:
        d = la_date(datetime.fromisoformat(str(r["called_at"]).replace("Z", "+00:00")))
        if d in calls:
            calls[d] += 1
            failed[d] += 0 if r.get("success") else 1
            if d == today:
                tin += r.get("tokens_in") or 0
                tout += r.get("tokens_out") or 0
            if not r.get("success") and r.get("error"):
                last_error = {"at": str(r["called_at"]), "message": r["error"]}  # rows are oldest first: keeps the latest
    reset = next_reset_utc(now)
    used = calls[today]
    return {
        "configured": configured,
        "model": model,
        "rpm_limit": rpm,
        "today": {
            "used": used,
            "failed": failed[today],
            "limit": rpd,
            "remaining": max(0, rpd - used),
            "tokens_in": tin,
            "tokens_out": tout,
            "resets_at": reset.isoformat(),
            "resets_in_seconds": max(0, int((reset - now).total_seconds())),
            "resets_at_dubai": reset.astimezone(DUBAI).strftime("%I:%M %p").lstrip("0"),
        },
        "days": [{"date": d.isoformat(), "calls": calls[d], "failed": failed[d]} for d in days],
        "last_error": last_error,
        "day_boundary": "midnight America/Los_Angeles",
    }


@router.get("/usage")
def ai_usage(_user: str = Depends(require_user)) -> dict[str, Any]:
    """The usage meter ("47/200 today, resets in 6h") and the last 7 days, straight from ai_usage."""
    s = get_settings()
    now = datetime.now(timezone.utc)
    first_day = la_date(now) - timedelta(days=DAYS - 1)
    since = datetime.combine(first_day, dtime.min, tzinfo=LA).astimezone(timezone.utc)
    rows = SupabaseUsage(get_client()).calls_since(since)
    limiter = process_limiter(s)
    return usage_summary(
        rows, now, rpd=limiter.rpd, rpm=limiter.rpm, model=s.gemini_model, configured=bool(s.gemini_api_key.strip()) and limiter.rpd > 0
    )
