"""Job-alert and marketing mail: recognised from the sender and subject alone, before anything is fetched or linked.

One source of truth for the pre-filter (matcher.prefilter) and the classifier. Pure functions, no I/O.
"""
import re
from email.utils import parseaddr
from html import unescape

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
    r"^(jobalerts?|job-?alerts?|jobs-listings|recommendedjobs|newsletters?|digest|marketing|promo(tions)?|invitations|"
    r"updates-noreply|news|career-interests-noreply|games-discovery-noreply|editors-noreply|billing-noreply)\b",
    re.I,
)

NOISE_SUBJECT = re.compile(
    r"\bapply now\b|\b(is|are) hiring\b|\bjobs? in\b|\bjob alerts?\b|\bnew jobs?\b|\brecommended (jobs|for you)\b|"
    r"\bjobs for you\b|\btop job picks\b|\byour job.s expiring\b|\brecently posted\b|\bi want to connect\b|"
    r"\bverify your new device\b|\bpeople also viewed\b|\bhave you registered\b|^tailor your (application|resume|cv)\b|"
    r"\bvisited your profile\b|\bcommented on your post\b|\bsee hiring trends\b|\bstill want to connect\b|"
    r"\bhired near you\b",
    re.I,
)

# A platform's own marketing that only sender and subject together give away: an employer may well use these words.
NOISE_FROM = (("glassdoor.", re.compile(r"\bwhat you need to know\b", re.I)),)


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


# Something being sold or published that uses the words of a hiring process: coaching, courses, apps, newsletters.
_ADVERT = tuple(
    re.compile(x, re.I)
    for x in (
        r"\b(save|get) \d+ ?%|\b\d+ ?% off\b",
        r"\bupgrade to\b|\bfree trial\b|\bsubscribe (now|today)\b",
        r"\b(enrol|enroll|sign up|register) (now|today|before|by)\b",
        r"\bour ([\w-]+ ){0,3}(course|coach|coaching|webinar|bootcamp|masterclass|e-?book|app|tool|blog)\b",
        r"\bmock interviews?\b|\b(practi[cs]e|ace) (your|every|the) ([\w-]+ ){0,2}(interview|answers|test)|\brehearse\b",
        r"\b(this|next) (week|month)['\u2019]s (issue|edition)\b|\bin this (issue|edition)\b|\bnewsletter\b",
        r"\bwe(['\u2019]ve| have)? (just )?launched\b|\bintroducing\b",
    )
)
# an employer talks about your application, whatever else the mail promotes
_ABOUT_YOURS = re.compile(
    r"\byour (job )?(application|candidacy)\b|\byou(['\u2019]ve| have)? applied\b|\b(position|role) (at|with)\b|"
    r"\binvit(e|ing|ed) you (to|for)\b",
    re.I,
)


def is_advert(text: str | None) -> bool:
    """Two signs of selling, and nothing about an application of yours."""
    said = text or ""
    return sum(bool(rx.search(said)) for rx in _ADVERT) >= 2 and not _ABOUT_YOURS.search(said)


# A delivery notice is the mail system talking, not the employer. Only a permanent failure means "not delivered": a
# delay notice says it is still being tried.
_DAEMON_LOCAL = re.compile(r"^(mailer-?daemon|postmaster|microsoftexchange[0-9a-f]*)$")
_DELAYED = re.compile(r"\bdelay(ed)?\b|\bwill retry\b|\bstill being retried\b|\btemporary problem\b|\bdelivery incomplete\b", re.I)
_FAILED = re.compile(
    r"\bfail|\bundeliver|\breturned\b|\bnot (?:been )?delivered\b|\b(?:wasn|couldn)['\u2019]?t (?:be )?delivered\b|"
    r"\baddress not found\b|\bmessage (?:was )?blocked\b|\bmessage (?:was )?rejected\b",
    re.I,
)


def is_delivery_notice(from_header: str | None) -> bool:
    return bool(_DAEMON_LOCAL.match(split_sender(from_header)[0]))


def is_bounce(from_header: str | None, subject: str | None, text: str | None = None) -> bool:
    """A permanent delivery failure."""
    said = f"{subject or ''}\n{text or ''}"
    return is_delivery_notice(from_header) and not _DELAYED.search(said) and bool(_FAILED.search(said))


# The words of mail about an application, read from the subject and Gmail's preview line. Only for senders nobody knows:
# narrow on purpose, so that "interview" or "assessment" alone opens nobody's personal mail.
_JOB_LIKE = re.compile(
    r"\byour (job )?(application|candidacy)\b|\bapplication (for|to|update|status|received)\b|\bjob application\b|"
    r"\b(thank you|thanks) for (applying|your application)\b|\bapplying (for|to)\b|\byou applied\b|\bshortlisted\b|"
    r"\bvideo interview\b|\binterview (invitation|invite)\b|\binvit(e|ed|es|ing) you (to|for) (an? )?"
    r"([a-z-]+ )?(interview|assessment)\b|\b(online|technical) assessment\b",
    re.I,
)


def looks_job_related(subject: str | None, snippet: str | None = None) -> bool:
    return bool(_JOB_LIKE.search(f"{subject or ''}\n{unescape(snippet or '')}"))


def _about_your_application(domain: str, subject: str | None) -> bool:
    """An employer's own confirmation sent from a marketing-looking subdomain (recruiting@jobalerts.<employer>): its
    subject says it is about your application. The platforms' own recommendation mailers never get this."""
    if any(domain == n or domain.endswith("." + n) for n in NOISE_DOMAINS):
        return False
    return looks_job_related(subject) and not NOISE_SUBJECT.search(subject or "")


def is_noise(from_header: str | None, subject: str | None = None) -> bool:
    local, domain = split_sender(from_header)
    return ((is_noise_domain(domain) and not _about_your_application(domain, subject)) or is_noise_local(local) or bool(NOISE_SUBJECT.search(subject or ""))
            or any(part in domain and words.search(subject or "") for part, words in NOISE_FROM))
