"""Gemini over plain HTTPS (no SDK dependency), plus the validated result model. The API key goes in a header, never in
the URL, and is never logged. Everything here is synchronous and injectable so it can be tested without the network."""
import json
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import requests
from pydantic import BaseModel, Field, ValidationError, field_validator

from . import zone
from .demo.guard import forbid_in_demo

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
CLASSES = [
    "Rejection",
    "Interview",
    "Assessment",
    "Recruiter Reply",
    "Auto-ack",
    "Application Confirmation",
    "Irrelevant",
]


class GeminiError(Exception):
    def __init__(self, message: str, status: int | None = None, *, key_refused: bool = False):
        super().__init__(message)
        self.status = status
        self.key_refused = key_refused  # Google says the key itself is no good (it answers 400 to a wrong one)


class GeminiRateLimited(GeminiError):
    """HTTP 429. `retry_after` is Gemini's own suggested delay in seconds, when it gave one."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message, 429)
        self.retry_after = retry_after


@dataclass
class GeminiResponse:
    text: str
    tokens_in: int | None
    tokens_out: int | None
    latency_ms: int


class AiResult(BaseModel):
    """The JSON Gemini must return (spec section 7). Anything else is invalid and falls back to rules."""

    classification: Literal[tuple(CLASSES)]  # type: ignore[valid-type]
    confidence: float = Field(ge=0.0, le=1.0)
    summary: str = ""
    action_needed: str | None = None
    interview_datetime: str | None = None

    @field_validator("summary", mode="before")
    @classmethod
    def _summary(cls, v):
        return (v or "").strip()[:400] if isinstance(v, str) or v is None else v

    @field_validator("action_needed", "interview_datetime", mode="before")
    @classmethod
    def _blank_to_none(cls, v):
        if isinstance(v, str):
            v = v.strip()
            return None if not v or v.lower() in {"null", "none", "n/a"} else v[:300]
        return v

    def interview_at(self) -> datetime | None:
        """The interview time as an aware datetime (a time without an offset is read as local time), or None."""
        # A bare date ("2026-12-02") is not an interview time; storing it would invent midnight.
        if not self.interview_datetime or not re.search(r"\d{1,2}:\d{2}", self.interview_datetime):
            return None
        try:
            dt = datetime.fromisoformat(self.interview_datetime.replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=zone.current())


def parse_result(text: str) -> AiResult:
    """Validate Gemini's text as an AiResult. Raises ValueError (incl. ValidationError) when it is not valid."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)  # tolerate a markdown fence
    try:
        return AiResult.model_validate_json(t)
    except ValidationError as e:
        raise ValueError(str(e)) from e


_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "classification": {"type": "STRING", "enum": CLASSES},
        "confidence": {"type": "NUMBER"},
        "summary": {"type": "STRING"},
        "action_needed": {"type": "STRING", "nullable": True},
        "interview_datetime": {"type": "STRING", "nullable": True},
    },
    "required": ["classification", "confidence", "summary"],
}


def _without_keys(text: str, api_key: str) -> str:
    """Google's own error texts can quote the key: "Consumer 'api_key:...' has been suspended"."""
    if api_key:
        text = text.replace(api_key, "[key]")
    return re.sub(r"AIza[\w-]{8,}|(?<=api_key:)[\w.-]+", "[key]", text)


def _key_refused(resp: requests.Response) -> bool:
    try:
        return any(d.get("reason") in ("API_KEY_INVALID", "API_KEY_EXPIRED")
                   for d in resp.json().get("error", {}).get("details", []))
    except (ValueError, AttributeError):
        return False


def _retry_delay(resp: requests.Response) -> float | None:
    """Seconds Gemini asks us to wait: the RetryInfo detail ("32s") or a Retry-After header."""
    try:
        for d in resp.json().get("error", {}).get("details", []):
            m = re.fullmatch(r"([\d.]+)s", str(d.get("retryDelay", "")))
            if m:
                return float(m.group(1))
    except ValueError:
        pass
    h = resp.headers.get("Retry-After")
    return float(h) if h and re.fullmatch(r"[\d.]+", h) else None


class GeminiClient:
    def __init__(
        self, api_key: str, model: str, *, thinking_level: str = "minimal", session: Any = None, timeout: float = 30.0
    ):
        # `thinkingLevel` is accepted by the Gemini 3.x Flash and Flash-Lite models; the older `thinkingBudget: 0` is
        # REJECTED by Flash-Lite (HTTP 400) and omitting it makes full Flash spend ~350 thinking tokens per e-mail.
        # An empty level sends no thinkingConfig at all (for models that accept neither).
        forbid_in_demo("Gemini")
        self.api_key, self.model, self.thinking_level = api_key, model, (thinking_level or "").strip()
        self.session = session or requests.Session()
        self.timeout = timeout

    def generate(self, prompt: str, schema: dict | None = None) -> GeminiResponse:
        """One JSON answer. `schema` defaults to the e-mail classification schema."""
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0,
                "maxOutputTokens": 500,
                "responseMimeType": "application/json",
                "responseSchema": schema or _SCHEMA,
            },
        }
        if self.thinking_level:  # classification needs no reasoning tokens
            body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": self.thinking_level}
        t0 = time.monotonic()
        try:
            resp = self.session.post(
                ENDPOINT.format(model=self.model),
                headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
                data=json.dumps(body),
                timeout=self.timeout,
            )
        except requests.RequestException as e:
            raise GeminiError(f"network error: {type(e).__name__}") from e
        latency = int((time.monotonic() - t0) * 1000)
        if resp.status_code == 429:
            raise GeminiRateLimited("rate limited (429)", _retry_delay(resp))
        if resp.status_code != 200:
            try:
                detail = resp.json().get("error", {}).get("message", "")
            except ValueError:
                detail = ""
            raise GeminiError(f"HTTP {resp.status_code}: {_without_keys(detail, self.api_key)[:160]}", resp.status_code,
                              key_refused=_key_refused(resp))
        try:
            data = resp.json()
            # Newer models may split the answer over several parts and mark reasoning parts with "thought".
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            if not text.strip():
                raise KeyError("text")
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise GeminiError("response had no text (blocked or empty)", 200) from e
        usage = data.get("usageMetadata", {})
        return GeminiResponse(text, usage.get("promptTokenCount"), usage.get("candidatesTokenCount"), latency)
