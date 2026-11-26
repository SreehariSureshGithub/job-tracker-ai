from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import applications_repo as repo
from ..auth import require_user
from ..config import get_settings
from ..constants import PLATFORMS, STATUSES
from ..db import get_client
from ..logic import (
    SORTABLE,
    build_timeline,
    filter_applications,
    find_duplicates,
    sort_applications,
    today_local,
    with_computed,
)
from ..schemas import ApplicationCreate, ApplicationUpdate
from ..textclean import tidy

router = APIRouter(prefix="/applications", tags=["applications"])


def _computed_rows(client) -> list[dict[str, Any]]:
    today, days = today_local(), get_settings().ghosted_after_days
    return [with_computed(r, today, days) for r in repo.fetch_all_applications(client)]


@router.get("/meta")
def meta(_user: str = Depends(require_user)) -> dict:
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
    _user: str = Depends(require_user),
) -> dict:
    if sort not in SORTABLE:
        raise HTTPException(422, f"sort must be one of {sorted(SORTABLE)}")
    rows = _computed_rows(get_client())
    rows = filter_applications(
        rows, q=q, statuses=status, platforms=platform, date_from=date_from, date_to=date_to
    )
    if due == "followup":
        from ..actions import follow_ups_due

        wanted = {f["app_code"] for f in follow_ups_due(rows, today_local(), get_settings().follow_up_after_days)}
        rows = [r for r in rows if r["app_code"] in wanted]
    rows = sort_applications(rows, sort, order == "desc")
    return {"total": len(rows), "items": rows[offset : offset + limit]}


@router.get("/check-duplicates")
def check_duplicates(
    company: str, role: str, _user: str = Depends(require_user)
) -> dict:
    """Warning only. Saving is never blocked (3 company+role pairs already exist)."""
    matches = find_duplicates(repo.fetch_all_applications(get_client()), company, role)
    return {
        "matches": [
            {k: m[k] for k in ("app_code", "company", "role", "status", "date_applied")} for m in matches
        ]
    }


@router.post("", status_code=201)
def create_application(body: ApplicationCreate, _user: str = Depends(require_user)) -> dict:
    data = body.model_dump(mode="json", exclude_none=True)
    # DB CURRENT_DATE is UTC; default to the user's local (Dubai) day instead.
    today = today_local().isoformat()
    data.setdefault("date_applied", today)
    data.setdefault("last_update_date", today)
    row = repo.insert_application(get_client(), data, actor="user")
    return with_computed(row, today_local(), get_settings().ghosted_after_days)


@router.get("/{app_code}")
def get_application(app_code: str, _user: str = Depends(require_user)) -> dict:
    row = repo.get_application(get_client(), app_code)
    if not row:
        raise HTTPException(404, "Application not found")
    return with_computed(row, today_local(), get_settings().ghosted_after_days)


@router.patch("/{app_code}")
def update_application(
    app_code: str, body: ApplicationUpdate, _user: str = Depends(require_user)
) -> dict:
    client = get_client()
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
                "current": with_computed(current, today_local(), get_settings().ghosted_after_days),
            },
        )
    return with_computed(row, today_local(), get_settings().ghosted_after_days)


@router.get("/{app_code}/timeline")
def timeline(app_code: str, _user: str = Depends(require_user)) -> dict:
    client = get_client()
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
