"""Oracle Cloud Recruiting: one-time codes (ignored, never kept), acknowledgements and status updates. Titles carry
the requisition number ("Data Analyst - 4821"), which is kept apart from the role."""
import re

from . import wording
from .base import Extraction, Mail, ignored

SENDERS = ("cloud.oracle.com", "oraclecloud.com")

_CODE_SUBJECT = re.compile(r"^confirm your identity\b", re.I)
_CODE_TEXT = re.compile(r"\bone-time pass ?code\b|\byour code( is|:)|\busing this code\b", re.I)
_PREFERENCES = re.compile(r"^confirm your communication preferences", re.I)
_JOB_NUMBER = re.compile(r"\(job number: *(\w+)\)", re.I)
_TRAILING_REF = re.compile(r"\s+[-–]\s*(\d{3,})$")
_DESK = re.compile(r"[\s|]*\b(human resources|talent acquisition|recruiting|recruitment|talent|careers?|hr)\b( team)?[\s|]*$", re.I)


def _signature(mail: Mail) -> str | None:
    """The line under "Sincerely," names the employer."""
    for i, line in enumerate(mail.lines[:-1]):
        if line.lower().rstrip(",") in ("sincerely", "best regards", "kind regards", "regards"):
            return _without_desk(mail.lines[i + 1])
    return None


def _without_desk(name: str) -> str | None:
    """"Acme Talent Acquisition Team" -> "Acme"."""
    previous = None
    while name != previous:
        previous, name = name, _DESK.sub("", name)
    return name.strip(" |") or None


def parse(mail: Mail) -> Extraction:
    if _PREFERENCES.search(mail.subject):
        return ignored("oracle_preferences")
    if _CODE_SUBJECT.search(mail.subject) or (_CODE_TEXT.search(mail.prose) and wording.what_happened(mail.prose) is None):
        return ignored("oracle_code")
    display = mail.name.strip('" ')
    company = (_without_desk(display) if display and "@" not in display else None) or _signature(mail)
    found = wording.read(mail, "oracle", company=company)
    number = _JOB_NUMBER.search(mail.subject)
    for job in found.jobs:
        if job.role and (m := _TRAILING_REF.search(job.role)):
            job.role, job.job_ref = job.role[: m.start()].strip(), m.group(1)
        if number:
            job.job_ref = number.group(1)
    return found
