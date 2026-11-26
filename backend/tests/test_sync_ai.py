"""The AI fallback inside the sync: only for mail the rules are unsure about, never for sent mail, never required."""
import json

from test_ai import GOOD, Clock, FakeClient, FakeUsage, drive, service  # noqa: F401
from test_sync import FakeSource, FakeStore, app, mail, run

from app import sync
from app.prompting import email_part
from app.ai import AiService
from app.ai_limiter import Limiter
from app.gemini import GeminiError, GeminiRateLimited

UNSURE = "Thanks for the interview yesterday. We will get back to you soon."  # rules: weak 'interview' only
# The same, but stating a time (an interview time is only kept when the e-mail itself states its date).
UNSURE_DATED = "Thanks for the interview yesterday. Could we speak again on 27 November at 2 pm? We will confirm soon."
REJECT = "Unfortunately we will not be moving forward with your application."


def ai_json(cls, conf=0.93, summary="The employer replied.", action=None, when=None):
    return json.dumps({"classification": cls, "confidence": conf, "summary": summary, "action_needed": action, "interview_datetime": when})


def go(apps, mails, outcomes, *, rpd=200, rpm=8, used=0, store=None):
    svc, clock, usage = service(outcomes, rpd=rpd, rpm=rpm, used=used)
    store = store or FakeStore(apps)
    events = list(sync.run_sync(store, FakeSource(mails), own_address="me@example.com", now=svc.limiter._now(), ai=svc))
    return store, svc, usage, events, events[-1]


def unsure_mail(mid="m1", thread="t1", frm="hr@globex.example", at="2026-11-24T08:00:00+00:00", body=UNSURE):
    return mail(mid, thread, frm, "Hello", body, at=at)


# ---- using the answer --------------------------------------------------------------------------------------------


def test_an_unsure_reply_is_resolved_by_the_ai_and_the_status_follows():
    store, svc, usage, _, done = go([app("APP-001", "Globex", threads=["t1"])], [unsure_mail(body=UNSURE_DATED)],
                                    [ai_json("Interview", 0.93, "They invite you to interview.", "Reply with availability", "2026-11-27T14:00:00+04:00")])
    a = store.apps["APP-001"]
    assert a["status"] == "Interview Scheduled" and a["latest_reply_summary"] == "They invite you to interview."
    assert a["interview_at"] == "2026-11-27T14:00:00+04:00" and a["updated_by"] == "app"
    row = store.emails["m1"]
    assert (row["classification"], row["summary_source"], row["confidence"]) == ("Interview", "ai", 0.93)
    assert done["summary"]["by_ai"] == 1 and done["away"][0]["action_needed"] == "Reply with availability"
    assert len(usage.rows) == 1 and usage.rows[0]["purpose"] == "classify:v3"


def test_a_confident_rule_answer_never_calls_the_ai():
    store, svc, usage, _, done = go([app("APP-001", "Globex", threads=["t1"])], [unsure_mail(body=REJECT)], [ai_json("Interview")])
    assert svc.client.prompts == [] and usage.rows == []
    assert store.apps["APP-001"]["status"] == "Rejected" and store.emails["m1"]["summary_source"] == "rules"


def test_a_low_confidence_ai_answer_is_recorded_but_changes_nothing():
    store, _, _, _, _ = go([app("APP-001", "Globex", threads=["t1"])], [unsure_mail()], [ai_json("Interview", 0.5)])
    assert store.updates == [] and store.apps["APP-001"]["status"] == "Waiting for Reply"
    row = store.emails["m1"]
    assert (row["classification"], row["summary_source"]) == ("Interview", "ai")  # the AI looked: not 'pending' again


def test_the_ai_calling_it_irrelevant_unlinks_it_and_raises_nothing():
    store, _, _, _, _ = go([app("APP-001", "Globex", threads=["t1"])], [unsure_mail()], [ai_json("Irrelevant", 0.95)])
    assert store.emails["m1"]["app_code"] is None and store.updates == [] and store.review == []


def test_ai_rejection_obeys_the_same_coexistence_rules_as_the_rules():
    apps = [app("APP-001", "Globex", status="Interview Scheduled", threads=["t1"], by="user")]
    store, _, _, _, _ = go(apps, [unsure_mail()], [ai_json("Rejection", 0.95)], store=FakeStore(apps, actors={"APP-001": "user"}))
    assert store.apps["APP-001"]["status"] == "Interview Scheduled"
    assert [r["type"] for r in store.review] == ["blocked_status_change"]


def test_an_interview_time_is_never_overwritten_and_never_written_to_a_locked_row():
    apps = [app("APP-001", "Globex", threads=["t1"]), app("APP-002", "Initech", threads=["t2"], locked=True)]
    apps[0]["interview_at"] = "2026-12-01T10:00:00+04:00"
    store, _, _, _, _ = go(apps, [unsure_mail("m1", "t1"), unsure_mail("m2", "t2", "hr@initech.example")],
                           [ai_json("Interview", 0.93, "x", None, "2026-11-27T14:00:00+04:00")] * 2)
    assert store.apps["APP-001"]["interview_at"] == "2026-12-01T10:00:00+04:00"
    assert store.apps["APP-002"].get("interview_at") is None and store.apps["APP-002"]["status"] == "Waiting for Reply"


# ---- AI is optional: the sync works without it -------------------------------------------------------------------


def test_without_ai_everything_still_works_and_unsure_mail_stays_pending():
    apps = [app("APP-001", "Globex", threads=["t1", "t2"])]
    store = FakeStore(apps)
    events = list(sync.run_sync(store, FakeSource([unsure_mail("m1", "t1"), unsure_mail("m2", "t2", body=REJECT)]),
                                own_address="me@example.com", now=service([])[0].limiter._now(), ai=None))
    assert store.emails["m1"]["summary_source"] == "pending" and store.apps["APP-001"]["status"] == "Rejected"
    assert events[-1]["summary"]["ai"] == {"configured": False} and events[-1]["summary"]["pending_left"] == 1


def test_at_quota_zero_rules_still_apply_and_the_rest_waits_for_tomorrow():
    store, svc, usage, _, done = go([app("APP-001", "Globex", threads=["t1", "t2"])],
                                    [unsure_mail("m1", "t1"), unsure_mail("m2", "t2", body=REJECT)], [ai_json("Interview")], rpd=5, used=5)
    assert svc.client.prompts == [] and usage.rows == []
    assert store.apps["APP-001"]["status"] == "Rejected"  # rules always apply
    assert store.emails["m1"]["summary_source"] == "pending"
    ai = done["summary"]["ai"]
    assert ai["daily_limit_hit"] is True and ai["resets_at_dubai"] == "12:00 PM" and done["summary"]["pending_left"] == 1


def test_a_bad_ai_answer_twice_falls_back_to_the_rules():
    store, _, _, _, done = go([app("APP-001", "Globex", threads=["t1"])], [unsure_mail()], ["nope", "still nope"])
    assert store.emails["m1"]["summary_source"] == "pending" and done["type"] == "done"


def test_429_everywhere_ends_as_the_daily_limit_and_the_sync_still_finishes():
    store, svc, _, events, done = go([app("APP-001", "Globex", threads=["t1"])], [unsure_mail()], [GeminiRateLimited("429")] * 4)
    assert done["type"] == "done" and svc.daily_hit and store.emails["m1"]["summary_source"] == "pending"
    assert any(e["type"] == "ai_wait" and e["reason"] == "retry" for e in events)


def test_a_wrong_model_stops_the_ai_at_once_with_the_reason_in_the_summary():
    mails = [unsure_mail(f"m{i}", f"t{i}", at=f"2026-11-2{i}T08:00:00+00:00") for i in range(1, 4)]
    store, svc, usage, _, done = go([app("APP-001", "Globex", threads=["t1", "t2", "t3"])], mails,
                                    [GeminiError("HTTP 404: model gemini-2.5-flash is no longer available", 404)] * 5)
    assert len(usage.rows) == 1 and done["type"] == "done"
    assert "no longer available" in done["summary"]["ai"]["stopped_reason"] and done["summary"]["pending"] == 3


def test_an_unexpected_ai_crash_never_fails_the_sync():
    store, _, _, _, done = go([app("APP-001", "Globex", threads=["t1"])], [unsure_mail()], [RuntimeError("boom")])
    assert done["type"] == "done" and done["summary"]["errors"] == 0 and store.emails["m1"]["summary_source"] == "pending"


def test_three_failed_emails_in_a_row_stop_asking():
    mails = [unsure_mail(f"m{i}", f"t{i}", at=f"2026-11-2{i}T08:00:00+00:00") for i in range(1, 6)]
    store, svc, usage, _, done = go([app("APP-001", "Globex", threads=[f"t{i}" for i in range(1, 6)])], mails,
                                    [GeminiError("HTTP 400: invalid argument", 400)] * 20)
    assert svc.stopped_reason and len(usage.rows) == 3 and done["type"] == "done"
    assert done["summary"]["pending"] == 5


# ---- sent mail and privacy ---------------------------------------------------------------------------------------


def test_sent_mail_never_reaches_the_ai():
    apps = [app("APP-001", "Globex", threads=["t1"])]
    sent = mail("s1", "t1", "Me <me@example.com>", "Following up", "Interview? Unfortunately availability?", at="2026-11-20T08:00:00+00:00",
                labels=("SENT",), to="hr@globex.example")
    store, svc, usage, _, _ = go(apps, [sent], [ai_json("Interview")])
    assert svc.client.prompts == [] and usage.rows == []
    assert store.emails["s1"]["summary_source"] == "rules" and store.emails["s1"]["direction"] == "out"


def test_what_the_sync_sends_is_redacted():
    body = UNSURE + " Call me on +971 50 123 4567 or mail priya@globex.example.\nBest regards,\nPriya Nair\nHead of Talent"
    store, svc, _, _, _ = go([app("APP-001", "Globex", threads=["t1"])],
                             [mail("m1", "t1", "Priya Nair <priya@globex.example>", "Hello Priya", body, at="2026-11-24T08:00:00+00:00")],
                             [ai_json("Recruiter Reply", 0.9)])
    sent = svc.client.prompts[0]
    for leaked in ("+971", "priya@", "Priya", "Nair", "Head of Talent", "sam"):
        assert leaked.lower() not in sent.lower().split("<<<email\n")[-1], leaked
    assert "Sender domain: globex.example" in sent


# ---- priority and pacing -----------------------------------------------------------------------------------------


def test_when_quota_is_low_unmatched_replies_come_before_tracked_ones_before_platform_mail():
    # two Globex applications: a company-domain mail on an unknown thread fits both, so it stays unmatched
    apps = [app("APP-001", "Globex", threads=["tracked"]), app("APP-002", "Globex", role="Data Analyst")]
    mails = [
        unsure_mail("plat", "p1", "Careers <noreply@candidates.workablemail.com>", at="2026-11-20T08:00:00+00:00"),  # platform, no match
        unsure_mail("trk", "tracked", "hr@globex.example", at="2026-11-21T08:00:00+00:00"),                          # tracked application
        unsure_mail("unm", "u1", "someone@globex.example", at="2026-11-22T08:00:00+00:00"),                          # ambiguous: unmatched
    ]
    # rpd=1: exactly one call. The unmatched-but-job-related one must get it, though it is the newest.
    store, svc, usage, _, done = go(apps, mails, [ai_json("Recruiter Reply", 0.9)], rpd=1)
    assert len(usage.rows) == 1 and usage.rows[0]["gmail_message_id"] == "unm"
    ai_ids = [i for i, e in store.emails.items() if e["summary_source"] == "ai"]
    assert ai_ids == ["unm"] and {i for i, e in store.emails.items() if e["summary_source"] == "pending"} == {"plat", "trk"}


def test_tracked_replies_beat_platform_notifications():
    apps = [app("APP-001", "Globex", threads=["tracked"])]
    mails = [unsure_mail("plat", "p1", "Careers <noreply@candidates.workablemail.com>", at="2026-11-20T08:00:00+00:00"),
             unsure_mail("trk", "tracked", "hr@globex.example", at="2026-11-21T08:00:00+00:00")]
    store, _, _, _, _ = go(apps, mails, [ai_json("Recruiter Reply", 0.9)], rpd=1)
    assert store.emails["trk"]["summary_source"] == "ai" and store.emails["plat"]["summary_source"] == "pending"


def test_the_per_minute_pause_is_streamed_through_the_sync_and_it_resumes():
    apps = [app("APP-001", "Globex", threads=["t1", "t2", "t3"])]
    mails = [unsure_mail(f"m{i}", f"t{i}", at=f"2026-11-2{i}T08:00:00+00:00") for i in (1, 2, 3)]
    store, svc, usage, events, done = go(apps, mails, [ai_json("Recruiter Reply", 0.9)] * 3, rpm=2)
    waits = [e for e in events if e["type"] == "ai_wait"]
    assert waits and waits[0]["reason"] == "minute" and any(e["type"] == "ai_resume" for e in events)
    assert len(usage.rows) == 3 and done["summary"]["by_ai"] == 3


# ---- the pending backlog -----------------------------------------------------------------------------------------


def pending_row(mid="old1", thread="t1", frm="hr@globex.example", subject="Hello", at="2026-11-22T08:00:00+00:00", app_code="APP-001"):
    return {"gmail_message_id": mid, "gmail_thread_id": thread, "app_code": app_code, "from_address": frm, "subject": subject,
            "received_at": at, "classification": "Unknown", "confidence": 0.3, "summary": "old", "summary_source": "pending",
            "needs_review": False, "direction": "in"}


def test_pending_mail_from_earlier_syncs_is_resolved_first_when_ai_is_available():
    apps = [app("APP-001", "Globex", threads=["t1"])]
    store = FakeStore(apps)
    store.emails["old1"] = pending_row()
    mails = [mail("old1", "t1", "hr@globex.example", "Hello", UNSURE, at="2026-11-22T08:00:00+00:00")]
    _, svc, _, events, done = go(apps, mails, [ai_json("Interview", 0.93, "Invite.", None, None)], store=store)
    assert store.apps["APP-001"]["status"] == "Interview Scheduled"
    row = store.emails["old1"]
    assert (row["classification"], row["summary_source"], row["summary"]) == ("Interview", "ai", "Invite.")
    assert [u[0] for u in store.email_updates] == ["old1"]          # updated in place, not inserted again
    assert done["summary"]["backlog_resolved"] == 1 and done["summary"]["pending_left"] == 0
    assert [e for e in events if e["type"] == "listed"][0]["backlog"] == 1


def test_junk_in_the_backlog_is_closed_for_free_without_fetching_or_calling_the_ai():
    apps = [app("APP-001", "Globex")]
    store = FakeStore(apps)
    store.emails["junk"] = pending_row("junk", "tz", "LinkedIn <jobs-noreply@linkedin.com>", "See who viewed your profile", app_code=None)
    src = FakeSource([mail("junk", "tz", "LinkedIn <jobs-noreply@linkedin.com>", "See who viewed your profile", "x")])
    svc, _, usage = service([ai_json("Interview")])
    list(sync.run_sync(store, src, own_address="me@example.com", now=svc.limiter._now(), ai=svc))
    assert store.emails["junk"]["classification"] == "Irrelevant" and store.emails["junk"]["summary_source"] == "rules"
    assert src.fetched == [] and usage.rows == []


def test_the_backlog_waits_when_there_is_no_quota_and_nothing_is_fetched():
    apps = [app("APP-001", "Globex", threads=["t1"])]
    store = FakeStore(apps)
    store.emails["old1"] = pending_row()
    src = FakeSource([mail("old1", "t1", "hr@globex.example", "Hello", UNSURE, at="2026-11-22T08:00:00+00:00")])
    svc, _, usage = service([ai_json("Interview")], rpd=5, used=5)
    events = list(sync.run_sync(store, src, own_address="me@example.com", now=svc.limiter._now(), ai=svc))
    assert src.fetched == [] and store.emails["old1"]["summary_source"] == "pending" and events[-1]["summary"]["pending_left"] == 1


def test_backlog_mail_older_than_the_applications_last_update_changes_nothing_but_its_own_row():
    apps = [app("APP-001", "Globex", threads=["t1"], last="2026-11-23")]
    store = FakeStore(apps)
    store.emails["old1"] = pending_row(at="2026-11-12T08:00:00+00:00")
    mails = [mail("old1", "t1", "hr@globex.example", "Hello", UNSURE, at="2026-11-12T08:00:00+00:00")]
    go(apps, mails, [ai_json("Interview", 0.93, "Invite.")], store=store)
    assert store.updates == [] and store.emails["old1"]["summary_source"] == "ai"


def test_the_owners_name_is_learned_from_the_to_header_and_stripped_from_every_prompt():
    apps = [app("APP-001", "Globex", threads=["t1", "t2"])]
    m1 = mail("m1", "t1", "hr@globex.example", "Hello", UNSURE, at="2026-11-23T08:00:00+00:00", to="Sam Doe <me@example.com>")
    m2 = mail("m2", "t2", "hr@globex.example", "Hello", "Thanks for the interview. Doe, are you free? " + UNSURE, at="2026-11-24T08:00:00+00:00")  # no To name
    store, svc, _, _, _ = go(apps, [m1, m2], [ai_json("Recruiter Reply", 0.9)] * 2)
    assert "Doe" in svc.own_names[-1] and len(svc.client.prompts) == 2
    for p in svc.client.prompts:
        assert "doe" not in email_part(p).lower()
