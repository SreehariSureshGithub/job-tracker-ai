"""The AI fallback for e-mails the rules are unsure about (spec sections 7 and 8).

`AiService.request` is a generator: it yields progress events (the sync forwards them to the UI as "Waiting Ns") and
RETURNS the validated result, or None when there is no usable answer. None is always safe: the caller keeps the rules'
answer and stores the e-mail as 'pending'. AI never raises into the sync.

Rules it follows:
- per-minute limit: pause and resume automatically; per-day limit (counted from ai_usage, day = America/Los_Angeles):
  stop calling for the rest of the sync;
- HTTP 429: retry up to 3 times, exponential backoff (Gemini's own retry delay when given), then treat as the daily limit;
- invalid JSON: retry once, then give up (rules apply);
- a key Google refuses, 401/403/404 (model not available to this key): stop for the rest of the sync, no retries;
- 5xx / network errors: retry up to twice with backoff, then give up on that e-mail only;
- 3 consecutive failed e-mails of any other kind: stop for the rest of the sync;
- every HTTP request is logged to ai_usage with the prompt version in `purpose`.
"""
import math
import time
from typing import Any, Generator

from . import ai_usage_repo, own_key, zone
from .ai_limiter import Limiter
from .config import Settings
from .gemini import AiResult, GeminiClient, GeminiError, GeminiRateLimited, parse_result
from .prompting import PURPOSE, build_prompt, known_names

MAX_429_RETRIES = 3
MAX_INVALID_RETRIES = 1
MAX_TRANSIENT_RETRIES = 2
MAX_CONSECUTIVE_FAILURES = 3
CONFIG_ERRORS = {401, 403, 404}  # the key or the model is wrong: retrying cannot help
BACKOFF_BASE_SECONDS = 2.0
PROGRESS_STEP_SECONDS = 5.0
MAX_RETRY_WAIT = 65.0  # a minute's limit is over by then; whoever is told to wait longer is done for this sync

_limiters: dict[str, Limiter] = {}  # by user id


def process_limiter(s: Settings, user_id: str, *, own: bool = False) -> Limiter:
    """One limiter per person and process, so the per-minute window survives across syncs. The settings are the limits
    of the owner's key; a key of one's `own` has other limits."""
    rpm, rpd = (own_key.RPM, own_key.RPD) if own else (s.gemini_rpm_limit, s.gemini_rpd_limit)
    limiter = _limiters.get(user_id)
    if limiter is None or (limiter.rpm, limiter.rpd) != (rpm, rpd):
        limiter = _limiters[user_id] = Limiter(rpm, rpd)
    return limiter


def limiter_of(s: Settings, person) -> Limiter:
    return process_limiter(s, person.id, own=not person.is_owner)


def forget(user_id: str) -> None:
    """What this process remembers of somebody who is gone."""
    _limiters.pop(user_id, None)
    own_key.forget(user_id)


def key_for(s: Settings, person) -> str:
    """The server's Gemini key. It is the owner's, so it is for the owner's mail only. The demo has none."""
    return (s.gemini_api_key or "").strip() if person.is_owner and not s.demo_mode else ""


def client_for(db_client, s: Settings, person):
    """What this person's mail may be sent with: the owner's key for the owner, their own for everybody else, or None."""
    if s.demo_mode:
        return None
    if person.is_owner:
        key = key_for(s, person)
        return GeminiClient(key, s.gemini_model, thinking_level=s.gemini_thinking_level) if key else None
    return own_key.OwnKeyClient(db_client, person.id, s) if own_key.has_key(db_client) else None


def available_to(s: Settings, person, db_client) -> bool:
    """Is there AI for this person at all (whatever is left of today's quota)?"""
    return client_for(db_client, s, person) is not None and limiter_of(s, person).rpd > 0


class AiService:
    def __init__(self, client: GeminiClient | None, limiter: Limiter, usage, own_names: list[str], *, sleep=time.sleep,
                 max_calls: int | None = None):
        self.client, self.limiter, self.usage = client, limiter, usage
        self.own_names = own_names
        self.sleep = sleep
        self.max_calls = max_calls  # in one sync; None = as many as the limits allow
        self.calls = 0  # HTTP requests this sync
        self.resolved = 0  # valid answers this sync
        self.invalid = 0
        self.failures = 0  # consecutive non-429 failures
        self.daily_hit = False
        self.stopped_reason: str | None = None

    @classmethod
    def from_settings(cls, db_client, s: Settings, own_names: list[str], person) -> "AiService":
        """`db_client` and `person` are the one the work is for. Somebody without a key of their own gets no client:
        nothing of theirs can be sent."""
        client = client_for(db_client, s, person)
        limiter = limiter_of(s, person) if client else Limiter(0, 0)
        return cls(client, limiter, ai_usage_repo.SupabaseUsage(db_client), own_names,
                   max_calls=None if person.is_owner else own_key.PER_SYNC)

    # -- state
    @property
    def configured(self) -> bool:
        return self.client is not None and self.limiter.rpd > 0

    @property
    def available(self) -> bool:
        """Can another call be attempted right now (ignoring the per-minute pause, which only delays)?"""
        return (self.configured and not self.stopped_reason and not self.daily_hit and not self.limiter.daily_exhausted()
                and (self.max_calls is None or self.calls < self.max_calls))

    def learn_names(self, own_address: str | None, to_header: str | None) -> None:
        """Pick up the owner's display name from any mail addressed to them ("Sam Doe <you@gmail.com>"), so it
        is stripped from prompts even when OWN_NAME is not configured."""
        from email.utils import getaddresses

        if not own_address:
            return
        for display, addr in getaddresses([to_header or ""]):
            if display and addr.lower() == own_address.lower() and display not in self.own_names:
                self.own_names.append(display)

    def begin(self) -> None:
        """Start of a sync: refresh today's count from ai_usage (the source of truth)."""
        if self.configured:
            try:
                self.limiter.load_today(self.usage.count_since(self.limiter.day_started_at()))
            except Exception:  # cannot read usage: do not risk the quota, behave as if AI were off this sync
                self.stopped_reason = "could not read AI usage"

    def stats(self) -> dict[str, Any]:
        return {
            "configured": self.configured,
            "calls": self.calls,
            "resolved": self.resolved,
            "invalid": self.invalid,
            "daily_limit_hit": self.daily_hit or (self.configured and self.limiter.daily_exhausted()),
            "stopped_reason": self.stopped_reason,
            "resets_at": self.limiter.resets_at().isoformat(),
            "resets_at_local": self.limiter.resets_at().astimezone(zone.current()).strftime("%I:%M %p").lstrip("0"),
        }

    # -- the call
    def _wait(self, seconds: float, reason: str) -> Generator[dict, None, None]:
        remaining = seconds
        while remaining > 0:
            yield {"type": "ai_wait", "seconds": math.ceil(remaining), "reason": reason}
            step = min(PROGRESS_STEP_SECONDS, remaining)
            self.sleep(step)
            remaining -= step
        yield {"type": "ai_resume"}

    def _log(
        self, message_id: str | None, resp, success: bool, error: str | None, latency_ms: int | None = None, *,
        purpose: str = PURPOSE,
    ) -> None:
        try:
            self.usage.log(
                model=self.client.model if self.client else "",
                purpose=purpose,
                gmail_message_id=message_id,
                tokens_in=getattr(resp, "tokens_in", None),
                tokens_out=getattr(resp, "tokens_out", None),
                latency_ms=getattr(resp, "latency_ms", latency_ms),
                success=success,
                error=error,
            )
        except Exception:  # a logging failure must never break the sync (the in-memory count still advanced)
            pass

    def _attempt(
        self, prompt: str, message_id: str | None, *, parse=parse_result, schema: dict | None = None,
        purpose: str = PURPOSE, no_wait: bool = False,
    ) -> Generator[dict, None, tuple[str, Any]]:
        """One logical attempt: waits for a free slot, retries 429 / 5xx, validates.
        -> ('ok'|'retry'|'give_up'|'stop', result): retry = invalid JSON (try once more), give_up = no answer for this
        e-mail only, stop = no more AI this sync."""
        tries_429 = tries_5xx = 0
        while True:
            if self.limiter.daily_exhausted():
                self.daily_hit = True
                return "stop", None
            wait = self.limiter.minute_wait()
            if wait > 0:
                if no_wait:  # an interactive request does not sit out the per-minute window: the caller falls back
                    return "stop", None
                yield from self._wait(wait, "minute")
                continue
            self.limiter.record_call()
            self.calls += 1
            try:
                resp = self.client.generate(prompt, schema)  # type: ignore[union-attr]
            except GeminiRateLimited as e:
                self._log(message_id, None, False, "429 rate limited", purpose=purpose)
                tries_429 += 1
                if no_wait or tries_429 > MAX_429_RETRIES:
                    self.daily_hit = True  # spec: after 3 retries treat it as the daily limit
                    return "stop", None
                delay = e.retry_after if e.retry_after else BACKOFF_BASE_SECONDS * 2 ** (tries_429 - 1)
                if delay > MAX_RETRY_WAIT:
                    self.daily_hit = True
                    return "stop", None
                yield from self._wait(delay, "retry")
                continue
            except GeminiError as e:
                self._log(message_id, None, False, str(e), purpose=purpose)
                if e.key_refused or e.status in CONFIG_ERRORS:
                    self.stopped_reason = f"AI unavailable ({str(e)[:100]})"
                    return "stop", None
                transient = e.status is None or e.status >= 500
                if transient and not no_wait and tries_5xx < MAX_TRANSIENT_RETRIES:
                    tries_5xx += 1
                    yield from self._wait(BACKOFF_BASE_SECONDS * 2 ** (tries_5xx - 1), "retry")
                    continue
                self.failures += 1
                if self.failures >= MAX_CONSECUTIVE_FAILURES:
                    self.stopped_reason = f"AI unavailable ({str(e)[:100]})"
                    return "stop", None
                return "give_up", None
            try:
                result = parse(resp.text)
            except ValueError:
                self._log(message_id, resp, False, "invalid JSON", purpose=purpose)
                self.invalid += 1
                self.failures = 0  # the service answered: not an outage
                return "retry", None
            self._log(message_id, resp, True, None, purpose=purpose)
            self.failures = 0
            return "ok", result

    def request(
        self, *, message_id: str, from_header: str | None, subject: str | None, body: str, to_header: str | None = None
    ) -> Generator[dict, None, AiResult | None]:
        """Ask Gemini to classify one e-mail. Returns the validated result or None (rules then apply)."""
        if not self.available:
            return None
        names = known_names(self.own_names, from_header, to_header)
        prompt = build_prompt(from_header=from_header, subject=subject, body=body, names=names)
        for _ in range(1 + MAX_INVALID_RETRIES):
            kind, result = yield from self._attempt(prompt, message_id)
            if kind == "ok":
                self.resolved += 1
                return result
            if kind in ("stop", "give_up") or not self.available:
                return None
        return None


def run_now(gen):
    """Drive one of the generators above to completion and return its value (for request/response endpoints)."""
    try:
        while True:
            next(gen)
    except StopIteration as stop:
        return stop.value


def ask_json(svc: "AiService", prompt: str, *, parse, schema: dict, purpose: str) -> Any:
    """One interactive JSON request (weekly insight, job extraction): never waits out a rate limit, retries invalid JSON
    once, logs every call. Returns the parsed value or None, in which case the caller uses its non-AI fallback."""
    if not svc.available:
        return None
    for _ in range(1 + MAX_INVALID_RETRIES):
        kind, result = run_now(svc._attempt(prompt, None, parse=parse, schema=schema, purpose=purpose, no_wait=True))
        if kind == "ok":
            svc.resolved += 1
            return result
        if kind in ("stop", "give_up") or not svc.available:
            return None
    return None
