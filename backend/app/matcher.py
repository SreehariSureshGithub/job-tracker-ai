"""Which application does an email belong to? Plus the cheap pre-filter that decides whether to look at it at all.

Pure functions over the already-fetched applications (spec section 6, steps 2-3). Matching order:
thread ID -> contact e-mail / domain -> company name (sender domain, subject, sender name, body start). The sender's
domain is evidence only when it is the company's name (label_names); one that merely resembles it only suggests.
An email that fits several applications equally well is reported as ambiguous, never guessed.
"""
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher
from email.utils import parseaddr
from typing import Any

from .mailers import SHARED_MAILERS, is_shared_mailer, is_unmatchable_address
from .noise import is_delivery_notice, is_noise, looks_job_related

# Job boards and hiring systems: one list, shared with the mail engine (mailers.py).
PLATFORM_SENDERS = SHARED_MAILERS
is_platform_sender = is_shared_mailer

GENERIC_MAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com",
    "proton.me", "protonmail.com", "aol.com", "msn.com", "me.com",
}

_LEGAL_WORDS = {
    "sarl", "srl", "wll", "inc", "llc", "ltd", "limited", "fz", "fze", "fzco", "fzllc", "pjsc", "psc", "co", "company", "corp",
    "corporation", "plc", "gmbh", "the", "holding", "holdings", "group", "pvt", "pte", "sa", "ag", "bv", "llp",
    "dmcc", "jsc", "of",
}
_GENERIC_ROLE_WORDS = {
    "senior", "junior", "lead", "principal", "staff", "engineer", "developer", "specialist", "manager", "analyst",
    "associate", "intern", "internship", "remote", "full", "time", "part", "and", "the", "for", "with", "ii", "iii",
}
_ROLE_STOPWORDS = {"of", "and", "the", "for", "at", "in", "a", "an", "to", "with", "or", "ii", "iii", "i"}
_SECOND_LEVEL = {"co", "com", "org", "net", "gov", "ac", "edu"}
_TERMINAL = {"Rejected", "Withdrawn"}
WEAK_METHODS = frozenset({"company_body", "company_fuzzy", "company_lookalike"})


# ---- normalisation ---------------------------------------------------------------------------------------------


def norm_text(s: str | None) -> str:
    """Lowercase, punctuation -> single spaces. Used for both company names and the text searched."""
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def norm_company(name: str | None) -> str:
    """'Brine (client: US agentic AI company)' -> 'brine'. Notes in brackets are context, not part of the name: left in,
    they make domain matching too eager (any *abudhabi* domain matched 'stafflink.ae (recruiter; client in Abu Dhabi)')."""
    base = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", name or "")
    return " ".join(w for w in norm_text(base).split() if w not in _LEGAL_WORDS)


# Job boards hide the employer behind these; two "Confidential" applications are not the same company, and a
# rejection "at Confidential" must never be matched to one of them by name.
_PLACEHOLDER_COMPANY = re.compile(r"^(confidential|confidentiel|undisclosed|stealth|anonymous|private|hidden|recruiter)\b")


def is_placeholder_company(normalised: str) -> bool:
    return not normalised or bool(_PLACEHOLDER_COMPANY.match(normalised))


def split_from(from_header: str | None) -> tuple[str, str]:
    """(display name, lowercase address)."""
    name, addr = parseaddr(from_header or "")
    return name.strip(), addr.strip().lower()


def domain_of(addr: str) -> str:
    return addr.rsplit("@", 1)[1] if "@" in addr else ""


def domain_label(domain: str) -> str:
    """The registrable name: 'talent.careem.com' -> 'careem', 'jobs.acme.co.uk' -> 'acme'."""
    parts = [p for p in domain.lower().split(".") if p]
    if len(parts) >= 3 and parts[-2] in _SECOND_LEVEL:
        return parts[-3]
    return parts[-2] if len(parts) >= 2 else (parts[0] if parts else "")


def label_names(company: str | None, label: str) -> bool:
    """Is a domain's name part this company's name, and not merely like it? Equal once case, spaces, punctuation and
    hyphens are gone, with or without the name's legal words. A longer or shorter domain is another domain, an
    abbreviation is not the name, and a letter outside a-z is kept, so that it never drops out to make two names equal."""
    name = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", (company or "").split("|")[0])
    words = re.findall(r"[^\W_]+", name.lower())
    return label.replace("-", "") in {"".join(words), "".join(w for w in words if w not in _LEGAL_WORDS)} - {""}


def _contact_emails(contact: str | None) -> list[str]:
    """The addresses in a contact field that can identify an application. A shared mailer's address says which system
    sent the mail, not which employer: it is never indexed, so no lookup by contact can ever hit it."""
    found = (e.lower() for e in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", contact or ""))
    return [e for e in found if not is_unmatchable_address(e)]


# ---- index over applications -----------------------------------------------------------------------------------


@dataclass
class Index:
    apps: dict[str, dict[str, Any]]
    by_thread: dict[str, list[str]] = field(default_factory=dict)
    by_contact_email: dict[str, list[str]] = field(default_factory=dict)
    by_contact_domain: dict[str, list[str]] = field(default_factory=dict)
    by_company: dict[str, list[str]] = field(default_factory=dict)  # normalised company -> codes
    companies: list[str] = field(default_factory=list)  # distinct normalised names, longest first


def index_app(idx: Index, app: dict[str, Any]) -> None:
    """Add an application, or what changed on one, so that the next e-mail of the same run finds it."""
    code = app["app_code"]
    idx.apps[code] = app

    def add(table: dict[str, list[str]], key: str) -> None:
        codes = table.setdefault(key, [])
        if code not in codes:
            codes.append(code)

    for t in app.get("gmail_thread_ids") or []:
        add(idx.by_thread, t)
    for e in _contact_emails(app.get("contact")):
        add(idx.by_contact_email, e)
        d = domain_of(e)
        if d and d not in GENERIC_MAIL_DOMAINS:
            add(idx.by_contact_domain, d)
    c = norm_company(app.get("company"))
    if c and not is_placeholder_company(c):  # threads and contacts still match placeholder-company applications
        if c not in idx.by_company:
            idx.companies = sorted([*idx.companies, c], key=len, reverse=True)
        add(idx.by_company, c)


def build_index(apps: list[dict[str, Any]]) -> Index:
    idx = Index(apps={})
    for a in apps:
        index_app(idx, a)
    return idx


# ---- pre-filter (no AI, no body needed) ------------------------------------------------------------------------


def prefilter(
    idx: Index, thread_id: str, from_header: str | None, subject: str | None = None, snippet: str | None = None
) -> str | None:
    """Why this message is worth fetching/processing, or None to ignore it.

    Job-alert and marketing mail is dropped here (before anything is fetched or linked) unless it sits on a tracked
    thread or comes from a tracked contact's exact address. "unknown" is mail that reads like it is about an application
    from a sender nothing tracked points to: it may only suggest. "company-domain" is a domain that is a tracked
    company's name or only resembles it: both are read, and match_email tells them apart. "bounce" is the mail system
    reporting on your mail."""
    if thread_id in idx.by_thread:
        return "thread"
    _, addr = split_from(from_header)
    domain = domain_of(addr)
    if not domain:
        return None
    if addr in idx.by_contact_email:
        return "contact"
    if is_delivery_notice(from_header):
        return "bounce"
    if is_noise(from_header, subject):
        return None
    if domain in idx.by_contact_domain:
        return "contact"
    if is_platform_sender(domain):
        return "platform"
    if domain not in GENERIC_MAIL_DOMAINS and _company_for_domain(idx, domain):
        return "company-domain"
    return "unknown" if looks_job_related(subject, snippet) else None


def _company_for_domain(idx: Index, domain: str) -> list[str]:
    """Normalised companies the sender's registrable domain names or resembles: enough to read the mail."""
    label = domain_label(domain)
    if len(label) < 3:
        return []
    out = []
    for c in idx.companies:
        compact = c.replace(" ", "")
        if (compact == label or (len(compact) >= 5 and (compact in label or (len(label) >= 5 and label in compact)))
                or any(label_names(idx.apps[a].get("company"), label) for a in idx.by_company[c])):
            out.append(c)
    return out


# ---- matching --------------------------------------------------------------------------------------------------


@dataclass
class Match:
    app_code: str | None
    # thread | contact_email | contact_domain | company_domain | company_lookalike (weak) | company_text
    # | company_body (weak) | company_fuzzy (weak) | none
    method: str
    candidates: list[str] = field(default_factory=list)  # set when ambiguous (app_code is None)

    @property
    def weak(self) -> bool:
        """Evidence too thin to act on automatically: the sync suggests the application instead of writing to it."""
        return self.method in WEAK_METHODS

    @property
    def ambiguous(self) -> bool:
        return self.app_code is None and len(self.candidates) > 1


def _role_tokens(role: str | None) -> set[str]:
    return {w for w in norm_text(role).split() if len(w) >= 4 and w not in _GENERIC_ROLE_WORDS}


def role_matches(app_role: str | None, text: str, threshold: float = 0.6) -> bool:
    """Does the email text mention (most of) the application's role? Used to avoid linking a confirmation for a
    DIFFERENT role at the same company. Roles with no usable words cannot be verified, so they do not match."""
    toks = [w for w in norm_text(app_role).split() if w not in _ROLE_STOPWORDS]
    if not toks:
        return False
    words = set(norm_text(text).split())
    return sum(1 for w in toks if w in words) / len(toks) >= threshold


def _pick(idx: Index, codes: list[str], haystack: str) -> list[str]:
    """Narrow several candidate applications: by role words in the text, else by being the only open one."""
    codes = list(dict.fromkeys(codes))
    if len(codes) <= 1:
        return codes
    scored = []
    words = set(haystack.split())
    for c in codes:
        toks = _role_tokens(idx.apps[c].get("role"))
        scored.append((len(toks & words), c))
    best = max(s for s, _ in scored)
    if best > 0:
        top = [c for s, c in scored if s == best]
        if len(top) == 1:
            return top
        codes = top
    open_ = [c for c in codes if idx.apps[c].get("status") not in _TERMINAL]
    return open_ if len(open_) == 1 else codes


def _result(idx: Index, codes: list[str], method: str, haystack: str) -> Match | None:
    codes = _pick(idx, codes, haystack)
    if not codes:
        return None
    if len(codes) == 1:
        return Match(codes[0], method)
    return Match(None, method, candidates=codes)


def _find_company(text_norm: str, companies: list[str], fuzzy: bool) -> tuple[list[str], bool]:
    """(matches, whether they came from the fuzzy pass). Exact word-bounded matches always win over fuzzy ones."""
    found = []
    for c in companies:
        if len(c) < 3:
            continue
        if re.search(r"\b" + re.escape(c).replace(r"\ ", r"\s+") + r"\b", text_norm):
            found.append(c)
    if found or not fuzzy:
        return found, False
    # Typos / spelling variants: compare same-length token windows.
    toks = text_norm.split()
    for c in companies:
        n = len(c.split())
        if len(c) < 6 or n > len(toks):
            continue
        for i in range(len(toks) - n + 1):
            if SequenceMatcher(None, c, " ".join(toks[i : i + n])).ratio() >= 0.9:
                found.append(c)
                break
    return found, bool(found)


def match_email(
    idx: Index, thread_id: str, from_header: str | None, subject: str | None, body: str | None
) -> Match:
    name, addr = split_from(from_header)
    domain = domain_of(addr)
    subj_n = norm_text(subject)
    hay_all = " ".join([subj_n, norm_text(name), norm_text((body or "")[:800])])

    # 1) thread
    if thread_id in idx.by_thread:
        m = _result(idx, idx.by_thread[thread_id], "thread", hay_all)
        if m:
            return m

    # 2) contact e-mail, then contact domain
    if addr in idx.by_contact_email:
        m = _result(idx, idx.by_contact_email[addr], "contact_email", hay_all)
        if m:
            return m
    if domain in idx.by_contact_domain:
        m = _result(idx, idx.by_contact_domain[domain], "contact_domain", hay_all)
        if m:
            return m

    # 3) company: sender's own domain (not for shared mailers), then subject, sender name, body start
    if domain and domain not in GENERIC_MAIL_DOMAINS and not is_platform_sender(domain):
        comps = _company_for_domain(idx, domain)
        if comps:
            codes = [c for comp in comps for c in idx.by_company[comp]]
            exact = [c for c in codes if label_names(idx.apps[c].get("company"), domain_label(domain))]
            m = _result(idx, exact or codes, "company_domain" if exact else "company_lookalike", hay_all)
            if m:
                return m
    # A company named only in the body, or only approximately ("Careemo"), is weak evidence: the sync asks instead of writing.
    for text, method in (
        (subj_n, "company_text"),
        (norm_text(name), "company_text"),
        (norm_text((body or "")[:800]), "company_body"),
    ):
        comps, fuzzy = _find_company(text, idx.companies, fuzzy=True)
        if comps:
            method = "company_fuzzy" if fuzzy else method
            # prefer the longest name: "Acme Cloud" beats "Acme" when both appear
            comps = [c for c in comps if not any(c != o and c in o for o in comps)]
            m = _result(idx, [code for comp in comps for code in idx.by_company[comp]], method, hay_all)
            if m:
                return m
    return Match(None, "none")


# ---- matching from extracted fields -------------------------------------------------------------------------------
# A recognised layout states the company and the role. They are compared with the tracked rows as names, never searched
# for in a body. The answer has three values: "unclear" goes to the user, so nothing is merged or created on a guess.

SAME, DIFFERENT, UNCLEAR = "same", "different", "unclear"
CONFIRM_DAYS = 3  # a board's confirmation this close to the applied date is the confirmation of that application
_EMPLOYER_SIDE = {"Company Website", "Other"}  # the employer's own system: compatible with whichever board you used


def _company_words(name: str | None) -> list[str]:
    """'Brine | Managed Services' -> ['brine']: what follows a bar is a slogan, legal forms and notes are not the name."""
    primary = (name or "").split("|")[0].replace("&", " and ")
    return [w for w in norm_company(primary).split() if w != "and"]


def _abbreviates(short: str, words: list[str]) -> bool:
    """'bnrd' for blue | nrd, 'cvomt' for crescent | vale | omt | bank: the first words of the name, two or more, each
    written whole or as its initial."""
    def spells(rest: str, n: int) -> bool:
        if not rest:
            return n >= 2
        return n < len(words) and any(rest.startswith(p) and spells(rest[len(p):], n + 1) for p in {words[n], words[n][0]})

    return len(short) >= 3 and spells(short, 0)


def compare_company(a: str | None, b: str | None) -> str:
    wa, wb = _company_words(a), _company_words(b)
    ca, cb = "".join(wa), "".join(wb)
    if not ca or not cb or is_placeholder_company(" ".join(wa)) or is_placeholder_company(" ".join(wb)):
        return UNCLEAR
    if ca == cb:
        return SAME
    if set(wa) <= set(wb) or set(wb) <= set(wa):  # "Palm" / "Palm Circuit", "Acme" / "Acme Gulf"
        return UNCLEAR
    if min(len(ca), len(cb)) >= 5 and (ca in cb or cb in ca):
        return UNCLEAR
    initials = {"".join(w[0] for w in wa), "".join(w[0] for w in wb)}
    if any(len(c) >= 3 and c in initials for c in (ca, cb)):  # an acronym of the other name
        return UNCLEAR
    if (len(wa) == 1 and _abbreviates(ca, wb)) or (len(wb) == 1 and _abbreviates(cb, wa)):
        return UNCLEAR
    return UNCLEAR if SequenceMatcher(None, ca, cb).ratio() >= 0.9 else DIFFERENT


_ABBREVIATIONS = {
    "sr": "senior", "snr": "senior", "jr": "junior", "jnr": "junior", "mgr": "manager", "engr": "engineer",
    "ml": "machine learning",
}
_ROLE_FILLERS = {"and", "the", "a", "an", "of", "for"}
_PLACES = {"dubai", "sharjah", "ajman", "abu", "dhabi", "riyadh", "doha"}
# A part of a title made only of these says where or how, not which job.
_WHERE_WORDS = _PLACES | {
    "uae", "united", "arab", "emirates", "emirate", "remote", "hybrid", "onsite", "on", "site", "full", "time",
    "fulltime", "based",
}
_REQUISITION = re.compile(
    r"(?:\b(?:ref|req|requisition|job\s*(?:id|code|ref|no))\b\.?\s*[:#-]?\s*|#\s*)[a-z-]*\d[\w-]*"
    r"|\b[a-z]{1,4}[-_]?\d{3,}[\w-]*"
    r"|\b(?!(?:19|20)\d\d\b)\d{4,}\b"
)
_ROLE_PARTS = re.compile(r"[|()\[\],:\u2013\u2014]|\s-\s")  # separators; a hyphen only when it stands alone


# ---- requisition numbers ------------------------------------------------------------------------------------------
# Two mails, or a mail and a row, with one number are about one opening; two different numbers are two openings. They
# are read from the reference and the title only, never from notes: a phone number or a salary there is not one.

_IN_A_REFERENCE = re.compile(r"(?<![a-z0-9])[a-z]{0,4}[-_]?\d{3,}", re.I)  # "Oracle Recruiting req. 12345", "H10475"
# Unmarked in a title, only bare digits: with letters it is as often a standard ("AS9100") as a reference.
_IN_A_TITLE = re.compile(r"(?<![a-z0-9])(?<!iso )(?<!iec )\d{4,}(?![a-z0-9])", re.I)
_MARKED = re.compile(  # "Req. 123", "Job ID: 456", "#789", "(AB-1234)": what a subject has to say about a number
    r"(?:\b(?:ref|req|requisition|reference|id|job\s*(?:id|code|ref|no|number))\b\.?\s*(?:no\.?|number)?\s*[:#-]?\s*|#\s*"
    r"|\((?=\s*(?:\d{4,}|[a-z]{1,4}[-_]?\d{4,}[a-z]?)\s*\))\s*|\b(?=(?:ref|req)[-_]?\d))([a-z]{0,4}[-_]?\d{3,})", re.I)


def _number(found: str) -> str | None:
    """One number however it was written; a bare year is not one."""
    written = re.sub(r"[^a-z0-9]", "", found.lower())
    if re.fullmatch(r"(19|20)\d\d", written):
        return None
    return re.sub(r"^(?:requisition|jobcode|jobref|jobid|jobno|req|ref|id|no)(?=\d)", "", written) or None


# The reference column also holds what a job board calls its own posting (a link, an "app ID"). No employer's mail ever
# states that, and read as a requisition number it would make the employer's own mail look like another job.
_A_BOARDS_ID = re.compile(r"\b(indeed|linkedin|naukrigulf|bayt)\b|://|www\.|\w\.[a-z]{2,}/", re.I)


def requisitions(job_ref: str | None = None, role: str | None = None, subject: str | None = None) -> frozenset[str]:
    """The requisition numbers stated by a reference field, a title and a subject."""
    employers = " ".join(part for part in (job_ref or "").split(";") if not _A_BOARDS_ID.search(part))
    found = [*_IN_A_REFERENCE.findall(employers), *_IN_A_TITLE.findall(role or ""), *_MARKED.findall(role or ""),
             *_MARKED.findall(subject or "")]
    return frozenset(n for f in found if (n := _number(f)))


# LinkedIn's own number of a job, in the link a card or a row holds. It tells two openings with one name apart, and is
# compared with another such number only: never with a requisition number, another board's id or notes.
_POSTING = re.compile(
    r"(?:^|(?<=[\s;,(<])|://|%3A%2F%2F)(?:[a-z0-9-]+\.)*linkedin\.com"  # the host: not a look-alike, not somebody's path
    r"(?:/|%2F)(?:comm(?:/|%2F))?jobs(?:/|%2F)view(?:/|%2F)(\d+)", re.I)


def postings(job_ref: str | None) -> frozenset[str]:
    return frozenset(_POSTING.findall(job_ref or ""))


def other_posting(job_ref: str | None, other_ref: str | None) -> bool:
    """Both hold a LinkedIn number and they are not the same one. For one company and title: two openings."""
    a, b = postings(job_ref), postings(other_ref)
    return bool(a and b and not a & b)


def posting_to_fill(app: dict[str, Any], job_ref: str | None) -> dict[str, str]:
    """What the mail that says you applied adds to an application with no reference yet: the job's LinkedIn link."""
    return {"job_ref": job_ref} if postings(job_ref) and not app.get("job_ref") and not app.get("status_locked") else {}


def app_requisitions(app: dict[str, Any]) -> frozenset[str]:
    return requisitions(app.get("job_ref"), app.get("role"))


def other_number(refs: frozenset[str], app: dict[str, Any]) -> bool:
    """Both state a requisition number and they are not the same one: another job, whatever else agrees."""
    theirs = app_requisitions(app)
    return bool(refs and theirs and not refs & theirs)


@dataclass
class _Role:
    words: list[str]  # every word that says which job it is
    core: set[str]  # those of the first part
    refs: set[str]  # requisition numbers
    places: set[str]


def _role(title: str | None) -> _Role:
    text = (title or "").lower().replace("&", " and ")
    refs = {n for m in _REQUISITION.finditer(text) if (n := _number(m.group()))}
    text = _REQUISITION.sub(" ", text)
    text = re.sub(r"\b[mfdx](?:\s*/\s*[mfdx]){1,2}\b", " ", text)  # (m/f/d)
    out = _Role([], set(), refs, set())
    for part in _ROLE_PARTS.split(text):
        words = [w for raw in norm_text(part).split() for w in _ABBREVIATIONS.get(raw, raw).split()]
        words = [w for w in words if w not in _ROLE_FILLERS]
        if not words:
            continue
        if set(words) <= _WHERE_WORDS:
            out.places |= set(words) & _PLACES
            continue
        out.core = out.core or set(words)
        out.words += words
    return out


def compare_role(a: str | None, b: str | None) -> str:
    """Same title, another job, or too close to say (a seniority, a team, a requisition number or a typo apart)."""
    ra, rb = _role(a), _role(b)
    if not ra.words or not rb.words:
        return UNCLEAR
    equal = Counter(ra.words) == Counter(rb.words) or "".join(ra.words) == "".join(rb.words)
    if equal:
        clash = (ra.refs and rb.refs and not ra.refs & rb.refs) or (ra.places and rb.places and ra.places != rb.places)
        return UNCLEAR if clash else SAME
    wa, wb = set(ra.words), set(rb.words)
    if wa <= wb or wb <= wa or ra.core == rb.core:
        return UNCLEAR
    only_a, only_b = wa - wb, wb - wa
    if len(only_a) == len(only_b) == 1:
        x, y = only_a.pop(), only_b.pop()
        typo = min(len(x), len(y)) >= 5 and SequenceMatcher(None, x, y).ratio() >= 0.8
        if typo or {x, y} == {"engineer", "developer"}:
            return UNCLEAR
    return DIFFERENT


@dataclass
class JobMatch:
    """What the tracker holds for a job an e-mail names.

    attach: `app_code` is that job.   new: nothing tracked is this job.
    duplicate: you applied again for `app_code`'s job, or (`why` says so) it may be that job: ask.
    unclear: it may be one of `candidates`, or nothing tells.
    """

    outcome: str
    app_code: str | None = None
    candidates: list[str] = field(default_factory=list)
    why: str = ""  # the evidence that makes it "is it this one?" rather than a second attempt


def _unclear(apps: list[dict[str, Any]]) -> JobMatch:
    return JobMatch("unclear", candidates=[a["app_code"] for a in apps])


def _is_open(app: dict[str, Any]) -> bool:
    return app.get("status") not in _TERMINAL


def _latest(apps: list[dict[str, Any]]) -> dict[str, Any]:
    return max(apps, key=lambda a: (_is_open(a), str(a.get("date_applied") or ""), a["app_code"]))


def _is_it(apps: list[dict[str, Any]], why: str) -> JobMatch:
    return JobMatch("duplicate", _latest(apps)["app_code"], [a["app_code"] for a in apps], why)


def _days_apart(app: dict[str, Any], day: date) -> int:
    return abs((day - date.fromisoformat(str(app["date_applied"])[:10])).days)


def confirms(app: dict[str, Any], platform: str | None, applied_on: date | None) -> bool:
    """Is a board's "applied" mail about the application already tracked, rather than a second attempt?"""
    theirs = app.get("platform")
    if theirs != platform and theirs not in _EMPLOYER_SIDE and platform not in _EMPLOYER_SIDE:
        return False
    if applied_on is None or not app.get("date_applied"):
        return False
    return _days_apart(app, applied_on) <= CONFIRM_DAYS


def named_alike(idx: Index, company: str | None, role: str | None) -> list[dict[str, Any]]:
    """The applications with plainly this company and this title."""
    if not company or not role:
        return []
    return [a for a in idx.apps.values()
            if compare_company(company, a.get("company")) == SAME and compare_role(role, a.get("role")) == SAME]


def same_opening(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Would two rows be one job listed twice: plainly the same company and title (and no two LinkedIn numbers), or one
    requisition number?"""
    names = (compare_company(a.get("company"), b.get("company")) == SAME
             and compare_role(a.get("role"), b.get("role")) == SAME
             and not other_posting(a.get("job_ref"), b.get("job_ref")))
    return names or bool(app_requisitions(a) & app_requisitions(b))


def match_job(
    idx: Index, company: str | None, role: str | None, platform: str | None, *,
    event: str | None = None, applied_on: date | None = None, refs: frozenset[str] = frozenset(),
    thread: str | None = None, board: bool = False, posted: frozenset[str] = frozenset(),
) -> JobMatch:
    """Which tracked application is the job an e-mail names? `event` is the template's; `applied_on` is the day the mail
    says you applied (for "applied" and "acknowledged", else the mail's Dubai date); `refs` are the requisition numbers
    it states; `thread` is its thread unless it is about several jobs; `board` says that thread is a job board's, which
    mixes employers; `posted` is LinkedIn's number for the job (postings), looked at after any requisition number.

    "new" means nothing tracked has this company and title, or this number: only then may an application be added."""
    threaded = [idx.apps[c] for c in idx.by_thread.get(thread, [])] if thread else []
    numbered = [a for a in idx.apps.values() if refs & app_requisitions(a)]
    if numbered:
        # Number, title and tracked thread together say which job, whatever the company is called. So does the number
        # with a company and title that are plainly the same: the name rules then decide among those rows. Any other
        # agreement of the number is asked. None of them is ever added.
        titled = [a for a in numbered if compare_role(role, a.get("role")) == SAME]
        all_three = [a for a in titled
                     if a in threaded and not (board and compare_company(company, a.get("company")) == DIFFERENT)]
        if len(all_three) == 1:
            return JobMatch("attach", all_three[0]["app_code"])
        if plain := [a for a in titled if compare_company(company, a.get("company")) == SAME]:
            return _by_name(build_index(plain), company, role, platform, event, applied_on, refs)
        if alike := [a for a in named_alike(idx, company, role) if a not in numbered and not other_number(refs, a)]:
            # The number points at one application, the company and title at another: the question names the latter.
            best = _latest(alike)["app_code"]
            codes = [a["app_code"] for a in [*alike, *numbered]]
            why = f"the company and the title are the same, though the requisition number is on {numbered[0]['app_code']}"
            return JobMatch("duplicate", best, [best, *(c for c in codes if c != best)], why)
        return _is_it(numbered, "the requisition number is the same")
    idx = _by_posting(idx, company, role, posted)
    threaded = [a for a in threaded if a["app_code"] in idx.apps]
    if found := _on_thread(idx, threaded, company, role, platform, event, applied_on, refs, board):
        return found
    found = _by_name(idx, company, role, platform, event, applied_on, refs)
    if found.outcome == "new" and (alike := named_alike(idx, company, role)):
        return _is_it(alike, "the company and the title are the same, but the requisition number is another")
    return found


def _by_posting(idx: Index, company: str | None, role: str | None, posted: frozenset[str]) -> Index:
    """The applications this job can still be, as LinkedIn's numbers tell it. Of those with plainly this company and title,
    one with another number is another opening, and where one has this very number the rest are out too."""
    alike = named_alike(idx, company, role) if posted else []
    held = {a["app_code"]: postings(a.get("job_ref")) for a in alike}
    ours = any(posted & numbers for numbers in held.values())
    out = {code for code, numbers in held.items() if not posted & numbers and (ours or numbers)}
    return build_index([a for code, a in idx.apps.items() if code not in out]) if out else idx


def _on_thread(idx, threaded, company, role, platform, event, applied_on, refs, board) -> JobMatch | None:
    """What the tracked thread adds. It never outweighs another requisition number or another title. None: nothing,
    so the names decide."""
    titles = [(a, compare_role(role, a.get("role")) if role else SAME) for a in threaded if not other_number(refs, a)]
    fits = [(a, title) for a, title in titles if title != DIFFERENT]
    if len(fits) != 1:
        return None
    app, title = fits[0]
    elsewhere = any(a["app_code"] != app["app_code"] for a in named_alike(idx, company, role))
    if company and compare_company(company, app.get("company")) == DIFFERENT:
        if board or not role or title != SAME or elsewhere:
            return None
        return _is_it([app], "the e-mail is on its thread with the same title, under another company name")
    if event == "applied" and not (title == SAME and confirms(app, platform, applied_on)):
        return None  # a claim about one attempt, so the thread adds nothing to a title that is not plainly this one
    if title != SAME and (event == "rejected" or elsewhere):
        return None  # a title that is not clearly this one never closes it, nor beats the one that is
    return JobMatch("attach", app["app_code"])


def _by_name(idx, company, role, platform, event, applied_on, refs) -> JobMatch:
    if not (company or "").strip():
        return JobMatch("unclear")
    apps = [a for a in idx.apps.values() if not other_number(refs, a)]
    hidden = [a for a in apps if is_placeholder_company(norm_company(a.get("company")))]

    if is_placeholder_company(norm_company(company)):
        # A hidden employer: two of them are the same only with an identical role on the same board.
        if not role:
            return _unclear([])
        same = [a for a in hidden if a.get("platform") == platform and compare_role(role, a.get("role")) == SAME]
        maybe: list[dict[str, Any]] = []
    else:
        named = [(a, compare_company(company, a.get("company"))) for a in apps if a not in hidden]
        here = [a for a, verdict in named if verdict == SAME]
        near = [a for a, verdict in named if verdict == UNCLEAR]
        if not role:  # only the one open application at that company can be meant
            open_here, open_near = [a for a in here if _is_open(a)], [a for a in near if _is_open(a)]
            if len(open_here) == 1 and not open_near:
                return JobMatch("attach", open_here[0]["app_code"])
            if not here and not near:
                return JobMatch("new")
            return _unclear(open_here + open_near or here + near)
        verdicts = [(a, compare_role(role, a.get("role"))) for a in here]
        same = [a for a, verdict in verdicts if verdict == SAME]
        maybe = [a for a, verdict in verdicts if verdict == UNCLEAR]
        maybe += [a for a in near if compare_role(role, a.get("role")) != DIFFERENT]

    if not same:
        return _unclear(maybe) if maybe else JobMatch("new")
    if event == "applied":
        recent = [a for a in same if confirms(a, platform, applied_on)]
        if len(recent) == 1:
            return JobMatch("attach", recent[0]["app_code"])
        if recent:
            return _unclear(recent)
        return JobMatch("duplicate", _latest(same)["app_code"], [a["app_code"] for a in same])
    if event == "acknowledged" and not any(_is_open(a) or confirms(a, platform, applied_on) for a in same):
        return JobMatch("duplicate", _latest(same)["app_code"], [a["app_code"] for a in same])  # a new attempt
    pool = [a for a in same if _is_open(a)] or same
    return JobMatch("attach", pool[0]["app_code"]) if len(pool) == 1 else _unclear(pool)


# ---- sent mail ---------------------------------------------------------------------------------------------------


def addresses(header: str | None) -> list[str]:
    """Lowercase e-mail addresses in a To/Cc header, in order, without duplicates."""
    from email.utils import getaddresses

    seen: dict[str, None] = {}
    for _, a in getaddresses([header or ""]):
        if "@" in a:
            seen.setdefault(a.strip().lower(), None)
    return list(seen)


def match_outbound(idx: Index, thread_id: str, recipients: list[str], subject: str | None, body: str | None) -> Match:
    """Which application is this SENT mail about? Evidence, strongest first:

    1. it is on a tracked thread;
    2. it is addressed to a tracked contact address (even in a brand-new thread, e.g. a scheduled follow-up);
    3. it is addressed to someone at a tracked contact's company domain;
    4. the company named in the SUBJECT (exact words) is a tracked company.
    Several applications sharing a contact are told apart by the role in the subject/body; if that does not settle it
    the result is ambiguous (never guessed)."""
    subj_n = norm_text(subject)
    hay = f"{subj_n} {norm_text((body or '')[:400])}"

    if thread_id in idx.by_thread:
        m = _result(idx, idx.by_thread[thread_id], "thread", hay)
        if m:
            return m
    for addr in recipients:
        if addr in idx.by_contact_email:
            m = _result(idx, idx.by_contact_email[addr], "contact_email", hay)
            if m:
                return m
    for addr in recipients:
        d = domain_of(addr)
        if d in idx.by_contact_domain:
            m = _result(idx, idx.by_contact_domain[d], "contact_domain", hay)
            if m:
                return m
    comps, fuzzy = _find_company(subj_n, idx.companies, fuzzy=False)
    if comps:
        comps = [c for c in comps if not any(c != o and c in o for o in comps)]
        m = _result(idx, [code for comp in comps for code in idx.by_company[comp]], "company_text", hay)
        if m:
            return m
    return Match(None, "none")
