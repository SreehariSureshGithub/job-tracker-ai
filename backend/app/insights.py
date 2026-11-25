"""Weekly insight: one short sentence about the search, from AGGREGATED numbers only (never e-mail content).

Gemini writes it when quota allows; otherwise (or when its answer is unusable) a template does. A Gemini answer that
contains any number not present in the input is rejected, so the insight can never state a made-up statistic. One
insight per Monday-start week, cached in sync_state.
"""
import json
import re
from collections import Counter
from datetime import date, timedelta
from typing import Any

from .actions import follow_ups_due
from .prompting import load_prompt
from .stats import REPLIED, _d, week_start

PURPOSE = "insight:v1"
SCHEMA = {"type": "OBJECT", "properties": {"insight": {"type": "STRING"}}, "required": ["insight"]}
KEY = "weekly_insight"


def numbers(rows: list[dict[str, Any]], today: date, follow_up_after_days: int) -> dict[str, Any]:
    monday = week_start(today)
    last_monday = monday - timedelta(days=7)
    applied = [d for r in rows if (d := _d(r.get("date_applied")))]
    by_platform: dict[str, list[int]] = {}
    for r in rows:
        p = by_platform.setdefault(r.get("platform") or "Other", [0, 0])
        p[0] += 1
        p[1] += r["display_status"] in REPLIED
    ranked = sorted(((n_rep / n, n_rep, n, p) for p, (n, n_rep) in by_platform.items() if n >= 5), reverse=True)
    c = Counter(r["display_status"] for r in rows)
    replies = sum(c[s] for s in REPLIED)
    return {
        "applications_total": len(rows),
        "applied_this_week": sum(1 for d in applied if d >= monday),
        "applied_last_week": sum(1 for d in applied if last_monday <= d < monday),
        "replies_total": replies,
        "response_rate_percent": round(100 * replies / len(rows)) if rows else 0,
        "in_progress": c["Under Review"] + c["Moved to Next Stage"] + c["Interview Scheduled"],
        "interviews": c["Interview Scheduled"],
        "offers": c["Offer"],
        "rejected": c["Rejected"],
        "ghosted": c["Ghosted"],
        "follow_ups_due": len(follow_ups_due(rows, today, follow_up_after_days)),
        "best_platform": ranked[0][3] if ranked else None,
        "best_platform_reply_percent": round(100 * ranked[0][0]) if ranked else None,
        "best_platform_applications": ranked[0][2] if ranked else None,
    }


def template(n: dict[str, Any]) -> str:
    """Deterministic fallback, built only from the numbers."""
    tw, lw = n["applied_this_week"], n["applied_last_week"]
    if tw == 0 and lw == 0:
        pace = "No new applications in the last two weeks."
    elif tw >= lw:
        pace = f"You've sent {tw} application{'s' if tw != 1 else ''} this week, {'up from' if tw > lw else 'matching'} {lw} last week."
    else:
        pace = f"{tw} application{'s' if tw != 1 else ''} so far this week against {lw} last week."
    if n["follow_ups_due"]:
        tip = f" {n['follow_ups_due']} Direct Email follow-up{'s are' if n['follow_ups_due'] != 1 else ' is'} due."
    elif n["best_platform"]:
        tip = f" {n['best_platform']} replies most often ({n['best_platform_reply_percent']}% of {n['best_platform_applications']})."
    else:
        tip = ""
    return (pace + tip).strip()


def _allowed_numbers(n: dict[str, Any]) -> set[str]:
    return {str(v) for v in n.values() if isinstance(v, int)}


def parse_insight(text: str, n: dict[str, Any]) -> str:
    """Validate Gemini's answer: JSON with a short insight that uses no number absent from the input."""
    try:
        data = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip()))
    except json.JSONDecodeError as e:
        raise ValueError("not JSON") from e
    insight = str(data.get("insight", "") if isinstance(data, dict) else "").strip()
    if not insight or len(insight) > 300:
        raise ValueError("empty or too long")
    used = set(re.findall(r"\d+", insight))
    if used - _allowed_numbers(n):
        raise ValueError(f"made-up numbers: {sorted(used - _allowed_numbers(n))}")
    return insight


def build_prompt(n: dict[str, Any]) -> str:
    return load_prompt("insight", "v1").replace("{numbers}", json.dumps(n, indent=1))


def get_insight(store, rows, today: date, follow_up_after_days: int, ai=None, *, refresh: bool = False) -> dict[str, Any]:
    """The cached insight for this week, or a new one (AI if available, else the template)."""
    from .ai import ask_json

    monday = week_start(today).isoformat()
    cached = store.get_state(KEY)
    if cached and cached.get("week") == monday and not refresh:
        return cached
    n = numbers(rows, today, follow_up_after_days)
    text, source = None, "template"
    if ai is not None and ai.available:
        text = ask_json(ai, build_prompt(n), parse=lambda t: parse_insight(t, n), schema=SCHEMA, purpose=PURPOSE)
        source = "ai" if text else "template"
    out = {"week": monday, "text": text or template(n), "source": source, "numbers": n, "generated_on": today.isoformat()}
    store.set_state(KEY, out)
    return out
