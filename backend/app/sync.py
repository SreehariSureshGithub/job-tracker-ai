"""Gmail sync (spec section 6): fetch -> pre-filter -> match -> classify -> store -> apply coexistence rules.

`run_sync` is a generator of progress events (the route turns them into Server-Sent Events). It talks to Gmail
through a `source` and to the database through a `store`, both injectable, so the whole pipeline is unit-testable.

Guarantees:
- Idempotent: emails are deduplicated by gmail_message_id; re-running changes nothing.
- Never throws away your data: automation only moves a status forward, skips locked rows, and asks (review item)
  when it is not allowed to apply something that looks meaningful.
- Never fails because of AI: AI is not involved here; low-confidence emails are stored as 'pending' for the AI step.
- Writes to `applications` go only through applications_repo.update_application (always `updated_by='app'`,
  optimistic-concurrency checked). A lost race becomes a `conflict` review item.
"""
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator, Protocol
from zoneinfo import ZoneInfo

from . import applications_repo, emails_repo, state_repo
from .classifier import HUMAN_REPLY_CLASSES, Classification, classify
from .constants import DISPLAY_TZ
from .gmail import MailBody, MailMeta, RateLimited
from .mail_text import clean_body, summarize
from .outbound import process_outbound
from .matcher import Index, Match, build_index, domain_of, is_platform_sender, match_email, prefilter, role_matches, split_from
from .status_rules import APPLY, REVIEW, decide_status, needs_status_actor

CHUNK = 40  # emails fetched, processed and committed per round: bounded memory, resumable after a stop
OVERLAP = timedelta(hours=6)  # re-scan a little before the last sync; dedup makes it free
MAX_AWAY_ITEMS = 100
_TZ = ZoneInfo(DISPLAY_TZ)

KEY_LAST_SYNC = "last_sync_at"
KEY_HISTORY = "last_history_id"
KEY_AWAY = "away_digest"

_lock = threading.Lock()


def is_running() -> bool:
    return _lock.locked()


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


class SupabaseStore:
    def __init__(self, client):
        self.c = client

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


# ---- helpers ---------------------------------------------------------------------------------------------------


def _local_date(dt: datetime):
    return dt.astimezone(_TZ).date()


def compute_since(apps: list[dict[str, Any]], last_sync_iso: str | None, now: datetime) -> tuple[datetime, bool]:
    """Where to start fetching. First run: the earliest date_applied (not a fixed window), so no reply is missed."""
    if last_sync_iso:
        return datetime.fromisoformat(last_sync_iso) - OVERLAP, False
    dates = [a["date_applied"] for a in apps if a.get("date_applied")]
    if dates:
        first = datetime.fromisoformat(min(dates)).replace(tzinfo=_TZ)
        return first.astimezone(timezone.utc), True
    return now - timedelta(days=14), True


def gmail_query(since: datetime) -> str:
    return f"after:{int(since.timestamp())} -in:chats -in:drafts -in:scheduled"


_PLATFORM_BY_DOMAIN = (
    ("linkedin.com", "LinkedIn"),
    ("indeed", "Indeed"),
    ("bayt.com", "Bayt"),
    ("naukrigulf.com", "Naukrigulf"),
)


def draft_application(meta: MailMeta, body: str) -> dict[str, Any]:
    """Best-effort draft fields for a confirmation email with no matching application."""
    subj = meta.subject or ""
    company = role = None
    m = re.search(r"application was sent to\s+(.+?)\s*(?:[-–|!.]|$)", subj, re.I)
    if m:
        company = m.group(1).strip()
    m = re.search(r"indeed application:\s*(.+)$", subj, re.I)
    if m:
        role = m.group(1).strip()
    if company is None:
        m = re.search(r"(?:submitted|sent) to\s+(.{2,60}?)\s*(?:[.!\n]|$)", body or "", re.I)
        if m:
            company = m.group(1).strip()
    _, addr = split_from(meta.from_header)
    domain = domain_of(addr)
    platform = next((p for d, p in _PLATFORM_BY_DOMAIN if d in domain), "Other")
    return {
        "company": company,
        "role": role,
        "platform": platform,
        "date_applied": _local_date(meta.received_at).isoformat(),
        "subject": subj[:200],
    }


def _bucket(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return items[:MAX_AWAY_ITEMS]


# ---- one email -------------------------------------------------------------------------------------------------


class Counters(dict):
    def bump(self, k: str, n: int = 1) -> None:
        self[k] = self.get(k, 0) + n


LINKABLE = HUMAN_REPLY_CLASSES | {"Application Confirmation", "Auto-ack"}


def resolve_link(idx: Index, cls: Classification, match: Match, meta: MailMeta, body: str):
    """Which application, if any, may this email be linked to? Returns (application, role_conflict).

    - Irrelevant mail, ambiguous and weak matches: never linked.
    - A tracked thread is authoritative: it links anything that is not Irrelevant, and adds nothing to the application.
    - Any other match (contact / company) must come from a confident Confirmation, Auto-ack or human reply, and for
      Confirmation / Auto-ack the ROLE must match too. A same-company, different-role mail comes back as
      `role_conflict` (the application that matched on company only) so it can be offered as a new application."""
    if cls.classification == "Irrelevant" or match.app_code is None or match.weak:
        return None, None
    app = idx.apps[match.app_code]
    if match.method == "thread":
        return app, None
    if not (cls.confident and cls.classification in LINKABLE):
        return None, None
    if cls.classification in ("Application Confirmation", "Auto-ack"):
        if not role_matches(app.get("role"), f"{meta.subject} {body[:800]}"):
            return None, app
    return app, None


def process_email(
    store: Store,
    idx: Index,
    meta: MailMeta,
    body: str,
    counters: Counters,
    away: list[dict[str, Any]],
) -> None:
    cls: Classification = classify(meta.subject, body, meta.from_header)
    summary = summarize(body)
    confident = cls.confident
    # Irrelevant mail (alerts, marketing, notifications) is never matched, linked or used to touch an application.
    match: Match = (
        Match(None, "none") if cls.classification == "Irrelevant"
        else match_email(idx, meta.thread_id, meta.from_header, meta.subject, body)
    )
    app, role_conflict = resolve_link(idx, cls, match, meta, body)
    received_date = _local_date(meta.received_at)

    review: list[tuple[str, str | None, dict, str]] = []  # (type, app_code, payload, reason)
    changes: dict[str, Any] = {}
    status_from = status_to = None
    older = False
    base_payload = {
        "subject": meta.subject[:200],
        "from": meta.from_header[:200],
        "classification": cls.classification,
        "confidence": round(cls.confidence, 2),
        "summary": summary,
        "received_at": meta.received_at.isoformat(),
    }

    if app is not None:
        counters.bump("matched")
        code = app["app_code"]
        if not app.get("status_locked"):
            # Remember the thread so future replies match instantly (only for mail that earned the link).
            if match.method != "thread" and meta.thread_id not in (app.get("gmail_thread_ids") or []):
                changes["gmail_thread_ids"] = [*(app.get("gmail_thread_ids") or []), meta.thread_id]
        if confident and cls.is_human_reply:
            last_update = str(app.get("last_update_date") or "")[:10]
            older = received_date.isoformat() < last_update  # already covered by an earlier update: store only
            if not older:
                newer = received_date.isoformat() > last_update
                proposed = cls.status
                actor = store.status_actor(code) if needs_status_actor(app["status"], proposed) else "app"
                d = decide_status(app["status"], proposed, locked=bool(app.get("status_locked")), updated_by=actor)
                if d.action == APPLY:
                    changes["status"] = proposed
                    status_from, status_to = app["status"], proposed
                elif d.action == REVIEW:
                    review.append(
                        ("blocked_status_change", code, {**base_payload, "current_status": app["status"], "suggested_status": proposed}, d.reason)
                    )
                if not app.get("status_locked"):
                    if newer:
                        changes["last_update_date"] = received_date.isoformat()
                    # Same-day mail: keep a richer summary someone already wrote.
                    if summary and (newer or not app.get("latest_reply_summary")):
                        changes["latest_reply_summary"] = summary
    else:
        counters.bump("irrelevant" if cls.classification == "Irrelevant" else "unmatched")
        from_platform = is_platform_sender(domain_of(split_from(meta.from_header)[1]))
        # Platform mailers send mostly notifications. Until the AI step has looked at an unsure one, it is not worth
        # the user's attention; step 6 raises a review item if it turns out to be a real reply.
        noise = cls.classification == "Irrelevant" or (from_platform and not confident)
        if role_conflict is not None:
            # Same company, different role: most likely a NEW application, so offer it as a draft.
            draft = draft_application(meta, body)
            draft["company"] = draft["company"] or role_conflict["company"]
            review.append(("new_application", None, {**base_payload, "draft": draft, "similar_app_code": role_conflict["app_code"]},
                           f"Confirmation for {role_conflict['company']}, but the role differs from "
                           f"{role_conflict['app_code']} ({role_conflict['role']}): probably a new application."))
        elif cls.classification == "Application Confirmation" and match.method == "none":
            review.append(("new_application", None, {**base_payload, "draft": draft_application(meta, body)},
                           "Application confirmation with no matching application."))
        elif cls.classification == "Application Confirmation" and match.weak:
            pass  # a confirmation that names a company we already track: nothing to add or decide
        elif not noise:
            payload = {**base_payload, "candidates": match.candidates}
            if match.app_code:  # weak (body-only / approximate) match: suggest, don't act
                payload["suggested_app_code"] = match.app_code
                reason = "Only a weak company-name match (body text or approximate spelling); confirm before it is attached."
            elif match.ambiguous:
                reason = "Fits several applications equally well."
            else:
                reason = "Could not match this email to an application."
            review.append(("unmatched_email", None, payload, reason))

    # --- write: application first (so a crash re-processes the email), then the email row, then review items ---
    applied_row = None
    if app is not None and changes:
        applied_row = store.update_app(app["app_code"], changes, app["updated_at"])
        if applied_row is None:
            counters.bump("conflicts")
            review = [r for r in review if r[0] != "blocked_status_change"]
            review.append(
                ("conflict", app["app_code"], {**base_payload, "proposed_changes": changes},
                 "The application was changed while syncing, so the update was not applied.")
            )
            status_to = None
        else:
            idx.apps[app["app_code"]] = applied_row
            for t in applied_row.get("gmail_thread_ids") or []:
                lst = idx.by_thread.setdefault(t, [])
                if app["app_code"] not in lst:
                    lst.append(app["app_code"])
            if status_to:
                counters.bump("status_changes")
            counters.bump("applications_updated")

    needs_review = bool(review)
    pending = not confident and cls.classification != "Irrelevant"
    row = {
        "gmail_message_id": meta.id,
        "gmail_thread_id": meta.thread_id,
        "app_code": app["app_code"] if app is not None else None,
        "from_address": meta.from_header[:300] or None,
        "subject": meta.subject[:500] or None,
        "received_at": meta.received_at.isoformat(),
        "classification": cls.classification,
        "confidence": round(cls.confidence, 2),
        "summary": summary or None,
        "summary_source": "pending" if pending else "rules",
        "needs_review": needs_review,
        "direction": "in",
    }
    store.insert_email(row)
    counters.bump("pending" if pending else "by_rules")
    for type_, code, payload, reason in review:
        if store.create_review_item(type_, app_code=code, gmail_message_id=meta.id, payload=payload, reason=reason):
            counters.bump("review_items")

    if confident and cls.is_human_reply and not older:
        away.append(
            {
                "gmail_message_id": meta.id,
                "app_code": app["app_code"] if app is not None else None,
                "company": app["company"] if app is not None else None,
                "role": app["role"] if app is not None else None,
                "subject": meta.subject[:160],
                "classification": cls.classification,
                "summary": summary,
                "status_from": status_from,
                "status_to": status_to,
                "received_at": meta.received_at.isoformat(),
                "needs_review": needs_review,
            }
        )


# ---- the whole run ---------------------------------------------------------------------------------------------


def run_sync(store: Store, source, *, own_address: str | None = None, now: datetime | None = None) -> Iterator[dict[str, Any]]:
    """Yield progress events: start, listed, progress..., done | error. Only one run at a time."""
    if not _lock.acquire(blocking=False):
        yield {"type": "busy", "message": "A sync is already running."}
        return
    try:
        yield from _run(store, source, own_address, now or datetime.now(timezone.utc))
    finally:
        _lock.release()


def _run(store: Store, source, own_address: str | None, now: datetime) -> Iterator[dict[str, Any]]:
    if not store.schema_ready():
        yield {"type": "error", "reconnect_required": False,
               "message": "Database migration pending: emails.direction does not exist yet."}
        return
    apps = store.fetch_apps()
    idx = build_index(apps)
    last = (store.get_state(KEY_LAST_SYNC) or {}).get("at")
    since, first_run = compute_since(apps, last, now)
    yield {"type": "start", "since": since.isoformat(), "first_run": first_run}

    history_id = source.profile_history_id()
    refs = source.list_refs(gmail_query(since))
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
        and prefilter(idx, metas[i].thread_id, metas[i].from_header, metas[i].subject)
    }
    header_only = {
        i for i in passing
        if (c := classify(metas[i].subject, "", metas[i].from_header)).classification == "Irrelevant" and c.confident
    }
    wanted = on_thread | passing | sent_ids
    # Gmail lists newest first; reversed it is a good chronological order for chunked, resumable processing.
    order = [r.id for r in reversed(fresh) if r.id in wanted]
    yield {"type": "listed", "in_mailbox": len(refs), "new": len(fresh), "relevant": len(order)}

    counters = Counters()
    away: list[dict[str, Any]] = []
    drafts_seen: set[tuple[str, str]] = set()
    done_n = 0
    partial = False
    for k in range(0, len(order), CHUNK):
        chunk = order[k : k + CHUNK]
        need = [i for i in chunk if i not in header_only]
        try:
            full = source.fetch_full(need) if need else {}
        except RateLimited as e:
            partial = True
            yield {"type": "warning", "message": f"{e}. Stopping here; the rest continues on the next sync."}
            break
        items = [full[i] for i in need if i in full] + [(metas[i], MailBody(None, None)) for i in chunk if i in header_only]
        items = sorted((it for it in items if not skip(it[0])), key=lambda it: it[0].received_at)
        for meta, b in items:
            try:
                text = clean_body(b.text, b.html)
                if meta.is_sent:  # its own path: never a reply, never a status change, never AI
                    process_outbound(store, idx, meta, text, b.attachments, own, counters, drafts_seen)
                else:
                    process_email(store, idx, meta, text, counters, away)
            except Exception as e:  # one bad email must not stop the sync
                counters.bump("errors")
                yield {"type": "warning", "message": f"{meta.id}: {type(e).__name__}"}
        done_n += len(chunk)
        yield {"type": "progress", "done": done_n, "total": len(order)}

    errors = counters.get("errors", 0) + (1 if partial else 0)
    summary = {
        "partial": partial,
        "in_mailbox": len(refs),
        "new_messages": len(fresh),
        "relevant": len(order),
        "ignored": len(fresh) - len(order),
        **{k: counters.get(k, 0) for k in
           ("matched", "unmatched", "irrelevant", "sent", "sent_matched", "followups_updated", "followups_skipped_locked",
            "applications_updated", "status_changes", "review_items", "conflicts", "by_rules", "pending", "errors")},
    }
    # Advance the cursor only on a clean run, so a failed email is retried next time instead of being skipped.
    if not errors:
        store.set_state(KEY_LAST_SYNC, {"at": now.isoformat(), "summary": summary})
        if history_id:
            store.set_state(KEY_HISTORY, {"id": history_id})
    if away:
        digest = store.get_state(KEY_AWAY) or {"since": now.isoformat(), "items": []}
        seen = {i.get("gmail_message_id") for i in digest["items"]}
        digest["items"] = _bucket([*digest["items"], *[a for a in away if a["gmail_message_id"] not in seen]])
        store.set_state(KEY_AWAY, digest)
    yield {"type": "done", "summary": summary, "away": away}
