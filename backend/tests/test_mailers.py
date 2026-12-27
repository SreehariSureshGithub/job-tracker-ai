"""The shared-mailer list. Invented local parts and company names."""
import pytest

from app import mailers
from app.matcher import PLATFORM_SENDERS


@pytest.mark.parametrize(
    "domain",
    [
        "ashbyhq.com", "candidates.workablemail.com", "us.greenhouse-mail.io", "applytojob.com", "mail.hirevue-app.eu",
        "globex.fa.ocs.oraclecloud.com", "globex.cloud.oracle.com", "globex.teamtailor-mail.com", "LinkedIn.com", "otp.workday.com",
    ],
)
def test_shared_mailer_domains(domain):
    assert mailers.is_shared_mailer(domain)


@pytest.mark.parametrize("domain", ["globex.example", "oracle.com", "notlinkedin.community", "gmail.com", ""])
def test_company_and_personal_domains_are_not_shared(domain):
    assert not mailers.is_shared_mailer(domain)


def test_nothing_the_matcher_treats_as_a_platform_was_dropped():
    for p in PLATFORM_SENDERS:
        assert mailers.is_shared_mailer(p if "." in p else f"mail.{p}.com")


def test_unmatchable_addresses():
    for addr in ("no-reply@ashbyhq.com", "noreply@candidates.workablemail.com", "jane@globex.teamtailor-mail.com"):
        assert mailers.is_unmatchable_address(addr)
    for addr in ("no-reply@globex.example", "careers@globex.example", "ashbyhq.com", ""):
        assert not mailers.is_unmatchable_address(addr)
