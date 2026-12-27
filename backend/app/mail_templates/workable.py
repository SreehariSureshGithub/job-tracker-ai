"""Workable: the receipt it sends itself, and employers' replies sent through it (subject "Role - Company")."""
from . import wording
from .base import Extraction, Mail

SENDERS = ("workablemail.com",)


def parse(mail: Mail) -> Extraction:
    role = company = None
    suffix = f" - {mail.name}"
    if mail.name and mail.subject.endswith(suffix):  # an employer's reply: both are in the header and subject
        role, company = wording.tidy_name(mail.subject[: -len(suffix)]), mail.name
    return wording.read(mail, "workable", role=role, company=company)
