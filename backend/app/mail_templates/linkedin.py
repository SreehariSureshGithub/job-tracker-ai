"""LinkedIn's application mails: sent, viewed and update. Read from the job card, never from the recommendations."""
import re

from .base import Extraction, JobEvent, Mail, ignored, is_badge, place, same_name, stated_date, unknown
from .wording import what_happened

SENDERS = ("jobs-noreply@linkedin.com",)

_SENT = re.compile(r"\byour application was sent to (.+)$", re.I)
_VIEWED = re.compile(r"^your application was viewed by (.+)$", re.I)
_UPDATE = re.compile(r"^your application to (.+) at (.+)$", re.I)
# nothing about an application that was made: reminders, recommendations and the weekly list of statuses
_NOTHING = re.compile(
    r"you have new application updates|complete your application|, apply (to|now)\b|^apply now|your saved job|"
    r"\b(is|are) hiring\b|new jobs similar",
    re.I,
)
_HEADING = re.compile(r"^(your application (was|to)\b|your update from\b|great job getting|now, take|(hi|hello|dear)\b)", re.I)
_FOOTER = re.compile(r"^this email was intended for", re.I)
_SIGN_OFF = re.compile(r"^(regards|best regards|kind regards|top jobs)\b", re.I)


def parse(mail: Mail) -> Extraction:
    lines = mail.lines
    for i, line in enumerate(lines):
        if _FOOTER.match(line):
            lines = lines[:i]
            break
    if m := _SENT.search(mail.subject):
        return _sent(mail, lines, m.group(1))
    if m := _VIEWED.search(mail.subject):
        return _viewed(mail, lines, m.group(1))
    if m := _UPDATE.search(mail.subject):
        return _update(mail, lines, m.group(1), m.group(2))
    return ignored("linkedin_other") if _NOTHING.search(mail.subject) else unknown("linkedin")


def _card(mail: Mail, lines: list[str], event: str) -> tuple[JobEvent, list[str]] | None:
    """The job card: a heading, the role on one line, "Company · Location (mode)" on the next. Also what follows the
    card. A line more or less between them and the role cannot be told."""
    at = next((i for i, x in enumerate(lines) if " · " in x), 0)
    if at < 2 or not _HEADING.match(lines[at - 2]) or _HEADING.match(lines[at - 1]) or is_badge(lines[at - 1]):
        return None
    company, _, where = lines[at].rpartition(" · ")
    location, mode = place(where)
    if not company.strip() or not location:
        return None
    job = JobEvent(event, company=company.strip(), role=lines[at - 1], location=location, work_mode=mode)
    if job.company is None:  # nothing but a bar stands where the company should
        return None
    rest = lines[at + 1 :]
    if rest and rest[0].lower().startswith("applied on "):
        job.applied_on = stated_date(rest[0], mail.received_on)
        rest = rest[1:]
    return job, rest


def _first_word(name: str) -> str:
    return next(iter(re.findall(r"\w+", name.lower())), "")


def _sent(mail: Mail, lines: list[str], company: str) -> Extraction:
    card = _card(mail, lines, "applied")
    # the subject may shorten the company ("Acme, LLC" for "Acme | Managed Services"): the first word must agree
    if card is None or _first_word(card[0].company) != _first_word(company):
        return unknown("linkedin_sent")
    return Extraction("linkedin_sent", complete=True, jobs=[card[0]])


def _viewed(mail: Mail, lines: list[str], company: str) -> Extraction:
    card = _card(mail, lines, "viewed")
    if card is None or not same_name(card[0].company, company):
        return unknown("linkedin_viewed")
    return Extraction("linkedin_viewed", complete=True, jobs=[card[0]])


def _update(mail: Mail, lines: list[str], role: str, company: str) -> Extraction:
    """An update is not automatically a rejection: the sentence under the card decides."""
    card = _card(mail, lines, "rejected")
    if card is None or not (same_name(card[0].company, company) and same_name(card[0].role, role)):
        return unknown("linkedin_update")
    job, rest = card
    decision = []
    for line in rest:
        if _SIGN_OFF.match(line):
            break
        decision.append(line)
    if what_happened("\n".join(decision)) != "rejected":
        return unknown("linkedin_update")
    return Extraction("linkedin_update", complete=True, jobs=[job])
