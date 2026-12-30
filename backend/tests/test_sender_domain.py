"""Ruling 45: what an employer's own domain earns, and what a domain that merely resembles it does not. All invented."""
from datetime import date

import pytest
from phase1_support import MemDB, draft_of, items_for, msg, run_sync, tracked

from app import review
from app.mail_templates.wording import role_and_company
from app.matcher import build_index, match_email
from app.trust import own_domain_company

HR = "Talent Team <hr@orchardkite.example>"
ROLE = "Ledger Analyst"
REJECTED = (f"Thank you for applying for the {ROLE} position at Orchard Kite.\n\n"
            "Unfortunately we will not be moving forward with your application.")
RECEIVED = f"Thank you for applying for the {ROLE} position at Orchard Kite.\n\nWe have received your application."


@pytest.mark.parametrize("sender,stated,name", [
    (HR, "Orchard Kite W.L.L", None),  # dotted legal forms are not read as one: unconfirmed, the safe side
    (HR, "Orchard Kite | We fly", "Orchard Kite | We fly"),
    ("a@yahoo.co.uk", "Yahoo", None),  # a mailbox provider under another ending is still nobody's employer
    ("a@orchard.example", "Örchard", None),  # a letter outside a-z is not dropped to make two names equal
    ("a@rchard.example", "Örchard", None),
])
def test_what_counts_as_the_same_name(sender, stated, name):
    assert own_domain_company(sender, stated, "", "") == name


def test_a_web_address_is_not_the_name_written():
    assert own_domain_company(HR, None, "Update", "Visit OrchardKite.example or mail Jobs@OrchardKite.example.") is None
    assert own_domain_company(HR, None, "Update", "Regards,\nThe Orchard Kite team") == "Orchard Kite"


@pytest.mark.parametrize("domain,method", [
    ("orchardkite.example", "company_domain"), ("mail.orchardkite.example", "company_domain"),
    ("orchardkite-jobs.example", "company_lookalike"), ("orchard.example", "company_lookalike"),
])
def test_only_the_exact_domain_is_strong(domain, method):
    idx = build_index([tracked(1, "Orchard Kite", ROLE)])
    found = match_email(idx, "t", f"hr@{domain}", "Your application at Orchard Kite", "")
    assert (found.app_code, found.method, found.weak) == ("APP-001", method, method != "company_domain")


@pytest.mark.parametrize("contact", [None, "dana@orchardkite.example"], ids=["company domain", "contact domain"])
def test_a_mail_that_names_another_employer_moves_nothing(contact):
    company = "Orchard Kite" if contact is None else "Slate Harbour"
    text = REJECTED if contact else REJECTED.replace("Orchard Kite", "Slate Harbour")
    db = MemDB([tracked(1, company, ROLE, contact=contact)])
    run_sync(db, [msg("m1", HR, "Your application", text)])
    assert db.apps["APP-001"]["status"] == "Waiting for Reply" and items_for(db, "m1")


@pytest.mark.parametrize("first", ["ack", "no"])
def test_a_rejection_after_a_waiting_receipt_adds_one_application_whichever_is_approved_first(first):
    db = MemDB()
    run_sync(db, [msg("ack", HR, "Your application", RECEIVED, at="2026-12-01T09:00:00Z")])
    run_sync(db, [msg("no", HR, "Your application", REJECTED, at="2026-12-10T08:00:00Z")])
    drafts = {mid: items_for(db, mid)[0] for mid in ("ack", "no")}
    assert draft_of(drafts["no"])["status"] == "Rejected" and draft_of(drafts["no"])["date_applied"] == "2026-12-01"
    store = review.SupabaseReviewStore(db.mine)
    second = "no" if first == "ack" else "ack"
    for mid in (first, second):
        assert review.bulk(store, [drafts[mid]["id"]], "create", today=date(2026, 12, 10))[0]["ok"]
    (app,) = db.apps.values()
    assert app["status"] == "Rejected" and {db.emails[m]["app_code"] for m in ("ack", "no")} == {app["app_code"]}


@pytest.mark.parametrize("tail", ["on Monday", "on December 3rd", "at 3 pm", "next week", "yesterday",
                                  "in Dubai, United Arab Emirates"])
def test_a_company_name_ends_before_the_day_time_or_place(tail):
    assert role_and_company(f"Thank you for applying to Orchard Kite {tail}.")[1] == "Orchard Kite"


@pytest.mark.parametrize("name", ["Monday.com", "Women in Tech", "Law at Work", "The Sunday Times", "Friday Health",
                                  "Last Mile", "Studio at 5", "Index on Data"])
def test_a_name_with_such_words_stays_whole(name):
    assert role_and_company(f"Thank you for applying to {name}.")[1] == name
