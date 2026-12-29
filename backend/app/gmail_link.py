"""Whether Gmail is connected, and what follows from it. Disconnecting keeps the account and all its data.

Three rows of sync_state:
- gmail_refresh_token   the sealed token; {} (or no row) = none;
- gmail_connection      {"id", "email", "connected_at", "disconnected_at"?, "paused_on"?, "withdrawn"?}. It has
                        "disconnected_at" exactly when the user disconnected, and then no token is used, whatever is
                        stored. A token without this row is a connection from before the row existed;
- gmail_caught_up       {"id"}: the connection whose sync has run to the end.

The token and the connection record are always written in one statement, so neither is ever seen without the other.

Reminders and the computed "Ghosted" count days of silence, and nobody is listening while Gmail is disconnected: they are
calculated as of `reminder_day`.

The `client` here is one person's (a UserDB, or a demo visitor's copy): the rows, the lock and the sync that is stopped
are all theirs.
"""
import secrets
from datetime import date, datetime, timezone
from typing import Any, Callable

from . import crypto, logs, oauth, state_repo, sync_gate, zone
from .config import Settings
from .logic import today_local
from .sync_job import Job

KEY = "gmail_connection"
KEY_CAUGHT_UP = "gmail_caught_up"

CONNECTED, DISCONNECTED, NOT_CONNECTED = "connected", "disconnected", "not_connected"
NOT_CONNECTED_MESSAGE = "Gmail is not connected."

_changing = sync_gate.KeyedLocks()  # one connect or disconnect at a time, per person


def record(client) -> dict[str, Any] | None:
    return state_repo.get_state(client, KEY) or None


def off(rec: dict[str, Any] | None) -> bool:
    """Disconnected on purpose."""
    return bool(rec and rec.get("disconnected_at"))


def state(client) -> tuple[str, dict[str, Any] | None]:
    """(connected | disconnected | not_connected, the connection record). The token row is read only without a record."""
    rec = record(client)
    if off(rec):
        return DISCONNECTED, rec
    if rec or state_repo.get_state(client, state_repo.TOKEN_KEY):
        return CONNECTED, rec
    return NOT_CONNECTED, None


def replaced(before: dict[str, Any] | None, now: dict[str, Any] | None) -> bool:
    """Has the connection a sync started with ended since?"""
    return off(now) or (now or {}).get("id") != (before or {}).get("id")


def _waiting(client, rec: dict[str, Any]) -> bool:
    """No sync of this connection has run to the end yet."""
    return (state_repo.get_state(client, KEY_CAUGHT_UP) or {}).get("id") != rec.get("id")


def _paused_on(client, rec: dict[str, Any] | None) -> str | None:
    """The day reminders stand at: from a disconnect until the first sync of the next connection is through."""
    day = (rec or {}).get("paused_on")
    return day if day and (off(rec) or _waiting(client, rec)) else None


def reminder_day(client) -> date:
    """The day to give is_ghosted and follow_ups_due. Every page gets it from here. Never later than today."""
    day, today = _paused_on(client, record(client)), today_local()
    return min(date.fromisoformat(day), today) if day else today


def _since(rec: dict[str, Any] | None) -> str | None:
    if not off(rec):
        return None
    return datetime.fromisoformat(rec["disconnected_at"]).astimezone(zone.current()).date().isoformat()


def status_fields(client, rec: dict[str, Any] | None, signed_in: str) -> dict[str, Any]:
    """The part of GET /gmail/status that does not come from Google. `expected_email` is the only address that can be
    connected."""
    return {
        "expected_email": (rec or {}).get("email") or signed_in,
        "since": _since(rec),
        "withdrawn": bool(rec.get("withdrawn")) if off(rec) else None,
        "reminders_paused_on": _paused_on(client, rec),
    }


def sync_info(client) -> dict[str, Any]:
    """The "gmail" part of GET /sync/status, from the database only."""
    name, rec = state(client)
    pending = name == CONNECTED and rec is not None and _waiting(client, rec)
    return {"state": name, "since": _since(rec), "first_sync_pending": pending}


def shown_job(job: Job | None, info: dict[str, Any]) -> dict[str, Any] | None:
    """The job as GET /sync/status shows it (`info` is sync_info): without Gmail, a failure from before the disconnect
    shows nowhere."""
    if job is None:
        return None
    out = job.public()
    if info["state"] != CONNECTED:
        out.update(error=None, warning=None)
    return out


def refused_sync(client) -> dict[str, Any]:
    """The answer to POST /sync without Gmail: a job that is already over and holds nothing. It is not kept, and there is
    no error to record."""
    job = Job()
    job.running, job.finished_at = False, job.started_at
    return {"started": False, "job": job.public(), "message": NOT_CONNECTED_MESSAGE, "gmail": sync_info(client)}


def connect(client, email: str, token_row: dict[str, Any], *, sync_key: str | None = None) -> None:
    """Store a new connection. A reminder pause that is still running carries on until this connection's first sync.
    A sync error from before goes: one recorded while a disconnect was under way must not come back with this one.
    `sync_key` is for the demo, where one user id stands for every visitor."""
    with _changing.get(sync_key or client.user_id):
        old = record(client)
        rec = {"id": secrets.token_hex(8), "email": email, "connected_at": datetime.now(timezone.utc).isoformat()}
        if paused := _paused_on(client, old):
            rec["paused_on"] = paused
        state_repo.set_states(client, {state_repo.TOKEN_KEY: token_row, KEY: rec, state_repo.KEY_LAST_ERROR: {}})


def disconnect(
    client, signed_in: str, *, withdraw: Callable[[dict[str, Any]], bool], sync_key: str | None = None
) -> bool:
    """Forget the token, stop the running sync, then withdraw the permission: `withdraw(token row)` says whether Google
    confirmed it. In this order nothing is left to use even if Google cannot be reached. A second call finds it done.
    True when Google confirmed it in this call."""
    key = sync_key or client.user_id
    with _changing.get(key):
        name, old = state(client)
        if name != CONNECTED:
            return False
        token_row = state_repo.get_state(client, state_repo.TOKEN_KEY)
        rec = {
            **(old or {"id": secrets.token_hex(8)}),
            "email": (old or {}).get("email") or signed_in,
            "disconnected_at": datetime.now(timezone.utc).isoformat(),
            "paused_on": _paused_on(client, old) or today_local().isoformat(),
            "withdrawn": False,
        }
        state_repo.set_states(client, {state_repo.TOKEN_KEY: {}, KEY: rec, state_repo.KEY_LAST_ERROR: {}})
        sync_gate.stop(key)
        confirmed = bool(token_row) and withdraw(token_row)
        if confirmed:
            try:
                state_repo.set_state(client, KEY, {**rec, "withdrawn": True})
            except Exception as e:  # noqa: BLE001 - disconnected all the same; only the type and location are logged
                logs.failure("noting that Google confirmed the withdrawal", e)
        return confirmed


def withdraw_at_google(token_row: dict[str, Any], s: Settings) -> bool:
    """Withdraw the stored permission. A token that cannot be opened leaves nothing to withdraw it with."""
    try:
        token = crypto.open_token(token_row, s)
    except (crypto.DecryptError, KeyError, TypeError, ValueError):
        return False
    return oauth.revoke(token)
