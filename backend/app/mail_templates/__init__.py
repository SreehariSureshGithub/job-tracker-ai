"""Fixed-layout e-mails read without rules or AI (brief section 4 A). Pure functions, no I/O.

One module per sender, listed in TEMPLATES: `SENDERS` (exact addresses, or domains with their subdomains) and
`parse(mail) -> Extraction`. A new sender is one file, one line here, and fixtures.
"""
from datetime import datetime
from email.utils import parseaddr

from . import applytojob, ashby, bayt, greenhouse, hirevue, indeed, linkedin, naukrigulf, oracle_cloud, teamtailor, workable
from .base import Extraction, JobEvent, Mail, body_lines

TEMPLATES = (linkedin, indeed, naukrigulf, bayt, workable, ashby, greenhouse, teamtailor, applytojob, oracle_cloud, hirevue)

__all__ = ["Extraction", "JobEvent", "body_text", "extract", "is_known_sender"]


def _template_for(sender: str | None):
    _, address = parseaddr(sender or "")
    address = address.strip().lower()
    domain = address.rpartition("@")[2]
    for t in TEMPLATES:
        for s in t.SENDERS:
            if address == s or ("@" not in s and "@" in address and (domain == s or domain.endswith("." + s))):
                return t
    return None


def is_known_sender(sender: str | None) -> bool:
    return _template_for(sender) is not None


def extract(sender: str | None, subject: str | None, text: str | None, html: str | None, *,
            received_at: datetime | None = None) -> Extraction | None:
    """None: not a sender with a known layout. `complete=False`: a known sender, an unexpected layout."""
    template = _template_for(sender)
    if template is None:
        return None
    name, address = parseaddr(sender)
    lines, prose = body_lines(text, html)
    found = template.parse(Mail(name.strip(), address.strip().lower(), " ".join((subject or "").split()), lines, prose, received_at, html or "", text or ""))
    for job in found.jobs:  # an empty or odd cell is no name, and nothing may be written from such a mail
        for name in ("company", "role"):
            value = getattr(job, name)
            if value is not None and not any(c.isalnum() for c in value):
                setattr(job, name, None)
                found.complete = False
        if job.company is None:
            found.complete = False
    return found


def body_text(text: str | None, html: str | None) -> str:
    """What the rules and the AI get for a known sender: the HTML as lines (else the plain part), recommendations cut."""
    return body_lines(text, html)[1]
