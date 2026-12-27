"""Does an e-mail come from a person? Pure functions, no I/O.

Used to stop automated mail from counting as a "Recruiter Reply": the AI classified a candidate-portal invitation
(info@), a match-score mail (shortlist@) and an application acknowledgement (noreply@) as recruiter replies, and each
was promoted to Under Review. A Recruiter Reply only moves an application when the sender looks human.
"""
import re

from .matcher import domain_label, domain_of, is_platform_sender, split_from
from .prompting import _NOT_A_PERSON

# Anywhere in the local part: the address is a mailer.
_AUTOMATED_ANYWHERE = re.compile(
    r"no-?reply|do-?not-?reply|donotreply|mailer-daemon|postmaster|bounce|notification|alerts?\b|automated|auto-?confirm",
    re.I,
)
# As the first word of the local part (info@, shortlist@, careers.uae@, hr-team@ ...): a shared or role mailbox.
_ROLE_MAILBOXES = frozenset(
    """info shortlist career careers job jobs jobalerts recruit recruiting recruitment recruiter recruiters talent hiring
    hr team support admin hello contact apply application applications candidate candidates update updates news newsletter
    marketing people office system mail mailer service services enquiries inquiries ta""".split()
)
# Job boards relay real messages from employers through no-reply addresses; these subjects mark such a relay.
_PLATFORM_MESSAGE = re.compile(
    r"^\s*new message from\b|\bsent you a (new )?message\b|\bmessaged you\b|\breplied to your (message|application)\b", re.I
)


def _tokens(local: str) -> list[str]:
    return [t for t in re.split(r"[._+-]+", local.lower()) if t]


def is_no_reply(addr: str) -> bool:
    """Nobody reads what is sent there, so nothing asked from it waits for an answer. A role mailbox (careers@) is read."""
    return bool(_AUTOMATED_ANYWHERE.search(addr.split("@")[0]))


def is_automated_address(addr: str) -> bool:
    local = addr.split("@")[0]
    toks = _tokens(local)
    return bool(_AUTOMATED_ANYWHERE.search(local)) or not toks or toks[0] in _ROLE_MAILBOXES


def _personal_local_part(local: str, domain: str) -> bool:
    """priya.nair@, omar@, leila.haddad@ look personal; acme@acme.com (the company's own name) does not."""
    toks = _tokens(local)
    if not 1 <= len(toks) <= 2 or not all(t.isalpha() and len(t) >= 2 for t in toks):
        return False
    if any(t in _NOT_A_PERSON or t in _ROLE_MAILBOXES for t in toks):
        return False
    return "".join(toks) != domain_label(domain)


def _personal_display_name(display: str, domain: str) -> bool:
    """'Priya Nair' looks like a person; 'Matchly Talent Team', 'Acme Human Capital Group', 'AppliedCo' do not.
    A single word is too often a company name to count on its own."""
    words = re.findall(r"[A-Za-zÀ-ɏ'’]+", display or "")
    if not 2 <= len(words) <= 4 or any(w.lower().strip("'’") in _NOT_A_PERSON for w in words):
        return False
    label = domain_label(domain)
    return bool(label) and label not in "".join(words).lower()


def is_platform_message(from_header: str | None, subject: str | None) -> bool:
    """Indeed "New Message from <Company>", LinkedIn "<Name> sent you a message": a person writing through a board."""
    _, addr = split_from(from_header)
    return is_platform_sender(domain_of(addr)) and bool(_PLATFORM_MESSAGE.search(subject or ""))


def sender_is_human(from_header: str | None, subject: str | None = None) -> bool:
    if is_platform_message(from_header, subject):
        return True
    display, addr = split_from(from_header)
    if "@" not in addr or is_automated_address(addr):
        return False
    local, domain = addr.split("@", 1)
    return _personal_local_part(local, domain) or _personal_display_name(display, domain)
