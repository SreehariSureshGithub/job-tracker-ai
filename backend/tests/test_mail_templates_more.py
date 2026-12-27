"""Layouts and wordings beyond the answer key, with invented names and numbers."""
import json
import re
from datetime import datetime, timezone
from html import escape
from pathlib import Path

import pytest

from app.intake import read_mail
from app.mail_templates import body_text, extract
from app.mail_templates.wording import company_name, role_and_company, what_happened
from app.mail_text import clean_body

CASES = json.loads((Path(__file__).parent / "fixtures" / "mail_templates_more.json").read_text(encoding="utf-8"))["emails"]
RECEIVED = datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc)


def page(lines):
    return "<html><body>" + "".join(f"<p>{escape(x)}</p>" for x in lines) + "</body></html>"


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_extract(case):
    found = extract(case["sender"], case["subject"], None, page(case["lines"]), received_at=RECEIVED)
    assert found.complete is case["complete"]
    assert len(found.jobs) == len(case["jobs"])
    for got, want in zip(found.jobs, case["jobs"]):
        for field, value in {"work_mode": None, "job_ref": None, "applied_on": None, **want}.items():
            actual = getattr(got, field)
            assert (actual.isoformat() if field == "applied_on" and actual else actual) == value, field


def test_naukrigulf_role_and_company_share_a_cell_and_twins_are_both_kept():
    block = ("<tr><td><div><strong><a>Data Engineer</a></strong> <span>Confidential Company</span></div></td></tr>"
             "<tr><td>Dubai - United Arab Emirates (UAE)</td></tr><tr><td>Application Submitted</td></tr>")
    html = ("<table><tr><td>Check the status of all the 2 jobs you’ve applied to</td></tr><tr><td>On 09 Dec 2026</td></tr>"
            f"{block}{block}<tr><td>View all 2 jobs</td></tr></table>")
    found = extract("updates@naukrigulf.com", "Review your application summary in Naukrigulf", None, html)
    assert found.complete
    assert [(j.role, j.company) for j in found.jobs] == [("Data Engineer", "Confidential Company")] * 2


@pytest.mark.parametrize("sender", ["messages-noreply@linkedin.com", '"jobs-noreply@linkedin.com" <x@mailer.example>',
                                    "jobs-noreply@linkedin.com.mailer.example", "x@notworkablemail.com", "", None])
def test_other_senders_have_no_template(sender):
    assert extract(sender, "Your application was sent to Copper Finch", "text", None) is None


def test_a_footer_under_a_heading_gives_way_to_the_html():
    plain = ("----------------------------------------\n\nThis email was intended for Alex Morgan (Engineer)\n"
             "Learn why we included this: https://example.com/help\nYou are receiving LinkedIn notification emails.\n\n"
             "Unsubscribe: https://example.com/u")
    html = page(["Your application was viewed by Copper Finch", "Great job getting noticed."])
    assert "getting noticed" in clean_body(plain, html)
    assert clean_body(plain, None)  # no HTML: the plain part is all there is


@pytest.mark.parametrize("sentence", ["The position has been closed.", "This role was cancelled.", "We have withdrawn this vacancy.",
                                      "We are no longer hiring for this."])
@pytest.mark.parametrize("sender", ["no-reply@us.greenhouse-mail.io", "Copper Finch <no-reply@copperfinch.example>"])
def test_a_job_that_is_gone_is_neither_an_acknowledgement_nor_a_rejection(sentence, sender):
    said = f"Thank you for applying for the Data Engineer position at Copper Finch. {sentence}"
    reading = read_mail(sender, "Your application to Copper Finch", said, None)
    assert reading.classification.classification == "Unknown" and reading.needs_ai and not reading.jobs
    hypothetical = f"Thank you for applying for the Data Engineer position at Copper Finch. If so, or if it is closed: {sentence.lower()}"
    assert read_mail(sender, "Your application to Copper Finch", hypothetical, None).classification.classification == "Auto-ack"


def test_text_hidden_from_outlook_only_is_read():
    html = '<html><body><p>One more step.</p><a style="mso-hide:all">Complete the additional step</a></body></html>'
    assert "Complete the additional step" in body_text(None, html)


def stated(sentence):
    reading = read_mail("Copper Finch <no-reply@copperfinch.example>", "We have your application", sentence, None)
    return [(j.company, j.role) for j in reading.jobs]


@pytest.mark.parametrize("number", ["Req. 30117", "Ref. HR-204", "No. 55", "Nr. 9", "req. #812"])
def test_a_full_stop_before_a_number_does_not_end_the_sentence(number):
    said = f"Thank you for applying for the Data Engineer ({number}) position at Copper Finch. We have received your application."
    assert stated(said) == [("Copper Finch", f"Data Engineer ({number})")]


@pytest.mark.parametrize("company", ["Copper Finch", "IBM", "Copper Finch (Middle East)", "Copper Finch L.L.C", "Finchbooking.com",
                                     "Finch.co", "St.Gallen Robotics", "Copper.Net"])
@pytest.mark.parametrize("gap", [" ", ""], ids=["space", "no space"])
def test_a_company_ends_with_its_sentence_also_without_a_space(company, gap):
    said = f"Thank you for applying for the Data Engineer position at {company}.{gap}We have received your application."
    assert [c.rstrip(".") for c, _ in stated(said)] == [company]


@pytest.mark.parametrize("name", ["Copper Finch" + " and everything that it stands for" * 3, "C" * 130])
def test_a_name_longer_than_any_real_one_is_none_not_cut(name):
    company = stated(f"Thank you for applying for the Data Engineer position at {name}. We have received your application.")
    assert all(c is None for c, _ in company), company
    role = stated(f"Thank you for applying for the position of {name * 2} at Copper Finch. We have received your application.")
    assert all(r is None for _, r in role), role


# Empty and odd cells: each text of each known layout in turn. No template may raise, and no name may be punctuation.
ODD = ["", "|", " | ", "·", " · ", "-", "(", "0", "Easy Apply", "word " * 90]
SEEDS = json.loads((Path(__file__).parent / "fixtures" / "email_templates.json").read_text(encoding="utf-8"))["emails"]


def variants(text, html):
    """The mail with one text replaced: a text node of the HTML, or a line of the plain part."""
    if html:
        parts = re.split(r"(?<=>)([^<>]*\S[^<>]*)(?=<)", html)
        for i in range(1, len(parts), 2):
            for odd in ODD:
                yield text, "".join(parts[:i] + [odd] + parts[i + 1:])
    if text:
        lines = text.split("\n")
        for i in (i for i, line in enumerate(lines) if line.strip()):
            for odd in ODD:
                yield "\n".join(lines[:i] + [odd] + lines[i + 1:]), None


@pytest.mark.parametrize("case", SEEDS + CASES, ids=lambda c: c["name"])
def test_an_empty_or_odd_cell_never_raises(case):
    text, html = case.get("text"), case.get("html") or (page(case["lines"]) if "lines" in case else None)
    for changed_text, changed_html in variants(text, html):
        found = extract(case["sender"], case["subject"], changed_text, changed_html, received_at=RECEIVED)
        for job in found.jobs if found else []:
            assert job.company is None or re.search(r"\w", job.company), job.company
            assert job.role is None or re.search(r"\w", job.role), job.role
            assert job.company or not found.complete


@pytest.mark.parametrize("sentence", [
    "We can't wait to learn more about you.", "We are glad you chose to apply.", "Someone from our team will be in touch.",
    "See what fits (and what doesn't), and whether this is the best use of your skills.",
])
def test_a_friendly_sentence_leaves_an_acknowledgement_as_it_is(sentence):
    text = f"Thank you for applying to Copper Finch. We have received your application. {sentence}"
    assert what_happened(text) == "acknowledged"


@pytest.mark.parametrize("sentence", [
    "You chose well, but we have chosen another candidate.", "We have given the place to someone else.",
    "Your application, sadly, will not be going further.", "A new colleague has been appointed to the role.",
])
def test_a_sentence_about_the_outcome_is_never_a_plain_acknowledgement(sentence):
    text = f"Thank you for applying to Copper Finch. We have received your application. {sentence}"
    assert what_happened(text) != "acknowledged"


# Round 3: a thank-you sentence may go on to say something else, without any word for it.
@pytest.mark.parametrize("text", [
    "We received your application and filled the post internally.", "We have your application, the role has since been frozen.",
    "Thank you for applying - the position has been put aside.", "We received your application, please send us your portfolio.",
    "We received your application and need your passport copy.", "Log into your portal and pick a slot.",
    "We cannot take your application further and cannot give all applicants feedback.",
])
def test_the_second_half_of_a_sentence_is_read_too(text):
    assert what_happened(f"Thank you for applying to Copper Finch. We have received your application.\n{text}") != "acknowledged"


@pytest.mark.parametrize("text,company", [
    ("A career at Copper Finch is about seeing further.", "Copper Finch"),
    ("Thank you for your interest in Copper Finch, we wish you a pleasant week.", "Copper Finch"),
    ("I am applying to Copper Finch, and I am still keen.", "Copper Finch"),
    ("I am applying to Copper Finch, or a junior seat on the same team.", "Copper Finch"),
    ("Thank you for applying to Copper Finch, a leading maker of lamps.", "Copper Finch"),
    ("Thank you for applying to Copper Finch and I hope you are well.", "Copper Finch"),
    ("Thank you for applying to Copper Finch, Inc.", "Copper Finch, Inc."),
    ("Thank you for applying to Finch, Lantern & Partners.", "Finch, Lantern & Partners"),
    ("Thank you for applying to Free Will Studios.", "Free Will Studios"),
])
def test_a_company_name_ends_where_the_sentence_goes_on(text, company):
    assert role_and_company(text)[1] == company


def test_a_name_that_is_all_sentence_is_no_name():
    assert company_name("is about to change") is None


@pytest.mark.parametrize("wish", [
    "We wish you success in your job search.", "We wish you all the best for your future.",
    "Wishing you every success in your career.", "We wish you the best of luck elsewhere.", "Good luck with your search.",
])
def test_a_goodbye_that_sends_you_elsewhere_is_left_undecided(wish):
    assert what_happened(f"Thank you for applying to Copper Finch. We have received your application. {wish}") is None


@pytest.mark.parametrize("wish", ["We wish you a great week.", "Wishing you success,", "Good luck!", "All the best,"])
def test_a_plain_closing_wish_says_nothing(wish):
    assert what_happened(f"Thank you for applying to Copper Finch. We have received your application.\n{wish}") == "acknowledged"


def test_a_stated_rejection_stays_one_whatever_it_wishes():
    assert what_happened("Thank you for applying. We will not be moving forward. We wish you success in your job search.") == "rejected"
