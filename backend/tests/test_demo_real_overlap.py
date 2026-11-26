"""Local-only check that no invented demo name happens to match the owner's real data.

It reads the real applications and e-mail senders from Supabase at run time (read-only), compares them with the seed,
and keeps nothing. It never runs in CI, and it skips when no Supabase credentials are configured. A failure message
names only the clashing SEED terms, never anything from the real data.
"""
import os
import re

import pytest

from app import config
from app.demo import seed

pytestmark = pytest.mark.skipif(bool(os.environ.get("CI")), reason="local-only: never runs in CI")


def _real_settings() -> config.Settings:
    s = config.Settings()  # backend/.env when run locally; nothing in CI
    if s.demo_mode or not (s.supabase_url and s.supabase_secret_key):
        pytest.skip("no real Supabase credentials configured")
    return s


def _all(client, table: str, cols: str) -> list[dict]:
    rows, start = [], 0
    while True:
        page = client.table(table).select(cols).range(start, start + 999).execute().data
        rows += page
        if len(page) < 1000:
            return rows
        start += 1000


def _seed_terms() -> dict[str, str]:
    """term -> what it is, for everything invented that could collide with a real person or organisation."""
    terms = {name: "company" for name, _ in seed.COMPANIES}
    terms.update({f"{first} {last}": "recruiter" for first, last, _ in seed.RECRUITERS})
    terms[seed.DEMO_USER["name"]] = "demo user"
    terms["Juniper Arc Analytics"] = "company"
    terms.update({v["company"]: "company" for v in seed.SAMPLE_LINKS.values()})
    return terms


def test_no_invented_demo_name_matches_real_data(monkeypatch):
    monkeypatch.delenv("DEMO_MODE", raising=False)
    s = _real_settings()
    from supabase import create_client

    client = create_client(s.supabase_url, s.supabase_secret_key)
    real = " \n ".join(
        str(v or "")
        for row in _all(client, "applications", "company,contact,notes") + _all(client, "emails", "from_address,subject")
        for v in row.values()
    ).lower()
    real_domains = set(re.findall(r"@([a-z0-9.-]+)", real))

    clashes = sorted(
        f"{kind}: {term}" for term, kind in _seed_terms().items()
        if re.search(r"(?<![a-z0-9])" + re.escape(term.lower()) + r"(?![a-z0-9])", real)
    )
    clashes += sorted(f"domain stem: {stem}" for _, stem in seed.COMPANIES
                      if any(d.split(".")[0] == stem or f".{stem}." in f".{d}" for d in real_domains))
    assert not clashes, "These invented demo names also occur in the real data; rename them in app/demo/seed.py: " + ", ".join(clashes)
