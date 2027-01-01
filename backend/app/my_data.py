"""Everything the app holds about one person, as a zip to keep: what they see in the app, in files other programs read.

Never in it: the Gmail permission, the Gemini key, the permission to send invitations and the notes about them, and numbers that only mean something inside the database.
"""
import csv
import io
import json
import zipfile
from typing import Any

from . import emails_repo, gmail_link, own_key, state_repo, welcome
from .applications_repo import fetch_all_applications
from .people import Person

_APPLICATION = ("app_code", "company", "role", "status", "date_applied", "last_update_date", "location", "platform", "job_ref",
                "contact", "latest_reply_summary", "notes", "interview_at", "follow_up_count", "last_follow_up_date",
                "status_locked", "updated_by", "created_at", "updated_at")
_HISTORY = ("created_at", "app_code", "actor", "action", "changes")
_MAIL = ("gmail_message_id", "gmail_thread_id", "app_code", "direction", "from_address", "subject", "received_at",
         "classification", "confidence", "summary", "summary_source", "needs_review")
_QUESTION = ("created_at", "type", "status", "resolved_at", "reason", "app_code", "gmail_message_id", "payload")
_CALL = ("called_at", "model", "purpose", "success", "tokens_in", "tokens_out")
_FORMULA = ("=", "+", "-", "@", "\t", "\r")  # what a spreadsheet would run instead of show

README = """Your data from ApplTrack

applications.csv    your applications, for a spreadsheet
applications.json   the same with every field
history.json        what changed on them, when, and whether you or the app did it
mails.json          every mail the app keeps something of: sender, subject, date, a short summary. Never the full text.
                    Of sent mail that has nothing to do with an application: only your name and address, when, and whether it
                    was forwarded.
questions.json      what the app asked you in Needs review, open and answered
settings.json       your account, your Gmail connection, and how often Gemini was used for you

Not in here: the stored Gmail permission and a Gemini key, if you gave one. Both are secrets, and both stay encrypted.
Also not in here, for the person who runs the app: the permission to send the invitation e-mails, a secret as well, and the
notes about which of those e-mails were sent.
Also not in here: the number Google gives your account, the records of your sign-ins, the list of what happened while you
were away, the weekly sentence, and which notifications you have read.
In the CSV file, a cell that starts with = + - or @ has an apostrophe in front, so that no spreadsheet runs it.
"""


def _only(rows: list[dict[str, Any]], columns: tuple[str, ...]) -> list[dict[str, Any]]:
    return [{c: r.get(c) for c in columns} for r in rows]


def _cell(value: Any) -> Any:
    return "'" + value if isinstance(value, str) and value.startswith(_FORMULA) else value


def _csv(rows: list[dict[str, Any]], columns: tuple[str, ...]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(columns)
    writer.writerows([_cell(r.get(c)) for c in columns] for r in rows)
    return "\ufeff" + out.getvalue()  # Excel reads other letters than a-z only with this mark


def _settings(client, person: Person, listed: dict[str, Any]) -> dict[str, Any]:
    state, connection = gmail_link.state(client)
    synced = state_repo.get_state(client, "last_sync_at") or {}
    return {
        "account": {"email": person.email, "name": person.name, "picture": person.picture, "time_zone": person.time_zone,
                    **{k: listed.get(k) for k in ("role", "status", "invited_at", "joined_at", "last_sign_in_at")}},
        "gmail": {"state": state, **{k: (connection or {}).get(k) for k in ("email", "connected_at", "disconnected_at")},
                  "last_sync_at": synced.get("at")},
        "first_import": welcome.import_of(client),
        "gemini_key_saved": bool(state_repo.get_state(client, own_key.KEY)),
        "gemini_calls": _only(emails_repo.all_rows(client, "ai_usage", "id"), _CALL),
    }


def archive(client, person: Person, listed: dict[str, Any]) -> bytes:
    """`client` is this person's, so every row read here is theirs."""
    applications = sorted(fetch_all_applications(client), key=lambda a: a["app_code"])
    mails = sorted(emails_repo.all_rows(client, "emails", "gmail_message_id"), key=lambda m: str(m.get("received_at") or ""))
    files: dict[str, Any] = {
        "applications.json": _only(applications, (*_APPLICATION, "gmail_thread_ids")),
        "history.json": _only(emails_repo.all_rows(client, "activity_log", "id"), _HISTORY),
        "mails.json": _only(mails, _MAIL),
        "questions.json": _only(emails_repo.all_rows(client, "review_items", "id"), _QUESTION),
        "settings.json": _settings(client, person, listed),
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", README)
        z.writestr("applications.csv", _csv(applications, _APPLICATION))
        for name, content in files.items():
            z.writestr(name, json.dumps(content, ensure_ascii=False, indent=1, default=str))
    return out.getvalue()
