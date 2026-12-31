"""Gmail sync (spec section 6): fetch -> pre-filter -> read (template, rules, AI) -> file -> store.

`run_sync` is a generator of progress events (a background job keeps the latest state for the page to poll; see
sync_job.py). It talks to Gmail through a `source` and to the database through a `store`, both injectable, so the whole
pipeline is unit-testable. What one e-mail says is in intake.py; what it does to the tracker is in filing.py.

Guarantees:
- Idempotent: emails are deduplicated by gmail_message_id; re-running changes nothing.
- Never throws away your data: automation only moves a status forward, skips locked rows, and asks (review item)
  when it is not allowed to apply something that looks meaningful.
- No confirmation is dropped: each one is added, attached or waits in review.
- Never fails because of AI: a complete template never reaches it, and unsure mail waits as 'pending' without it.
- Writes to `applications` go only through applications_repo (always `updated_by='app'`, updates
  optimistic-concurrency checked). A lost race becomes a `conflict` review item.
- With a `gate` (sync_gate.py), a disconnect or a block stops the run between two mails: what is written is whole, nothing
  is written afterwards and the cursor stays where it was.
- Everything is one person's: the store, and the lock that lets only one sync of theirs run at a time.
"""
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator, Protocol

from . import applications_repo, emails_repo, folding, gmail_link, state_repo, unsure, welcome, zone
from .ai import AiService
from .classifier import Classification, classify
from .filing import Filed, distinct_jobs, file_mail, job_key, template_summary
from .gemini import AiResult
from .gmail import MailBody, MailMeta, RateLimited
from .intake import Reading, read_mail
from .mail_text import clean_body, mask_codes, summarize
from .matcher import Index, build_index, domain_of, is_platform_sender, match_email, prefilter, split_from
from .noise import is_delivery_notice
from .outbound import finalize_follow_ups, process_outbound
from .sync_gate import Gate, Gated, KeyedLocks, SyncStopped, stopped_event

BACKLOG_LIMIT = 150  # stored 'pending' e-mails looked at per sync
CHUNK = 40  # emails fetched, processed and committed per round: bounded memory, resumable after a stop
OVERLAP = timedelta(hours=6)  # re-scan a little before the last sync; dedup makes it free
MAX_AWAY_ITEMS = 100

KEY_LAST_SYNC = "last_sync_at"
KEY_HISTORY = "last_history_id"
KEY_AWAY = "away_digest"
KEY_SENT_BACKFILL = "sent_backfill_done"  # set once the one-time sent-mail backfill has completed cleanly
KEY_FU_DIRTY = "followups_dirty"  # applications whose follow-ups still need counting after an unclean run

_locks = KeyedLocks()  # by user id


def is_running(user_id: str | None) -> bool:
    return _locks.get(user_id).locked()


# ---- storage seam ----------------------------------------------------------------------------------------------


class Store(Protocol):
    def fetch_apps(self) -> list[dict[str, Any]]: ...
    def get_state(self, key: str) -> Any | None: ...
    def set_state(self, key: str, value: Any) -> None: ...
    def existing_email_ids(self, ids: list[str]) -> set[str]: ...
    def insert_email(self, row: dict[str, Any]) -> bool: ...
    def create_review_item(
        self, type_: str, *, app_code: str | None, gmail_message_id: str | None, payload: dict, reason: str
    ) -> bool: ...
    def update_app(self, app_code: str, changes: dict[str, Any], expected_updated_at: str) -> dict[str, Any] | None: ...
    def status_actor(self, app_code: str) -> str: ...
    def app_emails(self, app_code: str, thread_ids: list[str]) -> list[dict[str, Any]]: ...
    def schema_ready(self) -> bool: ...
    def pending_emails(self, limit: int) -> list[dict[str, Any]]: ...
    def update_email(self, message_id: str, fields: dict[str, Any]) -> None: ...
    def count_pending(self) -> int: ...
    def insert_app(self, data: dict[str, Any]) -> dict[str, Any]: ...
    def open_new_applications(self) -> list[dict[str, Any]]: ...
    def close_review_item(self, item_id: int, status: str) -> bool: ...
    def close_answer_items(self, thread_id: str, before_iso: str) -> int: ...
    def unfinished_emails(self, limit: int) -> list[dict[str, Any]]: ...
    def items_about(self, message_id: str) -> list[dict[str, Any]]: ...
    def thread_apps(self, thread_id: str) -> list[str]: ...
    def open_review_items(self) -> list[dict[str, Any]]: ...
    def update_review_item(self, item_id: int, fields: dict[str, Any]) -> bool: ...
    def all_pending(self) -> list[dict[str, Any]]: ...
    def is_pending(self, message_id: str) -> bool: ...
    def close_read_item(self, item: dict[str, Any]) -> None: ...


# The methods of Store that write: with a gate, each is a unit of its own.
STORE_WRITES = ("set_state", "insert_email", "create_review_item", "update_app", "update_email", "insert_app",
                "close_review_item", "close_answer_items", "update_review_item", "close_read_item")


class SupabaseStore:
    def __init__(self, client):
        self.c = client
        self.user_id = getattr(client, "user_id", None)  # whose data this is

    def fetch_apps(self):
        return applications_repo.fetch_all_applications(self.c)

    def get_state(self, key):
        return state_repo.get_state(self.c, key)

    def set_state(self, key, value):
        state_repo.set_state(self.c, key, value)

    def existing_email_ids(self, ids):
        return emails_repo.existing_email_ids(self.c, ids)

    def insert_email(self, row):
        return emails_repo.insert_email(self.c, row)

    def create_review_item(self, type_, *, app_code, gmail_message_id, payload, reason):
        return emails_repo.create_review_item(
            self.c, type_, app_code=app_code, gmail_message_id=gmail_message_id, payload=payload, reason=reason
        )

    def update_app(self, app_code, changes, expected_updated_at):
        return applications_repo.update_application(
            self.c, app_code, changes, expected_updated_at=expected_updated_at, actor="app"
        )

    def status_actor(self, app_code):
        return emails_repo.last_status_actor(self.c, app_code)

    def app_emails(self, app_code, thread_ids):
        return emails_repo.app_emails(self.c, app_code, thread_ids)

    def schema_ready(self):
        return emails_repo.has_direction_column(self.c)

    def pending_emails(self, limit):
        return emails_repo.pending_emails(self.c, limit)

    def update_email(self, message_id, fields):
        emails_repo.update_email(self.c, message_id, fields)

    def count_pending(self):
        return emails_repo.count_pending(self.c)

    def insert_app(self, data):
        return applications_repo.insert_application(self.c, data, actor="app")

    def open_new_applications(self):
        return emails_repo.open_new_applications(self.c)

    def close_review_item(self, item_id, status):
        return emails_repo.close_review_item(self.c, item_id, status)

    def close_answer_items(self, thread_id, before_iso):
        return emails_repo.close_answer_items(self.c, thread_id, before_iso)

    def unfinished_emails(self, limit):
        return emails_repo.unfinished_emails(self.c, limit)

    def items_about(self, message_id):
        return emails_repo.items_about(self.c, message_id)

    def thread_apps(self, thread_id):
        return emails_repo.thread_apps(self.c, thread_id)

    def open_review_items(self):
        return emails_repo.open_review_items(self.c)

    def update_review_item(self, item_id, fields):
        return emails_repo.update_review_item(self.c, item_id, fields)

    def all_pending(self):
        return emails_repo.all_pending(self.c)

    def is_pending(self, message_id):
        return emails_repo.is_pending(self.c, message_id)

    def close_read_item(self, item):
        emails_repo.close_read_item(self.c, item)


# ---- helpers ---------------------------------------------------------------------------------------------------


def compute_since(apps: list[dict[str, Any]], last_sync_iso: str | None, now: datetime) -> tuple[datetime, bool]:
    """Where to start fetching. First run: the earliest date_applied (not a fixed window), so no reply is missed."""
    if last_sync_iso:
        return datetime.fromisoformat(last_sync_iso) - OVERLAP, False
    dates = [a["date_applied"] for a in apps if a.get("date_applied")]
    if dates:
        first = datetime.fromisoformat(min(dates)).replace(tzinfo=zone.current())
        return first.astimezone(timezone.utc), True
    return now - timedelta(days=14), True


def sent_query(since: datetime) -> str:
    """Only sent mail (the one-time backfill); drafts and scheduled-but-unsent mail are still excluded."""
    return f"after:{int(since.timestamp())} in:sent -in:chats -in:drafts -in:scheduled"


def gmail_query(since: datetime) -> str:
    return f"after:{int(since.timestamp())} -in:chats -in:drafts -in:scheduled"


def _bucket(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return items[-MAX_AWAY_ITEMS:]  # keep the newest


# ---- one email -------------------------------------------------------------------------------------------------


class Counters(dict):
    def __init__(self) -> None:
        super().__init__()
        self.layouts: dict[str, dict[str, int]] = {"templates": {}, "incomplete_layouts": {}}  # by sender domain

    def bump(self, k: str, n: int = 1) -> None:
        self[k] = self.get(k, 0) + n

    def layout(self, meta: MailMeta, reading: Reading) -> None:
        """Count recognised and unexpected layouts, so that a sender who changed theirs is noticed. Domains only."""
        # A board's many notifications are unexpected layouts too, and matter to nobody: not counted.
        if not reading.template or (not reading.complete and reading.classification.classification == "Irrelevant"):
            return
        kind = "templates" if reading.complete else "incomplete_layouts"
        domain = domain_of(split_from(meta.from_header)[1])
        self.bump(kind)
        self.layouts[kind][domain] = self.layouts[kind].get(domain, 0) + 1


def _storable(text: str | None) -> str | None:
    """Postgres refuses the NUL character, so no write may carry one."""
    return text.replace("\x00", "") if text else text


def _read(idx: Index, meta: MailMeta, body: MailBody) -> Reading:
    return read_mail(meta.from_header, meta.subject, _storable(body.text), _storable(body.html),
                     received_at=meta.received_at, on_tracked_thread=meta.thread_id in idx.by_thread)


def ai_priority(idx: Index, meta: MailMeta, reading: Reading) -> int | None:
    """Who gets the AI first when quota is low (spec section 8): 0 unmatched but job-related replies, 1 replies on
    tracked applications, 2 everything else unsure (platform notifications, weak matches). None = AI not needed."""
    if not reading.needs_ai:
        return None
    m = match_email(idx, meta.thread_id, meta.from_header, meta.subject, reading.text)
    if m.app_code and not m.weak:
        return 1
    if is_platform_sender(domain_of(split_from(meta.from_header)[1])):
        return 2
    return 0


def _ai_selection(ai: AiService | None, idx: Index, items: list[tuple[MailMeta, Reading]]) -> set[str]:
    """Which of these unsure incoming e-mails get an AI call, when quota is low: the most important first (oldest first
    within a priority), up to what is left today. The calls themselves happen in date order, one e-mail at a time, and
    each answer is written before the next call (see `handle` in _run)."""
    if ai is None or not ai.available:
        return set()
    wanted = []
    for meta, reading in items:
        pr = ai_priority(idx, meta, reading)
        if pr is not None:
            wanted.append((pr, meta.received_at, meta.id))
    wanted.sort(key=lambda w: (w[0], w[1]))
    return {mid for _, _, mid in wanted[: ai.limiter.remaining_today()]}


def _named(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    draft = payload.get("draft") or payload
    return draft.get("company"), draft.get("role")


def _store_items(
    store: Store, idx: Index, meta: MailMeta, filed: Filed, *, several: bool, again: bool, counters: Counters
) -> None:
    """Only one open item per type and e-mail can carry the e-mail's id. So the items of an e-mail naming several jobs
    name it in their payload, and only the last carries the id too: see emails_repo.unfinished_emails. Mail about one
    job that already has an open item goes into that item (folding.py)."""
    review = filed.review
    if several and again:  # cut short last time: what was already asked is not asked twice
        asked = {job_key(*_named(i.get("payload") or {})) for i in store.items_about(meta.id)}
        review = [i for i in review if job_key(*_named(i.payload)) not in asked]
    for n, item in enumerate(review):
        mid: str | None = meta.id
        if several:
            item.payload.update(source_message_id=meta.id, source_thread_id=meta.thread_id)
            mid = meta.id if n == len(review) - 1 else None
        elif folding.place(store, idx, meta.id, item.type, item.app_code, item.payload, item.reason):
            continue
        if store.create_review_item(item.type, app_code=item.app_code, gmail_message_id=mid, payload=item.payload,
                                    reason=item.reason):
            counters.bump("review_items")


def process_email(
    store: Store,
    idx: Index,
    meta: MailMeta,
    reading: Reading,
    counters: Counters,
    away: list[dict[str, Any]],
    *,
    ai: AiResult | None = None,
    existing: bool = False,
    can_create: bool = True,
    own: str = "",
    asks: bool = False,
    asked: bool = False,
) -> None:
    """Process one incoming e-mail. `ai` is Gemini's answer for it, if it was asked (only ever for mail the rules were
    unsure about). `existing=True` updates a row stored earlier instead of inserting a new one. `asks`: its person is
    asked about mail that nobody could read (see unsure.py). `asked`: there may be such a question about it already."""
    cls: Classification = reading.classification
    jobs = distinct_jobs(reading.jobs)
    if reading.complete and jobs:
        summary = template_summary(jobs, reading.text)
    else:
        summary = "" if reading.ignore else summarize(reading.text)
    use_ai = ai is not None and reading.needs_ai
    if use_ai:
        cls = Classification(ai.classification, ai.confidence, hits=["ai"])
        summary = _storable(mask_codes(ai.summary or "")) or summary
    pending = reading.needs_ai and not use_ai  # unsure and no AI yet: it waits for a later sync
    filed = file_mail(store, idx, meta, reading, cls, summary, ai=ai if use_ai else None, counters=counters, own=own,
                      can_create=can_create, ask_what=asks and pending)

    needs_review = bool(filed.review)
    if asks and not needs_review:  # the rules know enough, and nothing is left to ask: it does not wait
        pending = False
    row = {
        "gmail_message_id": meta.id,
        "gmail_thread_id": meta.thread_id,
        "app_code": filed.app_code,
        "from_address": meta.from_header[:300] or None,
        "subject": mask_codes(meta.subject)[:500] or None,
        "received_at": meta.received_at.isoformat(),
        "classification": cls.classification,
        "confidence": round(cls.confidence, 2),
        "summary": filed.summary or None,
        "summary_source": "ai" if use_ai else ("pending" if pending else "rules"),
        "needs_review": needs_review,
        "direction": "in",
    }
    def ask() -> None:
        _store_items(store, idx, meta, filed, several=len(jobs) > 1, again=existing, counters=counters)

    if existing:
        if asked:  # the new question before the mail counts as read: cut short in between, it is read once more
            ask()
        fields = ["app_code", "classification", "confidence", "summary", "summary_source"]
        if needs_review:  # never cleared here: a question asked earlier may still be open
            fields.append("needs_review")
        store.update_email(meta.id, {k: row[k] for k in fields})
        counters.bump("backlog_resolved")
    else:
        store.insert_email(row)
    counters.bump("by_ai" if use_ai else "pending" if pending else "by_rules")
    counters.layout(meta, reading)
    if not (existing and asked):
        ask()
    elif not pending:
        unsure.close_read(store, meta.id)

    for entry in filed.away:
        away.append({"gmail_message_id": meta.id, "subject": mask_codes(meta.subject)[:160],
                     "received_at": meta.received_at.isoformat(), "needs_review": needs_review, **entry})


# ---- the whole run ---------------------------------------------------------------------------------------------


def run_sync(
    store: Store,
    source,
    *,
    own_address: str | None = None,
    now: datetime | None = None,
    ai: AiService | None = None,
    gate: Gate | None = None,
    allowed: Callable[[], bool] | None = None,
    invited: bool = False,
    asks: bool | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield progress events: start, listed, progress..., done | error | stopped. Only one run of a person at a time.
    `allowed` says whether they may still be synced; it is asked with every look at the connection. `invited`: they are
    not the owner, and may have chosen a first import. `asks`: mail nobody could read becomes a question to them; if it is
    not said, that is so for everybody who was invited."""
    lock = _locks.get(getattr(store, "user_id", None))
    if not lock.acquire(blocking=False):
        yield {"type": "busy", "message": "A sync is already running."}
        return
    usage = getattr(ai, "usage", None)
    stopped = False
    try:
        if gate is not None:
            store = Gated(store, gate, STORE_WRITES)
            if ai is not None:
                ai.usage = Gated(usage, gate, ("log",))
        yield from _run(store, source, own_address, now or datetime.now(timezone.utc), ai, gate, allowed, invited,
                        invited if asks is None else asks)
    except SyncStopped:
        stopped = True
    except Exception:
        if gate is None or not gate.stopped:  # after a stop, an error is Google refusing the withdrawn token
            raise
        stopped = True
    finally:
        if gate is not None and ai is not None:
            ai.usage = usage
        lock.release()
    if stopped:
        yield stopped_event()


def _run(
    store: Store, source, own_address: str | None, now: datetime, ai: AiService | None = None, gate: Gate | None = None,
    allowed: Callable[[], bool] | None = None, invited: bool = False, asks: bool = False,
) -> Iterator[dict[str, Any]]:
    unit = gate.unit if gate is not None else nullcontext
    connection = store.get_state(gmail_link.KEY)

    def still_connected() -> None:
        """A disconnect or block in this process has stopped the gate; one in another shows only in the database."""
        if gate is None:
            return
        if (gate.stopped or (allowed is not None and not allowed())
                or gmail_link.replaced(connection, store.get_state(gmail_link.KEY))):
            gate.stopped = True
            raise SyncStopped

    still_connected()
    if not store.schema_ready():
        yield {"type": "error", "reconnect_required": False,
               "message": "Database migration pending: emails.direction does not exist yet."}
        return
    apps = store.fetch_apps()
    idx = build_index(apps)
    last = (store.get_state(KEY_LAST_SYNC) or {}).get("at")
    since, first_run = compute_since(apps, last, now)
    chosen = store.get_state(welcome.IMPORT_KEY) if invited else None
    from_day = welcome.waiting_import(chosen)
    if from_day:  # on a first run the chosen day is the answer to "how far back?"
        since = from_day if first_run else min(since, from_day)
    # Questions asked while the server had no key are still closed once their mail is read, though no new ones are asked.
    asked = asks or any(i["type"] == unsure.TYPE for i in store.open_review_items())
    if asked:
        with unit(), unsure.settling(store.user_id):
            unsure.make_good(store, ask=asks)
    yield {"type": "start", "since": since.isoformat(), "first_run": first_run}

    history_id = source.profile_history_id()
    refs = source.list_refs(gmail_query(since))

    # One-time sent-mail backfill. Sent mail was not stored before the sent-mail path existed, and the incremental window
    # (since the last sync) never reaches back to it. Until the backfill has completed once, also list ALL sent mail
    # from the earliest date_applied. Already-stored mail is skipped by the usual de-duplication.
    backfill = store.get_state(KEY_SENT_BACKFILL) is None
    backfill_since = from_day or compute_since(apps, None, now)[0]
    backfill_listed = 0
    if backfill and backfill_since < since:
        have = {r.id for r in refs}
        extra = [r for r in source.list_refs(sent_query(backfill_since)) if r.id not in have]
        refs = refs + extra
        backfill_listed = len(extra)
    known = store.existing_email_ids([r.id for r in refs])
    fresh = [r for r in refs if r.id not in known]

    own = (own_address or "").lower()

    def skip(m: MailMeta) -> bool:
        # Drafts and scheduled-but-unsent mail did not happen yet: counted once it is actually sent.
        # (Mail from my own address that is not in Sent is not a reply either.)
        return m.is_unsent or (not m.is_sent and bool(own and own in m.from_header.lower()))

    # Mail on a tracked thread is relevant by definition, so it is fetched once, in full. Everything else costs a
    # cheap headers-only call first. Incoming mail is fetched in full only if its sender passes the pre-filter (and
    # job-alert style mail is stored from its headers alone). SENT mail always goes to its own path, in full.
    on_thread = {r.id for r in fresh if r.thread_id in idx.by_thread}
    others = [r.id for r in fresh if r.id not in on_thread]
    metas = source.metadata(others) if others else {}
    sent_ids = {i for i in others if i in metas and metas[i].is_sent and not skip(metas[i])}
    passing = {
        i for i in others
        if i in metas and i not in sent_ids and not skip(metas[i])
        and prefilter(idx, metas[i].thread_id, metas[i].from_header, metas[i].subject, metas[i].snippet)
    }
    header_only = {  # junk by its subject alone is not fetched; a delivery failure always is
        i for i in passing
        if not is_delivery_notice(metas[i].from_header)
        and (c := classify(metas[i].subject, "", metas[i].from_header)).classification == "Irrelevant" and c.confident
    }
    wanted = on_thread | passing | sent_ids
    # Gmail lists newest first; reversed it is a good chronological order for chunked, resumable processing.
    order = [r.id for r in reversed(fresh) if r.id in wanted]

    counters = Counters()
    away: list[dict[str, Any]] = []
    drafts_seen: set[tuple[str, str]] = set()
    touched: set[str] = set()  # applications whose sent mail changed: their follow-ups are counted at the end
    failed_threads: set[str] = set()  # threads of e-mails that failed this run
    dirty: set[str] = set((store.get_state(KEY_FU_DIRTY) or {}).get("codes", []))
    away_saved = 0
    partial = False

    # A sync can be cut short at any progress event (tab closed, server restart): the generator simply stops. Anything
    # that must survive that is written as it happens, never only at the end.
    def remember_dirty() -> None:
        store.set_state(KEY_FU_DIRTY, {"codes": sorted(touched | dirty)})

    def save_away() -> None:
        nonlocal away_saved
        if len(away) > away_saved:
            digest = store.get_state(KEY_AWAY) or {"since": now.isoformat(), "items": []}
            seen = {(i.get("gmail_message_id"), i.get("app_code")) for i in digest["items"]}
            new = [a for a in away[away_saved:] if (a["gmail_message_id"], a.get("app_code")) not in seen]
            digest["items"] = _bucket([*digest["items"], *new])
            store.set_state(KEY_AWAY, digest)
            away_saved = len(away)
    if ai is not None:
        ai.begin()  # today's usage, from ai_usage

    def settling():
        """While a mail that may have been asked about is settled, its person cannot be answering at the same moment."""
        return unsure.settling(store.user_id) if asked else nullcontext()

    # Backlog: e-mails stored 'pending' by earlier syncs (the rules were unsure and the AI was out of quota or off).
    # First pass is free: a pending e-mail whose sender + subject are now recognisably junk is closed without a call.
    backlog: list[str] = []
    pending_rows = store.pending_emails(BACKLOG_LIMIT)
    for row in sorted(pending_rows, key=lambda r: r["received_at"] or ""):
        c = classify(row.get("subject"), "", row.get("from_address"))
        if c.classification == "Irrelevant" and c.confident:
            with unit(), settling():
                if asked and not store.is_pending(row["gmail_message_id"]):
                    continue
                store.update_email(row["gmail_message_id"], {
                    "classification": "Irrelevant", "confidence": round(c.confidence, 2), "summary_source": "rules"})
                if asked:
                    unsure.close_read(store, row["gmail_message_id"])
            counters.bump("backlog_irrelevant")
        else:
            backlog.append(row["gmail_message_id"])
    if ai is None or not ai.available:
        backlog = []  # reading their bodies again only makes sense when there is AI quota to spend on them
    # Stored as needing review but never asked: a run that was cut short. Finished first, AI or not.
    unfinished = [r["gmail_message_id"] for r in store.unfinished_emails(BACKLOG_LIMIT)]
    backlog = [i for i in backlog if i not in unfinished]
    total = len(unfinished) + len(backlog) + len(order)
    done_n = 0
    yield {"type": "listed", "in_mailbox": len(refs), "new": len(fresh), "relevant": len(order),
           "backlog": len(unfinished) + len(backlog), "total": total,
           "sent_backfill": backfill_listed if backfill else 0}

    def handle(items: list[tuple[MailMeta, MailBody]], existing: bool, can_create: bool = True):
        """Process one chunk, oldest first: AI answers for the unsure incoming mail (most important first), then each
        e-mail through its own path. Sent mail never reaches the AI."""
        nonlocal done_n
        waited = asked and existing and not can_create  # asked about in Needs review
        readings: dict[str, Any] = {}  # incoming: a Reading; sent: the cleaned text
        for m, b in items:
            try:
                m.subject = _storable(m.subject)
                readings[m.id] = _storable(mask_codes(clean_body(b.text, b.html))) if m.is_sent else _read(idx, m, b)
            except Exception as e:  # one unreadable e-mail must not take the rest of the chunk with it
                counters.bump("errors")
                failed_threads.add(m.thread_id)
                yield {"type": "warning", "message": f"{m.id}: {type(e).__name__}"}
        items = [(m, b) for m, b in items if m.id in readings]
        if ai is not None:
            for m, _ in items:
                ai.learn_names(own, m.to_header)
        selected = _ai_selection(ai, idx, [(m, readings[m.id]) for m, _ in items if not m.is_sent])
        for meta, b in items:
            try:
                reading, answer = None, None
                if not meta.is_sent:
                    # Read again: an earlier e-mail of this chunk may have started tracking this thread.
                    reading = _read(idx, meta, b)
                    if waited and not store.is_pending(meta.id):
                        continue  # answered meanwhile: never sent
                    if meta.id in selected and ai is not None and ai.available and reading.needs_ai:
                        try:  # the AI must never fail the sync
                            answer = yield from ai.request(message_id=meta.id, from_header=meta.from_header,
                                                           subject=mask_codes(meta.subject), body=reading.text,
                                                           to_header=meta.to_header)
                        except Exception:
                            answer = None
                    if waited and answer is None and reading.needs_ai:
                        continue  # no answer: its question stands as it is
                # Written right away (no yield in between): an interrupted sync never throws a paid answer away.
                with unit(), settling():  # the whole of one mail, or none of it
                    if waited and not store.is_pending(meta.id):
                        continue  # answered while Gemini was reading it: the person's word counts
                    if meta.is_sent:
                        before = len(touched)
                        process_outbound(store, idx, meta, readings[meta.id], b.attachments, own, counters,
                                         drafts_seen, touched, away, invited=invited)
                        if len(touched) > before:
                            remember_dirty()  # before the next yield: an abort must not lose the follow-up count
                    else:
                        process_email(store, idx, meta, reading, counters, away, ai=answer, existing=existing,
                                      can_create=can_create, own=own, asks=asks, asked=asked)
                    save_away()
            except Exception as e:  # one bad email must not stop the sync
                counters.bump("errors")
                failed_threads.add(meta.thread_id)
                yield {"type": "warning", "message": f"{meta.id}: {type(e).__name__}"}
            done_n += 1
            yield {"type": "progress", "done": done_n, "total": total}

    def again(ids: list[str], *, can_create: bool):
        """Stored e-mails once more. Old mail waiting for the AI asks instead of adding applications."""
        nonlocal done_n, partial
        for k in range(0, len(ids), CHUNK):
            if partial or (not can_create and (ai is None or not ai.available)):
                break  # the rest of the backlog stays pending for the next sync with quota
            chunk, start = ids[k : k + CHUNK], done_n
            still_connected()
            try:
                full = source.fetch_full(chunk)
            except RateLimited as e:
                partial = True
                yield {"type": "warning", "message": f"{e}. Stopping here; the rest continues on the next sync."}
                break
            items = sorted((full[i] for i in chunk if i in full and not skip(full[i][0]) and not full[i][0].is_sent),
                           key=lambda it: it[0].received_at)
            yield from handle(items, existing=True, can_create=can_create)
            done_n = start + len(chunk)
            yield {"type": "progress", "done": done_n, "total": total}

    yield from again(unfinished, can_create=True)
    yield from again(backlog, can_create=False)

    base = len(unfinished) + len(backlog)
    for k in range(0, 0 if partial else len(order), CHUNK):
        chunk = order[k : k + CHUNK]
        need = [i for i in chunk if i not in header_only]
        still_connected()
        try:
            full = source.fetch_full(need) if need else {}
        except RateLimited as e:
            partial = True
            yield {"type": "warning", "message": f"{e}. Stopping here; the rest continues on the next sync."}
            break
        items = [full[i] for i in need if i in full] + [(metas[i], MailBody(None, None)) for i in chunk if i in header_only]
        items = sorted((it for it in items if not skip(it[0])), key=lambda it: it[0].received_at)
        yield from handle(items, existing=False)
        done_n = base + k + len(chunk)
        yield {"type": "progress", "done": done_n, "total": total}

    # Follow-ups are counted once, from complete data. A run cut short by a rate limit has unprocessed mail of unknown
    # threads, so nothing is counted and everything stays remembered. Otherwise every application is counted except
    # those with an e-mail that failed on one of their threads (a reply might be missing there); those wait, so one
    # persistently failing e-mail cannot block follow-up counting for everything else.
    clean = not partial and not counters.get("errors", 0)
    pending_fu = touched | dirty
    blocked: set[str] | None = None  # None: nothing was counted
    if not partial and pending_fu:
        blocked = {c for c in pending_fu if c in idx.apps and set(idx.apps[c].get("gmail_thread_ids") or []) & failed_threads}
        still_connected()
        # Counting can take long, so it is not one unit: each write is its own, and a disconnect stops it half-way. The
        # whole list is remembered first, so that the next sync counts again.
        if gate is not None and touched:
            remember_dirty()
        finalize_follow_ups(store, idx, pending_fu - blocked, counters)

    errors = counters.get("errors", 0) + (1 if partial else 0)
    summary = {
        "partial": partial,
        "in_mailbox": len(refs),
        "new_messages": len(fresh),
        "relevant": len(order),
        "ignored": len(fresh) - len(order),
        **{k: counters.get(k, 0) for k in
           ("matched", "unmatched", "irrelevant", "automated_replies_ignored", "sent", "sent_matched", "followups_updated", "followups_skipped_locked",
            "applications_updated", "status_changes", "review_items", "conflicts", "by_rules", "by_ai", "pending",
            "backlog_resolved", "backlog_irrelevant", "unverified_senders", "interview_times_rejected", "created", "bounces",
            "templates", "incomplete_layouts", "errors")},
        "templates_by_sender": counters.layouts["templates"],
        "incomplete_by_sender": counters.layouts["incomplete_layouts"],
        "sent_backfill": {"ran": backfill, "listed": backfill_listed, "completed": bool(backfill and clean)},
        "ai": ai.stats() if ai is not None else {"configured": False},
        "pending_left": store.count_pending(),
    }
    with unit():  # what says how far this run got: all of it, or none
        still_connected()  # before the cursor moves
        if blocked is not None:
            store.set_state(KEY_FU_DIRTY, {"codes": sorted(blocked)})
        elif partial and touched:
            remember_dirty()
        if clean and backfill:
            store.set_state(KEY_SENT_BACKFILL, {"at": now.isoformat(), "since": backfill_since.isoformat(), "listed": backfill_listed})
        # Advance the cursor only on a clean run, so a failed email is retried next time instead of being skipped.
        if not errors:
            store.set_state(KEY_LAST_SYNC, {"at": now.isoformat(), "summary": summary})
            if history_id:
                store.set_state(KEY_HISTORY, {"id": history_id})
            if from_day and (rec := store.get_state(welcome.IMPORT_KEY) or {}).get("id") == chosen["id"]:
                store.set_state(welcome.IMPORT_KEY, {**rec, "finished_at": datetime.now(timezone.utc).isoformat()})
        if connection and not partial:  # the first sync of a connection is through: reminders run again
            store.set_state(gmail_link.KEY_CAUGHT_UP, {"id": connection.get("id")})
        save_away()
    yield {"type": "done", "summary": summary, "away": away}
