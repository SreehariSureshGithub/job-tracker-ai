"""Needs review: what the user decides about the items the sync was not allowed (or not sure enough) to act on.

Item types and what the actions do (all application writes go through applications_repo with actor='user', so they
are attributed to you in activity_log and optimistic-concurrency checked):

- unmatched_email         Approve: attach the e-mail to the suggested application.  Reassign: attach it to the one you
                          pick. Attaching links the e-mail, adds its thread to the application and, if the e-mail is a
                          reply, records it (last update, reply summary) and applies the status it implies when that is
                          a step forward (or a rejection). A locked status is never changed by attaching.
- blocked_status_change   Approve: apply the suggested status, and the interview time the e-mail stated if the row has
                          none (your decision, so it applies even to a locked row; the lock stays on).  Reassign: attach the e-mail to another application instead.
- conflict                Approve: re-apply the proposed changes on top of the CURRENT row (thread lists are merged).
- new_application         Approve: create the application from the (edited) draft and attach the e-mail to it.
                          Reassign: it is not new after all - attach the e-mail to an existing application.
- unsure_email            Mail nobody could read for sure. What it is comes first (unsure.py); here it can only be
                          dismissed.
- every type              Dismiss: close the item without changing anything else.

Groups (what the page sorts by): `answer` (something waits for your reply; an unmatched_email item with an app_code is
mail already on that application, and approving it just says it is dealt with), `duplicate`, `unconfirmed`, `other`; and
`unsure`, named only when there is such mail.

One e-mail can name several applications. Each of its items then carries payload.source_message_id (only one of them can
also carry gmail_message_id), and resolving one never links the e-mail or its thread to an application: they belong to
all of its jobs, and the next such e-mail would be pulled into one of them.

One item can also be about several e-mails on one job (payload.related, see folding.py). Resolving it covers them all:
they are linked to the application it ends on, and none of them is left waiting.

Nothing is ever deleted; a resolved item keeps its payload with status approved / reassigned / dismissed.
"""
from datetime import date, datetime
from typing import Any, Protocol

from pydantic import ValidationError

from . import applications_repo, emails_repo, logs, zone
from .classifier import HUMAN_REPLY_CLASSES, STATUS_FOR_CLASS
from .mail_text import mask_codes
from .matcher import (
    SAME, app_requisitions, compare_company, compare_role, confirms, other_number, other_posting, posting_to_fill,
    postings, requisitions,
)
from .schemas import ApplicationCreate
from .status_rules import APPLY, REVIEW, decide_status
from .textclean import tidy

ACTIONS = ("approve", "reassign", "dismiss")
BULK_ACTIONS = ("create", "dismiss")
GROUPS = ("answer", "duplicate", "unconfirmed", "other")
UNSURE, UNSURE_GROUP = "unsure_email", "unsure"
_DRAFT_FIELDS = ("company", "role", "location", "platform", "job_ref", "contact", "status", "date_applied")


class ReviewError(Exception):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


class Store(Protocol):
    def get_item(self, item_id: int) -> dict[str, Any] | None: ...
    def close_item(self, item_id: int, status: str) -> bool: ...
    def get_email(self, message_id: str) -> dict[str, Any] | None: ...
    def link_email(self, message_id: str, app_code: str) -> None: ...
    def clear_needs_review_if_done(self, message_id: str) -> None: ...
    def get_app(self, app_code: str) -> dict[str, Any] | None: ...
    def update_app(self, app_code: str, changes: dict[str, Any], expected_updated_at: str) -> dict[str, Any] | None: ...
    def insert_app(self, data: dict[str, Any]) -> dict[str, Any]: ...
    def all_apps(self) -> list[dict[str, Any]]: ...
    def update_item(self, item_id: int, fields: dict[str, Any]) -> bool: ...
    def update_email(self, message_id: str, fields: dict[str, Any]) -> None: ...
    def thread_emails(self, thread_id: str | None) -> list[dict[str, Any]]: ...


class SupabaseReviewStore:
    def __init__(self, client):
        self.c = client

    def get_item(self, item_id):
        res = self.c.table("review_items").select("*").eq("id", item_id).limit(1).execute()
        return res.data[0] if res.data else None

    def close_item(self, item_id, status):
        return emails_repo.close_review_item(self.c, item_id, status)

    def get_email(self, message_id):
        res = self.c.table("emails").select("*").eq("gmail_message_id", message_id).limit(1).execute()
        return res.data[0] if res.data else None

    def link_email(self, message_id, app_code):
        self.c.table("emails").update({"app_code": app_code}).eq("gmail_message_id", message_id).execute()

    def clear_needs_review_if_done(self, message_id):
        emails_repo.clear_needs_review_if_done(self.c, message_id)

    def get_app(self, app_code):
        return applications_repo.get_application(self.c, app_code)

    def update_app(self, app_code, changes, expected_updated_at):
        return applications_repo.update_application(
            self.c, app_code, changes, expected_updated_at=expected_updated_at, actor="user"
        )

    def insert_app(self, data):
        return applications_repo.insert_application(self.c, data, actor="user")

    def all_apps(self):
        return applications_repo.fetch_all_applications(self.c)

    def update_item(self, item_id, fields):
        return emails_repo.update_review_item(self.c, item_id, fields)

    def update_email(self, message_id, fields):
        emails_repo.update_email(self.c, message_id, fields)

    def thread_emails(self, thread_id):
        return emails_repo.thread_emails(self.c, thread_id) if thread_id else []


# ---- helpers ---------------------------------------------------------------------------------------------------


def app_or_fail(store: Store, app_code: str | None) -> dict[str, Any]:
    if not app_code:
        raise ReviewError("Choose an application first.")
    app = store.get_app(app_code)
    if app is None:
        raise ReviewError("That application does not exist.", 404)  # the same words for every code that is not yours
    return app


def write_app(store: Store, app: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    if not changes:
        return app
    row = store.update_app(app["app_code"], changes, app["updated_at"])
    if row is None:
        raise ReviewError(f"{app['app_code']} was changed elsewhere a moment ago. Reload and try again.", 409)
    return row


def local_date(ts: str | None):
    return datetime.fromisoformat(str(ts)).astimezone(zone.current()).date() if ts else None


def attach_changes(app: dict[str, Any], email: dict[str, Any] | None, suggested_status: str | None = None) -> dict[str, Any]:
    """What attaching an e-mail to an application changes. Pure; the caller writes it."""
    changes: dict[str, Any] = {}
    if email is None:
        return changes
    threads = list(app.get("gmail_thread_ids") or [])
    if email.get("gmail_thread_id") and email["gmail_thread_id"] not in threads:
        changes["gmail_thread_ids"] = [*threads, email["gmail_thread_id"]]
    if email.get("direction") == "out" or email.get("classification") not in HUMAN_REPLY_CLASSES:
        return changes  # an acknowledgement or your own mail: link it, nothing more
    received = local_date(email.get("received_at"))
    last = str(app.get("last_update_date") or "")[:10]
    if received and received.isoformat() > last:
        changes["last_update_date"] = received.isoformat()
        if email.get("summary"):
            changes["latest_reply_summary"] = email["summary"]
    proposed = suggested_status or STATUS_FOR_CLASS.get(email["classification"])
    if proposed and not app.get("status_locked"):
        # You are confirming this e-mail belongs here: a step forward or a rejection applies; a step back does not.
        if decide_status(app["status"], proposed, locked=False, updated_by="app").action in (APPLY, REVIEW):
            changes["status"] = proposed
    return changes


def _one_of_many(item: dict[str, Any]) -> bool:
    return bool((item.get("payload") or {}).get("source_message_id"))


def _email_of(store: Store, item: dict[str, Any]) -> dict[str, Any] | None:
    mid = emails_repo.item_message_id(item)
    return store.get_email(mid) if mid else None


def _cover(store: Store, item: dict[str, Any], app: dict[str, Any]) -> dict[str, Any]:
    """The item's other e-mails go where the item went: linked to the application, their threads added to it."""
    threads = list(app.get("gmail_thread_ids") or [])
    for message_id in [r["id"] for r in (item.get("payload") or {}).get("related") or []]:
        if email := store.get_email(message_id):
            store.link_email(message_id, app["app_code"])
            if (thread := email.get("gmail_thread_id")) and thread not in threads:
                threads.append(thread)
    return write_app(store, app, {"gmail_thread_ids": threads}) if threads != list(app.get("gmail_thread_ids") or []) else app


def _attach(store: Store, item: dict[str, Any], app_code: str | None) -> dict[str, Any]:
    app = app_or_fail(store, app_code)
    email = _email_of(store, item)
    suggested = (item.get("payload") or {}).get("suggested_status")
    changes = attach_changes(app, email, suggested)
    payload = item.get("payload") or {}
    if payload.get("event") == "applied":
        changes.update(posting_to_fill(app, (payload.get("draft") or payload).get("job_ref")))
    if _one_of_many(item):
        changes.pop("gmail_thread_ids", None)
    row = write_app(store, app, changes)
    if email is not None and not _one_of_many(item):
        store.link_email(email["gmail_message_id"], app["app_code"])
    return row


def _create(store: Store, item: dict[str, Any], application: dict[str, Any]) -> dict[str, Any]:
    email = _email_of(store, item)
    data = dict(application)
    if email:
        if email.get("gmail_thread_id") and not _one_of_many(item):
            data["gmail_thread_ids"] = [email["gmail_thread_id"]]
        if email.get("direction") != "out" and email.get("classification") in HUMAN_REPLY_CLASSES:
            # Created from a rejection or a reply: that mail is the latest thing that happened to it.
            if email.get("summary"):
                data.setdefault("latest_reply_summary", email["summary"])
            if received := local_date(email.get("received_at")):
                data["last_update_date"] = max(str(data.get("last_update_date") or ""), received.isoformat())
    row = store.insert_app(data)
    if email is not None and not _one_of_many(item):
        store.link_email(email["gmail_message_id"], row["app_code"])
    return row


# ---- what the page shows ----------------------------------------------------------------------------------------


def group_of(item: dict[str, Any]) -> str:
    """The group the sync gave the item, else (items written before there were groups) derived from what it is."""
    payload = item.get("payload") or {}
    if item["type"] == UNSURE:
        return UNSURE_GROUP
    if payload.get("group") in GROUPS:
        return payload["group"]
    if item["type"] == "unmatched_email" and (item.get("app_code") or payload.get("classification") in
                                              ("Interview", "Assessment", "Recruiter Reply")):
        return "answer"
    return "other"


def can_create(item: dict[str, Any]) -> bool:
    """A draft complete enough to be created without opening the form."""
    draft = (item.get("payload") or {}).get("draft") or {}
    return item["type"] == "new_application" and all(str(draft.get(k) or "").strip() for k in ("company", "role"))


def stored_email_view(item: dict[str, Any], email: dict[str, Any] | None) -> dict[str, Any]:
    """The e-mail as far as it was stored: the summary, never a body (none is kept)."""
    email, payload = email or {}, item.get("payload") or {}
    return {
        "subject": mask_codes(tidy(email.get("subject") or payload.get("subject")) or ""),
        "from": email.get("from_address") or payload.get("from"),
        "received_at": email.get("received_at") or payload.get("received_at"),
        "text": mask_codes(tidy(email.get("summary") or payload.get("summary")) or ""),
        "source": "summary",
    }


def application_from_draft(item: dict[str, Any], today: date) -> dict[str, Any]:
    """The application a complete draft describes, checked like one typed into the form."""
    if not can_create(item):
        raise ReviewError("Open this one: the draft has no company or no role.")
    payload = item.get("payload") or {}
    data = {k: v for k in _DRAFT_FIELDS if (v := payload["draft"].get(k))}
    received = local_date(payload.get("received_at"))
    data.setdefault("date_applied", (received or today).isoformat())
    data.setdefault("last_update_date", data["date_applied"])
    try:
        return ApplicationCreate(**data).model_dump(mode="json", exclude_none=True)
    except ValidationError as e:
        fields = ", ".join(sorted({str(err["loc"][0]) for err in e.errors() if err["loc"]}))
        raise ReviewError(f"Open this one: the draft's {fields} cannot be saved as it is.") from e


def same_job(store: Store, company: str | None, role: str | None, job_ref: str | None = None) -> str | None:
    """The newest application with this company and title, unless their numbers say two openings. Of a mail that names no
    title: the newest one at this company. It is only ever suggested."""
    if not company:
        return None
    refs = requisitions(job_ref, role)
    found = [a for a in store.all_apps()
             if compare_company(company, a.get("company")) == SAME and (not role or compare_role(role, a.get("role")) == SAME)
             and not other_number(refs, a) and not other_posting(job_ref, a.get("job_ref"))]
    return max(found, key=lambda a: str(a.get("date_applied") or ""))["app_code"] if found else None


def _already_listed(store: Store, application: dict[str, Any]) -> str | None:
    """The application this one would be a second copy of. Ticking several drafts must not add one job twice: the same
    company and title in the same days is that application, unless LinkedIn's numbers say two openings. The same
    requisition number on another one needs a look."""
    refs = requisitions(application.get("job_ref"), application.get("role"))
    applied = date.fromisoformat(application["date_applied"])
    ref, posted = application.get("job_ref"), postings(application.get("job_ref"))
    for app in sorted(store.all_apps(), key=lambda a: not posted & postings(a.get("job_ref"))):  # its own number first
        same = (compare_company(application["company"], app.get("company")) == SAME
                and compare_role(application["role"], app.get("role")) == SAME
                and not other_number(refs, app) and not other_posting(ref, app.get("job_ref")))  # two numbers, two openings
        if same and confirms(app, application.get("platform"), applied):
            return app["app_code"]
        if refs & app_requisitions(app):
            raise ReviewError(f"{app['app_code']} has this requisition number: open this one.")
    return None


def bulk(store: Store, ids: list[int], action: str, *, today: date) -> list[dict[str, Any]]:
    """Create or dismiss several items. Each stands alone: one that cannot be done stays open and says why."""
    if action not in BULK_ACTIONS:
        raise ReviewError(f"action must be one of {BULK_ACTIONS}")
    results = []
    for item_id in dict.fromkeys(ids):
        try:
            application, listed = None, None
            if action == "create":
                item = store.get_item(item_id)
                if item is not None and item["status"] == "open":
                    application = application_from_draft(item, today)
                    listed = _already_listed(store, application)
            step = "dismiss" if action == "dismiss" else "reassign" if listed else "approve"
            out = resolve(store, item_id, step, app_code=listed, application=application)
            results.append({"id": item_id, "ok": True, "status": out["status"], "app_code": out["app_code"], "error": None})
        except ReviewError as e:
            results.append({"id": item_id, "ok": False, "status": None, "app_code": None, "error": str(e)})
        except Exception as e:  # noqa: BLE001 - one item must not stop the others; type and location only in the log
            eid = logs.failure("bulk review", e)
            results.append({"id": item_id, "ok": False, "status": None, "app_code": None,
                            "error": f"Could not be saved (error {eid})."})
    return results


# ---- the one entry point ---------------------------------------------------------------------------------------


def resolve(
    store: Store,
    item_id: int,
    action: str,
    *,
    app_code: str | None = None,
    application: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Apply the user's decision. Returns {"item_id", "status", "app_code", "application"}."""
    if action not in ACTIONS:
        raise ReviewError(f"action must be one of {ACTIONS}")
    item = store.get_item(item_id)
    if item is None:
        raise ReviewError("Review item not found.", 404)
    if item["status"] != "open":
        raise ReviewError(f"This item was already {item['status']}.", 409)
    kind, payload = item["type"], item.get("payload") or {}
    row: dict[str, Any] | None = None
    if kind == UNSURE and action != "dismiss":
        raise ReviewError("Say first what this e-mail is.")

    if action == "dismiss":
        status = "dismissed"
    elif action == "reassign":
        if kind == "conflict":
            raise ReviewError("A conflict belongs to its application; approve or dismiss it.")
        row = _attach(store, item, app_code)
        status = "reassigned"
    elif kind == "unmatched_email":
        if item.get("app_code") and app_code in (None, item["app_code"]):
            row = app_or_fail(store, item["app_code"])  # already on that application: it is only dealt with
        else:
            row = _attach(store, item, app_code or payload.get("suggested_app_code"))
        status = "approved"
    elif kind == "blocked_status_change":
        app = app_or_fail(store, item.get("app_code"))
        suggested = payload.get("suggested_status")
        if not suggested:
            raise ReviewError("This item has no suggested status.")
        changes = {"status": suggested} if app["status"] != suggested else {}
        if payload.get("suggested_interview_at") and not app.get("interview_at"):  # a time the e-mail stated
            changes["interview_at"] = payload["suggested_interview_at"]
        row = write_app(store, app, changes)
        status = "approved"
    elif kind == "conflict":
        app = app_or_fail(store, item.get("app_code"))
        proposed = dict(payload.get("proposed_changes") or {})
        if "gmail_thread_ids" in proposed:  # merge, never drop a thread someone added meanwhile
            cur = list(app.get("gmail_thread_ids") or [])
            proposed["gmail_thread_ids"] = [*cur, *[t for t in proposed["gmail_thread_ids"] if t not in cur]]
        changes = {k: v for k, v in proposed.items() if k in applications_repo.WRITABLE_COLUMNS and app.get(k) != v}
        row = write_app(store, app, changes)
        status = "approved"
    elif kind == "new_application":
        if not application:
            raise ReviewError("Fill in the new application first.")
        row = _create(store, item, application)
        status = "approved"
    else:
        raise ReviewError(f"Unknown item type {kind}.")

    if row is not None:
        row = _cover(store, item, row)
    if not store.close_item(item_id, status):
        raise ReviewError("This item was resolved elsewhere a moment ago.", 409)
    for mid in emails_repo.item_message_ids(item):
        store.clear_needs_review_if_done(mid)
    return {"item_id": item_id, "status": status, "app_code": row["app_code"] if row else None, "application": row}
