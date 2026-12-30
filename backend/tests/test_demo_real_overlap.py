"""Local-only check that no invented demo name happens to match the owner's real data.

It reads the real applications and e-mail senders from the newest backup on this machine (scripts/export_backup.py),
compares them with the seed, and keeps nothing: no test connects to the live database (conftest.py). The backups are
looked for in APPLTRACK_REAL_BACKUPS, else in the export's own default folder. It never runs in CI, and it skips when
there is no backup. A failure message names only the clashing SEED terms, never anything from the real data.
"""
import json
import os
import re
from pathlib import Path

import pytest
from scripts.export_backup import DEFAULT_DIR

from app.demo import seed

pytestmark = pytest.mark.skipif(bool(os.environ.get("CI")), reason="local-only: never runs in CI")


def _newest_backup() -> Path:
    folder = Path(os.environ.get("APPLTRACK_REAL_BACKUPS") or DEFAULT_DIR)
    found = sorted(m.parent for m in folder.glob("*-api/manifest.json"))  # named after the time they were made
    if not found:
        pytest.skip("no backup of the real data on this machine")
    return found[-1]


def _all(backup: Path, table: str, cols: str) -> list[dict]:
    rows = json.loads((backup / f"{table}.json").read_text(encoding="utf-8"))
    assert rows, f"the backup holds no {table}: there is nothing to compare with"
    return [{c: r[c] for c in cols.split(",")} for r in rows]


def _seed_terms() -> dict[str, str]:
    """term -> what it is, for everything invented that could collide with a real person or organisation."""
    terms = {name: "company" for name, _ in seed.COMPANIES}
    terms.update({f"{first} {last}": "recruiter" for first, last, _ in seed.RECRUITERS})
    terms[seed.DEMO_USER["name"]] = "demo user"
    terms["Juniper Arc Analytics"] = "company"
    terms.update({v["company"]: "company" for v in seed.SAMPLE_LINKS.values()})
    return terms


def test_no_invented_demo_name_matches_real_data():
    backup = _newest_backup()
    real = " \n ".join(
        str(v or "")
        for row in _all(backup, "applications", "company,contact,notes") + _all(backup, "emails", "from_address,subject")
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
