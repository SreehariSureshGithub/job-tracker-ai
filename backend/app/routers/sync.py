import json
import re
from datetime import datetime, timezone
from typing import Any, Iterator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from google.auth.exceptions import TransportError
from googleapiclient.errors import HttpError

from .. import emails_repo, gmail, sync
from ..ai import AiService
from ..auth import require_user
from ..config import get_settings
from ..db import get_client

router = APIRouter(prefix="/sync", tags=["sync"])


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


def _events() -> Iterator[str]:
    client = get_client()
    try:
        creds = gmail.get_credentials(client, get_settings())
        service = gmail.gmail_service(creds)
        source = gmail.GmailSource(service)
        own = service.users().getProfile(userId="me").execute().get("emailAddress")
    except gmail.ReconnectRequired as e:
        yield _sse({"type": "error", "reconnect_required": True, "message": str(e)})
        return
    except (HttpError, TransportError) as e:
        yield _sse({"type": "error", "reconnect_required": False, "message": f"Gmail unreachable: {type(e).__name__}"})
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
        for ev in sync.run_sync(sync.SupabaseStore(client), source, own_address=own, ai=ai):
            yield _sse(ev)
    except gmail.ReconnectRequired as e:
        yield _sse({"type": "error", "reconnect_required": True, "message": str(e)})
    except Exception as e:  # the stream is already open: report instead of a broken connection
        yield _sse({"type": "error", "reconnect_required": False, "message": f"Sync failed: {type(e).__name__}"})


@router.post("")
def start_sync(_user: str = Depends(require_user)) -> StreamingResponse:
    """Run a sync and stream progress as Server-Sent Events (start, listed, progress, warning, done | error)."""
    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/status")
def sync_status(_user: str = Depends(require_user)) -> dict[str, Any]:
    client = get_client()
    store = sync.SupabaseStore(client)
    last = store.get_state(sync.KEY_LAST_SYNC) or {}
    digest = store.get_state(sync.KEY_AWAY) or {"items": []}
    return {
        "syncing": sync.is_running(),
        "last_sync_at": last.get("at"),
        "last_summary": last.get("summary"),
        "away": digest.get("items", []),
    }


@router.post("/away/dismiss")
def dismiss_away(_user: str = Depends(require_user)) -> dict[str, bool]:
    sync.SupabaseStore(get_client()).set_state(
        sync.KEY_AWAY, {"since": datetime.now(timezone.utc).isoformat(), "items": []}
    )
    return {"ok": True}
