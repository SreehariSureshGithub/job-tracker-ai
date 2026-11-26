"""What automation checks before it lets an e-mail change an application.

1. Is the sender who they claim to be? Anyone can put `From: hr@globex.example` on an e-mail. Gmail records what it
   verified in its own `Authentication-Results` header (the topmost one, added by mx.google.com; a sender can add fake
   ones further down, which are ignored). The sender counts as verified when DMARC passed for the From domain, or DKIM
   or SPF passed for a domain aligned with it (the same domain, or one a subdomain of the other).
   Mail on a thread the application already tracks needs no check: only the real participants can reply there.
2. Is an interview time believable? It must fall between the day before the e-mail and 180 days after it, and its
   date must actually be written in the e-mail ("27 November", "Nov 27", "27/11", "2026-11-27", "Thursday" for a date
   within the week, "today", "tomorrow"). A time the e-mail does not state is not stored.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .constants import DISPLAY_TZ
from .matcher import domain_of, split_from

_TZ = ZoneInfo(DISPLAY_TZ)
_RESULT = re.compile(r"\b(dmarc|dkim|spf)=([a-z]+)\b([^;]*)", re.I)
_PROP = re.compile(r"\b(header\.from|header\.d|header\.i|smtp\.mailfrom)=([^\s;()]+)", re.I)


def _aligned(a: str, b: str) -> bool:
    a, b = a.lower().strip(".@ "), b.lower().strip(".@ ")
    return bool(a and b) and (a == b or a.endswith("." + b) or b.endswith("." + a))


def sender_verified(from_header: str | None, auth_results: str | None) -> bool:
    """True when Gmail's own verdict shows the From domain was authenticated (see the module docstring)."""
    domain = domain_of(split_from(from_header)[1])
    ar = (auth_results or "").strip()
    if not domain or not ar.lower().startswith("mx.google.com"):
        return False
    for m in _RESULT.finditer(ar):
        method, verdict, rest = m.group(1).lower(), m.group(2).lower(), m.group(3)
        if verdict != "pass":
            continue
        for prop, value in _PROP.findall(rest):
            value = value.split("@")[-1]
            prop = prop.lower()
            if method == "dmarc" and prop == "header.from" and _aligned(value, domain):
                return True
            if method == "dkim" and prop in ("header.i", "header.d") and _aligned(value, domain):
                return True
            if method == "spf" and prop == "smtp.mailfrom" and _aligned(value, domain):
                return True
    return False


_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december"]
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _date_is_written(day, received_local, text: str) -> bool:
    t = text.lower()
    d, m, y = day.day, day.month, day.year
    month_words = f"(?:{_MONTHS[m - 1]}|{_MONTHS[m - 1][:3]}\\.?)"
    dd = f"0?{d}(?:st|nd|rd|th)?"
    patterns = [
        rf"\b{y}[-/.]0?{m}[-/.]0?{d}(?!\d)",  # 2026-11-27, 2026-11-27T14:00
        rf"\b0?{d}[/.-]0?{m}(?:[/.-](?:{y}|{y % 100:02d}))?\b",  # 27/11, 27.11.2026
        rf"\b0?{m}[/.-]0?{d}(?:[/.-](?:{y}|{y % 100:02d}))?\b",  # 11/27 (US order)
        rf"\b{dd}\s+(?:of\s+)?{month_words}",  # 27 November, 27th of Nov
        rf"\b{month_words}\s+{dd}\b",  # November 27, Nov 27th
    ]
    if any(re.search(p, t) for p in patterns):
        return True
    gap = (day - received_local).days
    if 0 <= gap <= 7 and re.search(rf"\b{_WEEKDAYS[day.weekday()]}\b", t):
        return True
    return (gap == 0 and re.search(r"\btoday\b", t) is not None) or (gap == 1 and re.search(r"\btomorrow\b", t) is not None)


def interview_time_is_plausible(when: datetime, received_at: datetime, text: str) -> bool:
    if not (received_at - timedelta(days=1) <= when <= received_at + timedelta(days=180)):
        return False
    return _date_is_written(when.astimezone(_TZ).date(), received_at.astimezone(_TZ).date(), text or "")
