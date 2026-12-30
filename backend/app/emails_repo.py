"""`emails` (app-owned) and `review_items` (app-owned) reads/writes, plus the activity_log lookup the sync needs."""
from datetime import datetime, timezone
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


# The unique index allows one open item per (type, e-mail), so the items for the 2nd and later jobs of one e-mail carry no
# gmail_message_id and name it in payload.source_message_id instead.


def item_message_id(item: dict[str, Any]) -> str | None:
    return item.get("gmail_message_id") or (item.get("payload") or {}).get("source_message_id")


def item_message_ids(item: dict[str, Any]) -> list[str]:
    """Every e-mail an item is about: its own, then the others about the same job (payload.related, see folding.py)."""
    related = [r["id"] for r in (item.get("payload") or {}).get("related") or []]
    return list(dict.fromkeys(m for m in [item_message_id(item), *related] if m))


def _items(client, cols: str, *, only_open: bool) -> list[dict[str, Any]]:
    def query():
        q = client.table(REVIEW).select(cols)
        return (q.eq("status", "open") if only_open else q).order("id")

    return _all_pages(query)


def open_review_items(client) -> list[dict[str, Any]]:
    return _items(client, "*", only_open=True)


def update_review_item(client, item_id: int, fields: dict[str, Any]) -> bool:
    """Change an OPEN item: another e-mail about its job arrived, or its job is on the list now. False when it was
    resolved meanwhile: what you decided is never rewritten."""
    res = client.table(REVIEW).update(_clean(fields)).eq("id", item_id).eq("status", "open").execute()
    return bool(res.data)


def clear_needs_review_if_done(client, message_id: str) -> None:
    """Unmark the e-mail once no open item is about it. It is dealt with then: no later sync reads it for the AI again,
    which is what keeps a dismissed item from coming back."""
    open_ = _items(client, "id,gmail_message_id,payload", only_open=True)
    if any(message_id in item_message_ids(i) for i in open_):
        return
    client.table(EMAILS).update({"needs_review": False}).eq("gmail_message_id", message_id).execute()
    client.table(EMAILS).update({"summary_source": "rules"}).eq("gmail_message_id", message_id).eq("summary_source", "pending").execute()


def items_about(client, message_id: str) -> list[dict[str, Any]]:
    """Every item of any status about one e-mail, including those that can only name it in the payload."""
    items = _items(client, "id,type,status,app_code,gmail_message_id,payload", only_open=False)
    return [i for i in items if message_id in item_message_ids(i)]


def thread_apps(client, thread_id: str) -> list[str]:
    """The applications that stored mail on this thread is linked to."""
    rows = client.table(EMAILS).select("app_code").eq("gmail_thread_id", thread_id).execute().data
    return sorted({r["app_code"] for r in rows if r.get("app_code")})


def thread_emails(client, thread_id: str) -> list[dict[str, Any]]:
    """The stored mail of one conversation, both directions."""
    return (client.table(EMAILS).select("gmail_message_id,direction,received_at").eq("gmail_thread_id", thread_id)
            .execute().data)


def linked_emails(client) -> list[dict[str, Any]]:
    """Every stored e-mail that is linked to an application."""
    rows = _all_pages(lambda: client.table(EMAILS).select("gmail_message_id,gmail_thread_id,app_code").order("gmail_message_id"))
    return [r for r in rows if r.get("app_code")]


def open_new_applications(client) -> list[dict[str, Any]]:
    return _all_pages(
        lambda: client.table(REVIEW).select("*").eq("type", "new_application").eq("status", "open").order("id"))


def close_review_item(client, item_id: int, status: str) -> bool:
    """Only an OPEN item can be closed: a second click (or a second tab) cannot resolve it twice."""
    res = (
        client.table(REVIEW)
        .update({"status": status, "resolved_at": datetime.now(timezone.utc).isoformat()})
        .eq("id", item_id)
        .eq("status", "open")
        .execute()
    )
    return bool(res.data)


def answered_by(item: dict[str, Any], mails: dict[str, dict[str, Any]], thread_id: str, before_iso: str) -> bool:
    """Is a sent mail on `thread_id` at `before_iso` your answer to this item? The thread must carry one of its e-mails,
    and nothing about the job may have arrived after you wrote. `mails`: the stored rows, by message id."""
    if not (item["type"] == "unmatched_email" and item.get("app_code") and (item.get("payload") or {}).get("group") == "answer"):
        return False
    about = [r for m in item_message_ids(item) if (r := mails.get(m)) and r.get("received_at")]
    before = datetime.fromisoformat(before_iso)
    return (any(r["gmail_thread_id"] == thread_id for r in about)
            and all(datetime.fromisoformat(r["received_at"]) < before for r in about))


def open_answer_items(client, thread_id: str, before_iso: str) -> list[dict[str, Any]]:
    """Open "needs an answer" items about mail of an application that had arrived on this thread by `before_iso`."""
    items = client.table(REVIEW).select("*").eq("type", "unmatched_email").eq("status", "open").execute().data
    mids = sorted({m for i in items if i.get("app_code") for m in item_message_ids(i)})
    if not mids:
        return []
    rows = client.table(EMAILS).select("gmail_message_id,gmail_thread_id,received_at").in_("gmail_message_id", mids).execute().data
    mails = {r["gmail_message_id"]: r for r in rows}
    return [i for i in items if answered_by(i, mails, thread_id, before_iso)]


def close_answer_items(client, thread_id: str, before_iso: str) -> int:
    """You wrote on the thread: what was waiting for your answer there is done."""
    closed = 0
    for item in open_answer_items(client, thread_id, before_iso):
        if close_review_item(client, item["id"], "approved"):
            closed += 1
            for message_id in item_message_ids(item):
                clear_needs_review_if_done(client, message_id)
    return closed


def unfinished_emails(client, limit: int) -> list[dict[str, Any]]:
    """Stored as needing review but no item of any status carries their id or lists them as related: the run died
    between the two writes. The item carrying the id is written last (an e-mail naming several jobs has others that only
    name it in the payload), and a dismissed item is still an item, so what you dismissed never comes back."""
    rows = _all_pages(lambda: client.table(EMAILS).select("*").eq("needs_review", True).order("gmail_message_id"))
    if not rows:
        return []
    named: set[str] = set()
    for item in _items(client, "gmail_message_id,payload", only_open=False):
        named.add(item.get("gmail_message_id"))
        named.update(r["id"] for r in (item.get("payload") or {}).get("related") or [])
    return sorted((r for r in rows if r["gmail_message_id"] not in named), key=lambda r: r.get("received_at") or "")[:limit]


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
    cols = "gmail_message_id,gmail_thread_id,app_code,received_at,classification,direction,subject,from_address,summary"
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


def all_rows(client, table: str, order: str) -> list[dict[str, Any]]:
    """Every row a person has in one table."""
    return _all_pages(lambda: client.table(table).select("*").order(order))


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


def all_pending(client) -> list[dict[str, Any]]:
    """Every incoming e-mail that is still unread, however many."""
    cols = "gmail_message_id,gmail_thread_id,app_code,from_address,subject,received_at,direction,classification,summary"
    rows = _all_pages(lambda: client.table(EMAILS).select(cols).eq("summary_source", "pending").order("gmail_message_id"))
    return [r for r in rows if (r.get("direction") or "in") == "in"]


def is_pending(client, message_id: str) -> bool:
    """Read now: the person may have answered it a moment ago."""
    rows = client.table(EMAILS).select("summary_source").eq("gmail_message_id", message_id).limit(1).execute().data
    return bool(rows) and rows[0]["summary_source"] == "pending"


def close_read_item(client, item: dict[str, Any]) -> None:
    """A question about mail that could not be read, which has been read now. Marked, since nobody answered it."""
    changed = (client.table(REVIEW).update({
        "status": "dismissed", "resolved_at": datetime.now(timezone.utc).isoformat(),
        "payload": _clean({**(item.get("payload") or {}), "read_later": True}),
    }).eq("id", item["id"]).eq("status", "open").execute().data)
    if changed and (message_id := item_message_id(item)):
        clear_needs_review_if_done(client, message_id)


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
