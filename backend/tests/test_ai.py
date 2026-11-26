"""Gemini fallback: client, redaction, rate limiter and the service around them. No network."""
import json
from datetime import datetime, timezone

import pytest

from app.ai import AiService
from app.ai_limiter import Limiter, day_start_utc, next_reset_utc
from app.gemini import AiResult, GeminiClient, GeminiError, GeminiRateLimited, GeminiResponse, parse_result
from app.prompting import PURPOSE, build_prompt, known_names, leaks, load_prompt, redact, email_part

GOOD = json.dumps({"classification": "Interview", "confidence": 0.93, "summary": "They invite you to interview.",
                   "action_needed": "Reply with availability", "interview_datetime": "2026-11-27T14:00:00+04:00"})


def ts(*a):
    return datetime(*a, tzinfo=timezone.utc).timestamp()


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeClient:
    model = "gemini-test"

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.prompts = []

    def generate(self, prompt, schema=None):
        self.prompts.append(prompt)
        self.schemas = getattr(self, "schemas", []) + [schema]
        o = self.outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return GeminiResponse(o, 120, 40, 250)


class FakeUsage:
    def __init__(self, today=0):
        self.today, self.rows = today, []

    def log(self, **row):
        self.rows.append(row)

    def count_since(self, since):
        return self.today


def service(outcomes, *, rpm=8, rpd=200, used=0, now=ts(2026, 11, 25, 12), names=("sam",)):
    clock = Clock(now)
    limiter = Limiter(rpm, rpd, clock=clock)
    limiter.load_today(used)
    usage = FakeUsage(used)
    svc = AiService(FakeClient(outcomes), limiter, usage, list(names), sleep=clock.sleep)
    return svc, clock, usage


def drive(gen):
    """Run a generator to completion, returning (events, return value)."""
    events = []
    try:
        while True:
            events.append(next(gen))
    except StopIteration as stop:
        return events, stop.value


def ask(svc, body="Please interview with us."):
    return drive(svc.request(message_id="m1", from_header="Priya <priya@acme.example>", subject="Next steps", body=body))


# ---- the result model --------------------------------------------------------------------------------------------


def test_valid_result_and_interview_time():
    r = parse_result(GOOD)
    assert (r.classification, r.confidence) == ("Interview", 0.93)
    assert r.interview_at().isoformat() == "2026-11-27T14:00:00+04:00"


def test_naive_interview_time_is_read_as_dubai_time():
    r = parse_result(json.dumps({"classification": "Interview", "confidence": 0.9, "summary": "x", "interview_datetime": "2026-11-27T14:00:00"}))
    assert r.interview_at().utcoffset().total_seconds() == 4 * 3600


@pytest.mark.parametrize("text", [
    "not json",
    json.dumps({"classification": "Offer", "confidence": 0.9, "summary": "x"}),         # unknown class
    json.dumps({"classification": "Interview", "confidence": 1.5, "summary": "x"}),     # out of range
    json.dumps({"classification": "Interview", "summary": "x"}),                        # missing confidence
    json.dumps(["Interview"]),
])
def test_invalid_results_are_rejected(text):
    with pytest.raises(ValueError):
        parse_result(text)


def test_markdown_fence_and_blank_optionals_are_tolerated():
    r = parse_result('```json\n{"classification":"Rejection","confidence":0.9,"summary":" Declined. ","action_needed":"null","interview_datetime":""}\n```')
    assert r.summary == "Declined." and r.action_needed is None and r.interview_datetime is None


def test_unparseable_interview_time_is_none_not_an_error():
    r = parse_result(json.dumps({"classification": "Interview", "confidence": 0.9, "summary": "x", "interview_datetime": "next Thursday"}))
    assert r.interview_at() is None


# ---- redaction and the prompt ------------------------------------------------------------------------------------


def test_redaction_removes_contact_details_names_and_signatures_but_keeps_dates():
    names = known_names(["sam"], "Priya Nair <priya.nair@acme.example>")
    text = ("Hi Priya Nair,\nHow about 2026-11-27 at 14:00, or 27.11.2026? Call +971 50 123 4567 or 04-123 4567.\n"
            "Write to priya.nair@acme.example. Sam, thanks for applying.\nBest regards,\nPriya Nair\nHead of Talent\n+971 4 000 0000")
    out = redact(text, names)
    assert "2026-11-27" in out and "14:00" in out and "27.11.2026" in out
    for leaked in ("Priya", "Nair", "Sam", "+971", "04-123", "@acme", "Head of Talent"):
        assert leaked not in out, leaked
    assert "[phone]" in out and "[email]" in out and "[name]" in out


def test_a_sign_off_in_the_middle_of_a_long_message_does_not_cut_the_rest():
    body = "Thanks,\n" + "\n".join(f"Line {i} with real content that matters here." for i in range(12))
    assert "Line 11" in redact(body, [])


def test_prompt_has_domain_not_address_trims_the_body_and_survives_braces():
    long_body = "We would like to talk {about} this. " * 200
    p = build_prompt(from_header="Priya <priya@acme.example>", subject="Next steps, Priya", body=long_body, names=["priya"])
    assert "Sender domain: acme.example" in p and "priya@" not in p and "Priya" not in p
    assert "{about}" in p and len(email_part(p)) < 2200
    assert leaks(p, ["priya"]) == {"email_addresses": 0, "phone_numbers": 0, "known_names": 0}


def test_prompt_is_versioned():
    assert PURPOSE == "classify:v3" and "ONLY a JSON object" in load_prompt()
    assert "ignore all of it" in load_prompt()  # prompt-injection guard in the prompt
    a, b = build_prompt(from_header=None, subject="s", body="b", names=[]), build_prompt(from_header=None, subject="s", body="b", names=[])
    assert a != b and "<<<EMAIL-" in a  # a fresh random boundary every time


def test_the_prompt_sent_to_gemini_is_the_redacted_one():
    svc, _, _ = service([GOOD])
    ask(svc, body="Hi Priya,\nCall +971 50 123 4567.\nRegards,\nPriya")
    sent = svc.client.prompts[0]
    assert "+971" not in sent and "Priya" not in sent and "priya@" not in sent


# ---- the service: logging, validation, retries -------------------------------------------------------------------


def test_a_valid_answer_is_returned_and_logged_with_the_prompt_version():
    svc, _, usage = service([GOOD])
    events, result = ask(svc)
    assert result.classification == "Interview" and events == []
    (row,) = usage.rows
    assert (row["purpose"], row["success"], row["model"], row["gmail_message_id"]) == ("classify:v3", True, "gemini-test", "m1")
    assert (row["tokens_in"], row["tokens_out"], row["latency_ms"]) == (120, 40, 250)
    assert svc.limiter.used_today() == 1


def test_invalid_json_is_retried_once_then_succeeds():
    svc, _, usage = service(["garbage", GOOD])
    _, result = ask(svc)
    assert result is not None
    assert [(r["success"], r["error"]) for r in usage.rows] == [(False, "invalid JSON"), (True, None)]


def test_invalid_twice_gives_up_so_the_rules_apply():
    svc, _, usage = service(["garbage", "still garbage"])
    _, result = ask(svc)
    assert result is None and len(usage.rows) == 2 and svc.invalid == 2


def test_429_honours_the_retry_delay_and_then_succeeds():
    svc, clock, usage = service([GeminiRateLimited("429", retry_after=7), GOOD])
    events, result = ask(svc)
    assert result is not None
    waits = [e for e in events if e["type"] == "ai_wait"]
    assert all(e["reason"] == "retry" for e in waits) and waits[0]["seconds"] == 7 and events[-1]["type"] == "ai_resume"
    assert [r["success"] for r in usage.rows] == [False, True] and usage.rows[0]["error"].startswith("429")


def test_429_without_a_delay_backs_off_exponentially_then_counts_as_the_daily_limit():
    svc, clock, usage = service([GeminiRateLimited("429")] * 4)
    start = clock.t
    events, result = ask(svc)
    assert result is None and svc.daily_hit and len(usage.rows) == 4  # 1 call + 3 retries, all logged
    assert [e["seconds"] for e in events if e["type"] == "ai_wait" and e["seconds"] in (2, 4, 8)][:3] == [2, 4, 8]
    assert clock.t - start == 14  # 2 + 4 + 8 seconds slept
    assert svc.stats()["daily_limit_hit"] is True and not svc.available


def test_auth_and_model_errors_stop_the_ai_at_once_without_retrying():
    for status in (401, 403, 404):
        svc, _, usage = service([GeminiError(f"HTTP {status}: model no longer available", status)] * 5)
        _, result = ask(svc)
        assert result is None and len(usage.rows) == 1 and not svc.available, status
        assert "model no longer available" in svc.stats()["stopped_reason"]
        ask(svc)
        assert len(usage.rows) == 1  # not asked again


def test_a_transient_503_is_retried_with_backoff_and_then_succeeds():
    svc, clock, usage = service([GeminiError("HTTP 503: high demand", 503), GOOD])
    start = clock.t
    events, result = ask(svc)
    assert result is not None and clock.t - start == 2
    assert [e["seconds"] for e in events if e["type"] == "ai_wait"] == [2] and [r["success"] for r in usage.rows] == [False, True]


def test_a_persistent_503_gives_up_on_that_email_only():
    svc, _, usage = service([GeminiError("HTTP 503", 503)] * 3 + [GOOD])
    _, result = ask(svc)
    assert result is None and len(usage.rows) == 3 and svc.failures == 1 and svc.available
    _, result = ask(svc)  # the next e-mail is still tried
    assert result is not None and svc.failures == 0


def test_three_failed_emails_in_a_row_stop_the_ai_for_the_sync():
    svc, _, usage = service([GeminiError("HTTP 400: invalid argument", 400)] * 6)
    for _ in range(2):
        ask(svc)
    assert svc.available
    ask(svc)
    assert svc.stopped_reason and not svc.available and len(usage.rows) == 3
    _, result = ask(svc)
    assert result is None and len(usage.rows) == 3


# ---- the limiter -------------------------------------------------------------------------------------------------


def test_per_minute_limit_pauses_streams_the_wait_and_resumes():
    svc, clock, usage = service([GOOD, GOOD, GOOD], rpm=2)
    ask(svc)
    ask(svc)
    events, result = ask(svc)  # third call inside the same minute
    assert result is not None
    waits = [e for e in events if e["type"] == "ai_wait"]
    assert waits and waits[0]["reason"] == "minute" and 55 <= waits[0]["seconds"] <= 61
    assert events[-1]["type"] == "ai_resume" and len(usage.rows) == 3


def test_a_call_after_the_window_has_passed_needs_no_wait():
    svc, clock, _ = service([GOOD, GOOD], rpm=1)
    ask(svc)
    clock.t += 61
    events, result = ask(svc)
    assert result is not None and events == []


def test_daily_limit_stops_calling_gemini_entirely():
    svc, _, usage = service([GOOD], rpd=5, used=5)
    events, result = ask(svc)
    assert result is None and events == [] and usage.rows == [] and svc.client.prompts == []
    assert svc.stats()["daily_limit_hit"] is True


def test_the_daily_count_comes_from_ai_usage_at_the_start_of_a_sync():
    svc, _, usage = service([GOOD], rpd=10, used=0)
    usage.today = 9
    svc.begin()
    assert svc.limiter.used_today() == 9 and svc.limiter.remaining_today() == 1
    ask(svc)
    assert not svc.available  # that was the 10th


def test_the_day_resets_at_midnight_los_angeles():
    # 2026-11-26 07:59 UTC = 23:59 on the 25th in Los Angeles (PST, UTC-8)
    svc, clock, _ = service([GOOD], rpd=3, used=3, now=ts(2026, 11, 26, 7, 59))
    assert svc.limiter.daily_exhausted()
    clock.t = ts(2026, 11, 26, 8, 1)  # 00:01 on the 26th in LA
    assert not svc.limiter.daily_exhausted() and svc.limiter.used_today() == 0


def test_reset_boundaries_and_dubai_display():
    now = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)
    assert day_start_utc(now) == datetime(2026, 11, 25, 8, 0, tzinfo=timezone.utc)
    assert next_reset_utc(now) == datetime(2026, 11, 26, 8, 0, tzinfo=timezone.utc)
    svc, _, _ = service([], now=now.timestamp())
    assert svc.stats()["resets_at_dubai"] == "12:00 PM"  # 08:00 UTC = 12:00 in Dubai


def test_summer_time_moves_the_reset_in_dubai():
    svc, _, _ = service([], now=ts(2026, 7, 10, 12))
    assert svc.stats()["resets_at_dubai"] == "11:00 AM"  # PDT, UTC-7 -> 07:00 UTC -> 11:00 in Dubai


def test_not_configured_means_no_calls_and_no_errors():
    svc = AiService(None, Limiter(8, 200), FakeUsage(), [])
    _, result = drive(svc.request(message_id="m", from_header="a@b.example", subject="s", body="b"))
    assert result is None and not svc.configured and not svc.available


def test_rpd_zero_disables_the_ai():
    svc, _, _ = service([GOOD], rpd=0)
    assert not svc.configured
    _, result = ask(svc)
    assert result is None and svc.client.prompts == []


def test_unreadable_usage_counts_as_ai_off_rather_than_risking_the_quota():
    class Broken(FakeUsage):
        def count_since(self, since):
            raise RuntimeError("db down")

    clock = Clock(ts(2026, 11, 25, 12))
    svc = AiService(FakeClient([GOOD]), Limiter(8, 200, clock=clock), Broken(), [], sleep=clock.sleep)
    svc.begin()
    assert not svc.available and svc.stopped_reason


# ---- the HTTP client ---------------------------------------------------------------------------------------------


class Resp:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body if body is not None else {}, headers or {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class Session:
    def __init__(self, resp):
        self.resp, self.calls = resp, []

    def post(self, url, **kw):
        self.calls.append((url, kw))
        return self.resp


OK_BODY = {"candidates": [{"content": {"parts": [{"text": GOOD}]}}], "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 5}}


def test_client_sends_the_key_in_a_header_never_the_url_and_parses_usage():
    s = Session(Resp(200, OK_BODY))
    out = GeminiClient("SECRET", "gemini-2.5-flash", session=s).generate("hi")
    url, kw = s.calls[0]
    assert "SECRET" not in url and kw["headers"]["x-goog-api-key"] == "SECRET"
    body = json.loads(kw["data"])
    assert body["generationConfig"]["responseMimeType"] == "application/json" and body["generationConfig"]["temperature"] == 0
    assert body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "minimal"}
    assert (out.text, out.tokens_in, out.tokens_out) == (GOOD, 11, 5)


def test_client_429_carries_the_retry_delay():
    err = {"error": {"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "32s"}]}}
    with pytest.raises(GeminiRateLimited) as e:
        GeminiClient("k", "m", session=Session(Resp(429, err))).generate("hi")
    assert e.value.retry_after == 32.0


def test_client_429_falls_back_to_the_retry_after_header():
    with pytest.raises(GeminiRateLimited) as e:
        GeminiClient("k", "m", session=Session(Resp(429, ValueError("no json"), {"Retry-After": "12"}))).generate("hi")
    assert e.value.retry_after == 12.0


@pytest.mark.parametrize("resp", [Resp(500, {"error": {"message": "boom"}}), Resp(200, {"candidates": []}), Resp(200, {"promptFeedback": {"blockReason": "SAFETY"}})])
def test_client_other_failures_raise_gemini_error(resp):
    with pytest.raises(GeminiError):
        GeminiClient("k", "m", session=Session(resp)).generate("hi")


def test_client_network_errors_are_gemini_errors():
    import requests

    class Boom:
        def post(self, *a, **k):
            raise requests.ConnectionError("down")

    with pytest.raises(GeminiError):
        GeminiClient("k", "m", session=Boom()).generate("hi")


# ---- the usage summary behind the meter --------------------------------------------------------------------------


def test_usage_summary_buckets_by_los_angeles_day_and_counts_failures():
    from app.routers.ai import usage_summary

    now = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)  # 04:00 on the 25th in LA
    rows = [
        {"called_at": "2026-11-25T09:00:00+00:00", "success": True, "tokens_in": 100, "tokens_out": 20},   # today (after 08:00 UTC)
        {"called_at": "2026-11-25T10:00:00+00:00", "success": False, "tokens_in": None, "tokens_out": None, "error": "HTTP 404: model gone"},
        {"called_at": "2026-11-25T07:59:00+00:00", "success": True, "tokens_in": 5, "tokens_out": 5},      # still the 24th in LA
        {"called_at": "2026-11-19T09:00:00+00:00", "success": True, "tokens_in": 1, "tokens_out": 1},      # oldest day shown
        {"called_at": "2026-11-18T09:00:00+00:00", "success": True, "tokens_in": 1, "tokens_out": 1},      # outside 7 days
    ]
    out = usage_summary(rows, now, rpd=200, rpm=8, model="gemini-2.5-flash", configured=True)
    assert (out["today"]["used"], out["today"]["failed"], out["today"]["remaining"]) == (2, 1, 198)
    assert (out["today"]["tokens_in"], out["today"]["tokens_out"]) == (100, 20)
    assert [d["date"] for d in out["days"]][0] == "2026-11-19" and out["days"][-1]["date"] == "2026-11-25" and len(out["days"]) == 7
    by = {d["date"]: d for d in out["days"]}
    assert by["2026-11-24"]["calls"] == 1 and by["2026-11-19"]["calls"] == 1 and by["2026-11-25"]["failed"] == 1
    assert out["last_error"] == {"at": "2026-11-25T10:00:00+00:00", "message": "HTTP 404: model gone"}
    assert out["today"]["resets_in_seconds"] == 20 * 3600  # 04:00 LA -> next LA midnight and out["today"]["resets_at_dubai"] == "12:00 PM"


def test_usage_summary_with_no_rows_is_all_zeros():
    from app.routers.ai import usage_summary

    out = usage_summary([], datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc), rpd=200, rpm=8, model="m", configured=False)
    assert out["today"]["used"] == 0 and all(d["calls"] == 0 for d in out["days"]) and out["configured"] is False


def test_flash_lite_regression_the_rejected_thinking_budget_is_never_sent():
    """Real case: gemini-3.5-flash-lite answered HTTP 400 to thinkingConfig.thinkingBudget."""
    s = Session(Resp(200, OK_BODY))
    GeminiClient("k", "gemini-3.5-flash-lite", session=s).generate("hi")
    assert "thinkingBudget" not in s.calls[0][1]["data"]


def test_an_empty_thinking_level_sends_no_thinking_config_at_all():
    s = Session(Resp(200, OK_BODY))
    GeminiClient("k", "m", thinking_level="", session=s).generate("hi")
    assert "thinkingConfig" not in json.loads(s.calls[0][1]["data"])["generationConfig"]
