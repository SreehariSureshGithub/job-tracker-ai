"""Fixes after the first real sync with AI: automated 'Recruiter Reply' promotions, double AI calls, forwards."""
import json

import pytest
from test_ai import service
from test_outbound import APPLIED, GLOBEX, followup, sent
from test_sync import FakeSource, FakeStore, app, mail, run

from app import sync
from app.prompting import PURPOSE, load_prompt
from app.senders import sender_is_human


def ai_json(cls, conf=0.9, summary="The sender wrote about the application."):
    return json.dumps({"classification": cls, "confidence": conf, "summary": summary, "action_needed": None, "interview_datetime": None})


UNSURE = "Thanks for your application submissions. Our team is reviewing them and we will get back to you with next steps."

# The three real senders whose mail the AI called a "Recruiter Reply" (each was promoted to Under Review).
AUTOMATED = [
    ("Matchly Talent Team <shortlist@matchly.example>", "Follow-up on your application to Software Engineer, AI Integrations - Remote"),
    ("Acme Human Capital Group <info@acmehumancapital.example>", "Invitation to Access Your Candidate Profile – Acme Human Capital Group"),
    ("Noreply - AppliedCo <noreply@hiringportal.example>", "Your application for AI Workflow Engineer at AppliedCo"),
]


# ---- who is a person ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sender,subject", AUTOMATED)
def test_the_three_real_automated_senders_are_not_people(sender, subject):
    assert not sender_is_human(sender, subject)


@pytest.mark.parametrize("sender,subject,human", [
    ("Priya Nair <priya.nair@acme.example>", "Next steps", True),
    ("Omar <omar@initech.example>", "Quick question", True),
    ("Nadia Rossi <nadia@teamworks.example>", "Re: your application", True),
    ("Indeed <messages-noreply@indeed.com>", "New Message from ChatFlow Labs - AI Automation Developer", True),  # relayed person
    ("LinkedIn <messages-noreply@linkedin.com>", "Priya sent you a message", True),
    ("hr@carparts.example", "Re: application", False),
    ("Hiring Team <team.careers@ekshop.example>", "Re: application", False),
    ("Acme <acme@acme.example>", "Hello", False),
    ("Careers <careers@globex.example>", "Your application", False),
    ("Indeed <noreply@indeed.com>", "Jobs you may like", False),
])
def test_sender_is_human(sender, subject, human):
    assert sender_is_human(sender, subject) is human


# ---- a Recruiter Reply from a mailer changes nothing ---------------------------------------------------------------


def go(apps, mails, outcomes, **kw):
    svc, _, usage = service(outcomes, **kw)
    store = FakeStore(apps)
    events = list(sync.run_sync(store, FakeSource(mails), own_address="me@example.com", now=svc.limiter._now(), ai=svc))
    return store, svc, usage, events


@pytest.mark.parametrize("sender,subject", AUTOMATED)
def test_an_automated_recruiter_reply_is_stored_but_does_not_move_the_application(sender, subject):
    apps = [app("APP-001", "Globex", threads=["t1"])]
    store, _, _, events = go(apps, [mail("m1", "t1", sender, subject, UNSURE, at="2026-11-24T08:00:00+00:00")],
                             [ai_json("Recruiter Reply", 0.95)])
    a = store.apps["APP-001"]
    assert store.updates == [] and a["status"] == "Waiting for Reply" and a["last_update_date"] == "2026-11-10"
    row = store.emails["m1"]
    # either the new rules recognise it as an acknowledgement (no AI call at all), or the AI's "Recruiter Reply" is
    # recorded but ignored because no person sent it
    assert (row["classification"], row["summary_source"]) in {("Recruiter Reply", "ai"), ("Auto-ack", "rules")}
    assert row["app_code"] == "APP-001" and row["summary"]  # linked by thread, summary kept
    done = events[-1]
    assert done["away"] == [] and store.review == []
    if row["classification"] == "Recruiter Reply":
        assert done["summary"]["automated_replies_ignored"] == 1


def test_a_person_replying_still_moves_it_to_under_review():
    apps = [app("APP-001", "Globex", threads=["t1"])]
    store, _, _, _ = go(apps, [mail("m1", "t1", "Priya Nair <priya.nair@globex.example>", "Re: application", UNSURE,
                                    at="2026-11-24T08:00:00+00:00")], [ai_json("Recruiter Reply")])
    assert store.apps["APP-001"]["status"] == "Under Review"


def test_a_message_relayed_by_a_job_board_counts_as_a_person():
    apps = [app("APP-001", "ChatFlow Labs", threads=["t1"])]
    store, _, _, _ = go(apps, [mail("m1", "t1", "Indeed <messages-noreply@indeed.com>", "New Message from ChatFlow Labs - AI Automation Developer",
                                    UNSURE, at="2026-11-24T08:00:00+00:00")], [ai_json("Recruiter Reply")])
    assert store.apps["APP-001"]["status"] == "Under Review"


def test_an_automated_recruiter_reply_never_earns_a_link_by_company():
    apps = [app("APP-001", "Matchly")]  # matched only by company domain, not by thread
    store, _, _, _ = go(apps, [mail("m1", "new-thread", *AUTOMATED[0], UNSURE, at="2026-11-24T08:00:00+00:00")],
                        [ai_json("Recruiter Reply", 0.95)])
    assert store.emails["m1"]["app_code"] is None and store.updates == [] and store.review == []


def test_rejections_and_interviews_from_mailers_still_count():
    """Only 'Recruiter Reply' needs a person; an ATS no-reply rejection is still a rejection."""
    apps = [app("APP-001", "Globex", threads=["t1"])]
    said = "Thank you for applying for the AI Engineer position at Globex. Unfortunately we will not be moving forward."
    store, _, _, _ = go(apps, [mail("m1", "t1", "no-reply@greenhouse-mail.io", "Update", said, at="2026-11-24T08:00:00+00:00")], [])
    assert store.apps["APP-001"]["status"] == "Rejected" and store.review == []


def test_a_rejection_from_a_mailer_that_names_no_company_is_asked_not_lost():
    """An unexpected layout may not write, even on the application's own thread: it is suggested there instead."""
    store, _, _, _ = go([app("APP-001", "Globex", threads=["t1"])],
                        [mail("m1", "t1", "no-reply@greenhouse-mail.io", "Update", "Unfortunately we will not be moving forward.",
                              at="2026-11-24T08:00:00+00:00")], [])
    assert store.apps["APP-001"]["status"] == "Waiting for Reply"
    (item,) = store.review
    assert (item["type"], item["app_code"], item["payload"]["suggested_status"]) == ("blocked_status_change", "APP-001", "Rejected")


# ---- the prompt --------------------------------------------------------------------------------------------------


def test_the_prompt_rules_out_the_automated_mail_that_was_misread():
    p = load_prompt()
    assert PURPOSE == "classify:v3"  # v3 kept every v2 rule and only changed the boundary around the e-mail
    for phrase in ("NEVER Recruiter Reply", "candidate profile", "match scores", "we have received your application",
                   "platform marketing", "When unsure whether a person wrote it"):
        assert phrase in p, phrase


# ---- one AI call per e-mail, written immediately -------------------------------------------------------------------


def unsure(mid, thread, day):
    return mail(mid, thread, "Priya Nair <priya.nair@globex.example>", "Hello", "Thanks for the interview yesterday. We will get back to you soon.",
                at=f"2026-11-2{day}T08:00:00+00:00")


def test_each_ai_answer_is_written_before_the_next_call_and_progress_moves_per_email():
    apps = [app("APP-001", "Globex", threads=["t1", "t2", "t3"])]
    svc, _, usage = service([ai_json("Recruiter Reply")] * 3)
    store = FakeStore(apps)
    gen = sync.run_sync(store, FakeSource([unsure("m1", "t1", 1), unsure("m2", "t2", 2), unsure("m3", "t3", 3)]),
                        own_address="me@example.com", now=svc.limiter._now(), ai=svc)
    for ev in gen:
        if ev["type"] == "progress":
            # at the first progress event exactly one call has been made and its answer is already stored
            assert len(svc.client.prompts) == 1 and store.emails["m1"]["summary_source"] == "ai" and "m2" not in store.emails
            assert ev["done"] == 1 and ev["total"] == 3
            break
    gen.close()


def test_an_interrupted_sync_never_pays_twice_for_the_same_email():
    """Real case: a sync stopped mid-chunk lost 34 answers; the next sync asked Gemini again."""
    apps = [app("APP-001", "Globex", threads=["t1", "t2", "t3"])]
    svc, _, usage = service([ai_json("Recruiter Reply")] * 6)
    store = FakeStore(apps)
    src = FakeSource([unsure("m1", "t1", 1), unsure("m2", "t2", 2), unsure("m3", "t3", 3)])
    gen = sync.run_sync(store, src, own_address="me@example.com", now=svc.limiter._now(), ai=svc)
    for ev in gen:
        if ev["type"] == "progress" and ev["done"] == 2:
            break
    gen.close()  # interrupted after two e-mails
    list(sync.run_sync(store, src, own_address="me@example.com", now=svc.limiter._now(), ai=svc))
    per_message = {}
    for r in usage.rows:
        per_message[r["gmail_message_id"]] = per_message.get(r["gmail_message_id"], 0) + 1
    assert per_message == {"m1": 1, "m2": 1, "m3": 1}


def test_quota_priority_still_holds_with_one_email_at_a_time():
    apps = [app("APP-001", "Globex", threads=["tracked"]), app("APP-002", "Globex", role="Data Analyst")]
    plat = mail("plat", "p1", "Careers <noreply@candidates.workablemail.com>", "Hello", UNSURE, at="2026-11-20T08:00:00+00:00")
    trk = mail("trk", "tracked", "Priya Nair <priya.nair@globex.example>", "Hello", UNSURE, at="2026-11-21T08:00:00+00:00")
    unm = mail("unm", "u1", "Omar Haddad <omar.haddad@globex.example>", "Hello", UNSURE, at="2026-11-22T08:00:00+00:00")
    store, _, usage, _ = go(apps, [plat, trk, unm], [ai_json("Recruiter Reply")] * 2, rpd=2)
    assert sorted(r["gmail_message_id"] for r in usage.rows) == ["trk", "unm"]  # the platform mail waits


# ---- forwards are never follow-ups ---------------------------------------------------------------------------------


@pytest.mark.parametrize("prefix", ["Fwd: ", "FW: ", "Fw: ", "fwd:"])
def test_a_forward_on_the_original_thread_is_not_a_follow_up(prefix):
    fwd = sent("f1", "t0", "mentor@example.org", f"{prefix}Application for AI Engineer", "FYI", at="2026-11-20T08:00:00+00:00")
    st = FakeStore([GLOBEX()])
    run(st, FakeSource([APPLIED, fwd, followup("s2", 22)]))
    assert st.apps["APP-001"]["follow_up_count"] == 1 and st.apps["APP-001"]["last_follow_up_date"] == "2026-11-22"


def test_a_forward_is_not_taken_for_the_application_either():
    """If the first thing in the thread were a forward, the real application must still anchor the count."""
    fwd = sent("f0", "t0", "mentor@example.org", "Fwd: AI Engineer posting", "look", at="2026-11-09T22:00:00+00:00")
    st = FakeStore([GLOBEX()])
    run(st, FakeSource([fwd, APPLIED, followup("s1", 14)]))
    assert st.apps["APP-001"]["follow_up_count"] == 1
