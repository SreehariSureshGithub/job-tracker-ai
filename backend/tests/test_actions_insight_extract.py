"""Action panel, weekly insight and job-posting extraction."""
import json
from datetime import date, datetime, timezone

import pytest
from test_ai import service

from app import actions, extract, insights, stats

TODAY = date(2026, 11, 26)  # a Thursday; the week started Monday 23 Nov


def row(code, *, platform="Direct Email", status="Waiting for Reply", applied="2026-11-10", last_fu=None, display=None, **kw):
    return {"app_code": code, "company": f"Co {code}", "role": "AI Engineer", "platform": platform, "status": status,
            "display_status": display or status, "date_applied": applied, "last_follow_up_date": last_fu,
            "follow_up_count": 1 if last_fu else 0, "updated_at": "v1", "contact": "hr@co.example", **kw}


# ---- follow-ups due ----------------------------------------------------------------------------------------------


def test_follow_ups_due_counts_from_the_last_contact_and_only_direct_email_waiting():
    rows = [
        row("A", applied="2026-11-10"),                          # 16 days: due
        row("B", applied="2026-11-10", last_fu="2026-11-24"),    # followed up 2 days ago: not due
        row("C", applied="2026-11-19"),                          # exactly 7 days: due
        row("D", applied="2026-11-20"),                          # 6 days: not yet
        row("E", platform="LinkedIn"),                           # not Direct Email
        row("F", status="Rejected"),                             # not waiting
    ]
    due = actions.follow_ups_due(rows, TODAY, 7)
    assert [(d["app_code"], d["days_since"]) for d in due] == [("A", 16), ("C", 7)]
    assert due[0]["last_contact"] == "2026-11-10"


def test_upcoming_interviews_soonest_first_and_scheduled_without_a_time():
    now = datetime(2026, 11, 26, 8, 0, tzinfo=timezone.utc)
    rows = [
        row("A", status="Interview Scheduled", interview_at="2026-12-02T11:00:00+00:00"),
        row("B", status="Interview Scheduled", interview_at="2026-11-28T06:00:00+00:00"),
        row("C", status="Interview Scheduled", interview_at="2026-11-20T06:00:00+00:00"),  # past
        row("D", status="Interview Scheduled"),                                              # no time yet
        row("E", status="Rejected", interview_at="2026-12-01T06:00:00+00:00"),              # rejected since
    ]
    out = actions.upcoming_interviews(rows, now)
    assert [i["app_code"] for i in out["timed"]] == ["B", "A"] and [i["app_code"] for i in out["untimed"]] == ["D"]


# ---- weekly insight ----------------------------------------------------------------------------------------------


ROWS = [row(f"A{i}", platform="LinkedIn", applied="2026-11-24", status="Under Review" if i < 3 else "Waiting for Reply") for i in range(6)] + \
       [row(f"B{i}", platform="Indeed", applied="2026-11-17") for i in range(5)] + [row("C0", applied="2026-11-10")]


def test_the_numbers_are_aggregates_only():
    n = insights.numbers(ROWS, TODAY, 7)
    assert n["applied_this_week"] == 6 and n["applied_last_week"] == 5 and n["best_platform"] == "LinkedIn"
    assert n["best_platform_reply_percent"] == 50 and n["follow_ups_due"] == 1
    assert all(isinstance(v, (int, float, str)) or v is None for v in n.values())  # no names, no e-mail text


def test_template_insight_uses_only_the_numbers():
    text = insights.template(insights.numbers(ROWS, TODAY, 7))
    assert text.startswith("You've sent 6 applications this week, up from 5 last week.") and "1 Direct Email follow-up is due" in text


def test_an_ai_insight_with_a_made_up_number_is_rejected():
    n = insights.numbers(ROWS, TODAY, 7)
    assert insights.parse_insight(json.dumps({"insight": "LinkedIn replies most: 50% of 6 applications."}), n)
    with pytest.raises(ValueError, match="made-up"):
        insights.parse_insight(json.dumps({"insight": "Your reply rate jumped 37% this week."}), n)


class State:
    def __init__(self):
        self.s = {}

    def get_state(self, k):
        return self.s.get(k)

    def set_state(self, k, v):
        self.s[k] = v


def test_insight_is_ai_written_when_possible_then_cached_for_the_week():
    svc, _, usage = service([json.dumps({"insight": "6 applications this week, up from 5: keep going."})])
    st = State()
    out = insights.get_insight(st, ROWS, TODAY, 7, svc)
    assert out["source"] == "ai" and out["week"] == "2026-11-23" and usage.rows[0]["purpose"] == "insight:v1"
    again = insights.get_insight(st, ROWS, TODAY, 7, svc)
    assert again == out and len(usage.rows) == 1  # cached: no second call this week


def test_insight_falls_back_to_the_template_without_ai_or_with_a_bad_answer():
    out = insights.get_insight(State(), ROWS, TODAY, 7, None)
    assert out["source"] == "template" and out["text"]
    svc, _, _ = service([json.dumps({"insight": "Up 99% this week!"})] * 2)
    out2 = insights.get_insight(State(), ROWS, TODAY, 7, svc)
    assert out2["source"] == "template"


def test_the_insight_uses_exactly_the_dashboard_numbers():
    """The sentence must agree with the stat cards (stats.overview) and the Today tile (actions.follow_ups_due)."""
    rows = ROWS + [row(f"D{i}", applied="2026-11-01") for i in range(11)]  # 12 Direct Email follow-ups due in total
    n = insights.numbers(rows, TODAY, 7)
    ov = stats.overview(rows, TODAY)
    assert n["follow_ups_due"] == len(actions.follow_ups_due(rows, TODAY, 7)) == 12
    assert n["applications_total"] == ov["total"] and n["replies_total"] == ov["replies"]
    assert n["applied_this_week"] == ov["this_week"] and n["in_progress"] == ov["in_progress"]
    assert n["ghosted"] == ov["ghosted"] and n["rejected"] == ov["rejected"] and n["offers"] == ov["offers"]
    assert f"{n['response_rate_percent']:.1f}" == f"{ov['response_rate'] * 100:.1f}"  # what the card prints
    text = insights.get_insight(State(), rows, TODAY, 7, None)["text"]
    assert "12 Direct Email follow-ups are due" in text


def test_a_cached_insight_is_rewritten_when_the_dashboard_numbers_change():
    st = State()
    first = insights.get_insight(st, ROWS, TODAY, 7, None)
    assert "1 Direct Email follow-up is due" in first["text"]
    more = ROWS + [row("D0", applied="2026-11-01"), row("D1", applied="2026-11-02")]
    second = insights.get_insight(st, more, TODAY, 7, None)  # same week, new numbers: not the stale sentence
    assert "3 Direct Email follow-ups are due" in second["text"] and second["numbers"]["follow_ups_due"] == 3
    assert insights.get_insight(st, more, TODAY, 7, None) == second  # unchanged numbers: cached


def test_an_ai_insight_may_quote_the_one_decimal_response_rate():
    n = insights.numbers(ROWS, TODAY, 7)
    rate = f"{n['response_rate_percent']:.1f}"
    assert insights.parse_insight(json.dumps({"insight": f"{rate}% of applications got a reply."}), n)
    with pytest.raises(ValueError, match="made-up"):
        insights.parse_insight(json.dumps({"insight": "12.7% of applications got a reply."}), n)


def test_what_the_insight_prompt_contains_is_only_the_numbers():
    svc, _, _ = service([json.dumps({"insight": "6 this week."})])
    insights.get_insight(State(), ROWS, TODAY, 7, svc)
    prompt = svc.client.prompts[0]
    assert "Co A0" not in prompt and "hr@co.example" not in prompt and '"applied_this_week": 6' in prompt


# ---- extraction: URL safety ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("url,ips", [
    ("http://127.0.0.1/admin", ["127.0.0.1"]),
    ("http://localhost:8000/", ["127.0.0.1"]),
    ("http://internal.example/", ["10.0.0.5"]),
    ("http://metadata.example/", ["169.254.169.254"]),
    ("http://v6.example/", ["::1"]),
    ("http://mapped.example/", ["::ffff:192.168.1.1"]),
    ("http://mixed.example/", ["93.184.216.34", "192.168.0.10"]),  # one private answer is enough to refuse
])
def test_private_and_internal_addresses_are_refused(url, ips):
    with pytest.raises(extract.ExtractError):
        extract.check_url(url, resolve=lambda h: ips)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x.example/a", "http://user:pw@x.example/", "http://x.example:6379/", "javascript:alert(1)"])
def test_only_plain_web_urls_are_allowed(url):
    with pytest.raises(extract.ExtractError):
        extract.check_url(url, resolve=lambda h: ["93.184.216.34"])


def test_a_public_url_is_allowed():
    assert extract.check_url("https://careers.globex.example/jobs/1", resolve=lambda h: ["93.184.216.34"])


class R:
    def __init__(self, status, body=b"", headers=None, encoding="utf-8"):
        self.status_code, self._body, self.headers, self.encoding = status, body, headers or {"Content-Type": "text/html"}, encoding

    def iter_content(self, n):
        yield self._body


class S:
    def __init__(self, responses):
        self.responses, self.urls = list(responses), []

    def get(self, url, **kw):
        assert kw["allow_redirects"] is False
        self.urls.append(url)
        return self.responses.pop(0)


def test_a_redirect_to_a_private_address_is_refused():
    ips = {"jobs.example": ["93.184.216.34"], "evil.example": ["10.0.0.1"]}
    s = S([R(302, headers={"Location": "http://evil.example/x"})])
    with pytest.raises(extract.ExtractError):
        extract.fetch_page("https://jobs.example/1", session=s, resolve=lambda h: ips[h])
    assert s.urls == ["https://jobs.example/1"]


def test_redirects_are_followed_a_few_times_then_refused():
    s = S([R(302, headers={"Location": "/next"})] * 10)
    with pytest.raises(extract.ExtractError, match="Too many"):
        extract.fetch_page("https://jobs.example/1", session=s, resolve=lambda h: ["93.184.216.34"])


def test_non_html_and_errors_are_refused():
    with pytest.raises(extract.ExtractError):
        extract.fetch_page("https://jobs.example/cv.pdf", session=S([R(200, headers={"Content-Type": "application/pdf"})]),
                           resolve=lambda h: ["93.184.216.34"])
    with pytest.raises(extract.ExtractError, match="999"):
        extract.fetch_page("https://www.linkedin.com/jobs/view/1", session=S([R(999)]), resolve=lambda h: ["93.184.216.34"])


# ---- extraction: fields --------------------------------------------------------------------------------------------


JSONLD = """<html><head><title>x</title><script type="application/ld+json">
{"@context":"https://schema.org","@type":"JobPosting","title":"Machine Learning Engineer",
 "hiringOrganization":{"@type":"Organization","name":"Globex"},
 "jobLocation":{"@type":"Place","address":{"addressLocality":"Dubai","addressCountry":"United Arab Emirates"}}}
</script></head><body>...</body></html>"""


def test_structured_job_data_in_the_page_is_used_without_ai():
    out = extract.extract(url="https://careers.globex.example/1", fetch=lambda u: (u, JSONLD))
    assert out["fields"] == {"company": "Globex", "role": "Machine Learning Engineer", "location": "Dubai, United Arab Emirates",
                             "platform": "Company Website"} and out["source"] == "page"


def test_linkedin_title_pattern():
    html = "<html><head><meta property='og:title' content='Globex hiring AI Engineer in Dubai, United Arab Emirates | LinkedIn'></head></html>"
    out = extract.extract(url="https://www.linkedin.com/jobs/view/1", fetch=lambda u: (u, html))
    assert out["fields"] == {"company": "Globex", "role": "AI Engineer", "location": "Dubai, United Arab Emirates", "platform": "LinkedIn"}


def test_pasted_text_goes_to_the_ai_redacted_and_the_answer_is_validated():
    svc, _, usage = service([json.dumps({"company": "Hooli", "role": "Data Engineer", "location": "Abu Dhabi", "platform": "Bayt"})])
    text = "Hooli is hiring a Data Engineer in Abu Dhabi. Contact priya@hooli.example or +971 50 123 4567."
    out = extract.extract(text=text, ai=svc)
    assert out["fields"] == {"company": "Hooli", "role": "Data Engineer", "location": "Abu Dhabi", "platform": "Bayt"} and out["source"] == "ai"
    sent = svc.client.prompts[0]
    assert "priya@" not in sent and "+971" not in sent and usage.rows[0]["purpose"] == "extract:v1"


def test_without_ai_pasted_text_gets_an_honest_note_and_nothing_invented():
    out = extract.extract(text="Some posting text", ai=None)
    assert out["fields"]["company"] is None and out["source"] == "none" and "AI is unavailable" in out["note"]


def test_an_invalid_platform_from_the_ai_is_dropped():
    svc, _, _ = service([json.dumps({"company": "Hooli", "role": "X", "location": None, "platform": "Monster"})])
    assert extract.extract(text="t", ai=svc)["fields"]["platform"] == "Other"


def test_nothing_to_read_is_an_error():
    with pytest.raises(extract.ExtractError):
        extract.extract()
