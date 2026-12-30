"""Pure functions (no I/O) so they are easy to unit test."""
import re
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

from . import zone
from .constants import STATUS_RANK

WAITING = "Waiting for Reply"


def today_local() -> date:
    return datetime.now(zone.current()).date()


def _d(value: Any) -> date | None:
    if not value:
        return None
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


# ---- ghosted (computed, never written by automation) ---------------------------------------------------------


def is_ghosted(row: dict[str, Any], today: date, ghosted_after_days: int) -> bool:
    """Waiting for Reply with no reply for N days since the later of last_update_date and your last follow-up. An
    application that was never delivered is not ghosted. An explicit 'Ghosted' always counts."""
    if row.get("status") == "Ghosted":
        return True
    if row.get("status") != WAITING or row.get("undelivered"):
        return False
    dates = [d for d in (_d(row.get("last_update_date")), _d(row.get("last_follow_up_date"))) if d]
    return bool(dates) and (today - max(dates)).days >= ghosted_after_days


def with_computed(
    row: dict[str, Any], today: date, ghosted_after_days: int, mail: dict[str, bool] | None = None
) -> dict[str, Any]:
    """The row as a page is sent it, without the owner's id. `mail` is what the stored e-mails say about this
    application (followups.mail_facts)."""
    row = {**row, **(mail or {})}
    row.pop("user_id", None)
    row.setdefault("undelivered", False)
    row.setdefault("has_incoming", False)
    ghosted = is_ghosted(row, today, ghosted_after_days)
    return {
        **row,
        "is_ghosted": ghosted,
        "display_status": "Ghosted" if ghosted else row.get("status"),
    }


# ---- list: filter / search / sort -------------------------------------------------------------------------


SORTABLE = {
    "app_code",
    "date_applied",
    "company",
    "role",
    "status",
    "platform",
    "last_update_date",
    "updated_at",
}

_SEARCH_FIELDS = (
    "app_code",
    "company",
    "role",
    "location",
    "platform",
    "contact",
    "job_ref",
    "notes",
    "latest_reply_summary",
)


def _matches_search(row: dict[str, Any], tokens: list[str]) -> bool:
    haystack = " ".join(str(row.get(f) or "") for f in _SEARCH_FIELDS).casefold()
    return all(t in haystack for t in tokens)


def filter_applications(
    rows: list[dict[str, Any]],
    *,
    q: str | None = None,
    statuses: list[str] | None = None,
    platforms: list[str] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> list[dict[str, Any]]:
    """Rows must already carry `display_status` (see with_computed)."""
    tokens = [t for t in (q or "").casefold().split() if t]
    out = []
    for r in rows:
        if statuses and r["display_status"] not in statuses:
            continue
        if platforms and r.get("platform") not in platforms:
            continue
        applied = _d(r.get("date_applied"))
        if date_from and (applied is None or applied < date_from):
            continue
        if date_to and (applied is None or applied > date_to):
            continue
        if tokens and not _matches_search(r, tokens):
            continue
        out.append(r)
    return out


def sort_applications(rows: list[dict[str, Any]], sort: str, descending: bool) -> list[dict[str, Any]]:
    if sort not in SORTABLE:
        raise ValueError(f"Cannot sort by {sort!r}")

    def key(r: dict[str, Any]):
        if sort == "status":
            return (STATUS_RANK.get(r["display_status"], 99), r["app_code"])
        v = r[sort]
        return (v.casefold() if isinstance(v, str) else v, r["app_code"])

    # Rows with no value for the sort column always go last, in either direction.
    present = [r for r in rows if sort == "status" or r.get(sort) is not None]
    missing = [r for r in rows if not (sort == "status" or r.get(sort) is not None)]
    return sorted(present, key=key, reverse=descending) + sorted(missing, key=lambda r: r["app_code"])


# ---- duplicate warning (never blocks saving) --------------------------------------------------------------

_COMPANY_NOISE = re.compile(
    r"\b(ltd|limited|llc|l\.l\.c|fz|fze|fzco|fzc|inc|corp|corporation|co|company|pvt|private|pjsc|group|holding|holdings)\b"
)


def _norm_company(name: str) -> str:
    s = re.sub(r"[^\w\s]", " ", (name or "").casefold())
    s = _COMPANY_NOISE.sub(" ", s)
    return " ".join(s.split())


def _norm_role(role: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", (role or "").casefold()).split())


def _roles_similar(a: str, b: str) -> bool:
    na, nb = _norm_role(a), _norm_role(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = set(na.split()), set(nb.split())
    if ta <= tb or tb <= ta:
        return True
    return SequenceMatcher(None, na, nb).ratio() >= 0.8


def find_duplicates(rows: list[dict[str, Any]], company: str, role: str) -> list[dict[str, Any]]:
    """Same company (normalised) and a similar role."""
    nc = _norm_company(company)
    if not nc:
        return []
    return [
        r
        for r in rows
        if _norm_company(r.get("company", "")) == nc and _roles_similar(r.get("role", ""), role)
    ]


# ---- timeline -----------------------------------------------------------------------------------------------

_HIDDEN_CHANGE_FIELDS = {"updated_by", "updated_at"}


def is_import_created(a: dict[str, Any]) -> bool:
    """True for the `created` entries of the initial import from the tracker sheet.

    That import is the only way Claude has ever created applications: the app itself creates them as 'app' (sync) or
    'user' (the form, or approving a detected application), so a `created` row by 'claude' means "imported".
    """
    return a.get("action") == "created" and a.get("actor") == "claude"


def build_timeline(activity: list[dict[str, Any]], emails: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge activity_log and emails into one newest-first list."""
    events: list[dict[str, Any]] = []
    for a in activity:
        if a["action"] == "created":
            events.append({"kind": "created", "at": a["created_at"], "actor": a["actor"], "changes": [],
                           "source": "import" if is_import_created(a) else "app"})
            continue
        changes = [
            {"field": f, "from": c.get("from"), "to": c.get("to")}
            for f, c in (a.get("changes") or {}).items()
            if f not in _HIDDEN_CHANGE_FIELDS
        ]
        if not changes:  # e.g. only the actor changed: noise
            continue
        events.append({"kind": "updated", "at": a["created_at"], "actor": a["actor"], "changes": changes})
    for e in emails:
        events.append(
            {
                "kind": "email",
                "at": e.get("received_at") or e.get("processed_at"),
                "classification": e.get("classification"),
                "summary": e.get("summary"),
                "summary_source": e.get("summary_source"),
                "subject": e.get("subject"),
                "from_address": e.get("from_address"),
                "direction": e.get("direction") or "in",  # rows stored before the column existed are all received mail
            }
        )
    events.sort(key=lambda ev: ev["at"] or "", reverse=True)
    return events
