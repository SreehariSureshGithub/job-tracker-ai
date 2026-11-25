"""The AI fallback for e-mails the rules are unsure about (spec sections 7 and 8).

`AiService.request` is a generator: it yields progress events (the sync forwards them to the UI as "Waiting Ns") and
RETURNS the validated result, or None when there is no usable answer. None is always safe: the caller keeps the rules'
answer and stores the e-mail as 'pending'. AI never raises into the sync.

Rules it follows:
- per-minute limit: pause and resume automatically; per-day limit (counted from ai_usage, day = America/Los_Angeles):
  stop calling for the rest of the sync;
- HTTP 429: retry up to 3 times, exponential backoff (Gemini's own retry delay when given), then treat as the daily limit;
- invalid JSON: retry once, then give up (rules apply);
- 401/403/404 (bad key, model not available to this key): stop for the rest of the sync, no retries;
- 5xx / network errors: retry up to twice with backoff, then give up on that e-mail only;
- 3 consecutive failed e-mails of any other kind: stop for the rest of the sync;
- every HTTP request is logged to ai_usage with the prompt version in `purpose`.
"""
import math
import time
from typing import Any, Generator

from . import ai_usage_repo
from .ai_limiter import DUBAI, Limiter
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

_limiter: Limiter | None = None


def process_limiter(s: Settings) -> Limiter:
    """One limiter per process, so the per-minute window survives across syncs."""
    global _limiter
    if _limiter is None or (_limiter.rpm, _limiter.rpd) != (s.gemini_rpm_limit, s.gemini_rpd_limit):
        _limiter = Limiter(s.gemini_rpm_limit, s.gemini_rpd_limit)
    return _limiter


class AiService:
    def __init__(self, client: GeminiClient | None, limiter: Limiter, usage, own_names: list[str], *, sleep=time.sleep):
        self.client, self.limiter, self.usage = client, limiter, usage
        self.own_names = own_names
        self.sleep = sleep
        self.calls = 0  # HTTP requests this sync
        self.resolved = 0  # valid answers this sync
        self.invalid = 0
        self.failures = 0  # consecutive non-429 failures
        self.daily_hit = False
        self.stopped_reason: str | None = None

    @classmethod
    def from_settings(cls, db_client, s: Settings, own_names: list[str]) -> "AiService":
        key = (s.gemini_api_key or "").strip()
        client = GeminiClient(key, s.gemini_model, thinking_level=s.gemini_thinking_level) if key else None
        return cls(client, process_limiter(s), ai_usage_repo.SupabaseUsage(db_client), own_names)

    # -- state
    @property
    def configured(self) -> bool:
        return self.client is not None and self.limiter.rpd > 0

    @property
    def available(self) -> bool:
        """Can another call be attempted right now (ignoring the per-minute pause, which only delays)?"""
        return self.configured and not self.stopped_reason and not self.daily_hit and not self.limiter.daily_exhausted()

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
            "resets_at_dubai": self.limiter.resets_at().astimezone(DUBAI).strftime("%I:%M %p").lstrip("0"),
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

    def _log(self, message_id: str | None, resp, success: bool, error: str | None, latency_ms: int | None = None) -> None:
        try:
            self.usage.log(
                model=self.client.model if self.client else "",
                purpose=PURPOSE,
                gmail_message_id=message_id,
                tokens_in=getattr(resp, "tokens_in", None),
                tokens_out=getattr(resp, "tokens_out", None),
                latency_ms=getattr(resp, "latency_ms", latency_ms),
                success=success,
                error=error,
            )
        except Exception:  # a logging failure must never break the sync (the in-memory count still advanced)
            pass

    def _attempt(self, prompt: str, message_id: str | None) -> Generator[dict, None, tuple[str, AiResult | None]]:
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
                yield from self._wait(wait, "minute")
                continue
            self.limiter.record_call()
            self.calls += 1
            try:
                resp = self.client.generate(prompt)  # type: ignore[union-attr]
            except GeminiRateLimited as e:
                self._log(message_id, None, False, "429 rate limited")
                tries_429 += 1
                if tries_429 > MAX_429_RETRIES:
                    self.daily_hit = True  # spec: after 3 retries treat it as the daily limit
                    return "stop", None
                delay = e.retry_after if e.retry_after else BACKOFF_BASE_SECONDS * 2 ** (tries_429 - 1)
                yield from self._wait(delay, "retry")
                continue
            except GeminiError as e:
                self._log(message_id, None, False, str(e))
                if e.status in CONFIG_ERRORS:
                    self.stopped_reason = f"AI unavailable ({str(e)[:100]})"
                    return "stop", None
                transient = e.status is None or e.status >= 500
                if transient and tries_5xx < MAX_TRANSIENT_RETRIES:
                    tries_5xx += 1
                    yield from self._wait(BACKOFF_BASE_SECONDS * 2 ** (tries_5xx - 1), "retry")
                    continue
                self.failures += 1
                if self.failures >= MAX_CONSECUTIVE_FAILURES:
                    self.stopped_reason = f"AI unavailable ({str(e)[:100]})"
                    return "stop", None
                return "give_up", None
            try:
                result = parse_result(resp.text)
            except ValueError:
                self._log(message_id, resp, False, "invalid JSON")
                self.invalid += 1
                self.failures = 0  # the service answered: not an outage
                return "retry", None
            self._log(message_id, resp, True, None)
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
