import re
from contextlib import suppress
from datetime import datetime, timezone
from functools import partial
from typing import Any, Iterator

from fastapi import APIRouter, Depends
from google.auth.exceptions import TransportError
from googleapiclient.errors import HttpError

from .. import emails_repo, gmail, gmail_link, logs, people, state_repo, sync, sync_gate, sync_turns, unsure, welcome, zone
from ..ai import AiService, available_to
from ..auth import require_user
from ..config import get_settings
from ..db import user_db
from ..people import Person
from ..sync_job import JOBS, Job

router = APIRouter(prefix="/sync", tags=["sync"])

KEY_LAST_ERROR = state_repo.KEY_LAST_ERROR


def _events(person: Person) -> Iterator[dict[str, Any]]:
    """One person's sync, as progress events (see sync_job): queued, turn, start, listed, progress, ai_wait, warning,
    done | error | stopped."""
    zone.use(person.time_zone)  # this thread works for them: their dates
    with sync_gate.registered(person.id) as gate:  # before the person and the connection are read, and before the wait
        yield from gate.guard(_in_turn(person.id, gate))


def _in_turn(user_id: str, gate: sync_gate.Gate) -> Iterator[dict[str, Any]]:
    with sync_turns.Turn(user_id) as turn:
        yield from turn.wait(gate)
        person = people.get(user_id)  # as they are now: the wait may have been long
        if person is None or person.status != people.ACTIVE:
            yield sync_gate.stopped_event()
            return
        zone.use(person.time_zone)
        yield from _sync(person, gate)


def _sync(person: Person, gate: sync_gate.Gate) -> Iterator[dict[str, Any]]:
    client = user_db(person)
    try:
        creds = gmail.get_credentials(client, get_settings())
        service = gmail.gmail_service(creds)
        source = gmail.GmailSource(service)
        own = service.users().getProfile(userId="me").execute().get("emailAddress")
    except gmail.NotConnected:  # disconnected since the request
        yield sync_gate.stopped_event()
        return
    except gmail.ReconnectRequired as e:
        yield {"type": "error", "reconnect_required": True, "message": str(e)}
        return
    except (HttpError, TransportError) as e:
        logs.failure("connecting to Gmail", e)
        yield {"type": "error", "reconnect_required": False, "message": f"Gmail unreachable: {type(e).__name__}"}
        return
    settings = get_settings()
    lead = re.match(r"[A-Za-z]{3,}", person.email.split("@")[0])  # a leading first name: "sam" from sam.personal123@
    names = [settings.own_name if person.is_owner else "", person.name or "", lead.group(0) if lead else ""]
    try:
        names.append(emails_repo.own_display_name(client) or "")
    except Exception:
        pass
    ai = AiService.from_settings(client, settings, names, person)  # AI problems never fail the sync (see ai.py)
    try:
        yield from sync.run_sync(sync.SupabaseStore(client), source, own_address=own, ai=ai, gate=gate,
                                 invited=not person.is_owner, asks=unsure.asks(settings, person),
                                 allowed=partial(people.is_active, person.id))
    except gmail.ReconnectRequired as e:
        yield {"type": "error", "reconnect_required": True, "message": str(e)}
    except Exception as e:  # noqa: BLE001 - reported on the page and in the log (type and location only)
        eid = logs.failure("sync", e)
        yield {"type": "error", "reconnect_required": False, "message": f"Sync failed: {type(e).__name__} (error {eid})"}


def _record_error(person: Person, message: str, error_id: str | None) -> None:
    logs.log.warning("sync ended with an error%s", f" [error {error_id}]" if error_id else "")
    client = user_db(person)
    # Looked at and written as one unit: a disconnect or block waits for it, or has been read here or has stopped the gate.
    with sync_gate.registered(person.id) as gate, suppress(sync_gate.SyncStopped), gate.unit():
        if not people.is_active(person.id) or gmail_link.state(client)[0] != gmail_link.CONNECTED:
            return  # blocked or disconnected meanwhile: that is not an error
        sync.SupabaseStore(client).set_state(KEY_LAST_ERROR, {
            "at": datetime.now(timezone.utc).isoformat(), "message": message[:300], "error_id": error_id})


def _record_success(person: Person) -> None:
    store = sync.SupabaseStore(user_db(person))
    with sync_gate.registered(person.id) as gate, suppress(sync_gate.SyncStopped), gate.unit():
        if people.is_active(person.id) and store.get_state(KEY_LAST_ERROR):
            store.set_state(KEY_LAST_ERROR, {})


def start_job(person: Person) -> tuple[Job, bool]:
    """(their job, whether this call started it)."""
    return JOBS.start(person.id, partial(_events, person), on_error=partial(_record_error, person),
                      on_done=partial(_record_success, person))


@router.post("", status_code=202)
def start_sync(person: Person = Depends(require_user)) -> dict[str, Any]:
    """Start a sync in the background (or return the one already running). Poll GET /sync/status for progress."""
    client = user_db(person)
    if gmail_link.state(client)[0] != gmail_link.CONNECTED:
        return gmail_link.refused_sync(client)
    job, started = start_job(person)
    return {"started": started, "job": job.public()}


@router.get("/status")
def sync_status(person: Person = Depends(require_user)) -> dict[str, Any]:
    client = user_db(person)
    store = sync.SupabaseStore(client)
    last = store.get_state(sync.KEY_LAST_SYNC) or {}
    digest = store.get_state(sync.KEY_AWAY) or {"items": []}
    job = JOBS.get(person.id)
    err = store.get_state(KEY_LAST_ERROR) or {}
    info = gmail_link.sync_info(client)
    # A failure only matters until a later sync succeeds, and not at all without Gmail.
    failed = err.get("at") and (not last.get("at") or err["at"] > last["at"])
    last_error = err if failed and info["state"] == gmail_link.CONNECTED else None
    return {
        "syncing": bool(job and job.running) or sync.is_running(person.id),
        "last_sync_at": last.get("at"),
        "last_summary": last.get("summary"),
        "last_error": last_error,
        "away": digest.get("items", []),
        "job": gmail_link.shown_job(job, info),
        "gmail": info,
        "ai": {"available": available_to(get_settings(), person, client), "waiting": store.count_pending()},
        "import": None if person.is_owner else welcome.import_of(client),
    }


@router.post("/away/dismiss")
def dismiss_away(person: Person = Depends(require_user)) -> dict[str, bool]:
    sync.SupabaseStore(user_db(person)).set_state(
        sync.KEY_AWAY, {"since": datetime.now(timezone.utc).isoformat(), "items": []}
    )
    return {"ok": True}
