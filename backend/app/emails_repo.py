"""`emails` (app-owned) and `review_items` (app-owned) reads/writes, plus the activity_log lookup the sync needs."""
from typing import Any

from postgrest.exceptions import APIError

EMAILS = "emails"


def _clean(v: Any) -> Any:
    """Remove NUL characters (Postgres rejects them in text and jsonb) from strings, recursively."""
    if isinstance(v, str):
        return v.replace("\x00", "")
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_clean(x) for x in v]
    return v
REVIEW = "review_items"
_CHUNK = 100


def existing_email_ids(client, ids: list[str]) -> set[str]:
    """Which of these Gmail message IDs are already stored (dedup, spec section 5 rule 7)."""
    found: set[str] = set()
    for i in range(0, len(ids), _CHUNK):
        chunk = ids[i : i + _CHUNK]
        res = client.table(EMAILS).select("gmail_message_id").in_("gmail_message_id", chunk).execute()
        found.update(r["gmail_message_id"] for r in res.data)
    return found


def insert_email(client, row: dict[str, Any]) -> bool:
    """Insert one processed email. Returns False if it was already there (never overwrites an existing row)."""
    res = (
        client.table(EMAILS)
        .upsert(_clean(row), on_conflict="gmail_message_id", ignore_duplicates=True)
        .execute()
    )
    return bool(res.data)


def create_review_item(
    client,
    type_: str,
    *,
    app_code: str | None,
    gmail_message_id: str | None,
    payload: dict[str, Any],
    reason: str,
) -> bool:
    """Create an open review item. A duplicate open item for the same email+type is silently ignored."""
    try:
        client.table(REVIEW).insert(
            {
                "type": type_,
                "app_code": app_code,
                "gmail_message_id": gmail_message_id,
                "payload": _clean(payload),
                "reason": _clean(reason),
            }
        ).execute()
        return True
    except APIError as e:
        if getattr(e, "code", None) == "23505":  # review_items_open_per_email_uidx
            return False
        raise


def last_status_actor(client, app_code: str) -> str:
    """Who last changed `status` on this application, per the trigger-maintained activity_log ('app' if never)."""
    res = (
        client.table("activity_log")
        .select("actor,changes,created_at")
        .eq("app_code", app_code)
        .order("created_at", desc=True)
        .limit(100)
        .execute()
    )
    for r in res.data:
        ch = r.get("changes") or {}
        if r["actor"] and "status" in ch:
            return r["actor"]
    return "app"


def has_direction_column(client) -> bool:
    """False until the `emails.direction` migration has been applied (the sync refuses to run without it)."""
    try:
        client.table(EMAILS).select("direction").limit(1).execute()
        return True
    except APIError:
        return False


def app_emails(client, app_code: str, thread_ids: list[str]) -> list[dict[str, Any]]:
    """Every stored e-mail linked to an application, or sitting on one of its threads (both directions)."""
    cols = "gmail_message_id,gmail_thread_id,app_code,received_at,classification,direction,subject,from_address"
    rows = {r["gmail_message_id"]: r for r in client.table(EMAILS).select(cols).eq("app_code", app_code).execute().data}
    if thread_ids:
        for r in client.table(EMAILS).select(cols).in_("gmail_thread_id", thread_ids).execute().data:
            rows.setdefault(r["gmail_message_id"], r)
    return list(rows.values())


_PAGE = 1000


def _all_pages(query) -> list[dict[str, Any]]:
    """Every row of a select: PostgREST returns at most 1000 at a time. `query()` must be ordered."""
    rows: list[dict[str, Any]] = []
    while True:
        page = query().range(len(rows), len(rows) + _PAGE - 1).execute().data
        rows.extend(page)
        if len(page) < _PAGE:
            return rows


def mail_for_facts(client) -> list[dict[str, Any]]:
    """What followups.mail_facts needs, for all applications at once: every stored e-mail, without its summary."""
    cols = "gmail_message_id,gmail_thread_id,app_code,received_at,direction,from_address,subject"
    return _all_pages(lambda: client.table(EMAILS).select(cols).order("gmail_message_id"))


def pending_emails(client, limit: int) -> list[dict[str, Any]]:
    """Incoming e-mails the rules were unsure about and no AI has looked at yet (never sent mail)."""
    res = (
        client.table(EMAILS)
        .select("gmail_message_id,gmail_thread_id,app_code,from_address,subject,received_at,direction")
        .eq("summary_source", "pending")
        .order("received_at")
        .limit(limit * 2)
        .execute()
    )
    return [r for r in res.data if (r.get("direction") or "in") == "in"][:limit]


def count_pending(client) -> int:
    res = client.table(EMAILS).select("gmail_message_id", count="exact").eq("summary_source", "pending").limit(1).execute()
    return int(res.count or 0)


_UPDATABLE = {"app_code", "classification", "confidence", "summary", "summary_source", "needs_review"}


def update_email(client, message_id: str, fields: dict[str, Any]) -> None:
    """Update the AI/rules outcome of a stored e-mail. Only these columns; the identity and direction never change."""
    bad = set(fields) - _UPDATABLE
    if bad:
        raise ValueError(f"emails columns not updatable here: {sorted(bad)}")
    client.table(EMAILS).update(_clean(fields)).eq("gmail_message_id", message_id).execute()


def own_display_name(client) -> str | None:
    """The name you sign with, read from a stored sent e-mail's From header (used to strip it from AI prompts)."""
    from email.utils import parseaddr

    res = client.table(EMAILS).select("from_address").eq("direction", "out").limit(1).execute()
    return (parseaddr(res.data[0]["from_address"])[0] or None) if res.data else None
