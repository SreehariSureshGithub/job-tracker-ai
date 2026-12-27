"""Bayt: the status digest says nothing new and is ignored; "We received your application" is an acknowledgement."""
import re

from . import wording
from .base import Extraction, Mail, ignored, unknown

SENDERS = ("bayt.com",)

_DIGEST = re.compile(r"current status of your job applications|^more jobs like\b", re.I)
_RECEIVED = re.compile(r"received your application", re.I)


def parse(mail: Mail) -> Extraction:
    if _DIGEST.search(mail.subject):
        return ignored("bayt_digest")
    if _RECEIVED.search(f"{mail.subject}\n{mail.prose}"):
        return wording.read(mail, "bayt_received")
    return unknown("bayt")
