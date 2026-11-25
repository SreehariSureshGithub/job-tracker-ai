"""Which application does an email belong to? Plus the cheap pre-filter that decides whether to look at it at all.

Pure functions over the already-fetched applications (spec section 6, steps 2-3). Matching order:
thread ID -> contact e-mail / domain -> company name (sender domain, subject, sender name, body start).
An email that fits several applications equally well is reported as ambiguous, never guessed.
"""
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from email.utils import parseaddr
from typing import Any

from .noise import is_noise

# Senders that are job platforms / ATS mailers (spec section 6). Entries with a dot are domain suffixes; the rest
# are substrings of the sender domain (e.g. "teamtailor" covers teamtailor.com and mail.teamtailor.io).
PLATFORM_SENDERS = (
    "linkedin.com",
    "indeed.com",
    "workablemail.com",
    "ashbyhq.com",
    "greenhouse-mail.io",
    "teamtailor",
    "smartrecruiters",
    "myworkday",
    "oraclecloud",
    "taleo",
    "bayt.com",
    "naukrigulf.com",
    "applytojob.com",
    "hibob.com",
    "recruitee",
)

GENERIC_MAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com",
    "proton.me", "protonmail.com", "aol.com", "msn.com", "me.com",
}

_LEGAL_WORDS = {
    "inc", "llc", "ltd", "limited", "fz", "fze", "fzco", "fzllc", "pjsc", "psc", "co", "company", "corp",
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
WEAK_METHODS = frozenset({"company_body", "company_fuzzy"})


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


def is_platform_sender(domain: str) -> bool:
    d = domain.lower()
    for p in PLATFORM_SENDERS:
        if "." in p:
            if d == p or d.endswith("." + p):
                return True
        elif p in d:
            return True
    return False


def _contact_emails(contact: str | None) -> list[str]:
    return [e.lower() for e in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", contact or "")]


# ---- index over applications -----------------------------------------------------------------------------------


@dataclass
class Index:
    apps: dict[str, dict[str, Any]]
    by_thread: dict[str, list[str]] = field(default_factory=dict)
    by_contact_email: dict[str, list[str]] = field(default_factory=dict)
    by_contact_domain: dict[str, list[str]] = field(default_factory=dict)
    by_company: dict[str, list[str]] = field(default_factory=dict)  # normalised company -> codes
    companies: list[str] = field(default_factory=list)  # distinct normalised names, longest first


def build_index(apps: list[dict[str, Any]]) -> Index:
    idx = Index(apps={a["app_code"]: a for a in apps})
    for a in apps:
        code = a["app_code"]
        for t in a.get("gmail_thread_ids") or []:
            idx.by_thread.setdefault(t, []).append(code)
        for e in _contact_emails(a.get("contact")):
            idx.by_contact_email.setdefault(e, []).append(code)
            d = domain_of(e)
            if d and d not in GENERIC_MAIL_DOMAINS and not is_platform_sender(d):
                idx.by_contact_domain.setdefault(d, []).append(code)
        c = norm_company(a.get("company"))
        if c and not is_placeholder_company(c):  # threads and contacts still match placeholder-company applications
            idx.by_company.setdefault(c, []).append(code)
    idx.companies = sorted(idx.by_company, key=len, reverse=True)
    return idx


# ---- pre-filter (no AI, no body needed) ------------------------------------------------------------------------


def prefilter(idx: Index, thread_id: str, from_header: str | None, subject: str | None = None) -> str | None:
    """Why this message is worth fetching/processing, or None to ignore it.

    Job-alert and marketing mail is dropped here (before anything is fetched or linked) unless it sits on a tracked
    thread or comes from a tracked contact's exact address."""
    if thread_id in idx.by_thread:
        return "thread"
    _, addr = split_from(from_header)
    domain = domain_of(addr)
    if not domain:
        return None
    if addr in idx.by_contact_email:
        return "contact"
    if is_noise(from_header, subject):
        return None
    if domain in idx.by_contact_domain:
        return "contact"
    if is_platform_sender(domain):
        return "platform"
    if domain not in GENERIC_MAIL_DOMAINS and _company_for_domain(idx, domain):
        return "company-domain"
    return None


def _company_for_domain(idx: Index, domain: str) -> list[str]:
    """Normalised companies whose compact name matches the sender's registrable domain label."""
    label = domain_label(domain)
    if len(label) < 3:
        return []
    out = []
    for c in idx.companies:
        compact = c.replace(" ", "")
        if compact == label or (len(compact) >= 5 and (compact in label or (len(label) >= 5 and label in compact))):
            out.append(c)
    return out


# ---- matching --------------------------------------------------------------------------------------------------


@dataclass
class Match:
    app_code: str | None
    # thread | contact_email | contact_domain | company_domain | company_text | company_body (weak)
    # | company_fuzzy (weak) | none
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
            m = _result(idx, [c for comp in comps for c in idx.by_company[comp]], "company_domain", hay_all)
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
