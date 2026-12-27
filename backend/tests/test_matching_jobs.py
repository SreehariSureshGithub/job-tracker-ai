"""Matching by the company and role an e-mail states. Every company and person here is invented."""
from datetime import date

import pytest

from app.followups import mail_facts
from app.matcher import build_index, compare_company, compare_role, match_job
from app.noise import is_bounce


@pytest.mark.parametrize("a,b", [
    ("Brine", "Brine LLC"), ("Brine", "Brine, SARL"), ("Brine", "BRINE FZ-LLC"), ("Brine", "Brine | Managed Services, Staffing"),
    ("Brine Labs", "BrineLabs"), ("Brine & Sons", "Brine and Sons"), ("Brine (client: a hidden AI firm)", "Brine"),
])
def test_companies_spelled_two_ways_are_the_same(a, b):
    assert compare_company(a, b) == "same" and compare_company(b, a) == "same"


@pytest.mark.parametrize("a,b", [
    ("Brine", "Brine Labs"), ("Brine Labs", "Brine Lab"), ("Brinelabs", "Brine Labs Middle East"), ("BNL", "Brine North Labs"),
    ("Confidential", "Confidential"), ("Brine", "Confidential"), ("Brine", ""), ("The Company", "Brine"),
])
def test_companies_that_might_be_the_same_are_unclear(a, b):
    assert compare_company(a, b) == "unclear" and compare_company(b, a) == "unclear"


@pytest.mark.parametrize("a,b", [("Brine", "Copper Finch"), ("Gulf Data", "Gulf Analytics"), ("Brightwave", "Brightwater")])
def test_other_companies_are_different(a, b):
    assert compare_company(a, b) == "different" and compare_company(b, a) == "different"


@pytest.mark.parametrize("a,b", [
    ("AI Engineer", "ai engineer"), ("AI Engineer", "AI Engineer (REQ-20417)"), ("AI Engineer", "AI Engineer - JR12345"),
    ("AI Engineer", "AI Engineer #88"), ("AI Engineer", "AI Engineer (m/f/d)"), ("AI Engineer", "AI Engineer - Dubai, UAE"),
    ("AI Engineer", "AI Engineer (Hybrid)"), ("ML Engineer", "Machine Learning Engineer"), ("Sr. Data Scientist", "Data Scientist (Senior)"),
    ("Fullstack Developer", "Full Stack Developer"), ("Forward Deployed Engineer, Platform", "Forward Deployed Engineer - Platform"),
    ("Data Engineer | Remote", "Data Engineer"),
])
def test_one_title_written_two_ways_is_the_same_role(a, b):
    assert compare_role(a, b) == "same" and compare_role(b, a) == "same"


@pytest.mark.parametrize("a,b", [
    ("AI Engineer", "Senior AI Engineer"), ("Data Engineer", "Data Engineer II"), ("AI Engineer", "Applied AI Engineer"),
    ("AI Engineer", "AI Engineer (Internal Tools)"), ("Machine Learning Engineer - Vision", "Machine Learning Engineer - Speech"),
    ("AI Engineer (REQ-1001)", "AI Engineer (REQ-2002)"), ("AI Engineer - Dubai", "AI Engineer - Sharjah"),
    ("AI Developer", "AI Engineer"), ("Data Anaylst", "Data Analyst"), ("Graduate Programme", "Graduate Programme 2027"),
    ("AI Engineer", ""), ("AI Engineer", None),
])
def test_titles_that_only_look_alike_are_unclear(a, b):
    assert compare_role(a, b) == "unclear" and compare_role(b, a) == "unclear"


@pytest.mark.parametrize("a,b", [
    ("AI Engineer", "Data Engineer"), ("Backend Developer", "Frontend Developer"), ("AI Engineer", "Payroll Accountant"),
    ("AI Engineer", "Machine Learning Engineer - Vision & Edge"), ("Automation Specialist (n8n / Agents)", "Data Engineer"),
])
def test_other_titles_are_different_roles(a, b):
    assert compare_role(a, b) == "different" and compare_role(b, a) == "different"


def app(n, company="Brine", role="AI Engineer", *, status="Waiting for Reply", applied="2026-12-08", platform="LinkedIn"):
    return {"app_code": f"APP-{n:03d}", "company": company, "role": role, "status": status, "date_applied": applied,
            "platform": platform, "gmail_thread_ids": [], "contact": None}


def match(apps, company="Brine", role="AI Engineer", platform="LinkedIn", event="applied", on="2026-12-09"):
    m = match_job(build_index(apps), company, role, platform, event=event, applied_on=date.fromisoformat(on))
    return m.outcome, m.app_code, m.candidates


def test_nothing_tracked_for_the_job_is_new():
    assert match([])[0] == "new"
    assert match([app(1, "Copper Finch"), app(2, role="Payroll Accountant")])[0] == "new"
    assert match([app(1, "Brine Labs", "Payroll Accountant")])[0] == "new"  # a near name, but another job anyway


@pytest.mark.parametrize("applied,attached", [("2026-12-05", False), ("2026-12-06", True), ("2026-12-12", True), ("2026-12-13", False)])
def test_a_confirmation_belongs_to_the_application_of_those_days(applied, attached):
    assert match([app(1, applied=applied)])[:2] == ("attach" if attached else "duplicate", "APP-001")


def test_applying_again_on_another_board_is_a_possible_duplicate():
    assert match([app(1, platform="Direct Email")])[:2] == ("duplicate", "APP-001")
    assert match([app(1, platform="Company Website")])[:2] == ("attach", "APP-001")  # the employer's system saw it first


def test_the_recent_one_of_two_applications_for_one_job_gets_the_confirmation():
    assert match([app(1, applied="2026-11-12"), app(2)])[:2] == ("attach", "APP-002")


def test_an_acknowledgement_or_reply_attaches_however_old_and_prefers_the_open_application():
    assert match([app(1, applied="2026-11-12", platform="Direct Email")], event="acknowledged")[:2] == ("attach", "APP-001")
    assert match([app(1, status="Rejected"), app(2)], event="rejected")[:2] == ("attach", "APP-002")
    assert match([app(1), app(2)], event="rejected") == ("unclear", None, ["APP-001", "APP-002"])


def test_a_job_that_may_be_a_tracked_one_is_unclear():
    assert match([app(1, role="Senior AI Engineer")]) == ("unclear", None, ["APP-001"])
    assert match([app(1, "Brine Labs")]) == ("unclear", None, ["APP-001"])


@pytest.mark.parametrize("apps,expected", [
    ([], ("new", None)),
    ([app(1)], ("attach", "APP-001")),
    ([app(1, status="Rejected"), app(2, role="Data Engineer")], ("attach", "APP-002")),
    ([app(1), app(2, role="Data Engineer")], ("unclear", None)),
    ([app(1, status="Rejected")], ("unclear", None)),
    ([app(1), app(2, "Brine Labs")], ("unclear", None)),
])
def test_without_a_role_only_the_one_open_application_at_that_company(apps, expected):
    assert match(apps, role=None, event="acknowledged")[:2] == expected


def test_hidden_employers_need_the_identical_role_on_the_same_board():
    tracked = [app(1, "Confidential")]
    assert match(tracked, "Confidential")[:2] == ("attach", "APP-001")
    assert match(tracked, "Confidential", platform="Indeed")[0] == "new"
    assert match(tracked, "Confidential", role="Senior AI Engineer")[0] == "new"
    assert match(tracked, "Brine")[0] == "new"  # a named employer is never matched to a hidden one


def test_no_company_is_never_new():
    assert match([app(1)], company=None)[0] == "unclear" and match([], company=" ")[0] == "unclear"


# ---- what the stored mail says about an application --------------------------------------------------------------


def stored(mid, thread, direction="in", sender="HR <hr@brine.example>", subject="Re: AI Engineer", at=1, code=None):
    return {"gmail_message_id": mid, "gmail_thread_id": thread, "app_code": code, "direction": direction,
            "from_address": sender, "subject": subject, "received_at": f"2026-12-{at:02d}T08:00:00+00:00"}


FAILED = {"sender": "Mail Delivery Subsystem <mailer-daemon@mail.example>", "subject": "Delivery Status Notification (Failure)"}


@pytest.mark.parametrize("subject,bounced", [
    ("Delivery Status Notification (Failure)", True), ("Undeliverable: AI Engineer", True), ("Undelivered Mail Returned to Sender", True),
    ("Mail delivery failed: returning message to sender", True), ("Delivery Status Notification (Delay)", False),
    ("Delayed Mail (still being retried)", False), ("Delivery Status Notification (Relay)", False),
])
def test_only_a_permanent_failure_from_the_mail_system_is_a_bounce(subject, bounced):
    assert is_bounce("postmaster@brine.example", subject) is bounced
    assert is_bounce("HR <hr@brine.example>", subject) is False  # a person writing those words is not a bounce


def test_a_bounce_on_the_thread_of_a_linked_mail_counts_even_if_the_row_does_not_track_it():
    rows = [stored("s1", "t9", "out", code="APP-001"), stored("b1", "t9", **FAILED, at=2)]
    assert mail_facts([app(1), app(2)], rows) == {
        "APP-001": {"has_incoming": False, "undelivered": True}, "APP-002": {"has_incoming": False, "undelivered": False}}


@pytest.mark.parametrize("later,undelivered", [
    (stored("r1", "t9", at=3), False), (stored("s2", "t9", "out", at=3), False),
    (stored("s2", "t9", "out", subject="Fwd: AI Engineer", at=3), True), (stored("s2", "t8", "out", at=3, code="APP-001"), True),
])
def test_what_clears_a_bounce(later, undelivered):
    rows = [stored("s1", "t9", "out", code="APP-001"), stored("b1", "t9", **FAILED, at=2), later]
    assert mail_facts([app(1)], rows)["APP-001"]["undelivered"] is undelivered
