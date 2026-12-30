from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .. import gmail, gmail_link, logs, public_ids, review, unsure
from ..auth import require_user
from ..config import get_settings
from ..db import user_db
from ..emails_repo import item_message_id
from ..logic import today_local
from ..mail_text import MAX_BODY_CHARS, clean_body, mask_codes
from ..people import Person
from ..schemas import ApplicationCreate
from ..textclean import tidy
from .applications import computed_after_write

router = APIRouter(prefix="/review", tags=["review"])
answers = APIRouter(prefix="/review", tags=["review"])  # not in the demo: it has no mail that could not be read

_SHOWN = 500  # at once
_EMAIL_COLS = "gmail_message_id,gmail_thread_id,app_code,from_address,subject,received_at,classification,confidence,summary,summary_source,direction"
_APP_COLS = "app_code,company,role,status,status_locked,platform,updated_at,last_update_date"


def open_items(client) -> list[dict[str, Any]]:
    """Open review items, newest first, with their group and the e-mail and the application(s) they refer to."""
    return _shown(client, client.table("review_items").select("*").eq("status", "open").order("created_at", desc=True).limit(_SHOWN).execute().data)


def _shown(client, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    mids = sorted({m for i in items if (m := item_message_id(i))})
    emails = {e["gmail_message_id"]: e for e in client.table("emails").select(_EMAIL_COLS).in_("gmail_message_id", mids).execute().data} if mids else {}
    codes = set()
    for i in items:
        p = i.get("payload") or {}
        codes.update(c for c in [i.get("app_code"), p.get("suggested_app_code"), p.get("similar_app_code"), *(p.get("candidates") or [])] if c)
    apps = {a["app_code"]: a for a in client.table("applications").select(_APP_COLS).in_("app_code", sorted(codes)).execute().data} if codes else {}
    out = []
    for i in items:
        p = i.get("payload") or {}
        related = [apps[c] for c in dict.fromkeys(
            c for c in [i.get("app_code"), p.get("suggested_app_code"), p.get("similar_app_code"), *(p.get("candidates") or [])] if c
        ) if c in apps]
        em = emails.get(item_message_id(i))
        if em:
            em = {**em, "summary": tidy(em.get("summary")), "subject": tidy(em.get("subject"))}
        out.append({**{k: v for k, v in i.items() if k != "user_id"}, "group": review.group_of(i), "deadline": p.get("deadline"), "can_create": review.can_create(i),
                    "email": em, "applications": related})
    return out


@router.get("")
def list_review(person: Person = Depends(require_user)) -> dict[str, Any]:
    items = [{**i, "id": public_ids.public(public_ids.REVIEW, person.id, i["id"])} for i in open_items(user_db(person))]
    counts: dict[str, int] = {}
    groups = dict.fromkeys(review.GROUPS, 0)
    for i in items:
        counts[i["type"]] = counts.get(i["type"], 0) + 1
        groups[i["group"]] = groups.get(i["group"], 0) + 1
    total = count_review(person)["open"] if len(items) >= _SHOWN else len(items)  # the rest follows as these are answered
    return {"total": total, "counts": counts, "groups": groups, "items": items}


@router.get("/count")
def count_review(person: Person = Depends(require_user)) -> dict[str, int]:
    res = user_db(person).table("review_items").select("id", count="exact").eq("status", "open").limit(1).execute()
    return {"open": int(res.count or 0)}


class Bulk(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[int] = Field(min_length=1, max_length=500)
    action: Literal["create", "dismiss"]


@router.post("/bulk")
def bulk_resolve(body: Bulk, person: Person = Depends(require_user)) -> dict[str, Any]:
    """Create the complete drafts, or dismiss, several items at once. The answer says what happened to each."""
    sent = {public_ids.raw(public_ids.REVIEW, person.id, i): i for i in body.ids}  # keeps the order, drops repeats
    with unsure.settling(person.id):
        results = review.bulk(review.SupabaseReviewStore(user_db(person)), list(sent), body.action, today=today_local())
    for r in results:
        r["id"] = sent[r["id"]]
    done = sum(r["ok"] for r in results)
    return {"results": results, "done": done, "failed": len(results) - done}


def _from_gmail(client, message_id: str) -> dict[str, Any]:
    """One message, read-only, cleaned the way the sync reads it, codes masked. Nothing is stored."""
    from ..mail_templates import body_text, is_known_sender

    creds = gmail.get_credentials(client, get_settings())
    meta, body = gmail.GmailSource(gmail.gmail_service(creds)).fetch_full([message_id])[message_id]
    read = body_text if is_known_sender(meta.from_header) else clean_body
    return {
        "subject": mask_codes(meta.subject),
        "from": meta.from_header,
        "received_at": meta.received_at.isoformat(),
        "text": mask_codes(read(body.text, body.html))[:MAX_BODY_CHARS],
        "source": "gmail",
    }


@router.get("/{item_id}/email")
def item_email(item_id: int, person: Person = Depends(require_user)) -> dict[str, Any]:
    """The e-mail behind a review item, to read beside the form. If Gmail cannot give it, the stored summary.
    `gmail_connected` false: it was not asked."""
    client = user_db(person)
    store = review.SupabaseReviewStore(client)
    item = store.get_item(public_ids.raw(public_ids.REVIEW, person.id, item_id))
    if item is None:
        raise HTTPException(404, "Review item not found.")
    message_id = item_message_id(item)
    connected = gmail_link.state(client)[0] == gmail_link.CONNECTED
    if message_id and connected and not get_settings().demo_mode:  # the demo has no Gmail, only its seed text
        try:
            return {**_from_gmail(client, message_id), "gmail_connected": True}
        except Exception as e:  # noqa: BLE001 - disconnected, deleted, rate-limited, unreadable: all the same here
            logs.failure("reading one e-mail from Gmail", e)
    view = review.stored_email_view(item, store.get_email(message_id) if message_id else None)
    return {**view, "gmail_connected": connected}


class Resolve(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reassign", "dismiss"]
    app_code: str | None = Field(default=None, max_length=40)
    application: ApplicationCreate | None = None  # for approving a new_application: the edited draft


@router.post("/{item_id}/resolve")
def resolve_item(item_id: int, body: Resolve, person: Person = Depends(require_user)) -> dict[str, Any]:
    client = user_db(person)
    application = None
    if body.application is not None:
        application = body.application.model_dump(mode="json", exclude_none=True)
        today = today_local().isoformat()
        application.setdefault("date_applied", today)
        application.setdefault("last_update_date", application["date_applied"])
    try:
        with unsure.settling(person.id):
            out = review.resolve(review.SupabaseReviewStore(client), public_ids.raw(public_ids.REVIEW, person.id, item_id),
                                 body.action, app_code=body.app_code, application=application)
    except review.ReviewError as e:
        raise HTTPException(e.status, str(e)) from e
    if out["application"]:
        out["application"] = computed_after_write(client, out["application"])
    return {**out, "item_id": item_id}


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal[tuple(unsure.KINDS)]  # type: ignore[valid-type]


@answers.post("/{item_id}/answer")
def answer_item(item_id: int, body: Answer, person: Person = Depends(require_user)) -> dict[str, Any]:
    """What a mail is that could not be read. `item` is the ordinary question that takes its place, if one does."""
    client, raw_id = user_db(person), public_ids.raw(public_ids.REVIEW, person.id, item_id)
    try:
        with unsure.settling(person.id):
            out = unsure.answer(review.SupabaseReviewStore(client), raw_id, body.kind)
    except review.ReviewError as e:
        raise HTTPException(e.status, str(e)) from e
    if out["application"]:
        out["application"] = computed_after_write(client, out["application"])
    item = _shown(client, client.table("review_items").select("*").eq("id", raw_id).eq("status", "open").execute().data)
    return {**out, "item_id": item_id, "item": {**item[0], "id": item_id} if item else None}
