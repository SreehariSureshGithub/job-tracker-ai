"""What is sent to Gemini: a versioned prompt plus a minimised, redacted copy of the e-mail. Pure functions, no I/O
apart from reading the prompt file.

Minimisation (spec section 7): body trimmed to ~2,000 characters, the sender's DOMAIN (never the address), the subject,
and phone numbers, e-mail addresses and personal names removed where possible. Names are removed three ways: names we
know (yours, the sender's and recipients' display names), the name after a greeting ("Hi Priya"), and everything after
a sign-off ("Best regards" + name/title/phone block). One-time codes are masked before (mail_text), and in the prompt
everything that could be one (number_mask). That is best effort, not a guarantee; the leak check in
scripts/ai_preview.py shows what would still be sent.
"""
import re
import secrets
from functools import lru_cache
from pathlib import Path

from .mail_text import LINK
from .matcher import addresses, domain_of, split_from
from .number_mask import mask_numbers

PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"
PROMPT_NAME = "classify"
PROMPT_VERSION = "v3"  # v3: a random boundary around the e-mail (v2 used a fixed one)
PURPOSE = f"{PROMPT_NAME}:{PROMPT_VERSION}"  # logged in ai_usage.purpose

MAX_BODY_CHARS = 2000
MAX_SUBJECT_CHARS = 200

# An address as written, spelled out ("dana (at) globex (dot) example", "dana at globex dot com"), encoded or spaced.
# From the start of a word only: tried again from every letter of a very long one, it would hold up everybody.
_LOCAL = r"(?:(?<![\w.+'\u2019-])[\w.+'\u2019-]*[\w+-])"
_AT = r"(?:[@\uff20]|%40)"
_EMAIL = re.compile(
    rf"{_LOCAL}{_AT}[\w-]+(?:\.[\w-]+)+"
    rf"|{_LOCAL}[@\uff20][A-Za-z][\w-]*[A-Za-z0-9]"  # "dana@globex"
    # spaced: only a lower-case local part, so that "Engineer @ Globex.io" keeps the job
    r"|(?<![\w.+-])(?-i:[a-z0-9._+-]+)[ \t]+[@\uff20][ \t]+(?:[\w-]+\.)+[A-Za-z]{2,}"
    rf"|{_LOCAL}\s*[\(\[{{<]\s*at\s*[\)\]}}>]\s*[\w-]+(?:(?:\.|\s*[\(\[{{<]\s*dot\s*[\)\]}}>]\s*|\s+dot\s+)[\w-]+)+"
    rf"|{_LOCAL}\s+at\s+(?!(?:a|an|the|our|this|that|one)\b)[\w-]+(?:\s+dot\s+[\w-]+)*?\s+dot\s+(?:com|net|org|ae|in|io|co|uk|edu|gov|info|biz|example)\b",
    re.I,
)
# A WhatsApp link is a phone number; it is masked before links are dropped.
_WHATSAPP = re.compile(r"(?:https?://)?(?<![\w.])wa\.me/\+?\d{6,15}(?:\?\S*[^\s.,;)])?", re.I)
# +971 50 123 4567, (04) 123-4567, 00971501234567, 050 123 4567 ... at least 8 digits overall
_PHONE = re.compile(r"(?<![\w/])(?:\+|00)?\(?\d[\d\s().-]{6,}\d(?![\w])")
# "04/4567890", and two numbers written as one: "0501234567/0559876543"
_SLASHED = re.compile(r"(?<![\w/.])(?:0\d{1,2}/\d{6,8}|(?:(?:\+|0)\d[\d -]{6,24}\d\s{0,3}/\s{0,3})+(?:\+|0)\d[\d -]{6,24}\d)(?![\w/])")
_GLUED = re.compile(r"(?<=\b[MTPF])(?:\+|00[1-9]|0[1-9])\d{7,12}(?!\w)")  # "M0501234567"
# Short ones count only with a word beside them that says what they are.
_CUED = re.compile(
    r"\b(?:(?:tel|telephone|phone|call(?: us)?(?: on| at)?)\b\.?[ \t]*(?:no\.?|number)?[ \t]*[:#-]?[ \t]*"
    r"(\d[\d -]{4,}\d)|ext(?:ension|n)?\b\.?[ \t]*[:#-]?[ \t]*(\d{2,6}))(?![\w/]|[.-]\d)", re.I
)
# A match that STARTS with a date is a date (possibly followed by the hour of "2026-11-27 14:00"), not a phone number.
_DATE_START = re.compile(r"^\s*\(?(?:\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}[-./]\d{1,2}[-./]\d{2,4})(?!\d)")
# What a long number is when it is not a phone number: the number of a job, an amount, a range of pay or years.
_NUMBERED = re.compile(
    r"(?:\b(?:job|req|requisition|vacancy|posting|ref|reference)\b(?:[ \t]*(?:id|no|number|code|ref))?\.?)[ \t]*[:#-]?[ \t]*$",  # "Job #", never a bare "#"
    re.I,
)
_PAID = re.compile(r"\b(?:AED|USD|INR|SAR|EUR|GBP|salary|ctc)\b\.?[ \t]*(?:is|of|:|-)?[ \t]*$", re.I)  # right before
_PAID_AFTER = re.compile(r"[ \t]*(?:(?:AED|USD|INR|SAR|EUR|GBP|CHF|PLN|CZK|HUF|TRY|BRL|QAR|KWD|OMR|BHD|EGP|SEK|NOK|DKK|zł|TL)\b|[€£₹])")
_RANGE = re.compile(r"[1-9]\d{3,6}\s*-\s*[1-9]\d{3,6}")


def _is_phone(m: "re.Match[str]") -> bool:
    """8+ digits and not a date, a job number, pay or a range: what says which job and when must survive redaction."""
    found, before = m.group(0), m.string[max(0, m.start() - 40) : m.start()]
    if len(re.sub(r"\D", "", found)) < 8 or _DATE_START.match(found):
        return False
    if found.startswith(("+", "0", "(")):
        return True
    return not (_NUMBERED.search(before) or _PAID.search(before) or _PAID_AFTER.match(m.string, m.end())
                or _RANGE.fullmatch(found))


def _is_cued_phone(m: "re.Match[str]") -> bool:
    number = m.group(m.lastindex)
    return m.lastindex == 2 or (len(re.sub(r"\D", "", number)) >= 6 and not _DATE_START.match(number))


_PHONE_RULES = (  # (pattern, whether a match is one); a pattern's group, if it has one, is the number
    (_WHATSAPP, lambda m: True), (_SLASHED, lambda m: True), (_GLUED, lambda m: True), (_PHONE, _is_phone),
    (_CUED, _is_cued_phone),
)


def _mask_phones(text: str) -> tuple[str, list[str]]:
    found: list[str] = []
    for pattern, is_one in _PHONE_RULES:
        def mask(m, is_one=is_one):
            if not is_one(m):
                return m.group(0)
            group, whole = m.lastindex or 0, m.group(0)
            found.append(m.group(group))
            return whole[: m.start(group) - m.start()] + "[phone]" + whole[m.end(group) - m.start() :]

        text = pattern.sub(mask, text)
    return text, found


def find_phones(text: str) -> list[str]:
    return _mask_phones(text)[1]


_GREETING = re.compile(
    r"\b(Hi|Hello|Dear|Hey|Greetings|Good (?:morning|afternoon|evening))\b[ ,]+"
    r"(?:(?:Mr|Mrs|Ms|Miss|Dr|Prof)\.?[ \t]+)?[A-Z][\w'’-]+(?:[ \t]+[A-Z][\w'’-]+){0,2}"  # ends with its line
)
_SIGNOFF = re.compile(
    r"^\s*(best regards|kind regards|warm regards|with regards|regards|sincerely|yours sincerely|yours faithfully|"
    r"best wishes|best|thanks|thank you|many thanks|cheers|talk soon|respectfully)\s*[,!.]?\s*$",
    re.I,
)
_MAX_SIGNATURE_LINES = 8


@lru_cache(maxsize=4)
def load_prompt(name: str = PROMPT_NAME, version: str = PROMPT_VERSION) -> str:
    return (PROMPT_DIR / f"{name}_{version}.md").read_text(encoding="utf-8")


def name_tokens(*names: str | None) -> list[str]:
    """Distinct name words (3+ letters) from display names / address local parts, longest first."""
    seen: dict[str, None] = {}
    for n in names:
        for t in re.split(r"[^A-Za-zÀ-ɏ'’]+", n or ""):
            t = t.strip("'’")
            if len(t) >= 3:
                seen.setdefault(t.lower(), None)
    return sorted(seen, key=len, reverse=True)


# Words that make a display name or address an organisation / role / mailer, not a person. Stripping them from the
# e-mail would change its meaning ("Do Not Reply" <do-not-reply@...> once turned "we will not be moving forward" into
# "we will [name] be moving forward").
_NOT_A_PERSON = frozenset(
    """no not do reply noreply donotreply team talent acquisition careers career jobs job hiring recruiting recruitment
    recruiter recruiters hr info support notification notifications alert alerts admin mail mailer contact hello apply
    application applications update updates news newsletter the and via from at of for linkedin indeed workday
    greenhouse lever ashby workable bayt naukrigulf customer service services group global solutions technologies
    technology tech consulting bank inc llc ltd company people office department desk portal system candidate
    candidates digest automated automatic team's""".split()
)


def _person_words(display: str | None) -> list[str]:
    """The words of a display name, if it looks like a person's name (1-4 words, none of them org/role words)."""
    words = re.findall(r"[A-Za-zÀ-ɏ'’]+", display or "")
    if not 1 <= len(words) <= 4 or any(w.lower().strip("'’") in _NOT_A_PERSON for w in words):
        return []
    return words


def _display_name(name: str) -> str:
    """A display name that is really an address or a domain names nobody: "com" is no part of anybody's name."""
    return "" if re.search(r"[@\uff20]|%40|\.(?:com|net|org|ae|in|io|co|uk|example)\b", name or "", re.I) else name


def _person_local_part(local: str) -> list[str]:
    """first.last@ / first_last@ / first-last@ reveal a name; info@, hr@, do-not-reply@, jobs-noreply@ do not."""
    m = re.fullmatch(r"([a-z]{2,})[._-]([a-z]{2,})", local.lower())
    if not m or m.group(1) in _NOT_A_PERSON or m.group(2) in _NOT_A_PERSON:
        return []
    return [m.group(1), m.group(2)]


def known_names(own_names: list[str], from_header: str | None, to_header: str | None = None) -> list[str]:
    """Personal names we can see in the headers (display names and first.last addresses), plus the owner's own."""
    from email.utils import getaddresses

    parts: list[str] = [_display_name(n) for n in own_names]
    for display, addr in getaddresses([from_header or "", to_header or ""]):
        parts.extend(_person_words(_display_name(display)))
        parts.extend(_person_local_part(addr.split("@")[0]))
    return name_tokens(*parts)


def redact(text: str, names: list[str]) -> str:
    """Remove links, e-mail addresses, phone numbers, known names, greeting names and signature blocks."""
    text = _WHATSAPP.sub("[phone]", text)
    text = re.sub(rf"[ \t]?(?:{LINK.pattern})", "", text)
    text = _EMAIL.sub("[email]", text)
    text = _mask_phones(text)[0]
    # signature block: a sign-off line followed by a few short lines to the end of the text
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if _SIGNOFF.match(line):
            tail = [ln for ln in lines[i + 1 :] if ln.strip()]
            if len(tail) <= _MAX_SIGNATURE_LINES and all(len(ln) < 80 for ln in tail):
                lines = lines[:i]
                break
    text = "\n".join(lines)
    text = _GREETING.sub(lambda m: f"{m.group(1)} [name]", text)
    for n in names:
        text = re.sub(rf"\b{re.escape(n)}\b", "[name]", text, flags=re.I)
    return re.sub(r"(?:\[name\][ ,]*){2,}", "[name] ", text)


def cut(text: str | None, limit: int) -> str:
    """The first `limit` characters, whole words only. Before anything is looked for in a text of any length."""
    text = text or ""
    if len(text) <= limit:
        return text
    whole = (text[:limit].rsplit(None, 1) or [""])[0]
    return whole if len(whole) > limit * 0.8 else text[:limit]  # Japanese has no spaces to cut at


def trim(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip() + " …"


_MARKER_LIKE = re.compile(r"[<>«»‹›＜＞]{3,}")  # anything that could pass for a <<<...>>> boundary


def neutralise(text: str) -> str:
    """E-mail text can never close (or open) the data block: runs of angle brackets are removed."""
    return _MARKER_LIKE.sub(" ", text)


def fill(template: str, values: dict[str, str]) -> str:
    """Fill {placeholders} in one pass, so text inserted for one placeholder is never treated as another."""
    return re.sub(r"\{(" + "|".join(map(re.escape, values)) + r")\}", lambda m: values[m.group(1)], template)


def build_prompt(*, from_header: str | None, subject: str | None, body: str, names: list[str], nonce: str | None = None) -> str:
    """The full prompt for one e-mail, its text between boundaries that carry a fresh random code."""
    domain = domain_of(split_from(from_header)[1]) or "unknown"
    return fill(load_prompt(), {
        "nonce": nonce or secrets.token_hex(6),
        "sender_domain": neutralise(domain),
        "subject": neutralise(trim(mask_numbers(redact(cut(subject, 5 * MAX_SUBJECT_CHARS), names)), MAX_SUBJECT_CHARS)),
        "body": neutralise(trim(mask_numbers(redact(cut(body, 5 * MAX_BODY_CHARS), names)), MAX_BODY_CHARS)),
    })


def email_part(prompt_text: str) -> str:
    """The e-mail text inside a built prompt (after the last opening boundary)."""
    return re.split(r"<<<EMAIL(?:-[0-9a-f]+)?\n", prompt_text)[-1]


def leaks(prompt_text: str, names: list[str]) -> dict[str, int]:
    """What the final prompt still contains that should have been removed (for the preview's leak check)."""
    body = email_part(prompt_text)
    return {
        "email_addresses": len(_EMAIL.findall(body)),
        "phone_numbers": len(find_phones(body)),
        "known_names": sum(len(re.findall(rf"\b{re.escape(n)}\b", body, flags=re.I)) for n in names),
    }


__all__ = ["PURPOSE", "build_prompt", "email_part", "fill", "known_names", "leaks", "neutralise", "redact", "addresses"]
