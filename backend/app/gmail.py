"""Gmail access using the stored (encrypted) refresh token. Read-only scope. Whether it is connected: gmail_link.py."""
import base64
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import unescape
from typing import Any

from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from . import crypto, gmail_link, state_repo
from .config import Settings
from .oauth import GMAIL_SCOPE
from .demo.guard import forbid_in_demo

TOKEN_URI = "https://oauth2.googleapis.com/token"


class RateLimited(Exception):
    """Gmail kept refusing with rate-limit errors; the sync stops cleanly and resumes next time."""


class ReconnectRequired(Exception):
    """Refresh token missing, revoked or expired (Testing-mode tokens expire after ~7 days)."""


class NotConnected(ReconnectRequired):
    """Disconnected on purpose, or never connected: nothing is wrong."""


def load_refresh_token(client, s: Settings) -> str | None:
    stored = state_repo.get_state(client, state_repo.TOKEN_KEY)
    if not stored:
        return None
    return crypto.open_token(stored, s)


def get_credentials(client, s: Settings) -> Credentials:
    """Return fresh credentials, or raise ReconnectRequired (NotConnected when there is nothing to reconnect)."""
    forbid_in_demo("Gmail")
    rec = gmail_link.record(client)
    if gmail_link.off(rec):
        raise NotConnected(gmail_link.NOT_CONNECTED_MESSAGE)
    try:
        token = load_refresh_token(client, s)
    except crypto.DecryptError as e:
        raise ReconnectRequired(str(e)) from e
    if not token:
        if rec is None:
            raise NotConnected(gmail_link.NOT_CONNECTED_MESSAGE)
        raise ReconnectRequired("The stored Gmail token is missing")
    creds = Credentials(
        token=None,
        refresh_token=token,
        token_uri=TOKEN_URI,
        client_id=s.google_client_id,
        client_secret=s.google_client_secret,
        scopes=[GMAIL_SCOPE],
    )
    try:
        creds.refresh(GoogleRequest())
    except RefreshError as e:  # invalid_grant: revoked, expired or password changed
        raise ReconnectRequired("Google rejected the stored token (invalid_grant)") from e
    return creds


def gmail_service(creds: Credentials):
    forbid_in_demo("Gmail")
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def status(client, s: Settings, signed_in: str = "") -> dict[str, Any]:
    """GET /gmail/status. Google is not called when Gmail is not connected."""
    rec = gmail_link.record(client)
    base = gmail_link.status_fields(client, rec, signed_in)
    try:
        creds = get_credentials(client, s)
        profile = gmail_service(creds).users().getProfile(userId="me").execute()
    except NotConnected:
        name = gmail_link.DISCONNECTED if gmail_link.off(rec) else gmail_link.NOT_CONNECTED
        return {**base, "state": name, "connected": False, "reconnect_required": False}
    except ReconnectRequired as e:
        return {**base, "state": "reconnect", "connected": False, "reconnect_required": True, "reason": str(e)}
    except (HttpError, TransportError) as e:
        return {**base, "state": "unreachable", "connected": False, "reconnect_required": False,
                "reason": f"Gmail unreachable: {type(e).__name__}"}
    return {
        **base,
        "state": gmail_link.CONNECTED,
        "connected": True,
        "reconnect_required": False,
        "email": profile.get("emailAddress"),
        "messages_total": profile.get("messagesTotal"),
        "threads_total": profile.get("threadsTotal"),
    }


# ---- reading mail --------------------------------------------------------------------------------------------

_BATCH = 20  # messages.get costs 5 quota units; Gmail also limits units per user per minute
_RATE_ROUNDS = 5
_RATE_REASONS = ("ratelimitexceeded", "userratelimitexceeded", "quotaexceeded")


@dataclass
class MailRef:
    id: str
    thread_id: str


@dataclass
class MailMeta:
    id: str
    thread_id: str
    from_header: str
    subject: str
    received_at: datetime  # UTC (for sent mail: when it was sent)
    labels: list[str]
    to_header: str = ""  # To + Cc (recipients), used for sent mail
    auth_results: str = ""  # Gmail's own (topmost) Authentication-Results header: was the sender verified? (trust.py)
    snippet: str = ""  # Gmail's preview line; comes with every metadata and full response

    @property
    def is_sent(self) -> bool:
        return "SENT" in self.labels

    @property
    def is_unsent(self) -> bool:
        """Drafts and scheduled-but-not-yet-sent mail: not mail that happened."""
        return "DRAFT" in self.labels or "SCHEDULED" in self.labels


@dataclass
class MailBody:
    text: str | None
    html: str | None
    attachments: list[str] = field(default_factory=list)  # file names only, never content


def _is_rate_limit(e: HttpError) -> bool:
    code = getattr(e.resp, "status", 0)
    if code == 429:
        return True
    text = (str(e) + (e.content or b"").decode("utf-8", "ignore")).lower()
    return code == 403 and any(r in text for r in _RATE_REASONS)


def _retry(fn, attempts: int = 6):
    """Rate limits (429, or 403 rateLimitExceeded) and 5xx are transient: back off and retry."""
    for i in range(attempts):
        try:
            return fn()
        except HttpError as e:
            transient = _is_rate_limit(e) or getattr(e.resp, "status", 0) in (500, 502, 503, 504)
            if not transient or i == attempts - 1:
                raise
            time.sleep(min(2 ** (i + 1), 30))


def _header(msg: dict[str, Any], name: str) -> str:
    for h in msg.get("payload", {}).get("headers", []):
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return ""


def _meta(msg: dict[str, Any]) -> MailMeta:
    ms = int(msg.get("internalDate", "0"))
    return MailMeta(
        id=msg["id"],
        thread_id=msg["threadId"],
        from_header=_header(msg, "From"),
        subject=_header(msg, "Subject")[:1000],
        received_at=datetime.fromtimestamp(ms / 1000, tz=timezone.utc),
        labels=msg.get("labelIds", []),
        to_header=", ".join(h for h in (_header(msg, "To"), _header(msg, "Cc")) if h),
        auth_results=_header(msg, "Authentication-Results"),  # the first one listed is the one Gmail added
        snippet=unescape(msg.get("snippet") or ""),
    )


def _attachments(part: dict[str, Any], out: list[str]) -> None:
    if part.get("filename"):
        out.append(part["filename"])
    for p in part.get("parts", []) or []:
        _attachments(p, out)


def _shown(part: dict[str, Any], within: str) -> bool:
    """Whether a part is what the mail says, not a file. Without a file name it is, unless it is marked as attached."""
    how = next((h.get("value", "") for h in part.get("headers") or [] if h.get("name", "").lower() == "content-disposition"), "")
    how = how.strip().lower()
    named = part.get("filename") and within not in ("multipart/alternative", "multipart/related") and not how.startswith("inline")
    return not how.startswith("attachment") and not named


def _walk(part: dict[str, Any], out: dict[str, str], named: dict[str, str], within: str = "") -> None:
    """The texts of a mail in `out`; one that has a file name in `named`. An attached file or mail is never opened."""
    mime = part.get("mimeType", "")
    if not _shown(part, within) or (within and mime == "message/rfc822"):
        return
    data, found = part.get("body", {}).get("data"), named if part.get("filename") else out
    if data and mime in ("text/plain", "text/html") and mime not in found:
        found[mime] = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")
    for p in part.get("parts", []) or []:
        _walk(p, out, named, mime or "?")


def message_body(msg: dict[str, Any]) -> MailBody:
    """Text, HTML and attachment names of one full-format message. Some programs give the text itself a file name: that
    one counts only if it is to be shown with the mail, and when there is no other."""
    found: dict[str, str] = {}
    named: dict[str, str] = {}
    _walk(msg.get("payload", {}), found, named)
    found = found or named
    files: list[str] = []
    _attachments(msg.get("payload", {}), files)
    return MailBody(text=found.get("text/plain"), html=found.get("text/html"), attachments=files)


class GmailSource:
    """Thin wrapper over the Gmail API; the sync talks to this interface so tests can substitute a fake."""

    def __init__(self, service):
        self.svc = service

    def profile_history_id(self) -> str | None:
        return _retry(lambda: self.svc.users().getProfile(userId="me").execute()).get("historyId")

    def list_refs(self, query: str) -> list[MailRef]:
        refs: list[MailRef] = []
        token = None
        while True:
            res = _retry(
                lambda: self.svc.users().messages().list(userId="me", q=query, maxResults=500, pageToken=token).execute()
            )
            refs += [MailRef(m["id"], m["threadId"]) for m in res.get("messages", [])]
            token = res.get("nextPageToken")
            if not token:
                return refs

    def _batch_get(self, ids: list[str], **params) -> dict[str, dict[str, Any]]:
        """messages.get for many IDs via batched HTTP. Only the IDs that hit a rate limit are retried.
        Messages that vanished (404) are skipped."""
        out: dict[str, dict[str, Any]] = {}
        pending = list(ids)
        rounds = 0
        while pending:
            retry_ids: list[str] = []
            for i in range(0, len(pending), _BATCH):
                chunk = pending[i : i + _BATCH]

                def cb(rid, resp, exc):
                    if exc is None:
                        out[resp["id"]] = resp
                    elif isinstance(exc, HttpError) and (
                        _is_rate_limit(exc) or getattr(exc.resp, "status", 0) in (500, 502, 503, 504)
                    ):
                        retry_ids.append(rid)
                    elif isinstance(exc, HttpError) and getattr(exc.resp, "status", 0) == 404:
                        pass
                    else:
                        raise exc

                batch = self.svc.new_batch_http_request(callback=cb)
                for mid in chunk:
                    batch.add(self.svc.users().messages().get(userId="me", id=mid, **params), request_id=mid)
                _retry(batch.execute)
            rounds += 1
            if retry_ids and rounds >= _RATE_ROUNDS:
                raise RateLimited(f"Gmail rate limit persisted for {len(retry_ids)} messages")
            if retry_ids:
                time.sleep(min(10 * 2 ** (rounds - 1), 60))  # 10s, 20s, 40s, 60s
            pending = retry_ids
        return out

    def metadata(self, ids: list[str]) -> dict[str, MailMeta]:
        """From / Subject / date / labels for many messages."""
        raw = self._batch_get(ids, format="metadata", metadataHeaders=["From", "Subject", "To", "Cc", "Authentication-Results"])
        return {i: _meta(m) for i, m in raw.items()}

    def fetch_raw(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        """Full messages as Gmail returns them (the mail export keeps headers that MailMeta does not)."""
        return self._batch_get(ids, format="full")

    def fetch_full(self, ids: list[str]) -> dict[str, tuple[MailMeta, MailBody]]:
        """Headers + body for many messages."""
        return {i: (_meta(msg), message_body(msg)) for i, msg in self.fetch_raw(ids).items()}
