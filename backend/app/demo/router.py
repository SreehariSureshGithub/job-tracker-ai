"""Routes that replace the real auth / Gmail / sync / AI-usage / extraction routes in demo mode.

None of them reach Google, Gmail, Gemini, Supabase or any URL: they read and write the visitor's in-memory copy only.
"""
from __future__ import annotations

import time
from datetime import datetime, time as dtime, timedelta, timezone
from typing import Any, Iterator

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from .. import state_repo
from ..ai_limiter import LA, la_date
from ..ai_usage_repo import SupabaseUsage
from ..auth import require_user
from ..config import get_settings
from ..db import get_client
from ..routers.ai import DAYS, usage_summary
from ..sync_job import JOBS
from . import seed
from .store import DemoDB, now_iso

router = APIRouter(tags=["demo"])

SYNC_KEY = "demo_sync_script"


# ---- who is signed in -----------------------------------------------------------------------------------------------
@router.get("/auth/me")
def me(_user: str = Depends(require_user)) -> dict:
    return {**seed.DEMO_USER, "picture": None, "demo": True}


@router.get("/auth/login")
def login():
    return RedirectResponse(get_settings().frontend_url.rstrip("/") + "/", status_code=302)


@router.post("/auth/logout")
def logout() -> dict:
    return {"ok": True}


@router.get("/gmail/status")
def gmail_status(_user: str = Depends(require_user)) -> dict:
    return {"connected": True, "email": seed.DEMO_USER["email"], "messages_total": 2481, "threads_total": 1973, "demo": True}


# ---- sync: a scripted run over the visitor's copy -------------------------------------------------------------------
PAUSE = 0.6  # seconds between scripted steps, so the progress bar is visible


def scripted_sync(db: DemoDB, pause: float | None = None) -> Iterator[dict[str, Any]]:
    pause = PAUSE if pause is None else pause
    script = state_repo.get_state(db, SYNC_KEY) or {"done": True, "items": []}
    items = [] if script.get("done") else script["items"]
    yield {"type": "start", "first_run": False}
    time.sleep(pause)
    yield {"type": "listed", "in_mailbox": 2481 + len(items), "new": len(items), "relevant": len(items), "total": len(items)}
    changed = 0
    for k, it in enumerate(items, start=1):
        time.sleep(pause)
        mid = f"demosync{k}"
        app = (db.table("applications").select("*").eq("app_code", it["app_code"]).limit(1).execute().data or [None])[0]
        thread = (app or {}).get("gmail_thread_ids", [None])[0] if app and app.get("gmail_thread_ids") else f"demotsync{k}"
        db.table("emails").upsert({
            "gmail_message_id": mid, "gmail_thread_id": thread, "app_code": it["app_code"] if app else None,
            "from_address": it["from"], "subject": it["subject"], "received_at": now_iso(), "classification": it["classification"],
            "confidence": 0.92, "summary": it["summary"], "summary_source": "rules", "direction": "in",
        }, on_conflict="gmail_message_id", ignore_duplicates=True).execute()
        # the coexistence rules still apply: never over a locked row or one that already moved on
        if app and not app.get("status_locked") and app.get("status") == "Waiting for Reply":
            today = datetime.now(timezone.utc).date().isoformat()
            db.table("applications").update({
                "status": it["status"], "last_update_date": today, "latest_reply_summary": it["summary"], "updated_by": "app",
            }).eq("app_code", app["app_code"]).execute()
            changed += 1
        yield {"type": "progress", "done": k, "total": len(items)}
    state_repo.set_state(db, SYNC_KEY, {**script, "done": True})
    summary = {"partial": False, "in_mailbox": 2481 + len(items), "new_messages": len(items), "relevant": len(items), "ignored": 0,
               "matched": len(items), "unmatched": 0, "applications_updated": changed, "status_changes": changed, "review_items": 0,
               "conflicts": 0, "by_rules": len(items), "by_ai": 0, "pending": 0, "errors": 0, "ai": {"configured": False}}
    state_repo.set_state(db, "last_sync_at", {"at": now_iso(), "summary": summary})
    yield {"type": "done", "summary": summary, "away": []}


@router.post("/sync", status_code=202)
def start_sync(request: Request, _user: str = Depends(require_user)) -> dict[str, Any]:
    db = get_client()  # captured now: the job runs after this request's context has been released
    job, started = JOBS.start("demo:" + request.state.demo_sid, lambda: scripted_sync(db))
    return {"started": started, "job": job.public()}


@router.get("/sync/status")
def sync_status(request: Request, _user: str = Depends(require_user)) -> dict[str, Any]:
    last = state_repo.get_state(get_client(), "last_sync_at") or {}
    job = JOBS.get("demo:" + request.state.demo_sid)
    return {"syncing": bool(job and job.running), "last_sync_at": last.get("at"), "last_summary": last.get("summary"),
            "last_error": None, "away": [], "job": job.public() if job else None}


# ---- AI usage: sample history, no AI at all -------------------------------------------------------------------------
@router.get("/ai/usage")
def ai_usage(_user: str = Depends(require_user)) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    since = datetime.combine(la_date(now) - timedelta(days=DAYS - 1), dtime.min, tzinfo=LA).astimezone(timezone.utc)
    rows = SupabaseUsage(get_client()).calls_since(since)
    out = usage_summary(rows, now, rpd=200, rpm=8, model="gemini-3.5-flash-lite", configured=True)
    return {**out, "demo": True}


# ---- job-link extraction: pre-written samples only -------------------------------------------------------------------
class ExtractIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    url: str | None = Field(default=None, max_length=2000)
    text: str | None = Field(default=None, max_length=50_000)


DISABLED = "Link extraction is disabled in the demo. Try one of the sample links: " + ", ".join(seed.SAMPLE_LINKS)


@router.post("/extract-job")
def extract_job(body: ExtractIn, _user: str = Depends(require_user)) -> dict[str, Any]:
    url = (body.url or "").strip().rstrip("/")
    if url and url in seed.SAMPLE_LINKS:
        return {"fields": dict(seed.SAMPLE_LINKS[url]), "source": "page",
                "note": "Sample result: the demo never fetches links."}
    raise HTTPException(422, DISABLED)


# ---- demo controls ---------------------------------------------------------------------------------------------------
@router.get("/demo/info")
def info() -> dict[str, Any]:
    return {"demo": True, "sample_links": list(seed.SAMPLE_LINKS), "idle_minutes": 60}


@router.post("/demo/reset")
def reset(request: Request) -> dict[str, bool]:
    request.app.state.demo_pool.reset(request.state.demo_sid)
    return {"ok": True}
