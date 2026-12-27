"""Indeed: application submitted, application update, new message from an employer."""
import re

from .base import Extraction, JobEvent, Mail, place, same_name, unknown
from .wording import what_happened

SENDERS = ("indeedapply@indeed.com", "noreply@indeed.com", "no-reply@indeed.com")

_SENT = re.compile(r"^indeed application: (.+)$", re.I)
_UPDATE = re.compile(r"^an update on your application from (.+)$", re.I)
_MESSAGE = re.compile(r"^new message from ", re.I)
_SENT_TO = re.compile(r"^The following items were sent to (.+)\. Good luck!")
_RECEIVED = re.compile(r"^you[’']ve received a new message from (.+)$", re.I)


def parse(mail: Mail) -> Extraction:
    if m := _SENT.match(mail.subject):
        return _sent(mail, m.group(1))
    if m := _UPDATE.match(mail.subject):
        return _update(mail, m.group(1))
    if _MESSAGE.match(mail.subject):
        return _message(mail)
    return unknown("indeed")


def _sent(mail: Mail, subject_role: str) -> Extraction:
    """"Application submitted", the role, then "Company - Location" (on one line or two). The sentence "The following
    items were sent to X" says exactly which part of that is the company."""
    lines = mail.lines
    company = next((m.group(1).strip() for x in lines if (m := _SENT_TO.match(x))), None)
    at = next((i for i, x in enumerate(lines) if x.lower() == "application submitted"), None)
    if company is None or at is None or len(lines) <= at + 3:
        return unknown("indeed_sent")
    role, card = lines[at + 1], lines[at + 2]
    if not card.startswith(company) or not same_name(role, subject_role):
        return unknown("indeed_sent")
    rest = card[len(company) :].lstrip(". ") or lines[at + 3]
    if not rest.startswith(("-", "–")):
        return unknown("indeed_sent")
    location, mode = place(rest[1:].strip())
    job = JobEvent("applied", company=company, role=role, location=location, work_mode=mode)
    return Extraction("indeed_sent", complete=location is not None, jobs=[job])


def _update(mail: Mail, company: str) -> Extraction:
    company = company.strip()
    sentence = re.compile(rf"Thank you for applying to the (.+?) position at {re.escape(company.rstrip('.'))}")
    m = sentence.search(mail.prose)
    if m is None or what_happened(mail.prose) != "rejected":
        return unknown("indeed_update")
    return Extraction("indeed_update", complete=True, jobs=[JobEvent("rejected", company=company, role=m.group(1))])


def _message(mail: Mail) -> Extraction:
    """"You've received a new message from X", then the role, the company and (usually) the location."""
    lines = mail.lines
    found = next(((i, m.group(1).strip()) for i, x in enumerate(lines) if (m := _RECEIVED.match(x))), None)
    if found is None or len(lines) <= found[0] + 2:
        return unknown("indeed_message")
    at, company = found
    role, card = lines[at + 1], lines[at + 2]
    if card != company or not same_name(mail.subject, role):
        return unknown("indeed_message")
    where = lines[at + 3] if len(lines) > at + 3 else ""
    location, mode = place("" if where.lower() == "view message" else where)
    job = JobEvent("message", company=company, role=role, location=location, work_mode=mode)
    return Extraction("indeed_message", complete=True, jobs=[job])
