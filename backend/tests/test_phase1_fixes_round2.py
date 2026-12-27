"""Phase 1, third round: the same rulings (28-37) tried with wordings and data nobody had seen. Everything here is invented.

A case marked `owner(...)` is a fault found in this round. It is a strict xfail: the suite stays green, and the day it is fixed the mark has to go."""
import pytest
from phase1_support import FIX, MemDB, do_read, event_of, msg, run_sync, sent_msg, substitute, tracked
from test_phase1_fixes_reading import EMPLOYER, GREENHOUSE, ORACLE, read
from test_phase1_fixes_tracking import (
    OTHER_NAME, REF, ROLE, amber, asked_about, confirmed, hirevue, oracle, rejected, related_ids,
)

from app.matcher import DIFFERENT, compare_company


def owner(name, why):
    return pytest.mark.xfail(strict=True, reason=f"{name}: {why}")


def cases(texts, *marks):
    return [pytest.param(t, marks=marks, id=t[:45]) for t in texts]


two_senders = pytest.mark.parametrize("sender", [ORACLE, EMPLOYER], ids=["oracle", "employer"])
THANKS = "Hello Alex,\n\nThank you for applying to Umber Works for the Tidal Data Engineer position."


def settled(reading, *events):
    """One of these, or left to the AI: undecided is allowed, wrong is not."""
    return event_of(reading) in events or reading.needs_ai


# ---- ruling 33 (1): bad news in other words is never an acknowledgement ------------------------------------------------------

UNREAD_REJECTIONS = [
    "After several conversations we decided to extend the offer to a colleague from our Muscat office.",
    "The hiring manager opted for an applicant with more shift experience.",
    "The vacancy was given to an internal applicant last week.",
    "On this occasion the panel's choice fell on another applicant.",
    "We settled on one of the other finalists.",
    "Our search has ended with the appointment of an external person.",
    "Another applicant was a stronger match.",
    "The team went ahead with someone who has worked with tide gauges before.",
    "We are sorry to tell you that you did not make the shortlist.",
    "You will not be joining us in the next stage.",
]


@two_senders
@pytest.mark.parametrize("sentence", [
    *cases(["The role went to a different applicant."]),
    *cases(UNREAD_REJECTIONS, owner("mail-dev", "read as a plain acknowledgement, and not sent to the AI")),
])
def test_bad_news_in_any_words_is_not_an_acknowledgement(sentence, sender):
    assert settled(read(sender, "Your application", f"{THANKS} {sentence}"), "rejected")


@two_senders
@pytest.mark.parametrize("sentence", [
    "We will compare it with the other candidates.",
    "Another candidate may be interviewed on the same day.",
    "The position will be filled in January.",
    "The position has not been filled yet.",
    "We have selected you and other candidates for the first round.",
])
def test_other_candidates_in_a_harmless_sentence_are_no_rejection(sentence, sender):
    assert event_of(read(sender, "Your application", f"{THANKS} We have received your application. {sentence}")) != "rejected"


# ---- ruling 33 (2): what is an advert, and what only sounds like one -----------------------------------------------------------

INVITATIONS = [
    "We'd love to interview you next week. We've just launched our new data platform and our engineering blog tells you more. Which day suits you?",
    "You are invited to an interview on Tuesday at 10:00. Please register before Monday at the front desk, and have a look at our staff newsletter.",
    "Please take our coding test and register before Friday. Introducing our new test room: it runs in the browser. You have 60 minutes.",
    "We would like to meet you for an interview. You get 20% off the train ticket through our travel app. Please choose a time.",
]


@pytest.mark.parametrize("text", cases(INVITATIONS, owner("mail-dev", "two phrases of an advert drop an employer's invitation, unseen by the AI")))
def test_an_employer_that_also_mentions_its_products_is_not_an_advert(text):
    r = read(EMPLOYER, "Interview with our tide team", f"Hi Alex,\n\n{text}")
    assert not r.ignore and r.classification.classification != "Irrelevant", r.classification


@owner("mail-dev", "the advert rule does not look at the thread")
def test_an_invitation_on_a_tracked_thread_is_never_dropped_as_an_advert():
    db = MemDB([tracked(1, "Umber Works", "Tidal Data Engineer", threads=["t1"])])
    run_sync(db, [msg("m1", EMPLOYER, "Interview with our tide team", f"Hi Alex,\n\n{INVITATIONS[0]}", thread="t1")])
    assert db.open_reviews or db.emails["m1"]["app_code"]


@pytest.mark.parametrize("subject,text", [
    ("Nail the video interview", "Record yourself, get a score, improve. Start with the basic plan at no cost."),
    ("Book your interview training", "Book a time with one of our trainers. Places are limited."),
    ("Alex, schedule your interview", "Schedule an interview with our simulated recruiter and see how you compare with 10,000 other users."),
])
@owner("mail-dev", "an advert in other words is an interview, decided without the AI")
def test_an_advert_in_other_words_is_not_an_interview(subject, text):
    r = read("PrepPal <hello@preppal.example>", subject, text)
    assert settled(r, "ignore", "Irrelevant", "Unknown")


# ---- ruling 33 (3): titles and names --------------------------------------------------------------------------------------------


def company_of(name):
    r = read(GREENHOUSE, "We have your application", f"Hello Alex,\n\nThank you for applying to {name}. We have received your application.")
    return [j.company for j in r.jobs if j.company]


@pytest.mark.parametrize("title", cases(["Data Science Lead", "Payroll Expert", "Product Owner", "Scrum Master", "Welder", "Front Desk Host"],
                                        owner("mail-dev", "a title that is not in the word list is still taken as the company")))
def test_a_title_outside_any_list_is_not_a_company_either(title):
    assert not company_of(title)


@pytest.mark.parametrize("name", cases(["Chef Works", "Mechanic Hub", "Senior Living Partners", "Lead Harbour", "Designer Outlet Gulf"],
                                       owner("mail-dev", "an employer is lost because its name holds a word from the list")))
def test_an_employer_whose_name_holds_a_title_word_is_kept(name):
    assert company_of(name) == [name]


# ---- ruling 33 (4) and (5) -------------------------------------------------------------------------------------------------------


@two_senders
@pytest.mark.parametrize("sentence", [
    *cases(["The link to the online test follows in another message.", "Shortlisted applicants get a link to a recorded interview later.",
            "If you are shortlisted, you will be asked to complete a short test."]),
])
def test_what_comes_later_is_nothing_to_do_now(sentence, sender):
    assert settled(read(sender, "Your application", f"{THANKS} We have received your application. {sentence}"), "acknowledged")


@owner("mail-dev", "an interview that somebody may arrange later is read as an invitation")
def test_a_call_that_may_come_is_not_an_invitation():
    r = read(EMPLOYER, "Your application", f"{THANKS} We have received your application. Our recruiter may call you to schedule an interview.")
    assert settled(r, "acknowledged")


FORMS = [
    "We kindly ask you to complete the attached visa form.",
    "Before we can go on, the enclosed questionnaire has to be returned.",
    "Your application is incomplete until the declaration is signed.",
    "Use the link to submit the outstanding form by Friday.",
    "The questionnaire must be completed within 48 hours.",
    "We are missing your salary form.",
]


@two_senders
@pytest.mark.parametrize("sentence", cases(FORMS, owner("mail-dev", "read as a plain acknowledgement: nothing tells you to act")))
def test_a_form_you_are_asked_for_in_any_words_waits_for_you(sentence, sender):
    assert settled(read(sender, "Your application", f"{THANKS} We have received your application. {sentence}"), "message")


@two_senders
@pytest.mark.parametrize("sentence", ["There is no need to fill in any form.", "You may complete the optional survey form.",
                                      "Should you get an offer, you must complete a medical form."])
def test_a_form_for_later_or_for_nobody_does_not(sentence, sender):
    assert event_of(read(sender, "Your application", f"{THANKS} We have received your application. {sentence}")) == "acknowledged"


# ---- ruling 32: codes --------------------------------------------------------------------------------------------------------------

UNREAD_CODES = {
    "login number": ("Your number", "Hello Alex,\n\nYour login number: 771204\n\nIt works once."),
    "pairs of digits": ("Umber Works careers", "We noticed a new device. To let it in, key in 66 20 18."),
    "a key": ("Your key", "Alex, your key for the candidate area is R7-QM-41. Valid for ten minutes."),
    "German": ("Ihr Anmeldecode", "Hallo Alex,\n\nIhr Code zur Anmeldung lautet 481926."),
    "reset code": ("Reset your password", "We received a request to reset the password. Reset code 582213."),
    "digits below": ("Login link and code", "Click the link or enter the six digits below to log in.\n\n204 881"),
}


@pytest.mark.parametrize("name", [pytest.param(n, marks=owner("mail-dev", "goes to the AI with the code in it")) for n in UNREAD_CODES])
def test_a_code_in_other_words_is_ignored(name):
    r = read(EMPLOYER, *UNREAD_CODES[name])
    assert r.ignore and not r.needs_ai


@pytest.mark.parametrize("text,event", [
    ("We would like to invite you to an interview for the Data Engineer position at Umber Works. At the gate, enter 4471 to sign in at reception.", "interview"),
    ("You are invited to complete an online assessment for the Data Engineer position at Umber Works. Your code is 559113; log in to the test page with it.",
     "assessment"),
    ("Unfortunately we will not be moving forward with your application for the Data Engineer position at Umber Works. Log in to see your profile. The code of "
     "conduct 2210 applies.", "rejected"),
])
def test_a_number_beside_the_news_does_not_hide_the_news(text, event):
    r = read(EMPLOYER, "Your application", text)
    assert not r.ignore and event_of(r) == event


# ---- ruling 34 ----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("written", [
    "Umber Works || Jobs", "| Umber Works",
    *[pytest.param(w, marks=owner("mail-dev", "a bar that is not the ASCII one keeps the slogan")) for w in ("Umber Works \u00a6 Careers", "Umber Works \uff5c Talent",
                                                                                                               "Umber Works \u2502 Talent")],
])
def test_a_slogan_goes_whatever_bar_is_used(written):
    assert [j.company for j in do_read(substitute(FIX["li_sent_1"], {"Palm Circuit": written})).jobs] == ["Umber Works"]


@owner("mail-dev", "AttributeError in the LinkedIn template: the mail is never filed and warns on every sync")
def test_a_name_that_is_only_a_bar_does_not_stop_the_mail():
    db = MemDB()
    run_sync(db, [confirmed(" | ", ROLE, "m1", day="2026-12-08")])
    assert db.emails.get("m1")


# ---- ruling 31: what may share an item ----------------------------------------------------------------------------------------------


def invite(mid, company, role, at="2026-12-08T09:00:00Z", **kw):
    return hirevue("hirevue_invite", company, mid, at, role=role, **kw)


def employers_in(item, truth):
    return {truth[i] for i in (item["gmail_message_id"], *related_ids(item)) if i in truth}


@pytest.mark.parametrize("roles", [("Payroll Accountant - 1024", "Drone Pilot - 1024"), ("AS9100 Auditor", "AS9100 Auditor")],
                         ids=["one number, two titles", "a standard in the title"])
@owner("tracking-dev", "a number alone joins two employers: one invitation is only a line under the other")
def test_two_employers_never_share_an_item_because_of_a_number(roles):
    db, truth = MemDB(), {"a": "Umber Works", "b": "Quill Harbor"}
    run_sync(db, [invite("a", truth["a"], roles[0]), invite("b", truth["b"], roles[1], "2026-12-08T15:00:00Z")])
    assert compare_company(*truth.values()) == DIFFERENT
    assert all(len(employers_in(item, truth)) == 1 for item in db.open_reviews), [r["payload"].get("company") for r in db.open_reviews]


@owner("tracking-dev", "the invitation is lost and the application is written as Rejected, by another employer's mail")
def test_another_employers_rejection_never_rides_into_an_application_on_a_number():
    db = MemDB([tracked(1, "Umber Works", ROLE, job_ref=REF, applied="2026-12-07")])
    run_sync(db, [invite("inv", "Quill Harbor", f"{ROLE} (Req. {REF})", "2026-12-08T08:00:00Z"),
                  oracle("Lantern Bay", "Payroll Accountant", REF, "rej", "rejection", at="2026-12-08T11:00:00Z"),
                  confirmed("Quill Harbor", ROLE, "sent", day="2026-12-08", at="2026-12-08T14:00:00Z")])
    assert not [a for a in db.apps.values() if a["company"] == "Quill Harbor" and a["status"] == "Rejected"]
    assert db.emails["inv"]["app_code"] or [r for r in db.open_reviews if "inv" in (r["gmail_message_id"], *related_ids(r))]


@owner("tracking-dev", "the question about a rejection is folded away under a newer invitation; attaching the item does not apply it")
def test_an_open_question_about_a_rejection_stays_a_question_of_its_own():
    db = MemDB([tracked(1, "Umber Works", ROLE, job_ref=REF, applied="2026-12-07")])
    run_sync(db, [oracle(OTHER_NAME, ROLE, REF, "rej", "rejection", at="2026-12-08T08:00:00Z"), invite("inv", "Umber Works", ROLE, "2026-12-08T12:00:00Z")])
    assert [r for r in db.open_reviews if r["gmail_message_id"] == "rej" and r["payload"]["event"] == "rejected"]


@owner("tracking-dev", "an interview mail shows the deadline of the older assessment, already past")
def test_a_deadline_is_not_carried_over_to_another_kind_of_mail():
    db = MemDB([tracked(1, "Umber Works", ROLE, applied="2026-12-07")])
    run_sync(db, [invite("a", "Umber Works", ROLE), msg("b", "talent@umberworks.example", f"Interview invitation - {ROLE}", "Hi Alex,\n\nWe would like to invite "
                                                        f"you to an interview for the {ROLE} position at Umber Works.", at="2026-12-09T12:00:00Z")],
             now=msg("n", "x", "x", "x", at="2026-12-09T12:30:00Z")[0].received_at)
    item = [r for r in db.open_reviews if r["gmail_message_id"] == "b"][0]
    assert not item["payload"].get("deadline")


def test_a_reminder_with_no_date_keeps_the_deadline_of_the_invitation():
    db = MemDB([tracked(1, "Umber Works", ROLE, applied="2026-12-07")])
    run_sync(db, [invite("a", "Umber Works", ROLE), hirevue("hirevue_reminder", "Umber Works", "b", "2026-12-08T15:00:00Z", role=ROLE, until="")])
    assert len(db.open_reviews) == 1 and db.open_reviews[0]["payload"]["deadline"] == "2026-12-11" and related_ids(db.open_reviews[0]) == ["a"]


def test_two_businesses_of_one_group_and_two_places_are_two_items():
    db = MemDB()
    run_sync(db, [invite("a", "Vale Bank", ROLE), invite("b", "Vale Energy", ROLE, "2026-12-08T12:00:00Z"),
                  invite("c", "Umber Works", "Data Engineer - Dubai"), invite("d", "Umber Works", "Data Engineer - Riyadh", "2026-12-08T12:00:00Z")])
    assert len(db.open_reviews) == 4


# ---- rulings 28 and 29: a question that is open is yours to answer ------------------------------------------------------------------


@pytest.mark.parametrize("later", [confirmed, rejected], ids=["confirmation", "rejection"])
@owner("tracking-dev", "a later board mail answers the open question with a second copy")
def test_an_open_question_about_a_number_is_not_answered_by_a_later_mail(later):
    db = MemDB([amber(threads=("t9",), applied="2026-12-07")])
    extra = {"day": "2026-12-08"} if later is confirmed else {}
    try:
        run_sync(db, [oracle(OTHER_NAME, ROLE, REF, "ack", at="2026-12-08T08:00:00Z"), later(OTHER_NAME, ROLE, "li", at="2026-12-08T14:00:00Z", **extra)])
    except AssertionError:  # the harness's own check sees the copy too
        pass
    assert len(db.apps) == 1 and asked_about(db, "APP-001")


@pytest.mark.parametrize("subject", [
    f"Application for {ROLE} (Req. {REF})", f"Application for {ROLE}, Job ID {REF}",
    *[pytest.param(s, marks=owner("tracking-dev", "an unmarked number in a sent subject is not read: a second copy is created"))
      for s in (f"Application for {ROLE} - {REF}", f"{ROLE} {REF}", f"Application: {REF} {ROLE}")],
])
def test_a_cv_sent_with_a_tracked_number_is_asked_however_the_number_is_written(subject):
    db = MemDB([amber(threads=("t9",), applied="2026-12-07")])
    try:
        run_sync(db, [sent_msg("s1", "jobs@lanternbay.example", subject, at="2026-12-08T09:00:00Z")])
    except AssertionError:
        pass
    assert len(db.apps) == 1 and asked_about(db, "APP-001", "s1")


def test_an_invitation_and_then_a_rejection_add_one_rejected_application():
    """Interface rule 6. Nothing stays open: there is nothing left to answer."""
    db = MemDB()
    run_sync(db, [invite("a", "Quill Harbor", ROLE), oracle("Quill Harbor", ROLE, None, "r", "rejection", at="2026-12-08T12:00:00Z")])
    assert [(a["company"], a["status"]) for a in db.apps.values()] == [("Quill Harbor", "Rejected")] and not db.open_reviews
