import re
from datetime import datetime, timezone
from typing import Any, Iterator

from fastapi import APIRouter, Depends
from google.auth.exceptions import TransportError
from googleapiclient.errors import HttpError

from .. import emails_repo, gmail, logs, sync
from ..ai import AiService
from ..auth import require_user
from ..config import get_settings
from ..db import get_client
from ..sync_job import JOBS, OWNER

router = APIRouter(prefix="/sync", tags=["sync"])

KEY_LAST_ERROR = "last_sync_error"


def _events() -> Iterator[dict[str, Any]]:
    """The sync's progress events (see sync_job): start, listed, progress, ai_wait, warning, done | error."""
    client = get_client()
    try:
        creds = gmail.get_credentials(client, get_settings())
        service = gmail.gmail_service(creds)
        source = gmail.GmailSource(service)
        own = service.users().getProfile(userId="me").execute().get("emailAddress")
    except gmail.ReconnectRequired as e:
        yield {"type": "error", "reconnect_required": True, "message": str(e)}
        return
    except (HttpError, TransportError) as e:
        logs.failure("connecting to Gmail", e)
        yield {"type": "error", "reconnect_required": False, "message": f"Gmail unreachable: {type(e).__name__}"}
        return
    settings = get_settings()
    lead = re.match(r"[A-Za-z]{3,}", settings.allowed_email.split("@")[0])  # a leading first name: "sam" from sam.personal123@
    names = [settings.own_name, lead.group(0) if lead else ""]
    try:
        names.append(emails_repo.own_display_name(client) or "")
    except Exception:
        pass
    ai = AiService.from_settings(client, settings, names)  # AI problems never fail the sync (see ai.py)
    try:
        yield from sync.run_sync(sync.SupabaseStore(client), source, own_address=own, ai=ai)
    except gmail.ReconnectRequired as e:
        yield {"type": "error", "reconnect_required": True, "message": str(e)}
    except Exception as e:  # noqa: BLE001 - reported on the page and in the log (type and location only)
        eid = logs.failure("sync", e)
        yield {"type": "error", "reconnect_required": False, "message": f"Sync failed: {type(e).__name__} (error {eid})"}


def _record_error(message: str, error_id: str | None) -> None:
    logs.log.warning("sync ended with an error%s", f" [error {error_id}]" if error_id else "")
    sync.SupabaseStore(get_client()).set_state(
        KEY_LAST_ERROR, {"at": datetime.now(timezone.utc).isoformat(), "message": message[:300], "error_id": error_id})


def _record_success() -> None:
    store = sync.SupabaseStore(get_client())
    if store.get_state(KEY_LAST_ERROR):
        store.set_state(KEY_LAST_ERROR, {})


@router.post("", status_code=202)
def start_sync(_user: str = Depends(require_user)) -> dict[str, Any]:
    """Start a sync in the background (or return the one already running). Poll GET /sync/status for progress."""
    job, started = JOBS.start(OWNER, _events, on_error=_record_error, on_done=_record_success)
    return {"started": started, "job": job.public()}


@router.get("/status")
def sync_status(_user: str = Depends(require_user)) -> dict[str, Any]:
    client = get_client()
    store = sync.SupabaseStore(client)
    last = store.get_state(sync.KEY_LAST_SYNC) or {}
    digest = store.get_state(sync.KEY_AWAY) or {"items": []}
    job = JOBS.get(OWNER)
    err = store.get_state(KEY_LAST_ERROR) or {}
    # A failure only matters until a later sync succeeds.
    last_error = err if err.get("at") and (not last.get("at") or err["at"] > last["at"]) else None
    return {
        "syncing": bool(job and job.running) or sync.is_running(),
        "last_sync_at": last.get("at"),
        "last_summary": last.get("summary"),
        "last_error": last_error,
        "away": digest.get("items", []),
        "job": job.public() if job else None,
    }


@router.post("/away/dismiss")
def dismiss_away(_user: str = Depends(require_user)) -> dict[str, bool]:
    sync.SupabaseStore(get_client()).set_state(
        sync.KEY_AWAY, {"since": datetime.now(timezone.utc).isoformat(), "items": []}
    )
    return {"ok": True}
