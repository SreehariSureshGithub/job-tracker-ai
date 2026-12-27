"""Ashby: acknowledgements and rejections, sent in the employer's name."""
import re

from . import wording
from .base import Extraction, Mail

SENDERS = ("ashbyhq.com",)

_TEAM = re.compile(r"\s+(hiring|talent|recruiting|recruitment)( team)?$", re.I)


def parse(mail: Mail) -> Extraction:
    name = mail.name.strip('" ')
    return wording.read(mail, "ashby", company=_TEAM.sub("", name) if _TEAM.search(name) else None)
