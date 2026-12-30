from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from .. import applications_repo, feed, gmail_link, public_ids, state_repo
from ..auth import require_user
from ..config import get_settings
from ..db import user_db
from ..people import Person
from .applications import computed

router = APIRouter(tags=["feed"])

_EMAIL_COLS = "gmail_message_id,app_code,direction,classification,subject,summary,received_at,from_address"


def _apps(client, day: date | None = None) -> tuple[dict[str, dict], list[dict]]:
    rows = computed(client, applications_repo.fetch_all_applications(client), day)
    return {r["app_code"]: r for r in rows}, rows


@router.get("/notifications")
def notifications(person: Person = Depends(require_user)) -> dict[str, Any]:
    client = user_db(person)
    day = gmail_link.reminder_day(client)
    apps, rows = _apps(client, day)
    since = (feed.utcnow() - feed.timedelta(days=feed.RECENT_DAYS)).isoformat()
    emails = (client.table("emails").select(_EMAIL_COLS).gte("received_at", since)
              .in_("classification", ["Interview", "Assessment", "Recruiter Reply"]).execute().data)
    reviews = client.table("review_items").select("id,type,app_code,gmail_message_id,payload,reason,created_at").eq("status", "open").execute().data
    read = (state_repo.get_state(client, feed.READ_KEY) or {}).get("ids", {})
    closed = [a for a in rows if a["status"] in feed.CLOSED]
    closed_at = {}
    if closed:
        codes = [a["app_code"] for a in closed]
        log = (client.table("activity_log").select("app_code,changes,created_at").in_("app_code", codes)
               .eq("action", "updated").execute().data)
        rejections = (client.table("emails").select("app_code,received_at").in_("app_code", codes)
                      .eq("classification", "Rejection").execute().data)
        closed_at = {a["app_code"]: feed.closed_since(a, log, rejections) for a in closed}
    added = (client.table("activity_log").select("app_code,created_at").eq("action", "created").eq("actor", "app")
             .gte("created_at", since).execute().data)
    items = feed.build_notifications(emails=emails, review_items=reviews, apps=apps, app_rows=rows, today=day,
                                     follow_up_after_days=get_settings().follow_up_after_days, read=read, closed_at=closed_at,
                                     added=added)
    for n in items:  # only now: `read` above is by the stored ids
        if n["id"].startswith("review:"):
            n["id"] = public_ids.public_key(n["id"], person.id)
            n["href"] = "/review#item-" + n["id"].partition(":")[2]
        if "member_ids" in n:
            n["member_ids"] = [public_ids.public_key(m, person.id) for m in n["member_ids"]]
    return {"unread": sum(1 for i in items if not i["read"]), "items": items}


class ReadIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[str] = Field(max_length=500)


@router.post("/notifications/read")
def mark_read(body: ReadIn, person: Person = Depends(require_user)) -> dict[str, Any]:
    client = user_db(person)
    now = feed.utcnow()
    read = feed.prune_read((state_repo.get_state(client, feed.READ_KEY) or {}).get("ids", {}), now)
    for i in body.ids:
        read.setdefault(public_ids.raw_key(i[:200], person.id), now.isoformat())
    state_repo.set_state(client, feed.READ_KEY, {"ids": read})
    return {"ok": True, "read": len(read)}


@router.get("/activity")
def activity(
    limit: int = Query(80, ge=1, le=300), before: datetime | None = None, person: Person = Depends(require_user)
) -> dict[str, Any]:
    """Everything that happened, newest first: application changes (with who made them), e-mails in and out, review
    decisions. Page with ?before=<the last item's `at`>."""
    client = user_db(person)
    apps, _ = _apps(client)

    def page(q, col):
        q = q.order(col, desc=True).limit(limit)
        return (q.lt(col, before.isoformat()) if before else q).execute().data

    log = page(client.table("activity_log").select("id,app_code,actor,action,changes,created_at"), "created_at")
    emails = page(client.table("emails").select(_EMAIL_COLS).not_.is_("received_at", "null"), "received_at")
    reviews = page(client.table("review_items").select("id,type,app_code,status,payload,resolved_at").neq("status", "open"), "resolved_at")
    items = feed.build_activity(log=log, emails=emails, reviews=reviews, apps=apps, limit=limit)
    for event in items:  # already in order of time, not of id
        event["id"] = public_ids.public_key(event["id"], person.id)
    return {"items": items, "next_before": items[-1]["at"] if len(items) == limit else None}
