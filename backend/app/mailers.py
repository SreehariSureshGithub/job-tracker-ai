"""Job platforms and hiring systems that send mail for many employers. The one list. Pure functions, no I/O.

An address on one of these domains says which mailer was used, not which company wrote: it must never be remembered
as a company's contact or used to match a later e-mail to an application.
"""

# Entries with a dot are domain suffixes; the rest are substrings of the sender domain (e.g. "teamtailor" covers
# teamtailor.com, mail.teamtailor.io and teamtailor-mail.com). Same meaning as matcher.PLATFORM_SENDERS.
SHARED_MAILERS = (
    # job boards
    "linkedin.com",
    "indeed.com",
    "indeedemail.com",  # Indeed's relay for employer messages
    "bayt.com",
    "naukrigulf.com",
    # hiring systems
    "workablemail.com",
    "workable.com",
    "ashbyhq.com",
    "greenhouse-mail.io",
    "greenhouse.io",
    "teamtailor",
    "smartrecruiters",
    "myworkday",
    "workday.com",  # otp.workday.com
    "oraclecloud",
    "cloud.oracle.com",
    "taleo",
    "applytojob.com",
    "hibob.com",
    "recruitee",
    "hirevue-app.eu",
    "hirevue-app.com",
    "hirevue.com",
    "ceipalmail.com",
    "darwinbox.in",
    "whitecarrot.io",
)


def is_shared_mailer(domain: str) -> bool:
    d = (domain or "").lower()
    for p in SHARED_MAILERS:
        if "." in p:
            if d == p or d.endswith("." + p):
                return True
        elif p in d:
            return True
    return False


def is_unmatchable_address(addr: str) -> bool:
    """True when an address must never match an application by contact. Every platform domain is on the list, so this
    covers "a no-reply style address on a platform domain" too: every address on such a domain is shared."""
    _, at, domain = (addr or "").strip().lower().rpartition("@")
    return bool(at) and is_shared_mailer(domain)
