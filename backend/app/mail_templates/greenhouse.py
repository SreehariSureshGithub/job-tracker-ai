"""Greenhouse: acknowledgements and rejections."""
from . import wording
from .base import Extraction, Mail

SENDERS = ("greenhouse-mail.io", "greenhouse.io")


def parse(mail: Mail) -> Extraction:
    return wording.read(mail, "greenhouse")
