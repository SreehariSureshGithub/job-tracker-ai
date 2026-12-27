"""Phase 1, the template engine on its own: app.mail_templates (brief section 6, checks 1 and 9, and section 4 A).

Checks 1-3 print a score per fixture when they fail. The layout variations and the renamed fixtures make sure the engine
reads the layouts instead of remembering the 34 examples.
"""
import copy
import re
from datetime import date

import pytest
from phase1_support import (
    APPLIED_ON, FIX, FIXED, FIELDS, KEY, TEMPLATED, do_extract, job_errors, rows_of, score, stated, substitute, without_row,
)

EVERY = (*FIELDS, "work_mode")


def exact(f, fields=FIELDS):
    """Problems with extract() on a fixture whose layout we know: [] = complete, and every field exactly right."""
    ex = do_extract(f)
    if ex is None:
        return ["extract() returned None: not recognised as a known sender"]
    want = f["expected"]
    out = [] if ex.complete else ["complete=False"]
    out += job_errors(ex.jobs, want["jobs"], fields)
    deadline = ex.deadline.isoformat() if ex.deadline else None
    if deadline != want.get("deadline"):
        out.append(f"deadline: got {deadline}, want {want.get('deadline')}")
    return out


# ---- check 1 ---------------------------------------------------------------------------------------------------------


def test_check_1_fixed_layouts_event_company_role_location():
    right, report = score(FIXED, exact)
    assert right == len(FIXED) == 19, report


def test_fixed_layouts_work_mode():
    right, report = score(FIXED, lambda f: exact(f, EVERY))
    assert right == 19, report


def test_every_hiring_system_in_the_answer_key():
    """Workable, Ashby, Greenhouse, Teamtailor, ApplyToJob, Oracle, HireVue as well: company and role never guessed."""
    right, report = score(TEMPLATED, lambda f: exact(f, EVERY))
    assert right == len(TEMPLATED), report


# ---- the day you applied and the reference (rulings 15 and 16) --------------------------------------------------------

# LinkedIn's cards in "viewed" and "update" mails give the day without a year.
NO_YEAR = {"li_viewed_5": "2026-11-11", "li_update_6": "2026-12-09", "li_update_7": "2026-11-26", "li_update_8": "2026-12-08"}


@pytest.mark.parametrize("f", TEMPLATED, ids=lambda f: f["name"])
def test_the_day_applied_is_what_the_mail_states_or_none(f):
    days = {j.applied_on for j in do_extract(f).jobs}
    if f["name"] in APPLIED_ON:
        assert days == {date.fromisoformat(APPLIED_ON[f["name"]])}
    elif f["name"] in NO_YEAR:
        assert days <= {None, date.fromisoformat(NO_YEAR[f["name"]])}
    else:
        assert days <= {None}


@pytest.mark.parametrize("name", ["li_sent_1", "naukri_summary_16"])
@pytest.mark.parametrize("day", ["2026-11-30", "2026-12-01", "2025-12-31"])
def test_another_stated_day(name, day):
    assert [j.applied_on for j in do_extract(stated(FIX[name], day)).jobs] == [date.fromisoformat(day)]


@pytest.mark.parametrize("name", ["li_sent_1", "naukri_summary_15", "naukri_summary_16"])
def test_a_confirmation_that_does_not_say_when_is_still_complete(name):
    ex = do_extract(stated(FIX[name], None))
    assert ex.complete and {j.applied_on for j in ex.jobs} == {None}


def test_a_day_without_a_year_is_never_put_in_the_future():
    f = FIX["li_viewed_5"]
    ex = do_extract({**f, "received_at": "2027-01-05T09:00:00Z"}, html=f["html"].replace("Applied on Nov 11", "Applied on Dec 30"))
    assert ex.complete and ex.jobs[0].applied_on in (None, date(2026, 12, 30))


@pytest.mark.parametrize("f", TEMPLATED, ids=lambda f: f["name"])
def test_the_job_reference_is_apart_from_the_role(f):
    assert [j.job_ref for j in do_extract(f).jobs] == ["7316" if f["name"] == "oracle_ack" else None] * len(f["expected"]["jobs"])


@pytest.mark.parametrize("name,part", [("li_sent_1", " · Dubai, United Arab Emirates (On-site)"), ("li_sent_4", " · United Arab Emirates"),
                                       ("indeed_sent_9", "- Dubai, United Arab Emirates"), ("naukri_summary_16", "United Arab Emirates")])
def test_a_confirmation_without_the_location_it_always_has_is_incomplete(name, part):
    f = FIX[name]
    assert part in f["html"]
    ex = do_extract(f, html=f["html"].replace(part, "", 1))
    assert ex is not None and ex.complete is False


# ---- the contract ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sender", [
    "Jamie Fox <jamie.fox@dunemetrics.example>", "Sam <sam@gmail.com>", "", "not an address",
    "LinkedIn <jobs-noreply@linkedin.com.evil.example>", "LinkedIn <jobs-noreply@notlinkedin.example>",
    '"jobs-noreply@linkedin.com" <x@evil.example>',
])
def test_an_unknown_or_lookalike_sender_is_none(sender):
    from app.mail_templates import extract, is_known_sender

    f = FIX["li_update_6"]
    assert extract(sender, f["subject"], f["text"], f["html"]) is None
    assert not is_known_sender(sender)


@pytest.mark.parametrize("f", TEMPLATED, ids=lambda f: f["name"])
def test_senders_in_the_key_are_known(f):
    from app.mail_templates import is_known_sender

    assert is_known_sender(f["sender"])


@pytest.mark.parametrize("f", TEMPLATED, ids=lambda f: f["name"])
@pytest.mark.parametrize("text,html", [(None, None), ("", ""), ("Hello.", None), (None, "<html><body><table><tr><td>"),
                                       (None, "<p>Something entirely new.</p>"), ("\x00\ufeff", "</td></tr></table>")])
def test_a_known_sender_with_nothing_we_recognise_is_incomplete_and_never_crashes(f, text, html):
    ex = do_extract({**f, "subject": "Something new"}, text=text, html=html)
    assert ex is not None and ex.complete is False


def test_the_deadline_needs_the_date_the_mail_arrived():
    from app.mail_templates import extract

    f = FIX["hirevue_invite"]
    ex = extract(f["sender"], f["subject"], f["text"], None)
    assert ex.complete and ex.deadline is None  # "within 3 days" of an unknown day is not a date
    five = do_extract(f, text=f["text"].replace("within 3 days", "within 5 days"))
    assert five.deadline.isoformat() == "2026-12-14"


@pytest.mark.parametrize("f", TEMPLATED, ids=lambda f: f["name"])
def test_extraction_is_pure(f):
    before = copy.deepcopy(f)
    assert do_extract(f) == do_extract(f)
    assert f == before


# ---- what rules and the AI get for a known sender --------------------------------------------------------------------


@pytest.mark.parametrize("name", ["li_sent_1", "li_sent_3", "li_viewed_5", "li_update_6", "li_update_7", "li_update_8"])
def test_body_text_is_the_html_without_the_recommendations(name):
    from app.mail_templates import body_text

    f = FIX[name]
    body = body_text(f["text"], f["html"])
    job = f["expected"]["jobs"][0]
    assert job["role"] in body and job["company"] in body
    for recommended in ("Lantern Bay", "Machine Learning Engineer", "Junior Data Analyst", "See more jobs", "Top jobs looking"):
        assert recommended not in body, recommended
    if job["event"] == "rejected":
        assert "will not be moving forward" in body  # the half that is missing from the plain part


def test_body_text_keeps_a_cell_on_its_own_line_and_a_sentence_in_one_piece():
    from app.mail_templates import body_text

    lines = [x.strip() for x in body_text(None, "<table><tr><td>Data\n   Engineer</td><td><b>Acme</b> <i>Labs</i></td></tr>"
                                                "<tr><td>Dubai</td></tr></table>").splitlines() if x.strip()]
    assert lines == ["Data Engineer", "Acme Labs", "Dubai"]


def test_body_text_falls_back_to_the_plain_part():
    from app.mail_templates import body_text

    f = FIX["workable_reject"]
    assert "move forward with other candidates" in body_text(f["text"], None)


# ---- the same layouts about other jobs -------------------------------------------------------------------------------

PLAIN = (["Tidemark Robotics", "Copper Finch", "Velvet Anchor Studio", "Sable Meridian", "Juniper Kite"],
         ["Site Reliability Engineer", "Technical Writer", "Payroll Accountant", "Growth Lead", "Embedded C Developer"],
         ["Al Ain", "Fujairah, United Arab Emirates", "Muscat, Oman"])
# Punctuation the layouts themselves use as separators, and HTML entities.
AWKWARD = (["Cobalt & Quay (MENA)", "O'Dell, Pike & Co", "1000 Lanterns", "Finch@Work", "north/south labs"],
           ["Senior ML/AI Engineer - Arabic NLP (Contract)", "C++ & Rust Developer", "Engineer at Scale, Platform", "R&D Lead | GenAI", "Data Engineer II"],
           ["Ras Al Khaimah, United Arab Emirates", "Dubai Marina & JBR", "Doha, Qatar"])
# Words the rules react to. They are names here, so they say nothing about what happened.
LOADED = (["Rejection Letters Press", "Offer Valley", "Interview Kickstart Labs", "Unfortunately Yours Media", "Assessment Works"],
          ["Interview Coordinator", "Assessment Designer", "Offer Management Analyst", "Test Automation Engineer", "Candidate Experience Lead"],
          ["Sharjah", "Ajman, United Arab Emirates", "Dubai"])


def renamed(f, names):
    companies, roles, places = names
    pairs = {}
    for kind, values in (("company", companies), ("role", roles), ("location", places)):
        seen = dict.fromkeys(j[kind] for j in f["expected"]["jobs"] if j[kind])
        pairs.update(zip(seen, values))
    if f["name"] == "li_sent_4":  # its subject shortens the company name; the card in the body is what counts
        pairs["Oryx Loop, SARL"] = companies[0]
    return substitute(f, pairs)


@pytest.mark.parametrize("names", [PLAIN, AWKWARD, LOADED], ids=["plain", "awkward", "loaded"])
def test_fixed_layouts_about_other_jobs(names):
    fixtures = [renamed(f, names) for f in FIXED]
    right, report = score(fixtures, exact)
    assert right == len(fixtures), report


@pytest.mark.parametrize("names", [PLAIN, LOADED], ids=["plain", "loaded"])
def test_hiring_systems_about_other_jobs(names):
    fixtures = [renamed(f, names) for f in TEMPLATED if f not in FIXED]
    right, report = score(fixtures, exact)
    assert right == len(fixtures), report


# ---- the same mail with a different layout ---------------------------------------------------------------------------


def _outside_tags(html, change):
    """Apply `change` to the text between tags only."""
    return "".join(p if p.startswith("<") else change(p) for p in re.split(r"(<[^>]*>)", html))


def one_line(html):
    return re.sub(r">\s+<", "><", re.sub(r"\s+", " ", html))


def wrapped_source(html):
    """Line breaks and indentation in the middle of names and sentences: HTML says they are spaces."""
    return _outside_tags(html, lambda t: re.sub(r"(?<=\S) (?=\S)", "\r\n        ", t))


def nested_tables(html):
    """Every paragraph in a table of its own, and the whole mail in three more."""
    html = re.sub(r"<p>(.*?)</p>", r"<table><tbody><tr><td><div><p>\1</p></div></td></tr></tbody></table>", html, flags=re.S)
    head, tail = re.split(r"(?<=<body>)", html, maxsplit=1)
    return head + "<table><tr><td>" * 3 + tail.replace("</body>", "</td></tr></table>" * 3 + "</body>", 1)


def attributes(html):
    html = re.sub(r"<(td|tr|table|p|div|h[1-3])>", r'<\1 class="x > y" style="font-family:Arial; padding:0" align="left">', html)
    return html.replace("<a>", '<a href="https://example.com/x?a=1&amp;b=2" target="_blank">')


def upper_case_tags(html):
    return re.sub(r"</?[a-z][a-z0-9]*\b", lambda m: m.group(0).upper(), html)


def invisible_padding(html):
    """What mailers put at the top: a style sheet, a comment, a tracking pixel and a row of zero-width characters."""
    junk = ("<style>td { color: #000 } .Offer:after { content: 'Interview' }</style><!-- Rejected: Data Analyst at Nobody Inc -->"
            '<img src="https://example.com/p.gif" width="1" height="1" alt=""><div style="display:none">' + "&#847;&zwnj;&nbsp;" * 30 + "</div>")
    return html.replace("<body>", "<body>" + junk, 1)


def hard_spaces(html):
    return _outside_tags(html, lambda t: t.replace(" · ", "&nbsp;&middot;&nbsp;").replace(", United", ",&nbsp;United"))


def inline_markup(html):
    """Bold and spans inside a line do not start a new line."""
    return re.sub(r"<p>\s*([^<>]+?) · ([^<>]+?)\s*</p>", r"<p><strong>\1</strong><span> · </span><span>\2</span></p>", html)


LAYOUTS = [one_line, wrapped_source, nested_tables, attributes, upper_case_tags, invisible_padding, hard_spaces, inline_markup]


@pytest.mark.parametrize("change", LAYOUTS, ids=lambda c: c.__name__)
def test_the_layout_may_change_as_long_as_the_content_does_not(change):
    fixtures = [{**f, "html": change(f["html"])} for f in FIXED if f["html"]]
    assert len(fixtures) == 17
    right, report = score(fixtures, exact)
    assert right == len(fixtures), report


def as_html(f):
    """A plain-text mail sent as HTML only."""
    paragraphs = "".join(f"<p>{p.replace(chr(10), '<br>')}</p>" for p in f["text"].split("\n\n"))
    return {**f, "text": None, "html": f"<html><body><div><table><tr><td>{paragraphs}</td></tr></table></div></body></html>"}


def as_wrapped_text(f):
    """The same text, hard-wrapped at 60 columns with Windows line ends."""
    import textwrap

    return {**f, "text": "\r\n".join("\r\n".join(textwrap.wrap(x, 60)) for x in f["text"].split("\n"))}


@pytest.mark.parametrize("change", [as_html, as_wrapped_text], ids=lambda c: c.__name__)
def test_hiring_systems_may_change_how_they_send_the_same_words(change):
    fixtures = [change(f) for f in TEMPLATED if not f["html"]]
    right, report = score(fixtures, exact)
    assert right == len(fixtures) == 12, report


@pytest.mark.parametrize("mode", ["On-site", "Hybrid", "Remote"])
def test_linkedin_work_mode_is_read_from_the_card(mode):
    f = FIX["li_sent_1"]
    ex = do_extract(f, html=f["html"].replace("(On-site)", f"({mode})"))
    assert (ex.jobs[0].location, ex.jobs[0].work_mode) == ("Dubai, United Arab Emirates", mode)


def test_the_same_company_in_the_recommendations_changes_nothing():
    """The real merge fault: another job at the SAME company under "similar jobs"."""
    for name in ("li_sent_1", "li_viewed_5", "li_update_6"):
        f = FIX[name]
        company = f["expected"]["jobs"][0]["company"]
        assert exact({**f, "html": f["html"].replace("Lantern Bay", company).replace("Marlin Peak", company)}) == [], name


# ---- a LinkedIn "update" is not automatically a rejection ------------------------------------------------------------

DECISION = re.compile(r"Thank you for your interest in the .*? position at .*?<br/><br/>", re.S)


def linkedin_update(sentence):
    f = FIX["li_update_6"]
    html, n = DECISION.subn(lambda m: sentence + "<br/><br/>", f["html"], count=1)
    assert n == 1
    return do_extract(f, html=html)


@pytest.mark.parametrize("sentence", [
    "The hiring team has paused this search and will be in touch if anything changes.",
    "Your application has moved to another stage. The team will explain what that means.",
    "Blue Falaj Labs has changed the details of this job.",
    "",
])
def test_an_unknown_sentence_in_a_linkedin_update_is_incomplete(sentence):
    ex = linkedin_update(sentence)
    assert ex is not None and ex.complete is False
    assert not [j for j in ex.jobs if j.event == "rejected"]


@pytest.mark.parametrize("sentence", [
    "Thank you for applying. We have decided to pursue other candidates for this position.",
    "Unfortunately, the position has been filled.",
    "After careful consideration we won’t be moving forward with your application.",
])
def test_a_rejection_in_other_words_is_a_rejection_or_unknown_never_anything_else(sentence):
    ex = linkedin_update(sentence)
    assert ex.complete is False or [j.event for j in ex.jobs] == ["rejected"]


# ---- check 9: a table row removed ------------------------------------------------------------------------------------

# (fixture, text inside the row that goes). What it held is stated nowhere else in the mail.
CUTS = [
    ("li_sent_1", "<a>AI Engineer</a>"), ("li_sent_1", "Palm Circuit · Dubai"),
    ("li_sent_2", "Vision &amp; Edge</a>"), ("li_sent_3", "Harbour Nine Tech · Sharjah"), ("li_sent_4", "<a>Junior Data Analyst</a>"),
    ("li_viewed_5", "<a>Forward Deployed Engineer, Platform</a>"), ("li_viewed_5", "Saffron Grid · Dubai"),
    ("li_update_6", "Unfortunately, we will not"), ("li_update_7", "Unfortunately, we will not"), ("li_update_8", "Unfortunately, we will not"),
    ("indeed_sent_9", "Northwind Souk</a>"), ("indeed_sent_11", "Confidential</a>"),
    ("naukri_summary_15", "Junior Data Analyst"), ("naukri_summary_15", "Marlin Peak"),
    ("naukri_summary_16", "Cedar &amp; Tide"), ("naukri_summary_16", "<td>United Arab Emirates</td>"),
]


@pytest.mark.parametrize("name,needle", CUTS, ids=[f"{n}-{x[:24]}" for n, x in CUTS])
def test_check_9_a_missing_row_is_incomplete(name, needle):
    f = FIX[name]
    ex = do_extract(f, html=without_row(f["html"], needle))
    assert ex is not None and ex.complete is False


@pytest.mark.parametrize("f", [f for f in FIXED if f["html"]], ids=lambda f: f["name"])
def test_whichever_row_goes_missing_a_complete_answer_is_still_right(f):
    """Each row in turn: no crash, and `complete` is never claimed for a wrong job, a missing one or a shifted field.
    A location or work mode that went with its row may be None, except where the layout always states a location (ruling 16)."""
    want, wrong = f["expected"]["jobs"], []
    always = f["expected"]["template"] in ("li_sent", "indeed_sent", "naukri_summary")
    for a, b in rows_of(f["html"]):
        ex = do_extract(f, html=f["html"][:a] + f["html"][b:])
        assert ex is not None
        if not ex.complete:
            continue
        fine = len(ex.jobs) == len(want) and all(
            (g.event, g.company, g.role) == (w["event"], w["company"], w["role"])
            and (g.location == w["location"] or (g.location is None and not always))
            and g.work_mode in (None, w["work_mode"]) for g, w in zip(ex.jobs, want))
        if not fine:
            wrong.append((f["html"][a:b][:120], ex.jobs))
    assert not wrong


@pytest.mark.parametrize("f", KEY, ids=lambda f: f["name"])
def test_a_mail_cut_off_anywhere_never_crashes(f):
    for part in ("html", "text"):
        whole = f[part] or ""
        for k in range(0, len(whole), max(1, len(whole) // 25)):
            do_extract(f, **{part: whole[:k]})


# ---- the shared helpers ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("domain", [
    "linkedin.com", "indeed.com", "naukrigulf.com", "bayt.com", "candidates.workablemail.com", "ashbyhq.com", "us.greenhouse-mail.io",
    "saffrongrid.teamtailor-mail.com", "applytojob.com", "workflow.mail.em2.cloud.oracle.com", "mail.hirevue-app.eu",
])
def test_every_mailer_in_the_key_is_on_the_one_list(domain):
    from app.mailers import SHARED_MAILERS, is_shared_mailer, is_unmatchable_address

    assert SHARED_MAILERS and is_shared_mailer(domain) and is_shared_mailer(domain.upper())
    assert is_unmatchable_address(f"no-reply@{domain}")


@pytest.mark.parametrize("addr", ["hr@globex.example", "priya.nair@dunemetrics.example", "careers@oryxloop.example", "someone@gmail.com"])
def test_an_employers_own_address_can_be_matched(addr):
    from app.mailers import is_shared_mailer, is_unmatchable_address

    assert not is_unmatchable_address(addr) and not is_shared_mailer(addr.split("@")[1])


@pytest.mark.parametrize("domain", ["notlinkedin.com", "linkedin.com.evil.example", "myindeed.com", "ashbyhq.com.example", "example"])
def test_a_lookalike_domain_is_not_a_shared_mailer(domain):
    from app.mailers import is_shared_mailer

    assert not is_shared_mailer(domain)


@pytest.mark.parametrize("text", [
    "Your code is 483920.", "Your verification code: 483920", "Use 483920 to confirm your identity.", "One-time passcode 483920 expires in 10 minutes",
    "Your code is\n\n483920",
])
def test_one_time_codes_are_masked(text):
    from app.mail_text import mask_codes

    assert "483920" not in mask_codes(text)


@pytest.mark.parametrize("text", [
    "Interview on 27 November 2026 at 14:00.", "Junior Data Scientist - 7316", "Expected salary: AED 12000 per month", "Application 281604 was received.",
])
def test_ordinary_numbers_are_not_masked(text):
    from app.mail_text import mask_codes

    assert mask_codes(text) == text


FOOTER = "Unsubscribe: https://example.com/u\nPrivacy policy\nYou are receiving this email because you applied."


def test_clean_body_uses_the_html_when_the_plain_part_is_only_a_footer():
    from app.mail_text import clean_body

    html = "<p>Dear Alex,</p><p>We will not be moving forward with your application.</p>"
    for plain in (None, "", "  \n", FOOTER, FIX["li_update_6"]["text"]):
        assert "not be moving forward" in clean_body(plain, html), plain


def test_clean_body_keeps_the_plain_part_of_a_persons_reply():
    """Quotes are marked in the plain part; in this HTML nothing says the old rejection is a quote."""
    from app.mail_text import clean_body

    plain = "Hi Alex,\n\nCould you send me your notice period?\n\nPriya\n\n> Unfortunately we will not be moving forward.\n"
    html = "<p>Hi Alex,</p><p>Could you send me your notice period?</p><p>Priya</p><div>Unfortunately we will not be moving forward.</div>"
    out = clean_body(plain, html)
    assert "notice period" in out and "moving forward" not in out


def test_a_short_personal_mail_is_not_taken_for_a_footer():
    from app.mail_text import clean_body

    assert clean_body("Can you talk at 4?", "<p>Can you talk at 4?</p><p>Sent with SomeMailer, the best mailer</p>") == "Can you talk at 4?"
