from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .. import review
from ..auth import require_user
from ..config import get_settings
from ..db import get_client
from ..logic import today_local, with_computed
from ..schemas import ApplicationCreate
from ..textclean import tidy

router = APIRouter(prefix="/review", tags=["review"])

_EMAIL_COLS = "gmail_message_id,gmail_thread_id,app_code,from_address,subject,received_at,classification,confidence,summary,summary_source,direction"
_APP_COLS = "app_code,company,role,status,status_locked,platform,updated_at,last_update_date"


def open_items(client) -> list[dict[str, Any]]:
    """Open review items, newest first, with the e-mail and the application(s) they refer to."""
    items = client.table("review_items").select("*").eq("status", "open").order("created_at", desc=True).limit(500).execute().data
    mids = sorted({i["gmail_message_id"] for i in items if i.get("gmail_message_id")})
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
        em = emails.get(i.get("gmail_message_id"))
        if em:
            em = {**em, "summary": tidy(em.get("summary")), "subject": tidy(em.get("subject"))}
        out.append({**i, "email": em, "applications": related})
    return out


@router.get("")
def list_review(_user: str = Depends(require_user)) -> dict[str, Any]:
    items = open_items(get_client())
    counts: dict[str, int] = {}
    for i in items:
        counts[i["type"]] = counts.get(i["type"], 0) + 1
    return {"total": len(items), "counts": counts, "items": items}


@router.get("/count")
def count_review(_user: str = Depends(require_user)) -> dict[str, int]:
    res = get_client().table("review_items").select("id", count="exact").eq("status", "open").limit(1).execute()
    return {"open": int(res.count or 0)}


class Resolve(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reassign", "dismiss"]
    app_code: str | None = Field(default=None, max_length=40)
    application: ApplicationCreate | None = None  # for approving a new_application: the edited draft


@router.post("/{item_id}/resolve")
def resolve_item(item_id: int, body: Resolve, _user: str = Depends(require_user)) -> dict[str, Any]:
    application = None
    if body.application is not None:
        application = body.application.model_dump(mode="json", exclude_none=True)
        today = today_local().isoformat()
        application.setdefault("date_applied", today)
        application.setdefault("last_update_date", application["date_applied"])
    try:
        out = review.resolve(review.SupabaseReviewStore(get_client()), item_id, body.action,
                             app_code=body.app_code, application=application)
    except review.ReviewError as e:
        raise HTTPException(e.status, str(e)) from e
    if out["application"]:
        out["application"] = with_computed(out["application"], today_local(), get_settings().ghosted_after_days)
    return out
