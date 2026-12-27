"""HireVue: the invitation to a recorded interview and its reminder. The sender is shown as the employer."""
import re
from datetime import timedelta

from . import wording
from .base import Extraction, Mail, stated_date

SENDERS = ("hirevue-app.eu", "hirevue-app.com", "hirevue.com")

_WITHIN = re.compile(r"\bwithin (\d{1,2}) days?\b", re.I)
_UNTIL = re.compile(r"\b(?:expires?d? on|deadline(?: is|:)|complete (?:it|the [\w ]{0,20}interview) by) ([^.\n]{0,30})", re.I)


def parse(mail: Mail) -> Extraction:
    found = wording.read(mail, "hirevue", company=mail.name.strip('" ') or None)
    if found.jobs and found.jobs[0].event in ("assessment", "reminder", "interview"):
        if (m := _WITHIN.search(mail.prose)) and mail.received_on:
            found.deadline = mail.received_on + timedelta(days=int(m.group(1)))
        elif m := _UNTIL.search(mail.prose):
            found.deadline = stated_date(m.group(1), mail.received_on, past=False)
    return found
