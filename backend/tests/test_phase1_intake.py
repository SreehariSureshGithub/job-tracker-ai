"""Phase 1, what one e-mail says before any matching: app.intake.read_mail (checks 2, 3 and the reading half of 4).

Covers the faults of brief section 3 that are about reading: 1 (the half nobody read), 3 (senders nobody knew), 7 (wording) and
8 (bounces), plus one-time codes."""
import re

import pytest
from phase1_support import FIX, FIXED, KEY, OTHER, TEMPLATED, at, do_read, event_of, expected_events, score


def read(sender, subject, text=None, html=None, **kw):
    from app.intake import read_mail

    kw.setdefault("received_at", at(FIX["li_sent_1"]))
    return read_mail(sender, subject, text, html, **kw)


def cls(reading):
    return reading.classification.classification


# ---- checks 2, 3, 4 --------------------------------------------------------------------------------------------------


def wrong_event(f):
    got = event_of(do_read(f))
    return [] if got in expected_events(f) else [f"event: got {got!r}, want {' or '.join(sorted(expected_events(f)))!r}"]


def wrong_names(f):
    """A company or role that is filled in and is not the one in the key. Empty is fine."""
    want = f["expected"]["jobs"] or [{"company": None, "role": None}]
    # The key lists no job for this one, because it may never become an application. The role IS in its text.
    if f["name"] == "unverified_interview":
        want = [{"company": None, "role": "Graduate ML Engineer"}]
    out = []
    for n, j in enumerate(do_read(f).jobs):
        w = want[n] if n < len(want) else {"company": None, "role": None}
        out += [f"{k}: got {getattr(j, k)!r}, key says {w[k]!r}" for k in ("company", "role") if getattr(j, k) not in (None, w[k])]
    return out


def test_check_2_other_fixtures_correct_event():
    right, report = score(OTHER, wrong_event)
    assert right >= 14 and len(OTHER) == 15, report


def test_check_3_other_fixtures_no_wrong_company_or_role():
    right, report = score(OTHER, wrong_names)
    assert right == len(OTHER), report


def test_fixed_layouts_events_through_intake_too():
    right, report = score(FIXED, lambda f: wrong_event(f) + wrong_names(f))
    assert right == 19, report


def test_check_4_no_fixed_layout_needs_the_ai():
    right, report = score(TEMPLATED, lambda f: ["needs_ai"] if do_read(f).needs_ai else [])
    assert right == len(TEMPLATED), report


@pytest.mark.parametrize("f", TEMPLATED, ids=lambda f: f["name"])
def test_a_recognised_layout_is_a_confident_template_reading(f):
    r = do_read(f)
    assert (r.source, r.complete, bool(r.template)) == ("template", True, True)
    assert r.bounce is False
    deadline = r.deadline.isoformat() if r.deadline else None
    assert deadline == f["expected"].get("deadline")


CLASS_FOR = {"applied": "Application Confirmation", "acknowledged": "Auto-ack", "rejected": "Rejection", "assessment": "Assessment",
             "reminder": "Assessment", "message": "Recruiter Reply", "viewed": "Irrelevant"}


@pytest.mark.parametrize("f", [f for f in TEMPLATED if f["expected"]["jobs"]], ids=lambda f: f["name"])
def test_an_event_is_stored_as_the_agreed_classification(f):
    r = do_read(f)
    assert cls(r) == CLASS_FOR[f["expected"]["jobs"][0]["event"]] and r.classification.confident


@pytest.mark.parametrize("f", [f for f in KEY if f["expected"]["template"] in ("untemplated", "bounce")], ids=lambda f: f["name"])
def test_only_a_template_may_say_complete(f):
    r = do_read(f)
    assert r.source == "rules" and not r.complete and len(r.jobs) <= 1


def test_a_changed_layout_goes_to_the_rules_with_the_html_text():
    f = FIX["li_update_6"]
    html = f["html"].replace("<h2>Your update from Blue Falaj Labs</h2>", "").replace("Blue Falaj Labs · ", "").replace("<a>Data Engineer</a>", "")
    r = do_read(f, html=html)
    assert r.complete is False
    assert "will not be moving forward" in r.text and "Lantern Bay" not in r.text
    assert cls(r) == "Rejection"


# ---- fault 1: the important half -------------------------------------------------------------------------------------


def test_a_decision_only_in_the_html_part_is_read_for_any_sender():
    plain = "You are receiving this email because you applied.\nUnsubscribe: https://example.com/u\nPrivacy policy"
    html = "<div><p>Dear Alex,</p><p>Unfortunately, we will not be moving forward with your application.</p></div>"
    r = read("Talent <talent@globex.example>", "Your application", plain, html)
    assert cls(r) == "Rejection" and r.classification.confident


def test_a_quoted_older_mail_is_not_what_the_reply_says():
    r = read("Priya Nair <priya.nair@globex.example>", "Re: Data Engineer",
             "Hi Alex,\n\nCould you share your notice period?\n\nPriya\n\n> Unfortunately we will not be moving forward with your application.",
             "<p>Hi Alex,</p><p>Could you share your notice period?</p><p>Unfortunately we will not be moving forward with your application.</p>",
             on_tracked_thread=True)
    assert cls(r) == "Recruiter Reply"


# ---- fault 7: wording ------------------------------------------------------------------------------------------------

THANKS = "Hi Alex,\n\nThank you for applying for the Data Engineer position at Globex. "


@pytest.mark.parametrize("sentence", [
    "We won't be moving forward with your application.",
    "We won’t be moving forward with your application.",
    "We wont be progressing with your application.",
    "We won't be progressing your application any further.",
    "We will not be progressing with your application on this occasion.",
    "We have decided not to move forward with your application at this time.",
    "Unfortunately, you have not been successful on this occasion.",
    "We’ve decided to move forward with other candidates.",
    "We regret to inform you that we are unable to offer you a position.",
])
def test_thank_you_for_applying_does_not_hide_a_rejection(sentence):
    r = read("Talent <talent@globex.example>", "Your application", THANKS + sentence)
    assert cls(r) == "Rejection" and not r.needs_ai


@pytest.mark.parametrize("sentence", [
    "Unfortunately we cannot reply to every applicant, but we will contact you if you are shortlisted.",
    "We won't be able to share feedback before the closing date.",
    "If your application is not selected, we will keep your CV on file.",
    "We have received your application and will review it.",
])
def test_an_acknowledgement_is_not_a_rejection(sentence):
    r = read("Talent <talent@globex.example>", "Your application", THANKS + sentence)
    assert not (cls(r) == "Rejection" and r.classification.confident)


@pytest.mark.parametrize("ask", [
    "Could you please share your current salary, expected salary and notice period?",
    "To proceed, kindly provide the following information:\n1. Notice period\n2. Current salary\n3. Visa status",
    "Are you available for a short call this week, and are you able to relocate to Dubai?",
    "Please reply with your updated CV and your earliest joining date.",
])
@pytest.mark.parametrize("sender", ["Priya Nair <priya.nair@globex.example>", "Careers <careers@globex.example>"])
def test_a_question_on_a_tracked_thread_is_a_reply_that_needs_an_answer(ask, sender):
    r = read(sender, "Re: Application for Data Engineer", "Dear Alex,\n\nThank you for applying for the Data Engineer role.\n\n" + ask,
             on_tracked_thread=True)
    assert r.action_needed is True
    assert cls(r) in ("Recruiter Reply", "Interview")  # a call this week may also be read as an interview; never an Auto-ack
    if "salary" in ask or "CV" in ask:
        assert cls(r) == "Recruiter Reply"


def test_the_question_in_the_key():
    r = do_read(FIX["human_questions"])
    assert cls(r) == "Recruiter Reply" and r.action_needed is True and not r.bounce and not r.ignore


def test_a_plain_acknowledgement_on_a_tracked_thread_needs_nothing():
    r = read("Careers <careers@globex.example>", "Re: Application for Data Engineer",
             THANKS + "We have received your application and will review it shortly.", on_tracked_thread=True)
    assert cls(r) == "Auto-ack" and r.action_needed is False


@pytest.mark.parametrize("name", ["li_update_6", "workable_reject", "li_sent_1", "greenhouse_ack", "li_viewed_5", "bounce"])
def test_mail_that_asks_nothing_needs_no_action(name):
    assert do_read(FIX[name]).action_needed is False


@pytest.mark.parametrize("name", ["indeed_message_14", "hirevue_invite", "hirevue_reminder", "human_questions"])
def test_mail_that_waits_for_you_needs_action(name):
    assert do_read(FIX[name]).action_needed is True


# ---- fault 8: bounces ------------------------------------------------------------------------------------------------

BOUNCES = [
    (FIX["bounce"]["sender"], FIX["bounce"]["subject"], FIX["bounce"]["text"]),
    ("Mail Delivery Subsystem <mailer-daemon@googlemail.com>", "Delivery Status Notification (Failure)",
     "Message not delivered\n\nYour message couldn't be delivered to hr@globex.example because the remote server is misconfigured."),
    ("Microsoft Outlook <postmaster@globex.example>", "Undeliverable: Application for Data Engineer",
     "Your message to careers@globex.example couldn't be delivered.\n\nThe address wasn't found at globex.example."),
]


@pytest.mark.parametrize("sender,subject,text", BOUNCES, ids=["not-found", "server", "outlook"])
@pytest.mark.parametrize("on_thread", [True, False])
def test_a_bounce_is_a_bounce_and_never_a_reply(sender, subject, text, on_thread):
    r = read(sender, subject, text, on_tracked_thread=on_thread)
    assert r.bounce is True and r.needs_ai is False and r.jobs == []
    assert cls(r) not in ("Rejection", "Interview", "Assessment", "Recruiter Reply", "Application Confirmation", "Auto-ack")


def test_a_rejection_that_says_undeliverable_things_is_not_a_bounce():
    r = read("Talent <talent@globex.example>", "Your application",
             THANKS + "We have decided not to move forward. Replies to this address are not delivered to our team.")
    assert r.bounce is False and cls(r) == "Rejection"


# ---- one-time codes --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text,html", [
    ("Dear Alex,\n\nWe need you to confirm your identity so that your job application can proceed. Your code is 483920.", None),
    (None, "<p>Dear Alex,</p><p>We need you to confirm your identity so that your job application can proceed.</p><h2>Your code is 483920.</h2>"),
])
def test_a_one_time_code_is_ignored_and_not_kept_in_the_reading(text, html):
    f = FIX["oracle_otp"]
    r = do_read(f, text=text, html=html)
    assert r.ignore is True and r.needs_ai is False and r.jobs == [] and r.action_needed is False
    assert "483920" not in repr(r)


@pytest.mark.parametrize("name", ["bayt_digest_17", "oracle_otp"])
def test_ignored_layouts(name):
    r = do_read(FIX[name])
    assert r.ignore is True and r.needs_ai is False


# ---- unknown senders and rules: suggest, do not guess ----------------------------------------------------------------


@pytest.mark.parametrize("sender,subject,text", [
    ("Careers <careers@globex.example>", "Your application", "Thank you for applying. We have received your application."),
    ("Talent <talent@agency.example>", "Update", "Unfortunately our client will not be moving forward with your application."),
    ("Nora <nora@agency.example>", "A role for you", "Your profile matches a role at one of our clients. Are you interested?"),
])
def test_rules_never_guess_a_company_or_role_the_words_do_not_state(sender, subject, text):
    for j in read(sender, subject, text).jobs:
        assert j.company is None and j.role is None


def test_a_reading_never_invents_words():
    """Whatever company or role comes out of any fixture is written in that e-mail, literally."""
    for f in KEY:
        seen = " ".join(re.sub(r"<[^>]+>", " ", " ".join(str(f[k] or "") for k in ("sender", "subject", "text", "html"))).split()).replace("&amp;", "&")
        for j in do_read(f).jobs:
            for v in (j.company, j.role):
                assert v is None or v in seen, (f["name"], v)
