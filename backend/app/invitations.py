"""The invitation e-mail: what it says, how often it may be sent, and what became of it.

One row of the owner's sync_state, `invite_mail`: {"people": {<person id>: NOTE}, "test": NOTE, "recent": [<time>, ...]}, with
NOTE = {"state": sent | not_sent | unclear, "at", "reason"}. `recent` holds the e-mails of the last 24 hours that were sent or
may have been. A note never holds an address.

Nobody gets two e-mails: a try is written down as "unclear" before Google hears of it, and if that fails nothing is sent.
After it the real result takes its place. Nothing is ever repeated without a click.
"""
import email
import hashlib
import secrets
import threading
from datetime import datetime, timedelta, timezone
from email import policy
from email.message import EmailMessage
from html import escape
from typing import Any

from . import invite_sender, logs, people, state_repo
from .config import Settings, get_settings
from .db import user_db
from .invite_sender import NOT_SENT, UNCLEAR

KEY = "invite_mail"
EVERY = timedelta(minutes=10)  # one e-mail to the same person in this time
DAY, PER_DAY = timedelta(hours=24), 50
LIMIT, TOO_SOON, ADDRESS = "limit", "too_soon", "address"  # reasons why nothing was sent, besides the sender's own
MESSAGES = {
    TOO_SOON: "An e-mail went to this address less than 10 minutes ago. Wait a little, then send it again.",
    LIMIT: f"{PER_DAY} invitation e-mails went out in the last 24 hours, which is the limit. Try again later.",
}

FROM_NAME = "Sreehari Suresh (ApplTrack)"
SUBJECT = "Sreehari invited you to ApplTrack"

_notes = threading.Lock()  # one change of the row at a time; never held while Google is asked
_salt = secrets.token_bytes(16)
# When an address last got an e-mail, under a hash that means nothing outside this process. So that somebody removed and
# added again gets no second one at once, without anything being stored of a person who is gone.
_last: dict[bytes, datetime] = {}


# ---- what it says ------------------------------------------------------------------------------------------------

_INTRO = ("You're invited to use ApplTrack, a job application dashboard by Sreehari Suresh. It keeps all your job applications "
          "in one place and can find employers' replies in your Gmail.")
_ACCOUNT = "Sign in with this Google account:"
_WARNING = ("Connecting Gmail is optional, and the app can only read it. Google will show a warning because this is a small "
            "private app. The app explains what to do.")
_IGNORE = "Not expecting this? You can ignore this e-mail."


def text(link: str, address: str = "{address}") -> str:
    """The plain text. Without an address it is the text the owner can copy, with a place for one."""
    return "\n\n".join(("Hi,", _INTRO, f"Open ApplTrack: {link}", f"{_ACCOUNT} {address}", _WARNING, _IGNORE)) + "\n"


# Mail programs drop much of a page's CSS, so every element carries its own. The <style> only adds a dark version for the
# programs that read it; the others show the light one, or turn its colours round themselves.
_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{subject}</title>
<style>
@media (prefers-color-scheme: dark) {{
  .page {{ background-color: #111118 !important; }}
  .card {{ background-color: #1c1c26 !important; border-color: #34343f !important; }}
  .strong {{ color: #f4f4f6 !important; }}
  .text {{ color: #d6d6de !important; }}
  .small {{ color: #a3a3b0 !important; }}
  .brand {{ color: #a5b4fc !important; }}
  .box {{ background-color: #272733 !important; }}
}}
</style>
</head>
<body class="page" style="margin:0;padding:0;background-color:#f4f4f7;">
<table role="presentation" class="page" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#f4f4f7" style="background-color:#f4f4f7;">
<tr><td align="center" style="padding:24px 12px;">
<table role="presentation" class="card" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#ffffff" style="max-width:560px;background-color:#ffffff;border:1px solid #e3e3ea;border-radius:12px;">
<tr><td align="left" style="padding:28px 24px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:16px;line-height:24px;">
<p class="brand" style="margin:0 0 20px;font-size:20px;line-height:28px;font-weight:700;color:#4f46e5;">ApplTrack</p>
<p class="text" style="margin:0 0 16px;color:#33333d;">Hi,</p>
<p class="text" style="margin:0 0 24px;color:#33333d;">{intro}</p>
<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 12px;">
<tr><td align="center" bgcolor="#4f46e5" style="background-color:#4f46e5;border-radius:8px;"><a href="{link}" style="display:inline-block;padding:12px 24px;font-size:16px;line-height:24px;font-weight:600;color:#ffffff;text-decoration:none;">Open ApplTrack</a></td></tr>
</table>
<p class="small" style="margin:0 0 24px;font-size:14px;line-height:20px;color:#5c5c69;word-break:break-word;"><a href="{link}" class="brand" style="color:#4f46e5;text-decoration:underline;">{link}</a></p>
<table role="presentation" class="box" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#f1f1f8" style="margin:0 0 24px;background-color:#f1f1f8;border-radius:8px;">
<tr><td class="text" style="padding:12px 16px;font-size:16px;line-height:24px;color:#33333d;">{account}<br><strong class="strong" style="color:#16161d;word-break:break-word;overflow-wrap:anywhere;">{address}</strong></td></tr>
</table>
<p class="text" style="margin:0 0 24px;color:#33333d;">{warning}</p>
<p class="small" style="margin:0;font-size:13px;line-height:20px;color:#5c5c69;">{ignore}</p>
</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""


def html(link: str, address: str, subject: str = SUBJECT) -> str:
    return _HTML.format(**{name: escape(value, quote=True) for name, value in (
        ("subject", subject), ("intro", _INTRO), ("link", link), ("account", _ACCOUNT), ("address", address),
        ("warning", _WARNING), ("ignore", _IGNORE))})


class Unwritable(ValueError):
    """This address cannot stand in a header without some mail program reading another one."""


_ON_ONE_LINE = policy.SMTP.clone(max_line_length=998)  # a long address is never cut or encoded


def message(sender: str, address: str, link: str, *, test: bool = False) -> bytes:
    """The finished e-mail. It is read back before it is used: one To, and exactly this address."""
    if "=?" in address:  # the start of an encoded word, which programs decode into something else
        raise Unwritable
    subject = f"Test: {SUBJECT}" if test else SUBJECT
    msg = EmailMessage()
    msg["From"] = f'"{FROM_NAME}" <{sender}>'
    msg["To"] = address
    msg["Subject"] = subject
    msg.set_content(text(link, address), cte="quoted-printable")
    msg.add_alternative(html(link, address, subject), subtype="html", cte="quoted-printable")
    raw = msg.as_bytes(policy=_ON_ONE_LINE)
    to = email.message_from_bytes(raw, policy=policy.default).get_all("To")
    if len(to) != 1 or [a.addr_spec for a in to[0].addresses] != [address] or email.message_from_bytes(raw).get_all("To") != [address]:
        raise Unwritable
    return raw


# ---- the notes and the limits ------------------------------------------------------------------------------------


def _read(client) -> dict[str, Any]:
    return state_repo.get_state(client, KEY) or {}


def _written(notes: dict[str, Any], person_id: str | None, note: dict[str, Any], recent: list[str]) -> dict[str, Any]:
    """The row with this note in it. `person_id` None: the test e-mail."""
    if person_id is None:
        return {**notes, "test": note, "recent": recent}
    return {**notes, "people": {**notes.get("people", {}), person_id: note}, "recent": recent}


def _mark(address: str) -> bytes:
    return hashlib.sha256(_salt + people.email_key(address).encode()).digest()


def _note(state: str, at: datetime, reason: str | None = None) -> dict[str, Any]:
    return {"state": state, "at": at.isoformat(), "reason": reason}


class OverLimit(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _begin(client, person_id: str | None, address: str) -> datetime:
    """Count this e-mail and write it down as "unclear", or raise OverLimit."""
    now = datetime.now(timezone.utc)
    with _notes:
        notes = _read(client)
        before = (notes.get("test") if person_id is None else notes.get("people", {}).get(person_id)) or {}
        for mark in [m for m, at in _last.items() if now - at >= EVERY]:
            del _last[mark]
        counted = before.get("state") not in (None, NOT_SENT)
        if _mark(address) in _last or (counted and now - datetime.fromisoformat(before["at"]) < EVERY):
            raise OverLimit(TOO_SOON)
        recent = [at for at in notes.get("recent", []) if now - datetime.fromisoformat(at) < DAY]
        if len(recent) >= PER_DAY:
            raise OverLimit(LIMIT)
        state_repo.set_state(client, KEY, _written(notes, person_id, _note(UNCLEAR, now), [*recent, now.isoformat()]))
        _last[_mark(address)] = now
    return now


def _finish(client, person_id: str | None, address: str, began: datetime, note: dict[str, Any]) -> None:
    """The real result in place of "unclear". What was not sent does not count."""
    with _notes:
        if note["state"] == NOT_SENT:
            _last.pop(_mark(address), None)
        notes = _read(client)
        recent = list(notes.get("recent", []))
        if note["state"] == NOT_SENT and began.isoformat() in recent:
            recent.remove(began.isoformat())
        state_repo.set_state(client, KEY, _written(notes, person_id, note, recent))


def _send(owner: people.Person, sender: dict[str, Any], person_id: str | None, address: str, s: Settings) -> dict[str, Any]:
    """One e-mail, or none. Returns the note about it; raises OverLimit and nothing else."""
    client = user_db(owner)
    try:
        began = _begin(client, person_id, address)
    except OverLimit:
        raise
    except Exception as e:  # noqa: BLE001 - not written down, so not sent; only the type and location are logged
        logs.failure("noting an invitation e-mail", e)
        return _note(NOT_SENT, datetime.now(timezone.utc))
    try:
        raw = message(sender["email"], address, s.frontend_url, test=person_id is None)
    except Exception as e:  # noqa: BLE001 - as above
        logs.failure("writing an invitation e-mail", e)
        result = NOT_SENT, ADDRESS
    else:
        result = invite_sender.send(owner, sender, raw, s)
    note = _note(result[0], began, result[1])
    try:
        _finish(client, person_id, address, began, note)
    except Exception as e:  # noqa: BLE001 - it stays "unclear", which counts as sent
        logs.failure("noting what became of an invitation e-mail", e)
    return note


def forget(person_id: str) -> None:
    """Somebody is gone, and so is the note about their e-mail. Whatever fails here, they stay deleted."""
    try:
        owner = people.owner()
        if owner is None:
            return
        client = user_db(owner)
        with _notes:
            notes = _read(client)
            if person_id in notes.get("people", {}):
                left = {k: v for k, v in notes["people"].items() if k != person_id}
                state_repo.change_state(client, KEY, {**notes, "people": left})
    except Exception as e:  # noqa: BLE001 - only the type and location are logged
        logs.failure("deleting the note about an invitation e-mail", e)


# ---- what the owner does -----------------------------------------------------------------------------------------


def shown(owner: people.Person, entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Entries of the list with what is known of each person's e-mail, and whether the invitations go out from their
    account."""
    notes = _read(user_db(owner)).get("people", {})
    sender = invite_sender.record(owner)
    senders = people.with_account(sender["email"], sender.get("google_id")) if sender else set()
    return [{**p, "invitation": notes.get(p["id"]), "sends_invitations": p["id"] in senders} for p in entries]


def shown_after(owner: people.Person, entry: dict[str, Any], note: dict[str, Any] | None = None) -> dict[str, Any]:
    """The same for one person after a change, which a failure here must not turn into an error."""
    try:
        entry = shown(owner, [entry])[0]
    except Exception as e:  # noqa: BLE001 - only the type and location are logged
        logs.failure("reading the notes about invitation e-mails", e)
        entry = {**entry, "invitation": None, "sends_invitations": False}
    return {**entry, "invitation": note} if note else entry


def after_adding(owner: people.Person, entry: dict[str, Any]) -> dict[str, Any]:
    """The person is on the list and stays there whatever happens here."""
    note = None
    try:
        with people.changing(entry["id"]):
            if sender := invite_sender.record(owner):
                entry = people.to_invite(entry["id"])  # as they are now
                try:
                    note = _send(owner, sender, entry["id"], entry["email"], get_settings())
                except OverLimit as e:
                    note = _note(NOT_SENT, datetime.now(timezone.utc), e.reason)
                    _not_tried(owner, entry["id"], note)
    except people.Refused:  # signed in, blocked or removed in this very moment
        pass
    except Exception as e:  # noqa: BLE001 - only the type and location are logged
        logs.failure("sending an invitation e-mail after adding a person", e)
    return shown_after(owner, entry, note)


def _not_tried(owner: people.Person, person_id: str, note: dict[str, Any]) -> None:
    """A new person over a limit: the list has to say that there was no e-mail."""
    client = user_db(owner)
    with _notes:
        notes = _read(client)
        state_repo.set_state(client, KEY, _written(notes, person_id, note, notes.get("recent", [])))


def _sender(owner: people.Person) -> dict[str, Any]:
    if sender := invite_sender.record(owner):
        return sender
    raise people.Refused(409, "No sending address is connected.")


def send_again(owner: people.Person, person_id: str) -> dict[str, Any]:
    with people.changing(person_id):
        entry = people.to_invite(person_id)
        try:
            note = _send(owner, _sender(owner), entry["id"], entry["email"], get_settings())
        except OverLimit as e:
            raise people.Refused(429, MESSAGES[e.reason]) from e
    return shown_after(owner, entry, note)


def send_test(owner: people.Person) -> dict[str, Any]:
    """The real invitation, to the address the owner signs in with."""
    try:
        return _send(owner, _sender(owner), None, owner.email, get_settings())
    except OverLimit as e:
        raise people.Refused(429, MESSAGES[e.reason]) from e
