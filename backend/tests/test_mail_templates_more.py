"""Layouts and wordings beyond the answer key, with invented names and numbers."""
import json
from datetime import datetime, timezone
from html import escape
from pathlib import Path

import pytest

from app.intake import read_mail
from app.mail_templates import body_text, extract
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
