"""ApplyToJob / JazzHR: the receipt, sent in the employer's name."""
from . import wording
from .base import Extraction, Mail

SENDERS = ("applytojob.com",)


def parse(mail: Mail) -> Extraction:
    return wording.read(mail, "applytojob", company=mail.name or None)
