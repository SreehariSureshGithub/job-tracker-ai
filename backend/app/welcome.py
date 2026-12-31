"""The first steps of a person who was invited: what the app does, Gmail, the first import, what was found.

`users.welcomed_at` says that they are over. Until then sync_state `welcome` keeps the step, so that a closed tab comes
back to it. The owner never sees them.

The first import is a day to read mail from: sync_state `first_import`, {"id", "since", "chosen_at", "finished_at"}. It
is open until a sync has run to its end, however many it takes: each one looks at everything since that day and skips
the mail that is stored already.
"""
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any

from . import gmail_link, people, state_repo, zone
from .logic import today_local

KEY, IMPORT_KEY = "welcome", "first_import"
STEPS = ("about", "gmail", "import", "done")
OLD_STEPS = {"key": "done"}  # there was a step for the key: rows and open tabs from then still name it
FINISHED = "finished"
DAYS = (30, 60, 90)
DEFAULT_DAYS = 90
MAX_DAYS = 365


class BadDate(ValueError):
    pass


def shown_to(person: people.Person) -> bool:
    return not person.is_owner and person.role != people.OWNER and person.welcomed_at is None


# ---- the import ------------------------------------------------------------------------------------------------


def _public(rec: dict[str, Any] | None) -> dict[str, Any] | None:
    return {k: rec.get(k) for k in ("since", "chosen_at", "finished_at")} if rec else None


def stored_import(client) -> dict[str, Any] | None:
    return state_repo.get_state(client, IMPORT_KEY)


def import_of(client) -> dict[str, Any] | None:
    return _public(stored_import(client))


def chosen_day(days: int | None, since: date | None) -> date:
    today = today_local()
    if (days is None) == (since is None):
        raise BadDate("Choose a number of days or a date.")
    if days is not None:
        if days not in DAYS:
            raise BadDate("Choose 30, 60 or 90 days, or a date.")
        return today - timedelta(days=days)
    if since > today:
        raise BadDate("Choose a date that is not in the future.")
    if since < today - timedelta(days=MAX_DAYS):
        raise BadDate(f"Choose a date in the last {MAX_DAYS} days.")
    return since


def open_import(client, since: date) -> dict[str, Any]:
    rec = {"id": secrets.token_hex(8), "since": since.isoformat(), "chosen_at": datetime.now(timezone.utc).isoformat(),
           "finished_at": None}
    state_repo.set_state(client, IMPORT_KEY, rec)
    return _public(rec)


def put_back(client, rec: dict[str, Any] | None) -> None:
    """The import as it was before one that could not start."""
    if rec:
        state_repo.set_state(client, IMPORT_KEY, rec)
    else:
        state_repo.delete_state(client, IMPORT_KEY)


def waiting_import(rec: dict[str, Any] | None) -> datetime | None:
    """The moment an import that is still open starts from: midnight of its day, where the person is."""
    if not rec or rec.get("finished_at"):
        return None
    return datetime.fromisoformat(rec["since"]).replace(tzinfo=zone.current()).astimezone(timezone.utc)


# ---- the steps -------------------------------------------------------------------------------------------------


def _count(client, table: str, **only: str) -> int:
    query = client.table(table).select("user_id", count="exact")
    for column, value in only.items():
        query = query.eq(column, value)
    return int(query.limit(1).execute().count or 0)


def _job_mails(client) -> int:
    """Received mail about jobs: not what turned out to be something else, and not sent mail, most of which is private."""
    return _count(client, "emails", direction="in") - _count(client, "emails", direction="in", classification="Irrelevant")


def view(client, person: people.Person) -> dict[str, Any]:
    shown, today = shown_to(person), today_local()
    kept = (state_repo.get_state(client, KEY) or {}).get("step") if shown else None
    kept = OLD_STEPS.get(kept, kept)
    state, rec = gmail_link.state(client)
    return {
        "show": shown,
        "step": kept if kept in STEPS else STEPS[0],
        "gmail": {"state": state, "expected_email": (rec or {}).get("email") or person.email},
        "import": import_of(client) if not person.is_owner else None,
        "import_limits": {"earliest": (today - timedelta(days=MAX_DAYS)).isoformat(), "today": today.isoformat(),
                          "default_days": DEFAULT_DAYS},
        "found": {"applications": _count(client, "applications"), "mails": _job_mails(client),
                  "questions": _count(client, "review_items", status="open")},
    }


def go_to(client, person: people.Person, step: str) -> people.Person:
    """Keep the step, or end the steps for good. Nothing changes for somebody they are not shown to."""
    if not shown_to(person):
        return person
    if step != FINISHED:
        state_repo.set_state(client, KEY, {"step": OLD_STEPS.get(step, step)})
        return person
    people.set_welcomed(person.id)
    state_repo.delete_state(client, KEY)
    return people.get(person.id) or person
