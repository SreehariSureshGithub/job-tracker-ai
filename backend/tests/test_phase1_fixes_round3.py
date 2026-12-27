"""Phase 1, last round: rulings 38, 39, 41 and 42 with wordings and data nobody had seen. Everything here is invented.

`owner(...)` marks a fault found in this round: a strict xfail, so the mark has to go the day it is fixed."""
import re
from datetime import date

import pytest
from phase1_support import FIX, MemDB, fixture_msg, run_sync, sent_msg, substitute, tracked
from test_phase1_fixes_reading import EMPLOYER, read
from test_phase1_fixes_round2 import THANKS, cases, invite, owner, settled, two_senders
from test_phase1_fixes_tracking import REF, ROLE, asked_about, confirmed, oracle

UMBER, QUILL = "Umber Works", "Quill Harbor"
GOT_IT = f"{THANKS} We have received your application. "

# ---- ruling 38: acknowledged only on evidence -------------------------------------------------------------------------------


@two_senders
@pytest.mark.parametrize("sentence", [
    *cases(["We gave the seat to an internal colleague."]),
    *cases([
        "Our interviews are finished and your name is not on the list for the second round.",
        "We will continue without you on this occasion.",
        "The team has found its new data engineer.",
        "Things have moved quickly and the desk is taken.",
        "It was a close call, and it did not go your way.",
        "Your background impressed us, yet the fit was better elsewhere.",
        "We hired from within.",
        "We have stopped looking for a data engineer this year.",
        "Another profile matched the brief better.",
        "The recruitment for this post is over.",
        "The headcount for this team was frozen.",
    ], owner("mail-dev", "no signal word: still a plain acknowledgement that the AI never sees")),
])
def test_bad_news_without_the_usual_words_is_not_an_acknowledgement(sentence, sender):
    assert settled(read(sender, "Your application", f"{THANKS} {sentence}"), "rejected")


@two_senders
@pytest.mark.parametrize("sentence", cases([
    "Reply with a copy of your passport.",
    "We still need two referees from you.",
    "Log in to your profile and add your visa status, or we cannot process it.",
    "Send your portfolio to hr@umberworks.example before Sunday.",
    "Kindly record a short introduction and send it to us.",
    "One step is left: answer the screening questions in the portal.",
], owner("mail-dev", "something you have to do is read as a plain acknowledgement")))
def test_something_to_do_that_is_not_a_form_is_not_an_acknowledgement(sentence, sender):
    assert settled(read(sender, "Your application", f"{THANKS} {sentence}"), "message", "assessment")


@two_senders
@pytest.mark.parametrize("sentence", [
    "Our team is reviewing it.",
    "If your profile matches, we will contact you within two weeks.",
    "Due to the high number of applications we cannot answer each one personally.",
    "Please do not reply to this message, the mailbox is not monitored.",
    "Only shortlisted candidates will be contacted.",
    "If you do not hear from us within 30 days, consider it unsuccessful.",
    "The next step is a review by the hiring manager. You will hear from us either way.",
    "A member of our talent team will get in touch if there is a match.",
    "Umber Works is an equal opportunity employer and all qualified applicants are considered without regard to age or origin.",
    "Feel free to apply for other roles that suit you on our careers page.",
    "The selection process can take up to four weeks.",
])
def test_an_ordinary_acknowledgement_does_not_need_the_ai(sentence, sender):
    r = read(sender, "Your application", GOT_IT + sentence)
    assert settled(r, "acknowledged") and not r.needs_ai


# ---- ruling 39: interviews on evidence ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "Are you free on Thursday at 11 for a call with our data lead? It takes half an hour.",
    "Your CV caught our eye and we want to talk. Pick a slot in my calendar.",
    "Please attend the interview on 14 December at 10:00, third floor, reception desk.",
    "You have been shortlisted. Please finish the coding exercise before Friday.",
    "We would like to see you for a chat about the analyst opening. Our newsletter and our app have more about us.",
    "Your interview has moved from Monday to Tuesday, same time.",
])
def test_an_invitation_from_somebody_unknown_is_never_dropped(text):
    r = read("Dana Reed <dana.reed@quillharbor.example>", "Next step", f"Hi Alex,\n\n{text}")
    assert not r.ignore and settled(r, "interview", "assessment", "message")


@pytest.mark.parametrize("text", [
    "You are invited to our free interview clinic on Saturday. Please book your seat.",
    "Please join our live session: how to pass a technical assessment. Reserve your place before Friday.",
    "Get interviews for a Data Engineer role in 30 days. Schedule a call with a career coach.",
    "Let us rewrite your CV and land you an interview. Your application deserves better.",
    pytest.param("We want to speak with you about a visa package. Book a call.", marks=owner("mail-dev", "any 'speak with you' from a stranger is an interview")),
])
def test_an_offer_from_a_seller_is_never_an_interview_by_rule(text):
    assert settled(read("CareerNook <hi@careernook.example>", "For your job search", f"Hi Alex,\n\n{text}"), "ignore", "Irrelevant", "Unknown")


# ---- ruling 41: a number against a name -----------------------------------------------------------------------------------------


def test_another_employers_rejection_with_our_number_changes_nothing():
    db = MemDB([tracked(1, UMBER, ROLE, job_ref=REF, applied="2026-12-07")])
    run_sync(db, [oracle(QUILL, ROLE, REF, "m", "rejection")])
    assert db.apps["APP-001"]["status"] == "Waiting for Reply" and len(db.apps) == 1 and asked_about(db, "APP-001", "m")


@owner("tracking-dev", "the question points only at the other employer, because of the number; attaching there is a wrong Rejected")
def test_the_question_names_the_application_with_the_same_company_and_title():
    db = MemDB([tracked(1, UMBER, ROLE, job_ref=REF, applied="2026-12-07"), tracked(2, QUILL, ROLE, applied="2026-12-07")])
    run_sync(db, [oracle(QUILL, ROLE, REF, "m", "rejection")])
    assert db.emails["m"]["app_code"] == "APP-002" or asked_about(db, "APP-002", "m")


def test_a_standard_in_the_title_is_not_a_shared_number():
    db = MemDB([tracked(1, UMBER, "AS9100 Auditor", applied="2026-12-07")])
    run_sync(db, [confirmed(QUILL, "AS9100 Auditor", "m", day="2026-12-08")])
    assert len(db.apps) == 2 and not db.open_reviews


def test_a_standard_beside_a_real_number_does_not_keep_the_mail_away():
    db = MemDB([tracked(1, UMBER, "Quality Auditor (ISO 27001)", job_ref=REF, applied="2026-12-07")])
    run_sync(db, [oracle(UMBER, "Quality Auditor (ISO 27001)", REF, "m", "rejection")])
    assert db.apps["APP-001"]["status"] == "Rejected"


@pytest.mark.parametrize("subject", [f"{ROLE} - 0501234567", f"Application for {ROLE} 2026"])
def test_a_number_nothing_has_does_not_stop_a_sent_application(subject):
    db = MemDB([tracked(1, UMBER, "Payroll Accountant", job_ref="2026", applied="2026-12-07")])
    run_sync(db, [sent_msg("s1", "jobs@lanternbay.example", subject)])
    assert len(db.apps) == 2 and not db.open_reviews


# ---- ruling 42: questions that are open ------------------------------------------------------------------------------------------


def asked():
    """Another employer's mail states our number: "is it APP-001?" is open."""
    return [tracked(1, UMBER, ROLE, job_ref=REF, applied="2026-12-07")], oracle(QUILL, ROLE, REF, "ack", at="2026-12-08T08:00:00Z")


def test_an_invitation_joins_the_question_and_a_rejection_is_asked_beside_it():
    before, ack = asked()
    db = MemDB(before)
    run_sync(db, [ack, invite("inv", QUILL, ROLE, "2026-12-08T09:00:00Z"), oracle(QUILL, ROLE, None, "rej", "rejection", at="2026-12-08T12:00:00Z")])
    assert len(db.apps) == 1 and db.apps["APP-001"]["status"] == "Waiting for Reply"
    assert sorted(r["gmail_message_id"] for r in asked_about(db, "APP-001") + [r for r in db.open_reviews if r["payload"]["group"] == "answer"]) == ["inv", "rej"]


def test_another_title_at_that_employer_is_still_added():
    before, ack = asked()
    db = MemDB(before)
    run_sync(db, [ack, confirmed(QUILL, "Payroll Accountant", "li", day="2026-12-08", at="2026-12-08T10:00:00Z")])
    assert [a["role"] for a in db.apps.values()] == [ROLE, "Payroll Accountant"] and len(db.open_reviews) == 1


def second_attempt():
    """The same job confirmed again weeks later: "you may have applied to this again" is open."""
    return [tracked(1, QUILL, ROLE, applied="2026-11-20")], confirmed(QUILL, ROLE, "again", day="2026-12-08", at="2026-12-08T08:00:00Z")


def dated_rejection(day):
    f = FIX["li_update_6"]
    d = date.fromisoformat(day)
    html, n = re.subn(r"Applied on [A-Z][a-z]+ \d+", f"Applied on {d:%b} {d.day}", f["html"])
    assert n
    job = f["expected"]["jobs"][0]
    return fixture_msg(substitute({**f, "html": html}, {job["company"]: QUILL, job["role"]: ROLE}), "rej", at="2026-12-08T12:00:00Z")


@pytest.mark.parametrize("day,status", [("2026-11-20", "Rejected"), ("2026-12-08", "Waiting for Reply")])
def test_a_rejection_with_its_date_goes_to_the_attempt_of_that_date(day, status):
    before, again = second_attempt()
    db = MemDB(before)
    run_sync(db, [again, dated_rejection(day)])
    assert db.apps["APP-001"]["status"] == status and asked_about(db, "APP-001", "again")


@pytest.mark.parametrize("later", ["rejection", "invitation"])
@owner("tracking-dev", "the first attempt gets the status although the open question is which attempt it is")
def test_news_without_a_date_is_asked_while_a_second_attempt_is_open(later):
    before, again = second_attempt()
    db = MemDB(before)
    at = "2026-12-08T12:00:00Z"
    run_sync(db, [again, oracle(QUILL, ROLE, None, "m", "rejection", at=at) if later == "rejection" else invite("m", QUILL, ROLE, at)])
    assert db.apps["APP-001"]["status"] == "Waiting for Reply" and [r for r in db.open_reviews if r["gmail_message_id"] == "m"]


@owner("tracking-dev", "a waiting draft becomes an application without another look at its number")
def test_a_waiting_draft_is_checked_again_before_it_is_added():
    db = MemDB()
    try:
        run_sync(db, [oracle("Harbour Lumen Energy", ROLE, REF, "r1", "rejection", at="2026-12-08T08:00:00Z"),
                      oracle("Harbour Lumen", "Senior Data Engineer", REF, "ack", at="2026-12-08T10:00:00Z"),
                      fixture_msg(substitute(FIX["li_update_6"], {"Blue Falaj Labs": "Harbour Lumen Energy", "Data Engineer": ROLE}), "r2", at="2026-12-08T12:00:00Z")])
    except AssertionError:  # the harness's own check sees it too
        pass
    assert len(db.apps) <= 1
