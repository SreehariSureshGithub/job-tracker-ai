"""A person's own Gemini key: agreed to, tried once, kept encrypted, used for that person only.

One row of sync_state, `gemini_key`: {"id", "ciphertext", "last4", "state", "added_at", "agreed", "billing"}. The encryption
is bound to the person (crypto.seal_key), so a row copied into somebody else's cannot be opened there. No answer, log line,
usage row, download or backup of ours holds the key (a backup made by Supabase holds the row, encrypted); `last4` is what the person sees of it.

The stored key is read again before every single call (OwnKeyClient), so that removing or replacing it counts at once,
also in the middle of a sync. The owner has no row here: their mail goes with the server's key (ai.key_for).

The app offers to add a key once, in a pop-up after the welcome steps. A second row, `key_offer`, says that this is over:
the pop-up was closed, or a key was saved.
"""
import re
import secrets
from datetime import datetime, timezone
from typing import Any

from . import ai_usage_repo, crypto, logs, people, state_repo
from .config import Settings
from .gemini import GeminiClient, GeminiError, GeminiRateLimited, GeminiResponse
from .ratelimit import Limiter
from .sync_gate import KeyedLocks

KEY, OFFER_KEY = "gemini_key", "key_offer"
OK, USED_UP, REFUSED = "ok", "used_up", "refused"
KEY_PAGE = "https://aistudio.google.com/app/apikey"
RPM, RPD = 8, 200  # a person's own limits: the owner's settings are about the owner's key
PER_SYNC = 40  # mails read with a key in one sync: the rest stays a question, and nobody holds up the others for long
TRIES = ("gemini-key", 10, 600)  # keys tried per person in ten minutes

CONSENT_VERSION = "2"
BILLING = "This key belongs to a Google project with billing switched on."
CONSENT = [
    "When the app’s own rules cannot read a mail for sure that may be about a job (also private mail from a contact or a "
    "company in your list), it sends three things to Google’s Gemini: the subject, "
    "the sender’s domain (the part after the @) and up to the first 2,000 characters of the text. Mail you have already "
    "answered yourself is not sent.",
    "Links, e-mail addresses, phone numbers, one-time codes and the names it recognises are taken out first. This is "
    "automatic and can miss something.",
    "Two more things use your key: the text of a job post that you give the app to read, with the name of its site, and, for the weekly sentence on your "
    "dashboard, counts from your search and the name of the job site that answers you most.",
    "Use a key from a Google project with billing switched on: Google’s terms do not allow personal information on the "
    "free service, and mail is personal. Google can charge you for what the key is used for.",
    "You must be 18 or older. Without such a key, skip this step: the app works without it.",
    "Your key is stored encrypted (its last four characters readable, to show you which one it is) and used only for you. "
    "You can remove it at any time; after that nothing more is sent.",
]
MESSAGES = {
    USED_UP: "Your key works, but its limit at Google is used up for now. Mail that could not be read stays in Needs "
             "review, and the app tries again at a later sync.",
    REFUSED: "Google no longer accepts this key. It may have been deleted or switched off. Nothing is lost: mail that "
             "could not be read waits in Needs review. Add a new key, or remove this one.",
}
WRONG = "Google did not accept this key. Copy it once more from Google’s page and check that nothing is missing."
UNREACHABLE = "Google could not be reached to try the key, so it was not saved. Try again in a few minutes."
MALFORMED = "That does not look like a Gemini key. Copy the whole key from Google’s page."
TOO_MANY = "Too many tries. Wait a few minutes, then try again."

_SHAPE = re.compile(r"[A-Za-z0-9._-]{20,200}")
_TEST_PROMPT = 'This is a test call. Answer with this JSON and nothing else: {"ok": true}'
_TEST_SCHEMA = {"type": "OBJECT", "properties": {"ok": {"type": "BOOLEAN"}}, "required": ["ok"]}
_TEST_PURPOSE = "key_test:v1"
_changing = KeyedLocks()  # one change of a person's row at a time
_tries = Limiter()


class KeyRefused(Exception):
    """The key was not saved; the message is for the person."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _record(client) -> dict[str, Any] | None:
    return state_repo.get_state(client, KEY) or None


def has_key(client) -> bool:
    """Is there a key that Google has not refused?"""
    rec = _record(client)
    return bool(rec) and rec.get("state") != REFUSED


def _opened(client, rec: dict[str, Any], s: Settings) -> str | None:
    try:
        return crypto.open_key(rec["ciphertext"], client.user_id, s)
    except (crypto.DecryptError, KeyError, TypeError, AttributeError):
        return None


def _offered(client, person: people.Person) -> bool:
    """Is the pop-up still to be shown? Never to the owner, during the welcome steps, or once there has been a key."""
    if person.is_owner or person.role == people.OWNER or person.welcomed_at is None:
        return False
    return state_repo.get_state(client, KEY) is None and state_repo.get_state(client, OFFER_KEY) is None


def _offer_over() -> dict[str, Any]:
    return {"closed_at": datetime.now(timezone.utc).isoformat()}


def close_offer(client, person: people.Person) -> None:
    with _changing.get(person.id):
        if _offered(client, person):
            state_repo.set_state(client, OFFER_KEY, _offer_over())


def status(client, s: Settings, person: people.Person) -> dict[str, Any]:
    """The answer of every route about the key. Of a row that is not this person's own, or cannot be opened any more,
    not even the last four characters."""
    allowed = not person.is_owner
    rec = (_record(client) if allowed else None) or {}
    mine = bool(rec) and _opened(client, rec, s) is not None
    state = (rec.get("state") if mine else REFUSED) if rec else None
    return {
        "allowed": allowed, "saved": bool(rec), "last4": rec.get("last4") if mine else None, "added_at": rec.get("added_at"),
        "state": state, "message": MESSAGES.get(state), "key_page": KEY_PAGE,
        "consent": {"version": CONSENT_VERSION, "points": CONSENT, "billing": BILLING},
        "offer": _offered(client, person),
    }


def _note(client, key_id: str, state: str) -> None:
    """How the last call went, on the row of that very key. Only ever a change of an existing row: a key removed
    meanwhile does not come back."""
    try:
        with _changing.get(client.user_id):
            rec = _record(client)
            if rec and rec.get("id") == key_id and rec.get("state") != state:
                state_repo.change_state(client, KEY, {**rec, "state": state})
    except Exception as e:  # noqa: BLE001 - a note about the key must not fail the call; only type and location logged
        logs.failure("noting the state of a key", e)


class OwnKeyClient:
    """Stands where a GeminiClient does. Nothing Google says is passed on: its error texts can name the key."""

    def __init__(self, client, person_id: str, s: Settings):
        self._db, self._person_id, self._settings = client, person_id, s
        self.model = s.gemini_model

    def generate(self, prompt: str, schema: dict | None = None) -> GeminiResponse:
        rec = _record(self._db)
        if not rec or rec.get("state") == REFUSED:
            raise GeminiError("no key", key_refused=True)
        try:
            key = crypto.open_key(rec["ciphertext"], self._person_id, self._settings)
        except (crypto.DecryptError, KeyError, TypeError):
            _note(self._db, rec.get("id"), REFUSED)
            raise GeminiError("the stored key cannot be opened", key_refused=True) from None
        try:
            answer = _call(key, self._settings, prompt, schema)
        except GeminiRateLimited:
            _note(self._db, rec["id"], USED_UP)
            raise
        except GeminiError as e:
            if e.key_refused:
                _note(self._db, rec["id"], REFUSED)
            raise
        if rec.get("state") != OK:
            _note(self._db, rec["id"], OK)
        return answer


def _call(key: str, s: Settings, prompt: str, schema: dict | None, **options: Any) -> GeminiResponse:
    """One request. An error keeps its number and loses its text."""
    try:
        return GeminiClient(key, s.gemini_model, thinking_level=s.gemini_thinking_level, **options).generate(prompt, schema)
    except GeminiRateLimited as e:
        raise GeminiRateLimited("rate limited (429)", e.retry_after) from None
    except GeminiError as e:
        refused = e.key_refused or e.status in (401, 403)
        text = "the key was not accepted" if refused else f"HTTP {e.status}" if e.status else "network error"
        raise GeminiError(text, e.status, key_refused=refused) from None


def _try(client, key: str, s: Settings) -> str:
    """The state a new key starts with. Raises KeyRefused when it is not to be saved."""
    error, answer = None, None
    try:
        answer = _call(key, s, _TEST_PROMPT, _TEST_SCHEMA, timeout=15.0)
    except GeminiError as e:
        error = e
    try:
        ai_usage_repo.SupabaseUsage(client).log(
            model=s.gemini_model, purpose=_TEST_PURPOSE, gmail_message_id=None,
            tokens_in=getattr(answer, "tokens_in", None), tokens_out=getattr(answer, "tokens_out", None),
            latency_ms=getattr(answer, "latency_ms", None), success=error is None, error=str(error) if error else None)
    except Exception as e:  # noqa: BLE001 - as in ai.py: a usage row that is missing stops nothing
        logs.failure("logging a key test", e)
    if error is None or error.status == 200:  # 200 without a text: Google took the key
        return OK
    if isinstance(error, GeminiRateLimited):
        return USED_UP
    raise KeyRefused(400, WRONG) if error.key_refused else KeyRefused(503, UNREACHABLE)


def save(client, person_id: str, key: str, s: Settings) -> None:
    """Try the key with one small call and keep it, with what was agreed to (the route has checked both). Whatever goes
    wrong, the key stored before stays."""
    key = key.strip()
    if not _SHAPE.fullmatch(key):
        raise KeyRefused(422, MALFORMED)
    if _tries.allow(person_id, *TRIES) is not None:
        raise KeyRefused(429, TOO_MANY)
    state = _try(client, key, s)
    with _changing.get(person_id):
        state_repo.set_states(client, {
            KEY: {
                "id": secrets.token_hex(8), "ciphertext": crypto.seal_key(key, person_id, s), "last4": key[-4:],
                "state": state, "added_at": datetime.now(timezone.utc).isoformat(), "agreed": CONSENT_VERSION,
                "billing": True,
            },
            OFFER_KEY: _offer_over(),
        })


def remove(client) -> None:
    with _changing.get(client.user_id):
        if state_repo.get_state(client, KEY) is not None:
            # before the key goes, and also for one from before there was an offer: it is not offered again
            state_repo.set_state(client, OFFER_KEY, _offer_over())
        state_repo.delete_state(client, KEY)


def forget(person_id: str) -> None:
    """What this process remembers of somebody who is gone."""
    _tries.forget(person_id)
