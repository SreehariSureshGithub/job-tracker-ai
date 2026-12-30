"""Regression tests for issues found in the step 5/6 code review."""
import json

import pytest
from test_ai import GOOD, service
from test_backfill import OLD_SENT, store_after_a_sync_that_predates_sent_mail
from test_outbound import APPLIED, GLOBEX, followup
from test_sync import FakeSource, FakeStore, app, mail, run

from app import emails_repo, intake, sync
from app.gemini import GeminiClient, parse_result
from app.matcher import build_index, match_email, norm_company, prefilter
from app.prompting import known_names, redact

# ---- redaction must never change what an e-mail means -----------------------------------------------------------

REJECTION = "We will not be moving forward with your job application. Please do not reply. The talent team."


@pytest.mark.parametrize("sender", [
    "Do Not Reply <do-not-reply@acme.example>",
    "no-reply@greenhouse-mail.io",
    "LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>",
    "Talent Acquisition Team <talent.acquisition@acme.example>",
    "Careers <careers@acme.example>",
])
def test_role_and_mailer_names_are_not_treated_as_personal_names(sender):
    """Real defect: 'Do Not Reply' turned 'we will not be moving forward' into 'we will [name] be moving forward'."""
    assert redact(REJECTION, known_names([], sender)) == REJECTION


def test_personal_names_from_headers_are_still_removed():
    names = known_names([], "Priya Nair <priya.nair@acme.example>", "Sam Doe <sam.doe@example.com>")
    assert {"priya", "nair", "sam", "doe"} <= set(names)
    assert "Priya" not in redact("Thanks, Priya. Sam, see you then.", names)


@pytest.mark.parametrize("text", ["Interview on 2026-11-27 14:00 Dubai time", "on 27.11.2026 10:30", "slot: 2026/11/27 09:15"])
def test_a_date_followed_by_a_time_is_not_a_phone_number(text):
    """Real defect: '2026-11-27 14:00' became '[phone]:00', so the AI lost the interview time."""
    assert redact(text, []) == text


def test_real_phone_numbers_are_still_removed():
    assert redact("Call +971 50 123 4567 or (04) 123-4567", []) == "Call [phone] or [phone]"


# ---- Gemini answers ----------------------------------------------------------------------------------------------


def test_a_date_without_a_time_is_not_an_interview_time():
    r = parse_result(json.dumps({"classification": "Interview", "confidence": 0.9, "summary": "x", "interview_datetime": "2026-12-02"}))
    assert r.interview_at() is None


def test_answer_text_split_over_parts_is_joined_and_thoughts_are_skipped():
    from test_ai import Resp, Session

    body = {"candidates": [{"content": {"parts": [{"text": "internal reasoning", "thought": True},
                                                  {"text": GOOD[:20]}, {"text": GOOD[20:]}]}}]}
    out = GeminiClient("k", "m", session=Session(Resp(200, body))).generate("hi")
    assert out.text == GOOD and parse_result(out.text).classification == "Interview"


# ---- matching ----------------------------------------------------------------------------------------------------


def a(code, company, **kw):
    return {"app_code": code, "company": company, "role": kw.get("role", "AI Engineer"), "gmail_thread_ids": kw.get("threads", []),
            "contact": kw.get("contact"), "status": "Waiting for Reply"}


def test_placeholder_companies_are_never_matched_by_name():
    """Five real applications are 'Confidential...'; a rejection 'at Confidential' for some other job must not hit one."""
    idx = build_index([a("APP-031", "Confidential"), a("APP-069", "Confidential Company"), a("APP-063", "Confidential Careers")])
    m = match_email(idx, "x", "jobs-noreply@linkedin.com", "Your application to AI Engineer at Confidential", "Unfortunately ...")
    assert m.app_code is None and not m.candidates


def test_placeholder_company_applications_still_match_by_thread_and_contact():
    idx = build_index([a("APP-031", "Confidential", threads=["t1"], contact="hr@hidden.example")])
    assert match_email(idx, "t1", "x@y.example", "Hi", "b").app_code == "APP-031"
    assert match_email(idx, "n", "hr@hidden.example", "Hi", "b").app_code == "APP-031"


def test_notes_in_brackets_are_not_part_of_the_company_name():
    assert norm_company("Brine (client: US agentic AI company)") == "brine"
    assert norm_company("stafflink.ae (recruiter; client in Abu Dhabi)") == "stafflink ae"
    idx = build_index([a("APP-098", "stafflink.ae (recruiter; client in Abu Dhabi)"), a("APP-083", "Brine (client: US agentic AI company)")])
    # before: any *abudhabi* / *agentic* sender domain matched these by substring
    assert prefilter(idx, "x", "news@abudhabi-events.example") is None
    assert prefilter(idx, "x", "team@agentic.example") is None
    assert match_email(idx, "n", "x@mailer.example", "Update from Brine", "b").app_code == "APP-083"


# ---- storage -----------------------------------------------------------------------------------------------------


def test_nul_characters_are_stripped_before_writing():
    """Postgres rejects NUL in text and jsonb: such an e-mail would fail on every sync."""
    assert emails_repo._clean({"subject": "a\x00b", "payload": {"x": ["c\x00"]}, "n": 1}) == {"subject": "ab", "payload": {"x": ["c"]}, "n": 1}


def test_a_per_message_server_error_in_a_gmail_batch_is_retried_not_fatal(monkeypatch):
    import time

    from test_gmail_source import FakeService, err

    from app import gmail

    monkeypatch.setattr(time, "sleep", lambda s: None)
    svc = FakeService({"b": [err(500), None]})
    assert set(gmail.GmailSource(svc)._batch_get(["a", "b"], format="metadata")) == {"a", "b"}


# ---- runs that end early or partly fail --------------------------------------------------------------------------


def test_a_sync_cut_short_after_a_follow_up_still_gets_it_counted_next_time(monkeypatch):
    """Closing the tab stops the generator at a progress event; the end-of-run bookkeeping never runs."""
    monkeypatch.setattr(sync, "CHUNK", 1)
    store = store_after_a_sync_that_predates_sent_mail()
    gen = sync.run_sync(store, FakeSource(OLD_SENT), own_address="me@example.com", now=sync.datetime(2026, 11, 25, 9, tzinfo=sync.timezone.utc))
    for ev in gen:
        if ev["type"] == "progress" and ev["done"] == 2:
            break
    gen.close()  # the abort
    assert not sync.is_running(store.user_id) and store.state[sync.KEY_FU_DIRTY]["codes"] == ["APP-001"]
    assert store.apps["APP-001"]["follow_up_count"] == 0
    run(store, FakeSource(OLD_SENT))  # next sync: picks up the rest and counts from complete data
    assert store.apps["APP-001"]["follow_up_count"] == 2 and store.state[sync.KEY_FU_DIRTY]["codes"] == []


def test_one_failing_email_elsewhere_does_not_block_follow_up_counting(monkeypatch):
    store = FakeStore([GLOBEX(), app("APP-002", "Initech", threads=["other"])])
    original = intake.clean_body
    monkeypatch.setattr(intake, "clean_body", lambda t, h: (_ for _ in ()).throw(RuntimeError("boom")) if t == "BOOM" else original(t, h))
    poison = mail("bad", "other", "hr@initech.example", "Hi", "BOOM", at="2026-11-20T08:00:00+00:00")
    _, done = run(store, FakeSource([APPLIED, followup("s1", 14), poison]))
    assert done["summary"]["errors"] == 1
    assert store.apps["APP-001"]["follow_up_count"] == 1  # Globex's threads are complete: counted
    assert store.state[sync.KEY_FU_DIRTY]["codes"] == []


def test_a_failing_email_on_the_applications_own_thread_holds_its_count_back(monkeypatch):
    store = FakeStore([GLOBEX()])
    original = intake.clean_body
    monkeypatch.setattr(intake, "clean_body", lambda t, h: (_ for _ in ()).throw(RuntimeError("boom")) if t == "BOOM" else original(t, h))
    reply = mail("r1", "t0", "hr@globex.example", "Re: Application", "BOOM", at="2026-11-13T08:00:00+00:00")  # might close the window
    run(store, FakeSource([APPLIED, followup("s1", 12), reply, followup("s2", 18)]))
    assert store.apps["APP-001"]["follow_up_count"] == 0 and store.state[sync.KEY_FU_DIRTY]["codes"] == ["APP-001"]


def test_the_backlog_stops_fetching_once_the_ai_quota_is_spent(monkeypatch):
    monkeypatch.setattr(sync, "CHUNK", 1)
    apps = [app("APP-001", "Globex", threads=["t1", "t2", "t3"])]
    store = FakeStore(apps)
    unsure = "Thanks for the interview yesterday. We will get back to you soon."
    mails = []
    for i in (1, 2, 3):
        store.emails[f"old{i}"] = {"gmail_message_id": f"old{i}", "gmail_thread_id": f"t{i}", "app_code": "APP-001", "from_address": "hr@globex.example",
                                   "subject": "Hello", "received_at": f"2026-11-2{i}T08:00:00+00:00", "classification": "Unknown", "confidence": 0.3,
                                   "summary": "old", "summary_source": "pending", "needs_review": False, "direction": "in"}
        mails.append(mail(f"old{i}", f"t{i}", "hr@globex.example", "Hello", unsure, at=f"2026-11-2{i}T08:00:00+00:00"))
    svc, _, usage = service([json.dumps({"classification": "Recruiter Reply", "confidence": 0.9, "summary": "x"})], rpd=1)
    src = FakeSource(mails)
    list(sync.run_sync(store, src, own_address="me@example.com", now=svc.limiter._now(), ai=svc))
    assert len(usage.rows) == 1 and src.fetched == ["old1"]  # not old2/old3: no quota left to spend on them


def test_the_away_panel_keeps_the_newest_items_and_is_saved_as_replies_arrive(monkeypatch):
    monkeypatch.setattr(sync, "MAX_AWAY_ITEMS", 2)
    reject = "Unfortunately we will not be moving forward with your application."
    store = FakeStore([app("APP-001", "Globex", threads=["t1", "t2", "t3"])],
                      state={sync.KEY_AWAY: {"since": "x", "items": [{"gmail_message_id": "old"}]}})
    gen = sync.run_sync(store, FakeSource([mail("m1", "t1", "hr@globex.example", "x", reject, at="2026-11-21T08:00:00+00:00"),
                                           mail("m2", "t2", "hr@globex.example", "y", reject, at="2026-11-22T08:00:00+00:00")]),
                        own_address="me@example.com", now=sync.datetime(2026, 11, 25, 9, tzinfo=sync.timezone.utc))
    for ev in gen:
        if ev["type"] == "progress" and ev["done"] == 1:
            break
    gen.close()
    assert [i["gmail_message_id"] for i in store.state[sync.KEY_AWAY]["items"]] == ["old", "m1"]  # saved before the abort
    run(store, FakeSource([mail("m2", "t2", "hr@globex.example", "y", reject, at="2026-11-22T08:00:00+00:00")]))
    assert [i["gmail_message_id"] for i in store.state[sync.KEY_AWAY]["items"]] == ["m1", "m2"]  # newest kept
