"""`emails` (app-owned) and `review_items` (app-owned) reads/writes, plus the activity_log lookup the sync needs."""
from typing import Any

from postgrest.exceptions import APIError

EMAILS = "emails"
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
        .upsert(row, on_conflict="gmail_message_id", ignore_duplicates=True)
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
                "payload": payload,
                "reason": reason,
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
    cols = "gmail_message_id,gmail_thread_id,app_code,received_at,classification,direction"
    rows = {r["gmail_message_id"]: r for r in client.table(EMAILS).select(cols).eq("app_code", app_code).execute().data}
    if thread_ids:
        for r in client.table(EMAILS).select(cols).in_("gmail_thread_id", thread_ids).execute().data:
            rows.setdefault(r["gmail_message_id"], r)
    return list(rows.values())
