"""Teamtailor: a recruiter's mail, the sender shown as "Person - Company"."""
from . import wording
from .base import Extraction, Mail

SENDERS = ("teamtailor-mail.com",)


def parse(mail: Mail) -> Extraction:
    _, dash, company = mail.name.strip('" ').rpartition(" - ")
    return wording.read(mail, "teamtailor", company=company if dash else None)
