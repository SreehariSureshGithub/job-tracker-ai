"""What every sender module shares: the result types, the mail as they read it, and HTML turned into lines.

Lines come from block and table-cell boundaries, never from line breaks in the HTML source, and everything from the
first "jobs you may also like" heading onwards is cut before anything is read: that list is other employers' jobs.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from ..constants import DISPLAY_TZ

_TZ = ZoneInfo(DISPLAY_TZ)


@dataclass
class JobEvent:
    event: str  # applied | viewed | acknowledged | rejected | assessment | interview | message | reminder
    company: str | None = None
    role: str | None = None
    location: str | None = None
    work_mode: str | None = None  # On-site | Hybrid | Remote
    applied_on: date | None = None  # the day the mail itself says you applied
    job_ref: str | None = None

    def __post_init__(self) -> None:  # here, so that matching, creation, drafts and notices all see the same name
        self.company = without_slogan(self.company)


def without_slogan(company: str | None) -> str | None:
    """"Acme | Talent & Recruitment" is Acme. A role keeps what follows a bar; a company does not."""
    return next((part for part in (x.strip() for x in (company or "").split("|")) if part), None)


@dataclass
class Extraction:
    template: str
    complete: bool  # every expected part was found; when False nobody may write to an application from it
    jobs: list[JobEvent] = field(default_factory=list)
    deadline: date | None = None


@dataclass
class Mail:
    name: str  # display name of the sender
    address: str  # lowercase
    subject: str
    lines: list[str]  # the HTML part (else the plain part), one block or cell per line, recommendations cut
    prose: str  # the same, with one paragraph per line so that a sentence is in one piece
    received_at: datetime | None = None
    html: str = ""  # as received, for a sender whose own markup has to be read

    @property
    def received_on(self) -> date | None:
        return self.received_at.astimezone(_TZ).date() if self.received_at else None


def ignored(template: str) -> Extraction:
    """Recognised, and nothing to do about it."""
    return Extraction(template, complete=True)


def unknown(template: str) -> Extraction:
    """A known sender, an unexpected layout."""
    return Extraction(template, complete=False)


# ---- text --------------------------------------------------------------------------------------------------------

_BLOCK = frozenset(
    "address article aside blockquote body br caption center dd div dl dt fieldset figure footer form h1 h2 h3 h4 h5 h6 "
    "header hr li main nav ol p pre section table tbody td tfoot th thead tr ul".split()
)
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_SKIPPED = frozenset({"head", "script", "style", "template", "title", "blockquote"})
_HIDDEN = re.compile(r"display\s*:\s*none", re.I)
_INVISIBLE = frozenset("͏­ᅟᅠㅤﾠ")


class _Lines(HTMLParser):
    """Text outside hidden elements and quoted history, broken at block boundaries."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._open: list[tuple[str, bool]] = []  # (tag, does it hide its content)
        self._hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in _BLOCK:
            self.parts.append("\n")
        if tag in _VOID:
            return
        a = dict(attrs)
        # <head> is optional to close, so it only hides until the body starts
        if tag == "body":
            self._open, self._hidden = [], 0
        hides = tag in _SKIPPED or bool(_HIDDEN.search(a.get("style") or "")) or "gmail_quote" in (a.get("class") or "")
        self._open.append((tag, hides))
        self._hidden += hides

    def handle_endtag(self, tag):
        if tag in _BLOCK:
            self.parts.append("\n")
        if any(t == tag for t, _ in self._open):  # a stray end tag closes nothing
            while self._open:
                t, hides = self._open.pop()
                self._hidden -= hides
                if t == tag:
                    break

    def handle_data(self, data):
        if not self._hidden:
            self.parts.append(re.sub(r"\s+", " ", data))  # a line break in the source is a space


def clean_line(line: str) -> str:
    line = "".join(c for c in line if c not in _INVISIBLE and unicodedata.category(c) not in ("Cf", "Cc"))
    return re.sub(r"\s+", " ", line).strip()


def html_lines(html: str | None) -> list[str]:
    if not html:
        return []
    p = _Lines()
    try:
        p.feed(html)
        p.close()
    except Exception:  # markup the parser cannot take: no lines, so the plain part is used
        return []
    return [x for x in (clean_line(x) for x in "".join(p.parts).split("\n")) if x]


def plain_lines(text: str | None) -> list[str]:
    """The plain part without quoted history; blank lines stay, as paragraph breaks."""
    out = []
    for raw in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = clean_line(raw.replace("\t", " "))
        if line.startswith(">") or re.match(r"(On .{0,200}wrote:$|-{2,}\s*(Original|Forwarded) [Mm]essage)", line):
            if line.startswith(">"):
                continue
            break
        out.append(line)
    return out


_RECOMMENDATIONS = re.compile(
    r"^(top jobs looking for your skills|(view|explore|see) similar jobs|similar jobs\b|jobs (you may be interested in|"
    r"recommended for you|similar to)|recommended (jobs|for you)|more jobs (like|for you)|people also (viewed|applied)|"
    r"other jobs you may|you may also be interested)",
    re.I,
)


def cut_recommendations(lines: list[str]) -> list[str]:
    for i, line in enumerate(lines):
        if _RECOMMENDATIONS.match(line):
            return lines[:i]
    return lines


def unwrap(lines: list[str]) -> list[str]:
    """Plain text hard-wrapped by a mailer: join a long line that stops mid-sentence with the one after it."""
    out: list[str] = []
    previous = ""
    for line in lines:
        if line and len(previous) >= 35 and not previous.endswith((".", "!", "?", ":")) and out:
            out[-1] = f"{out[-1]} {line}"
        elif line:
            out.append(line)
        previous = line
    return out


def body_lines(text: str | None, html: str | None) -> tuple[list[str], str]:
    """(lines, prose) of a mail: from the HTML part when it has any text, else from the plain part."""
    lines = cut_recommendations(html_lines(html))
    if lines:
        return lines, "\n".join(lines)
    raw = cut_recommendations(plain_lines(text))
    return [x for x in raw if x], "\n".join(unwrap(raw))


# ---- dates -------------------------------------------------------------------------------------------------------

_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_DAY_MONTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)? +([A-Z][a-z]{2,8})\.?,? *(\d{4})?\b")
_MONTH_DAY = re.compile(r"\b([A-Z][a-z]{2,8})\.? +(\d{1,2})(?:st|nd|rd|th)?\b(?:,? *(\d{4}))?")


def stated_date(text: str, received_on: date | None, *, past: bool = True) -> date | None:
    """The first date written in `text` ("9 Dec 2026", "December 9, 2026", "Dec 9"). A date without a year takes the
    year of the mail; for a day in the past, never one that would put it after the mail."""
    for rx, order in ((_MONTH_DAY, (1, 2, 3)), (_DAY_MONTH, (2, 1, 3))):
        for m in rx.finditer(text):
            month = _MONTHS.get(m.group(order[0])[:3].lower())
            if not month:
                continue
            day, year = int(m.group(order[1])), m.group(order[2])
            try:
                if year:
                    return date(int(year), month, day)
                if received_on is None:
                    return None
                found = date(received_on.year, month, day)
                return found.replace(year=found.year - 1) if past and found > received_on else found
            except ValueError:  # "31 Nov"
                return None
    return None


# ---- names -------------------------------------------------------------------------------------------------------

_WORK_MODE = re.compile(r"\s*\((on-?site|hybrid|remote)\)\s*$", re.I)
_MODES = {"onsite": "On-site", "on-site": "On-site", "hybrid": "Hybrid", "remote": "Remote"}


def place(text: str) -> tuple[str | None, str | None]:
    """("Dubai, United Arab Emirates", "On-site") from "Dubai, United Arab Emirates (On-site)"."""
    mode = None
    if m := _WORK_MODE.search(text):
        mode, text = _MODES[m.group(1).lower()], text[: m.start()]
    return text.strip(" ,-–") or None, mode


def same_name(a: str | None, b: str | None) -> bool:
    """Two spellings of one company or role: equal, or one is the other with more words around it."""
    x, y = (re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip() for s in (a, b))
    if not x or not y:
        return False
    return f" {x} " in f" {y} " or f" {y} " in f" {x} "
