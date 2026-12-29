from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import applications_repo as repo
from .. import emails_repo, gmail_link, logs
from ..auth import require_user
from ..config import get_settings
from ..constants import PLATFORMS, STATUSES
from ..db import user_db
from ..followups import mail_facts
from ..logic import (
    SORTABLE,
    build_timeline,
    filter_applications,
    find_duplicates,
    sort_applications,
    today_local,
    with_computed,
)
from ..people import Person
from ..schemas import ApplicationCreate, ApplicationUpdate
from ..textclean import tidy

router = APIRouter(prefix="/applications", tags=["applications"])


def computed(client, rows: list[dict[str, Any]], day: date | None = None) -> list[dict[str, Any]]:
    """Rows as every page shows them: one read of the stored mail for all of them. The other routers use this too, so
    that the list, the dashboard, the bell and the insight never disagree. `day` is gmail_link.reminder_day, passed in by
    a caller that needs it as well."""
    day, days = day or gmail_link.reminder_day(client), get_settings().ghosted_after_days
    facts = mail_facts(rows, emails_repo.mail_for_facts(client)) if rows else {}
    return [with_computed(r, day, days, facts.get(r["app_code"])) for r in rows]


def _day_after_write(client) -> date:
    """The reminder day, or today if it cannot be read: a write that happened is not answered with an error."""
    try:
        return gmail_link.reminder_day(client)
    except Exception as e:  # noqa: BLE001 - only the type and location are logged
        logs.failure("reading the reminder day after a write", e)
        return today_local()


def computed_after_write(client, row: dict[str, Any]) -> dict[str, Any]:
    """The answer to a write. The write already happened: if the stored mail cannot be read now, answer with the row
    rather than an error."""
    day = _day_after_write(client)
    try:
        return computed(client, [row], day)[0]
    except Exception as e:  # noqa: BLE001 - only the type and location are logged
        logs.failure("reading stored mail after a write", e)
        return with_computed(row, day, get_settings().ghosted_after_days)


@router.get("/meta")
def meta(person: Person = Depends(require_user)) -> dict:
    return {"statuses": STATUSES, "platforms": PLATFORMS}


@router.get("")
def list_applications(
    q: str | None = None,
    status: list[str] | None = Query(None),
    platform: list[str] | None = Query(None),
    date_from: date | None = None,
    date_to: date | None = None,
    sort: str = "date_applied",
    order: str = Query("desc", pattern="^(asc|desc)$"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    due: str | None = Query(None, pattern="^followup$"),
    person: Person = Depends(require_user),
) -> dict:
    if sort not in SORTABLE:
        raise HTTPException(422, f"sort must be one of {sorted(SORTABLE)}")
    client = user_db(person)
    day = gmail_link.reminder_day(client)
    rows = computed(client, repo.fetch_all_applications(client), day)
    rows = filter_applications(
        rows, q=q, statuses=status, platforms=platform, date_from=date_from, date_to=date_to
    )
    if due == "followup":
        from ..actions import follow_ups_due

        wanted = {f["app_code"] for f in follow_ups_due(rows, day, get_settings().follow_up_after_days)}
        rows = [r for r in rows if r["app_code"] in wanted]
    rows = sort_applications(rows, sort, order == "desc")
    return {"total": len(rows), "items": rows[offset : offset + limit]}


@router.get("/check-duplicates")
def check_duplicates(
    company: str, role: str, person: Person = Depends(require_user)
) -> dict:
    """Warning only. Saving is never blocked (3 company+role pairs already exist)."""
    matches = find_duplicates(repo.fetch_all_applications(user_db(person)), company, role)
    return {
        "matches": [
            {k: m[k] for k in ("app_code", "company", "role", "status", "date_applied")} for m in matches
        ]
    }


@router.post("", status_code=201)
def create_application(body: ApplicationCreate, person: Person = Depends(require_user)) -> dict:
    data = body.model_dump(mode="json", exclude_none=True)
    # DB CURRENT_DATE is UTC; default to the user's local (Dubai) day instead.
    today = today_local().isoformat()
    data.setdefault("date_applied", today)
    data.setdefault("last_update_date", today)
    client = user_db(person)
    row = repo.insert_application(client, data, actor="user")
    return with_computed(row, _day_after_write(client), get_settings().ghosted_after_days)  # no mail about it yet


@router.get("/{app_code}")
def get_application(app_code: str, person: Person = Depends(require_user)) -> dict:
    client = user_db(person)
    row = repo.get_application(client, app_code)
    if not row:
        raise HTTPException(404, "Application not found")
    return computed(client, [row])[0]


@router.patch("/{app_code}")
def update_application(
    app_code: str, body: ApplicationUpdate, person: Person = Depends(require_user)
) -> dict:
    client = user_db(person)
    changes = body.model_dump(mode="json", exclude={"expected_updated_at"}, exclude_unset=True)
    if not changes:
        raise HTTPException(422, "No fields to update")
    row = repo.update_application(
        client, app_code, changes, expected_updated_at=body.expected_updated_at, actor="user"
    )
    if row is None:
        current = repo.get_application(client, app_code)
        if current is None:
            raise HTTPException(404, "Application not found")
        # Row changed since the client read it (e.g. Claude edited it): never overwrite blindly.
        raise HTTPException(
            409,
            detail={
                "message": "This application was changed elsewhere. Reload to see the latest version.",
                "current": computed_after_write(client, current),
            },
        )
    return computed_after_write(client, row)


@router.get("/{app_code}/timeline")
def timeline(app_code: str, person: Person = Depends(require_user)) -> dict:
    client = user_db(person)
    if repo.get_application(client, app_code) is None:
        raise HTTPException(404, "Application not found")
    activity = (
        client.table("activity_log")
        .select("*")
        .eq("app_code", app_code)
        .order("created_at", desc=True)
        .execute()
        .data
    )
    emails = (
        client.table("emails")
        .select("*")
        .eq("app_code", app_code)
        .execute()
        .data
    )
    for e in emails:  # stored summaries may carry invisible padding / separator rows: tidy them for display
        e["summary"], e["subject"] = tidy(e.get("summary")), tidy(e.get("subject"))
    return {"events": build_timeline(activity, emails)}
