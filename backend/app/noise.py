"""Job-alert and marketing mail: recognised from the sender and subject alone, before anything is fetched or linked.

One source of truth for the pre-filter (matcher.prefilter) and the classifier. Pure functions, no I/O.
"""
import re
from email.utils import parseaddr

# Mailers that only ever send recommendations / marketing.
NOISE_DOMAINS = (
    "match.indeed.com",
    "jobalert.indeed.com",
    "em.linkedin.com",
    "e.linkedin.com",
)

# A marketing-style first label on a 3+ part domain: updates.example.com, news.example.co, jobalert.indeed.com.
MARKETING_LABELS = frozenset(
    {"updates", "marketing", "news", "newsletter", "em", "e", "promo", "promotions", "campaign", "campaigns",
     "mailer", "digest", "alerts", "alert", "jobalert", "jobalerts"}
)

# Sender local-parts that are never a person reacting to an application.
NOISE_LOCAL = re.compile(
    r"^(jobalerts?|job-?alerts?|jobs-listings|newsletter|digest|marketing|promo(tions)?|invitations|updates-noreply|news)\b",
    re.I,
)

NOISE_SUBJECT = re.compile(
    r"\bapply now\b|\b(is|are) hiring\b|\bjobs? in\b|\bjob alerts?\b|\bnew jobs?\b|\brecommended (jobs|for you)\b|"
    r"\bjobs for you\b|\btop job picks\b|\byour job.s expiring\b|\brecently posted\b|\bi want to connect\b|"
    r"\bverify your new device\b|\bpeople also viewed\b|\bhave you registered\b",
    re.I,
)


def split_sender(from_header: str | None) -> tuple[str, str]:
    """(local part, domain), both lowercase."""
    _, addr = parseaddr(from_header or "")
    local, _, domain = addr.lower().partition("@")
    return local, domain


def is_noise_domain(domain: str) -> bool:
    d = domain.lower()
    if any(d == n or d.endswith("." + n) for n in NOISE_DOMAINS):
        return True
    labels = d.split(".")
    return len(labels) >= 3 and labels[0] in MARKETING_LABELS


def is_noise_local(local: str) -> bool:
    return bool(NOISE_LOCAL.match(local))


def is_noise(from_header: str | None, subject: str | None = None) -> bool:
    local, domain = split_sender(from_header)
    return is_noise_domain(domain) or is_noise_local(local) or bool(NOISE_SUBJECT.search(subject or ""))
