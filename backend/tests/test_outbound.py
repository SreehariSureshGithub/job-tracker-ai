"""Sent mail: follow-ups, new-application drafts, and the guarantees around them."""
from datetime import datetime, timezone

import pytest
from test_sync import FakeSource, FakeStore, mail, run

from app.followups import follow_up_changes, follow_ups
from app.outbound import draft_from_sent, looks_like_application, role_from_subject
from app.gmail import MailMeta

ME = "Me <me@example.com>"


def fapp(code, company, contact, *, role="AI Engineer", applied="2026-11-10", threads=("t0",), count=0, last=None,
         status="Waiting for Reply", locked=False, by="claude"):
    return {
        "app_code": code, "company": company, "role": role, "status": status, "last_update_date": applied,
        "gmail_thread_ids": list(threads), "status_locked": locked, "updated_by": by,
        "updated_at": f"2026-11-1{code[-1]}T00:00:00+00:00", "date_applied": applied, "contact": contact,
        "latest_reply_summary": "Claude's summary", "follow_up_count": count, "last_follow_up_date": last,
    }


def sent(mid, thread, to, subject, body="Just following up on my application.", *, at, labels=("SENT",), files=()):
    return mail(mid, thread, ME, subject, body, at=at, labels=labels, to=to, files=files)


def go(apps, mails, **kw):
    store = FakeStore(apps, **kw)
    events, done = run(store, FakeSource(mails))
    return store, done


GLOBEX = lambda **k: fapp("APP-001", "Globex", "HR, hr@globex.example", **k)  # noqa: E731


# ---- 1. sent mail is never a reply ------------------------------------------------------------------------------


def test_sent_mail_never_changes_status_or_summary_or_reaches_the_ai():
    store, done = go([GLOBEX()], [sent("s1", "t0", "hr@globex.example", "Re: AI Engineer",
                                      "Thank you for the interview. Unfortunately I must decline. Schedule a call? Calendly.",
                                      at="2026-11-20T08:00:00+00:00")])
    a = store.apps["APP-001"]
    assert a["status"] == "Waiting for Reply" and a["latest_reply_summary"] == "Claude's summary"
    assert done["away"] == []
    row = store.emails["s1"]
    assert row["direction"] == "out" and row["classification"] is None
    assert row["summary_source"] == "rules"  # never 'pending': the AI step only picks up 'pending'


def test_incoming_rows_are_marked_in():
    store, _ = go([GLOBEX()], [mail("m1", "t0", "hr@globex.example", "Hi", "We regret to inform you.", at="2026-11-20T08:00:00+00:00")])
    assert store.emails["m1"]["direction"] == "in"


# ---- 2. follow-ups: sent in the ORIGINAL thread, after the application, before anyone else replied -------------


APPLIED = sent("s0", "t0", "hr@globex.example", "Application for AI Engineer", "Please find my CV.",
               at="2026-11-10T06:00:00+00:00", files=("Sam_Doe_CV.pdf",))  # the application itself (thread t0)


def followup(mid, day, thread="t0", subject="Re: Application for AI Engineer"):
    return sent(mid, thread, "hr@globex.example", subject, at=f"2026-11-{day}T08:00:00+00:00")


def test_a_message_sent_in_the_original_thread_after_the_application_is_a_follow_up():
    store, done = go([GLOBEX()], [APPLIED, followup("s1", 20)])
    a = store.apps["APP-001"]
    assert (a["follow_up_count"], a["last_follow_up_date"]) == (1, "2026-11-20") and a["updated_by"] == "app"
    (_, changes, _), = store.updates
    assert set(changes) == {"follow_up_count", "last_follow_up_date"}  # nothing else is written
    assert done["summary"]["followups_updated"] == 1


def test_follow_ups_are_counted_in_order():
    store, _ = go([GLOBEX()], [APPLIED, followup("s1", 14), followup("s2", 18), followup("s3", 25)])
    a = store.apps["APP-001"]
    assert (a["follow_up_count"], a["last_follow_up_date"]) == (3, "2026-11-25")
    assert len(store.updates) == 1  # counted once, at the end of the run, from complete data


def test_the_application_email_itself_is_not_a_follow_up_and_a_same_day_resend_is_not_either():
    resend = sent("s0b", "t0", "hr@globex.example", "Re: Application for AI Engineer", at="2026-11-10T06:06:00+00:00")
    store, _ = go([GLOBEX()], [APPLIED, resend])
    assert store.updates == [] and store.apps["APP-001"]["follow_up_count"] == 0
    assert store.emails["s0"]["app_code"] == "APP-001"  # stored, so the timeline shows it


def test_mail_in_another_thread_is_never_a_follow_up_even_to_the_tracked_contact_address():
    """E.g. a brand-new thread, or a second tracked thread that is not the application's own."""
    apps = [GLOBEX(threads=("t0", "t9"))]
    store, _ = go(apps, [APPLIED, followup("s1", 20, thread="brand-new", subject="Following up"),
                         followup("s2", 21, thread="t9", subject="Following up: AI Engineer at Globex")])
    assert store.updates == [] and store.apps["APP-001"]["follow_up_count"] == 0
    assert store.emails["s1"]["app_code"] == "APP-001"  # still linked for the timeline (contact address)


def test_after_the_company_has_replied_in_the_thread_nothing_is_a_follow_up():
    reply = mail("r1", "t0", "hr@globex.example", "Re: Application for AI Engineer", "Thanks, we will review.",
                 at="2026-11-12T08:00:00+00:00")
    store, _ = go([GLOBEX()], [APPLIED, followup("s1", 11), reply, followup("s2", 15), followup("s3", 20)])
    assert store.apps["APP-001"]["follow_up_count"] == 1  # only the one sent BEFORE the reply


def test_any_incoming_message_closes_the_window_even_an_automatic_reply():
    auto = mail("a1", "t0", "no-reply@greenhouse-mail.io", "Application received", "We have received your application.",
                at="2026-11-10T09:00:00+00:00")
    store, _ = go([GLOBEX()], [APPLIED, auto, followup("s1", 20)])
    assert store.updates == []


def test_when_no_sent_mail_exists_in_a_tracked_thread_there_is_no_follow_up():
    store, _ = go([GLOBEX()], [followup("s1", 20, thread="elsewhere")])
    assert store.updates == []


# ---- 6. max(stored, derived), never blind increments ------------------------------------------------------------


def test_scheduled_task_already_recorded_the_same_follow_ups_so_nothing_is_counted_twice():
    store, _ = go([GLOBEX(count=2, last="2026-11-23")], [APPLIED, followup("s1", 18), followup("s2", 23)])
    assert store.updates == []
    assert (store.apps["APP-001"]["follow_up_count"], store.apps["APP-001"]["last_follow_up_date"]) == (2, "2026-11-23")


def test_stored_count_is_never_lowered_when_sent_mail_shows_fewer():
    store, _ = go([GLOBEX(count=3, last="2026-11-24")], [APPLIED, followup("s1", 18)])
    assert store.updates == [] and store.apps["APP-001"]["follow_up_count"] == 3


def test_stored_values_are_kept_when_the_original_thread_shows_nothing():
    """Real cases (APP-003, APP-119, APP-127): follow-ups the scheduled task/Claude recorded in other threads."""
    store, _ = go([GLOBEX(count=2, last="2026-11-25", threads=("t0", "t9"))],
                  [APPLIED, followup("s1", 14, thread="t9"), followup("s2", 25, thread="t9")])
    assert store.updates == []
    assert (store.apps["APP-001"]["follow_up_count"], store.apps["APP-001"]["last_follow_up_date"]) == (2, "2026-11-25")


def test_derived_higher_than_stored_raises_to_the_derived_value_not_by_increment():
    store, _ = go([GLOBEX(count=1, last="2026-11-14")], [APPLIED, followup("s1", 14), followup("s2", 18), followup("s3", 24)])
    a = store.apps["APP-001"]
    assert (a["follow_up_count"], a["last_follow_up_date"]) == (3, "2026-11-24")  # max(1, 3), not 1 + 3


def test_only_the_date_moves_when_the_count_already_covers_it():
    store, _ = go([GLOBEX(count=2, last="2026-11-12")], [APPLIED, followup("s1", 14), followup("s2", 22)])
    assert all(set(u[1]) == {"last_follow_up_date"} for u in store.updates)  # the count is never touched
    assert store.apps["APP-001"]["last_follow_up_date"] == "2026-11-22" and store.apps["APP-001"]["follow_up_count"] == 2


def test_resyncing_never_double_counts():
    store = FakeStore([GLOBEX()])
    src = FakeSource([APPLIED, followup("s1", 20)])
    run(store, src)
    n = len(store.updates)
    run(store, src)
    run(store, src)
    assert len(store.updates) == n and store.apps["APP-001"]["follow_up_count"] == 1


def test_a_follow_up_arriving_in_a_later_sync_adds_one_more_without_recounting():  # noqa: D103
    store = FakeStore([GLOBEX()])
    run(store, FakeSource([APPLIED, followup("s1", 14)]))
    run(store, FakeSource([followup("s2", 25)]))  # the second sync only sees mail since the first (NOW is 25 Nov 09:00 UTC)
    assert store.apps["APP-001"]["follow_up_count"] == 2


def test_drafts_and_scheduled_mail_are_ignored_until_actually_sent():
    store, _ = go([GLOBEX()], [
        APPLIED,
        sent("d1", "t0", "hr@globex.example", "Following up", at="2026-11-20T08:00:00+00:00", labels=("DRAFT",)),
        sent("q1", "t0", "hr@globex.example", "Following up", at="2026-11-25T08:30:00+00:00", labels=("SCHEDULED",)),
    ])
    assert set(store.emails) == {"s0"} and store.updates == []
    # ...and once the scheduled one is actually sent (the label changes), it counts
    run(store, FakeSource([sent("q1", "t0", "hr@globex.example", "Following up", at="2026-11-25T08:30:00+00:00")]))
    assert store.apps["APP-001"]["follow_up_count"] == 1


def test_locked_applications_are_never_touched():
    store, done = go([GLOBEX(locked=True)], [APPLIED, followup("s1", 20)])
    assert store.updates == [] and done["summary"]["followups_skipped_locked"] == 1
    assert "s1" in store.emails


def test_follow_up_update_losing_a_race_becomes_a_conflict_item():
    store, _ = go([GLOBEX()], [APPLIED, followup("s1", 20)], conflict_on={"APP-001"})
    assert [r["type"] for r in store.review] == ["conflict"] and store.apps["APP-001"]["follow_up_count"] == 0


def test_an_ambiguous_thread_is_not_guessed_and_raises_no_review_item():
    apps = [fapp("APP-001", "Stafflink", "Leila, leila@stafflink.ae", role="Data Scientist"),
            fapp("APP-002", "Stafflink", "Leila, leila@stafflink.ae", role="Backend Developer")]
    store, _ = go(apps, [sent("s0", "t0", "leila@stafflink.ae", "Application", at="2026-11-10T06:00:00+00:00"),
                         sent("s1", "t0", "leila@stafflink.ae", "Following up", at="2026-11-20T08:00:00+00:00")])
    assert store.updates == [] and store.review == []
    assert store.emails["s1"]["app_code"] is None


def test_the_cv_and_application_check_plays_no_part_in_follow_ups():
    """Follow-ups need no CV and no application wording: it is purely thread position."""
    store, _ = go([GLOBEX()], [APPLIED, sent("s1", "t0", "hr@globex.example", "ping", "hello", at="2026-11-20T08:00:00+00:00")])
    assert store.apps["APP-001"]["follow_up_count"] == 1 and store.review == []


# ---- 3. new-application drafts ----------------------------------------------------------------------------------


def test_application_sent_to_a_new_recruiter_with_a_cv_is_created():
    store, _ = go([GLOBEX()], [sent("s1", "n1", "Priya <priya@initech-ai.example>", "Application for Machine Learning Engineer - Sam Doe",
                                   "Hello, please find my CV attached.", at="2026-11-20T08:00:00+00:00", files=("Sam_Doe_CV.pdf",))])
    assert store.inserts == ["APP-002"] and store.review == []
    a = store.apps["APP-002"]
    assert (a["company"], a["role"], a["platform"], a["date_applied"]) == ("Initech Ai", "Machine Learning Engineer", "Direct Email", "2026-11-20")
    assert a["contact"] == "priya@initech-ai.example" and a["status"] == "Waiting for Reply" and a["gmail_thread_ids"] == ["n1"]
    e = store.emails["s1"]
    assert e["app_code"] == "APP-002" and e["needs_review"] is False and e["direction"] == "out"


def test_application_wording_alone_is_enough():
    store, _ = go([GLOBEX()], [sent("s1", "n1", "jobs@hooli.example", "Applying for the Data Engineer position",
                                   "I am applying for the role.", at="2026-11-20T08:00:00+00:00")])
    assert [r["type"] for r in store.review] == ["new_application"]


def test_ordinary_sent_mail_is_stored_but_raises_nothing():
    store, _ = go([GLOBEX()], [sent("s1", "n1", "friend@gmail.com", "Lunch on Friday?", "Are you free?", at="2026-11-20T08:00:00+00:00")])
    assert store.review == [] and store.updates == [] and "s1" in store.emails


def test_the_same_application_mailed_twice_is_one_application():
    store, _ = go([GLOBEX()], [
        sent("s1", "n1", "jobs@hooli.example", "Application for Data Engineer", at="2026-11-20T08:00:00+00:00", files=("CV.pdf",)),
        sent("s2", "n2", "jobs@hooli.example", "Re: Application for Data Engineer", at="2026-11-21T08:00:00+00:00", files=("CV.pdf",)),
    ])
    assert store.inserts == ["APP-002"] and store.apps["APP-002"]["role"] == "Data Engineer" and store.review == []
    assert store.emails["s1"]["app_code"] == store.emails["s2"]["app_code"] == "APP-002"


def test_an_application_to_a_tracked_contact_is_not_drafted_again():
    store, _ = go([GLOBEX()], [sent("s1", "n1", "hr@globex.example", "Application for AI Engineer", at="2026-11-20T08:00:00+00:00", files=("CV.pdf",))])
    assert store.review == []


# ---- helpers ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "subject,role",
    [
        ("Application for Senior AI Engineer - Sam Doe", "Senior AI Engineer"),
        ("Re: Application for the position of Data Scientist", "Data Scientist"),
        ("Applying as ML Engineer | Sam Doe", "ML Engineer"),
        ("Job application: Backend Developer at Initech", "Backend Developer"),
        ("Machine Learning Engineer", "Machine Learning Engineer"),
        ("Application – AI Engineer – Abu Dhabi – Sam Doe (Dubai-based, Immediate Joiner)", "AI Engineer"),
        ("Application – AI Engineer (H10475) – RAK – Sam Doe", "AI Engineer"),
        ("AI Engineer – Abu Dhabi – Sam Doe (UAE-based, Immediate Joiner)", "AI Engineer"),
        ("", None),
    ],
)
def test_role_from_subject(subject, role):
    assert role_from_subject(subject) == role


def test_draft_company_is_not_guessed_from_free_mail_domains():
    meta = MailMeta("x", "t", ME, "Application", datetime(2026, 11, 20, 8, tzinfo=timezone.utc), ["SENT"])
    assert draft_from_sent(meta, ["recruiter@gmail.com"], [])["company"] is None


def test_looks_like_application():
    assert looks_like_application("Hello", "", ["Sam_Doe_CV.pdf"])
    assert looks_like_application("Application for X", "", [])
    assert looks_like_application("Hello", "Please find my resume attached.", [])
    assert not looks_like_application("Lunch?", "see you", ["menu.pdf"])
    assert not looks_like_application("Re: Application status", "thanks", [])  # a reply, no CV


# ---- the pure follow-up functions -------------------------------------------------------------------------------


def _row(mid, thread, at, direction="out"):
    return {"gmail_message_id": mid, "gmail_thread_id": thread, "received_at": at, "direction": direction, "classification": None}


def test_follow_ups_are_distinct_by_message_id_and_in_order():
    app = fapp("APP-001", "Globex", "hr@globex.example", threads=("t",))
    rows = [_row("app", "t", "2026-11-10T08:00:00+00:00"), _row("b", "t", "2026-11-21T08:00:00+00:00"),
            _row("a", "t", "2026-11-20T08:00:00+00:00"), _row("a", "t", "2026-11-20T08:00:00+00:00")]
    assert [r["gmail_message_id"] for r in follow_ups(app, rows)] == ["a", "b"]


def test_dubai_local_day_decides_whether_a_send_is_after_the_application_day():
    app = fapp("APP-001", "Globex", "hr@globex.example", threads=("t",))
    # application at 10:00 UTC on the 10th; 20:30 UTC the same day is 00:30 on the 11th in Dubai: a later day
    assert len(follow_ups(app, [_row("app", "t", "2026-11-10T10:00:00+00:00"), _row("a", "t", "2026-11-10T20:30:00+00:00")])) == 1
    assert len(follow_ups(app, [_row("app", "t", "2026-11-10T10:00:00+00:00"), _row("a", "t", "2026-11-10T11:00:00+00:00")])) == 0


def test_untracked_threads_are_ignored_entirely():
    app = fapp("APP-001", "Globex", "hr@globex.example", threads=("t",))
    assert follow_ups(app, [_row("app", "other", "2026-11-10T08:00:00+00:00"), _row("a", "other", "2026-11-20T08:00:00+00:00")]) == []


def test_follow_up_changes_only_go_up():
    app = fapp("APP-001", "Globex", "x@y.example", count=2, last="2026-11-23")
    assert follow_up_changes(app, []) == {}
    assert follow_up_changes(app, [_row("a", "t", "2026-11-20T08:00:00+00:00")]) == {}
    two_later = [_row("a", "t", "2026-11-24T08:00:00+00:00"), _row("b", "t", "2026-11-25T08:00:00+00:00")]
    assert follow_up_changes(app, two_later) == {"last_follow_up_date": "2026-11-25"}
    three = [*two_later, _row("c", "t", "2026-11-22T08:00:00+00:00")]
    assert follow_up_changes(app, three) == {"follow_up_count": 3, "last_follow_up_date": "2026-11-25"}
    fresh = fapp("APP-002", "X", "x@y.example")
    assert follow_up_changes(fresh, two_later) == {"follow_up_count": 2, "last_follow_up_date": "2026-11-25"}
