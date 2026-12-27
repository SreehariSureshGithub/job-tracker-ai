"""Gmail sync (spec section 6): fetch -> pre-filter -> match -> classify -> store -> apply coexistence rules.

`run_sync` is a generator of progress events (a background job keeps the latest state for the page to poll; see
sync_job.py). It talks to Gmail through a `source` and to the database through a `store`, both injectable, so the whole
pipeline is unit-testable.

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
from .ai import AiService
from .gemini import AiResult
from .classifier import HUMAN_REPLY_CLASSES, Classification, classify
from .constants import DISPLAY_TZ
from .gmail import MailBody, MailMeta, RateLimited
from .mail_text import clean_body, summarize
from .outbound import finalize_follow_ups, process_outbound
from .senders import sender_is_human
from .matcher import Index, Match, build_index, domain_of, is_platform_sender, match_email, prefilter, role_matches, split_from
from .status_rules import APPLY, REVIEW, decide_status, needs_status_actor
from .trust import interview_time_is_plausible, sender_verified

BACKLOG_LIMIT = 150  # stored 'pending' e-mails looked at per sync
CHUNK = 40  # emails fetched, processed and committed per round: bounded memory, resumable after a stop
OVERLAP = timedelta(hours=6)  # re-scan a little before the last sync; dedup makes it free
MAX_AWAY_ITEMS = 100
_TZ = ZoneInfo(DISPLAY_TZ)

KEY_LAST_SYNC = "last_sync_at"
KEY_HISTORY = "last_history_id"
KEY_AWAY = "away_digest"
KEY_SENT_BACKFILL = "sent_backfill_done"  # set once the one-time sent-mail backfill has completed cleanly
KEY_FU_DIRTY = "followups_dirty"  # applications whose follow-ups still need counting after an unclean run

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
    def pending_emails(self, limit: int) -> list[dict[str, Any]]: ...
    def update_email(self, message_id: str, fields: dict[str, Any]) -> None: ...
    def count_pending(self) -> int: ...
    def insert_app(self, data: dict[str, Any]) -> dict[str, Any]: ...
    def open_new_applications(self) -> list[dict[str, Any]]: ...
    def close_review_item(self, item_id: int, status: str) -> bool: ...
    def close_answer_items(self, thread_id: str, before_iso: str) -> int: ...
    def unfinished_emails(self, limit: int) -> list[dict[str, Any]]: ...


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


def sent_query(since: datetime) -> str:
    """Only sent mail (the one-time backfill); drafts and scheduled-but-unsent mail are still excluded."""
    return f"after:{int(since.timestamp())} in:sent -in:chats -in:drafts -in:scheduled"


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
    return items[-MAX_AWAY_ITEMS:]  # keep the newest


# ---- one email -------------------------------------------------------------------------------------------------


class Counters(dict):
    def bump(self, k: str, n: int = 1) -> None:
        self[k] = self.get(k, 0) + n


LINKABLE = HUMAN_REPLY_CLASSES | {"Application Confirmation", "Auto-ack"}


def resolve_link(idx: Index, cls: Classification, match: Match, meta: MailMeta, body: str, human_sender: bool = True):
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
    if cls.classification == "Recruiter Reply" and not human_sender:
        return None, None  # an automated mail the AI called a reply: not evidence about any application
    if cls.classification in ("Application Confirmation", "Auto-ack"):
        if not role_matches(app.get("role"), f"{meta.subject} {body[:800]}"):
            return None, app
    return app, None


def ai_priority(idx: Index, meta: MailMeta, text: str) -> int | None:
    """Who gets the AI first when quota is low (spec section 8): 0 unmatched but job-related replies, 1 replies on
    tracked applications, 2 everything else unsure (platform notifications, weak matches). None = AI not needed."""
    cls = classify(meta.subject, text, meta.from_header)
    if cls.confident or cls.classification == "Irrelevant":
        return None
    m = match_email(idx, meta.thread_id, meta.from_header, meta.subject, text)
    if m.app_code and not m.weak:
        return 1
    if is_platform_sender(domain_of(split_from(meta.from_header)[1])):
        return 2
    return 0


def _ai_selection(ai: AiService | None, idx: Index, items: list[tuple[MailMeta, str]]) -> set[str]:
    """Which of these unsure incoming e-mails get an AI call, when quota is low: the most important first (oldest first
    within a priority), up to what is left today. The calls themselves happen in date order, one e-mail at a time, and
    each answer is written before the next call (see `handle` in _run)."""
    if ai is None or not ai.available:
        return set()
    wanted = []
    for meta, text in items:
        pr = ai_priority(idx, meta, text)
        if pr is not None:
            wanted.append((pr, meta.received_at, meta.id))
    wanted.sort(key=lambda w: (w[0], w[1]))
    return {mid for _, _, mid in wanted[: ai.limiter.remaining_today()]}


def process_email(
    store: Store,
    idx: Index,
    meta: MailMeta,
    body: str,
    counters: Counters,
    away: list[dict[str, Any]],
    *,
    ai: AiResult | None = None,
    existing: bool = False,
) -> None:
    """Process one incoming e-mail. `ai` is Gemini's answer for it, if it was asked (only ever for mail the rules were
    unsure about). `existing=True` updates a row stored earlier as 'pending' instead of inserting a new one."""
    cls: Classification = classify(meta.subject, body, meta.from_header)
    summary = summarize(body)
    use_ai = ai is not None and not cls.confident and cls.classification != "Irrelevant"
    if use_ai:
        cls = Classification(ai.classification, ai.confidence, hits=["ai"])
        summary = ai.summary or summary
    confident = cls.confident
    # A "Recruiter Reply" only counts when a person sent it (or a job board relayed a person's message). An automated
    # mail the AI read as a reply is stored with its summary and changes nothing.
    human_sender = sender_is_human(meta.from_header, meta.subject)
    automated_reply = cls.classification == "Recruiter Reply" and not human_sender
    human_reply = cls.is_human_reply and not automated_reply
    if automated_reply:
        counters.bump("automated_replies_ignored")
    # Irrelevant mail (alerts, marketing, notifications) is never matched, linked or used to touch an application.
    match: Match = (
        Match(None, "none") if cls.classification == "Irrelevant"
        else match_email(idx, meta.thread_id, meta.from_header, meta.subject, body)
    )
    app, role_conflict = resolve_link(idx, cls, match, meta, body, human_sender)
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
        "action_needed": ai.action_needed if use_ai else None,
    }

    if app is not None:
        counters.bump("matched")
        code = app["app_code"]
        # A tracked thread is trusted (only its real participants can reply there). Any other match needs a sender that
        # Gmail verified, or anyone could write "From: hr@<company>" and move the application (see trust.py).
        trusted = match.method == "thread" or sender_verified(meta.from_header, meta.auth_results)
        if not trusted:
            counters.bump("unverified_senders")
        if not app.get("status_locked") and trusted:
            # Remember the thread so future replies match instantly (only for mail that earned the link).
            if match.method != "thread" and meta.thread_id not in (app.get("gmail_thread_ids") or []):
                changes["gmail_thread_ids"] = [*(app.get("gmail_thread_ids") or []), meta.thread_id]
        if confident and human_reply:
            last_update = str(app.get("last_update_date") or "")[:10]
            older = received_date.isoformat() < last_update  # already covered by an earlier update: store only
            if not older:
                newer = received_date.isoformat() > last_update
                proposed = cls.status
                status_payload = {**base_payload, "current_status": app["status"], "suggested_status": proposed}
                # Only the AI can read a specific interview time, and only one the e-mail itself states is kept.
                when = ai.interview_at() if use_ai and cls.classification == "Interview" else None
                if when is not None and not interview_time_is_plausible(when, meta.received_at, f"{meta.subject}\n{body}"):
                    counters.bump("interview_times_rejected")
                    when = None
                if not trusted:
                    if proposed and proposed != app["status"]:
                        review.append(("blocked_status_change", code, status_payload,
                                       "The sender could not be verified (Gmail found no passing DMARC, DKIM or SPF result "
                                       "for its domain) and the e-mail is not on a tracked thread, so nothing was changed."))
                else:
                    actor = store.status_actor(code) if needs_status_actor(app["status"], proposed) else "app"
                    d = decide_status(app["status"], proposed, locked=bool(app.get("status_locked")), updated_by=actor)
                    ai_off_thread = use_ai and match.method != "thread"
                    if d.action == APPLY and ai_off_thread:
                        # The AI's reading of an e-mail outside a tracked thread is a suggestion, not a decision.
                        if when is not None and not app.get("interview_at"):
                            status_payload["suggested_interview_at"] = when.isoformat()
                        review.append(("blocked_status_change", code, status_payload,
                                       "Suggested by the AI from an e-mail that is not on a tracked thread: confirm before "
                                       "it changes the status."))
                    elif d.action == APPLY:
                        changes["status"] = proposed
                        status_from, status_to = app["status"], proposed
                    elif d.action == REVIEW:
                        review.append(("blocked_status_change", code, status_payload, d.reason))
                    if not app.get("status_locked"):
                        if newer:
                            changes["last_update_date"] = received_date.isoformat()
                        # Same-day mail: keep a richer summary someone already wrote.
                        if summary and (newer or not app.get("latest_reply_summary")):
                            changes["latest_reply_summary"] = summary
                        # Never overwrite an interview time that is already set.
                        if when is not None and not app.get("interview_at") and not ai_off_thread:
                            changes["interview_at"] = when.isoformat()
    else:
        counters.bump("irrelevant" if cls.classification == "Irrelevant" else "unmatched")
        from_platform = is_platform_sender(domain_of(split_from(meta.from_header)[1]))
        # Platform mailers send mostly notifications. Until the AI step has looked at an unsure one, it is not worth
        # the user's attention; step 6 raises a review item if it turns out to be a real reply.
        noise = cls.classification == "Irrelevant" or (from_platform and not confident) or automated_reply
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
    pending = not confident and cls.classification != "Irrelevant" and not use_ai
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
        "summary_source": "ai" if use_ai else ("pending" if pending else "rules"),
        "needs_review": needs_review,
        "direction": "in",
    }
    if existing:
        store.update_email(meta.id, {k: row[k] for k in
                                     ("app_code", "classification", "confidence", "summary", "summary_source", "needs_review")})
        counters.bump("backlog_resolved")
    else:
        store.insert_email(row)
    counters.bump("by_ai" if use_ai else "pending" if pending else "by_rules")
    for type_, code, payload, reason in review:
        if store.create_review_item(type_, app_code=code, gmail_message_id=meta.id, payload=payload, reason=reason):
            counters.bump("review_items")

    if confident and human_reply and not older:
        away.append(
            {
                "gmail_message_id": meta.id,
                "app_code": app["app_code"] if app is not None else None,
                "company": app["company"] if app is not None else None,
                "role": app["role"] if app is not None else None,
                "subject": meta.subject[:160],
                "classification": cls.classification,
                "summary": summary,
                "action_needed": ai.action_needed if use_ai else None,
                "status_from": status_from,
                "status_to": status_to,
                "received_at": meta.received_at.isoformat(),
                "needs_review": needs_review,
            }
        )


# ---- the whole run ---------------------------------------------------------------------------------------------


def run_sync(
    store: Store,
    source,
    *,
    own_address: str | None = None,
    now: datetime | None = None,
    ai: AiService | None = None,
) -> Iterator[dict[str, Any]]:
    """Yield progress events: start, listed, progress..., done | error. Only one run at a time."""
    if not _lock.acquire(blocking=False):
        yield {"type": "busy", "message": "A sync is already running."}
        return
    try:
        yield from _run(store, source, own_address, now or datetime.now(timezone.utc), ai)
    finally:
        _lock.release()


def _run(store: Store, source, own_address: str | None, now: datetime, ai: AiService | None = None) -> Iterator[dict[str, Any]]:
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

    # One-time sent-mail backfill. Sent mail was not stored before the sent-mail path existed, and the incremental window
    # (since the last sync) never reaches back to it. Until the backfill has completed once, also list ALL sent mail
    # from the earliest date_applied. Already-stored mail is skipped by the usual de-duplication.
    backfill = store.get_state(KEY_SENT_BACKFILL) is None
    backfill_since, _ = compute_since(apps, None, now)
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
        and prefilter(idx, metas[i].thread_id, metas[i].from_header, metas[i].subject)
    }
    header_only = {
        i for i in passing
        if (c := classify(metas[i].subject, "", metas[i].from_header)).classification == "Irrelevant" and c.confident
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
            seen = {i.get("gmail_message_id") for i in digest["items"]}
            digest["items"] = _bucket([*digest["items"], *[a for a in away[away_saved:] if a["gmail_message_id"] not in seen]])
            store.set_state(KEY_AWAY, digest)
            away_saved = len(away)
    if ai is not None:
        ai.begin()  # today's usage, from ai_usage

    # Backlog: e-mails stored 'pending' by earlier syncs (the rules were unsure and the AI was out of quota or off).
    # First pass is free: a pending e-mail whose sender + subject are now recognisably junk is closed without a call.
    backlog: list[str] = []
    pending_rows = store.pending_emails(BACKLOG_LIMIT)
    for row in sorted(pending_rows, key=lambda r: r["received_at"] or ""):
        c = classify(row.get("subject"), "", row.get("from_address"))
        if c.classification == "Irrelevant" and c.confident:
            store.update_email(row["gmail_message_id"], {"classification": "Irrelevant", "confidence": round(c.confidence, 2),
                                                         "summary_source": "rules"})
            counters.bump("backlog_irrelevant")
        else:
            backlog.append(row["gmail_message_id"])
    if ai is None or not ai.available:
        backlog = []  # reading their bodies again only makes sense when there is AI quota to spend on them
    total = len(backlog) + len(order)
    done_n = 0
    yield {"type": "listed", "in_mailbox": len(refs), "new": len(fresh), "relevant": len(order),
           "backlog": len(backlog), "total": total, "sent_backfill": backfill_listed if backfill else 0}

    def handle(items: list[tuple[MailMeta, MailBody]], existing: bool):
        """Process one chunk, oldest first: AI answers for the unsure incoming mail (most important first), then each
        e-mail through its own path. Sent mail never reaches the AI."""
        nonlocal done_n
        texts: dict[str, str] = {}
        for m, b in items:
            try:
                texts[m.id] = clean_body(b.text, b.html)
            except Exception as e:  # one unreadable e-mail must not take the rest of the chunk with it
                counters.bump("errors")
                failed_threads.add(m.thread_id)
                yield {"type": "warning", "message": f"{m.id}: {type(e).__name__}"}
        items = [(m, b) for m, b in items if m.id in texts]
        if ai is not None:
            for m, _ in items:
                ai.learn_names(own, m.to_header)
        selected = _ai_selection(ai, idx, [(m, texts[m.id]) for m, _ in items if not m.is_sent])
        for meta, b in items:
            try:
                if meta.is_sent:
                    before = len(touched)
                    process_outbound(store, idx, meta, texts[meta.id], b.attachments, own, counters, drafts_seen, touched)
                    if len(touched) > before:
                        remember_dirty()  # before the next yield: an abort here must not lose the follow-up count
                else:
                    answer = None
                    if meta.id in selected and ai is not None and ai.available:
                        try:  # the AI must never fail the sync
                            answer = yield from ai.request(message_id=meta.id, from_header=meta.from_header,
                                                           subject=meta.subject, body=texts[meta.id], to_header=meta.to_header)
                        except Exception:
                            answer = None
                    # Written right away (no yield in between): an interrupted sync never throws a paid answer away.
                    process_email(store, idx, meta, texts[meta.id], counters, away, ai=answer, existing=existing)
                    save_away()
            except Exception as e:  # one bad email must not stop the sync
                counters.bump("errors")
                failed_threads.add(meta.thread_id)
                yield {"type": "warning", "message": f"{meta.id}: {type(e).__name__}"}
            done_n += 1
            yield {"type": "progress", "done": done_n, "total": total}

    for k in range(0, len(backlog), CHUNK):
        if ai is None or not ai.available:
            break  # the rest of the backlog stays pending for the next sync with quota
        chunk = backlog[k : k + CHUNK]
        try:
            full = source.fetch_full(chunk)
        except RateLimited as e:
            partial = True
            yield {"type": "warning", "message": f"{e}. Stopping here; the rest continues on the next sync."}
            break
        items = sorted((full[i] for i in chunk if i in full and not skip(full[i][0])), key=lambda it: it[0].received_at)
        yield from handle(items, existing=True)
        done_n = k + len(chunk)
        yield {"type": "progress", "done": done_n, "total": total}

    base = len(backlog)
    for k in range(0, 0 if partial else len(order), CHUNK):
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
        yield from handle(items, existing=False)
        done_n = base + k + len(chunk)
        yield {"type": "progress", "done": done_n, "total": total}

    # Follow-ups are counted once, from complete data. A run cut short by a rate limit has unprocessed mail of unknown
    # threads, so nothing is counted and everything stays remembered. Otherwise every application is counted except
    # those with an e-mail that failed on one of their threads (a reply might be missing there); those wait, so one
    # persistently failing e-mail cannot block follow-up counting for everything else.
    clean = not partial and not counters.get("errors", 0)
    pending_fu = touched | dirty
    if not partial and pending_fu:
        blocked = {c for c in pending_fu if c in idx.apps and set(idx.apps[c].get("gmail_thread_ids") or []) & failed_threads}
        finalize_follow_ups(store, idx, pending_fu - blocked, counters)
        store.set_state(KEY_FU_DIRTY, {"codes": sorted(blocked)})
    elif partial and touched:
        remember_dirty()
    if clean and backfill:
        store.set_state(KEY_SENT_BACKFILL, {"at": now.isoformat(), "since": backfill_since.isoformat(), "listed": backfill_listed})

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
            "backlog_resolved", "backlog_irrelevant", "unverified_senders", "interview_times_rejected", "errors")},
        "sent_backfill": {"ran": backfill, "listed": backfill_listed, "completed": bool(backfill and clean)},
        "ai": ai.stats() if ai is not None else {"configured": False},
        "pending_left": store.count_pending(),
    }
    # Advance the cursor only on a clean run, so a failed email is retried next time instead of being skipped.
    if not errors:
        store.set_state(KEY_LAST_SYNC, {"at": now.isoformat(), "summary": summary})
        if history_id:
            store.set_state(KEY_HISTORY, {"id": history_id})
    save_away()
    yield {"type": "done", "summary": summary, "away": away}
