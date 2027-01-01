"""A person and everything about them goes: by their own wish, or removed by the owner. Never the owner.

In this order, so that nothing can be written or let in behind it:
1. nobody gets in as them any more: status blocked, every session ended;
2. Gmail is disconnected: the stored permission is forgotten, a running sync stopped, the permission withdrawn at Google;
3. every row of theirs goes in one database transaction (delete_person in the step 3 migration), all or none;
4. the owner's note about their invitation e-mail goes, and the sending address if it is their Google account (forgotten,
   then withdrawn at Google), and what this process still remembers of them.
If the database fails, nothing is deleted. They stay signed out, may sign in as before, and can try again.
"""
from . import ai, gmail_link, invitations, invite_sender, logs, people, sync_gate
from .config import get_settings
from .db import user_db
from .sync_job import JOBS


class NotDeleted(Exception):
    """The rows are all still there."""


def _withdraw(person: people.Person) -> bool | None:
    """True: Google confirmed that the permission is gone. False: it may still be there. None: there is none."""
    client, s = user_db(person), get_settings()
    state, connection = gmail_link.state(client)
    if state == gmail_link.NOT_CONNECTED:
        return None
    if state == gmail_link.DISCONNECTED:
        return None if (connection or {}).get("withdrawn") else False
    return gmail_link.disconnect(client, person.email, withdraw=lambda row: gmail_link.withdraw_at_google(row, s))


def delete(person: people.Person) -> bool | None:
    """Delete this person. Returns what became of the Gmail permission, as in _withdraw; also False when the permission to
    send the invitations from their account may still be there."""
    with people.changing(person.id):
        try:
            now = people.get(person.id)  # as they are now: the owner may have blocked them a moment ago
        except Exception as e:  # noqa: BLE001 - only the type and location are logged
            logs.failure("deleting a person", e)
            raise NotDeleted from e
        return _delete(now) if now else None


def _delete(person: people.Person) -> bool | None:
    try:
        people.shut_out(person.id)
        sync_gate.stop(person.id)  # also one that is waiting its turn, or has no Gmail to disconnect
        withdrawn = _withdraw(person)
        people.delete_rows(person.id)
    except Exception as e:  # noqa: BLE001 - only the type and location are logged
        logs.failure("deleting a person", e)
        try:
            people.let_back(person.id, person.status)
        except Exception as again:  # noqa: BLE001 - they stay blocked: the owner can unblock them
            logs.failure("letting a person back in", again)
        raise NotDeleted from e
    invitations.forget(person.id)
    sending_withdrawn = invite_sender.forget_account(person, get_settings())
    JOBS.forget(person.id)
    ai.forget(person.id)
    return False if sending_withdrawn is False else withdrawn
