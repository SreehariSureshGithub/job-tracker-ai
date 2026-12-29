"""Ruling 45: mail from the employer's own domain. Written from the ruling, before the implementation. Everything here is invented.

A sender is confirmed when Gmail verified it AND the name part of its registrable domain equals the company the mail names. A confirmed
sender's news is proposed or acted on; everybody else's stays "sender not confirmed" and writes nothing."""
from datetime import date, datetime, timezone

import pytest
from phase1_support import MemDB, counting_ai, do_read, draft_of, event_of, items_for, msg, run_sync, tracked, unchanged
from test_phase1_fixes_round2 import owner

from app import review

LOOM, FINCH, ROLE = "Tessera Loom", "Copperfinch", "Tidal Analyst"
HR = "Talent Team <hr@tesseraloom.example>"

LOOKALIKES = {
    "longer": "hr@tesseraloomhiring.example",
    "hyphenated": "hr@tesseraloom-careers.example",
    "word in front": "hr@jobs-tesseraloom.example",
    "shorter": "hr@tesseralo.example",
    "one letter": "hr@tesseral00m.example",
    "own domain as a subdomain": "hr@tesseraloom.example-mail.example",
    "own domain in front of another": "hr@tesseraloom.example.inboxhub.example",
    "free hosting": "hr@tesseraloom.pagehost.example",
    "another alphabet": "hr@xn--tesseralom-q4a.example",
}
lookalikes = pytest.mark.parametrize("address", LOOKALIKES.values(), ids=LOOKALIKES)

REJECTED = ("Dear Alex,\n\nThank you for applying for the {role} position at {company}.\n\n"
            "Unfortunately we will not be moving forward with your application.")
RECEIVED = "Dear Alex,\n\nThank you for applying for the {role} position at {company}.\n\nWe have received your application."
INVITED = "Dear Alex,\n\nWe would like to invite you to an interview for the {role} position at {company}. It is on 14 December at 10:00."
UNCLEAR = "Dear Alex,\n\nThank you for applying to {company} for the {role} position. Things have moved quickly and the desk is taken."
NAMELESS = "Dear Alex,\n\nThank you for your application.\n\nUnfortunately we will not be moving forward with your application."
EVENTS = {REJECTED: "rejected", RECEIVED: "acknowledged", INVITED: "interview", NAMELESS: "rejected"}


def confirmed_name(sender, stated=None, subject="", text=""):
    from app.trust import own_domain_company  # here, so that a missing function fails the test and not the collection

    return own_domain_company(sender, stated, subject, text)


def news(sender, text, mid="m1", *, company=LOOM, role=ROLE, subject="Your application", **kw):
    """One mail with this wording. It must be read as intended, or the test would prove nothing."""
    said = text.format(company=company, role=role)
    reading = do_read({"sender": sender, "subject": subject, "text": said, "html": None, "received_at": "2026-12-09T09:00:00Z"})
    assert reading.needs_ai if text == UNCLEAR else event_of(reading) == EVENTS[text] and reading.classification.confident, "fix the test"
    return msg(mid, sender, subject, said, **kw)


def synced(apps, *mails, **kw):
    db = MemDB(apps)
    run_sync(db, list(mails), **kw)
    return db


def nothing_new(db, mails, **kw):
    """The whole mailbox once more, with the sync's cursor forgotten: every mail is listed again and nothing changes."""
    before = db.snapshot()
    db.tables["sync_state"].clear()
    run_sync(db, mails, **kw)
    return db.snapshot() == before


def only_item(db, mid="m1"):
    (item,) = items_for(db, mid)
    return item


def unconfirmed(db, mid="m1"):
    return [i["payload"].get("group") for i in items_for(db, mid)] == ["unconfirmed"]


def named(item):
    return draft_of(item).get("company") or item["payload"].get("company")


def create_all(db, ids=None):
    return review.bulk(review.SupabaseReviewStore(db), ids or [r["id"] for r in db.open_reviews], "create", today=date(2026, 12, 10))


# ---- the pure function -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("address", [
    "hr@tesseraloom.example", "hr@mail.tesseraloom.example", "no-reply@eu.jobs.tesseraloom.example", "hr@tesseraloom.co.uk",
    "hr@careers.tesseraloom.com.example", "hr@tessera-loom.example", "HR@TesseraLoom.Example",
])
def test_the_employers_own_domain_and_its_subdomains(address):
    assert confirmed_name(f"Talent Team <{address}>", LOOM) == LOOM
    assert confirmed_name(f"Talent Team <{address}>", None, "Your application", f"Thank you for applying to {LOOM}.") == LOOM


@pytest.mark.parametrize("address,name", [
    ("hr@tesseraloom.example", "Tessera Loom LLC"), ("hr@tesseraloom.example", "Tessera Loom Group"), ("hr@tesseraloom.example", "TESSERA-LOOM"),
    ("hr@tesseraloom.example", "TesseraLoom"), ("hr@tesseraloomgroup.example", "Tessera Loom Group"), ("hr@copperfinch.example", FINCH),
])
def test_the_name_is_compared_without_spaces_punctuation_and_legal_words(address, name):
    assert confirmed_name(address, name) == name


@lookalikes
def test_a_lookalike_domain_is_another_domain(address):
    assert confirmed_name(f"{LOOM} <{address}>", LOOM) is None
    assert confirmed_name(f"{LOOM} <{address}>", None, f"Your application to {LOOM}", f"Thank you for applying to {LOOM}.") is None


@pytest.mark.parametrize("address,name", [("hr@tl.example", LOOM), ("hr@tloom.example", LOOM), ("hr@tessera.example", LOOM), ("hr@globe.example", "Globex")])
def test_a_short_form_is_not_the_name(address, name):
    assert confirmed_name(address, name) is None


def test_only_the_company_the_mail_states_is_compared():
    assert confirmed_name(HR, FINCH, f"News from {LOOM}", f"{LOOM} writes on behalf of {FINCH}.") is None


@pytest.mark.parametrize("subject,text,name", [
    (f"{LOOM}: your application", "", LOOM),
    ("", f'The "{LOOM}" team thanks you.', LOOM),
    ("", f"{LOOM}'s talent team thanks you.", LOOM),
    ("", f"Regards,\nRecruiting\n{LOOM}", LOOM),
])
def test_an_unstated_name_is_found_where_it_stands_as_words(subject, text, name):
    assert confirmed_name(HR, None, subject, text) == name


@pytest.mark.parametrize("sender,text,name", [
    ("hr@bankoftheambercoast.example", "Greetings from Bank of the Amber Coast today.", "Bank of the Amber Coast"),
    ("hr@7lanterns.example", "Greetings from 7Lanterns today.", "7Lanterns"),
])
def test_up_to_five_words_and_a_leading_digit(sender, text, name):
    assert confirmed_name(sender, None, "", text) == name


@pytest.mark.parametrize("text", [
    "Thank you for your application.",
    "We work with tessera loom every day.",  # not written as a name
    "We build TesseraLooms.",  # part of a longer word
    "Write to Careers@TesseraLoom.example.",
    "Write to mailto:Careers@TesseraLoom.example.",
    "See https://TesseraLoom.example/jobs.",
    "See https://jobs.inboxhub.example/TesseraLoom/apply.",
    "See https://jobs.inboxhub.example/apply?company=TesseraLoom&lang=en.",
    "See www.TesseraLoom.example.",
    "See TesseraLoom.example.",
    "See Careers.TesseraLoom.example/apply for more.",
])
def test_a_name_that_only_stands_in_an_address_or_a_link_does_not_count(text):
    assert confirmed_name(HR, None, "Your application", text) is None
    assert confirmed_name(HR, None, text, "") is None


def test_a_display_name_is_never_proof():
    assert confirmed_name(f"{LOOM} <hr@tesseraloom.example>", None, "Your application", NAMELESS) is None
    assert confirmed_name(f'"{LOOM} hr@tesseraloom.example" <hr@inboxhub.example>', LOOM) is None


@pytest.mark.parametrize("sender,name", [
    ("no-reply@greenhouse.io", "Greenhouse"), ("noreply@candidates.workablemail.com", "Workablemail"), ("jobs-noreply@linkedin.com", "LinkedIn"),
    ("someone@gmail.com", "Gmail"), ("someone@outlook.com", "Outlook"), ("hr@confidential.example", "Confidential"),
    ("hr@confidentialcompany.example", "Confidential Company"),
])
def test_shared_mailers_free_mail_and_hidden_employers_never_count(sender, name):
    assert confirmed_name(sender, name) is None
    assert confirmed_name(sender, None, f"Your application to {name}", f"Thank you for applying to {name}.") is None


def test_a_two_letter_word_is_no_name():
    assert confirmed_name("hr@qz.example", None, "Your application", "QZ thanks you.") is None


@pytest.mark.parametrize("sender", [None, "", "no address here", "hr@", "@", "hr@localhost"])
def test_a_broken_sender_is_nobody(sender):
    assert confirmed_name(sender, None, None, None) is None and confirmed_name(sender, LOOM, None, None) is None


# ---- a job nobody tracks -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("address", ["hr@tesseraloom.example", "hr@mail.tesseraloom.example", "hr@tesseraloom.co.uk"])
def test_a_rejection_for_an_unknown_job_is_one_proposed_rejected_application(address):
    db = MemDB()
    box = [news(address, REJECTED)]
    run_sync(db, box)
    item = only_item(db)
    draft = draft_of(item)
    assert db.apps == {} and item["type"] == "new_application"
    assert (draft["status"], draft["company"], draft["role"]) == ("Rejected", LOOM, ROLE)
    assert item["payload"]["event"] == "rejected" and item["payload"]["group"] == "other" and draft["platform"] and draft["date_applied"]
    assert nothing_new(db, box)


def test_creating_that_proposal_adds_one_rejected_application():
    db = synced([], news(HR, REJECTED))
    create_all(db)
    (app,) = db.apps.values()
    assert (app["company"], app["role"], app["status"]) == (LOOM, ROLE, "Rejected") and not db.open_reviews
    assert db.emails["m1"]["app_code"] == app["app_code"]


def test_the_role_is_empty_when_the_mail_states_none():
    db = synced([], msg("m1", HR, f"Your application to {LOOM}", NAMELESS))
    draft = draft_of(only_item(db))
    assert draft["status"] == "Rejected" and draft["company"] == LOOM and not draft.get("role")


def test_an_acknowledgement_is_proposed_and_never_added_by_itself():
    db = synced([], news(HR, RECEIVED))
    item = only_item(db)
    assert db.apps == {} and item["type"] == "new_application" and item["payload"]["group"] == "other"
    assert draft_of(item)["company"] == LOOM and draft_of(item).get("status") != "Rejected"


def test_an_invitation_needs_an_answer():
    db = synced([], news(HR, INVITED))
    item = only_item(db)
    assert db.apps == {} and item["type"] == "new_application" and item["payload"]["group"] == "answer" and draft_of(item)["company"] == LOOM


@owner("mail-dev", "wording.py takes the date after the company into its name; a wrong name also makes the own domain look like another company's")
@pytest.mark.parametrize("when", ["on 3 December", "on 14 December at 10:00", "next Monday at 10:00", "last week"])
def test_a_date_behind_the_company_is_not_part_of_its_name(when):
    text = f"Dear Alex,\n\nThank you for applying for the {ROLE} position at {LOOM} {when}. Unfortunately we will not be moving forward with your application."
    reading = do_read({"sender": HR, "subject": "Your application", "text": text, "html": None, "received_at": "2026-12-09T09:00:00Z"})
    assert [j.company for j in reading.jobs] in ([LOOM], [None])


def test_unclear_mail_is_not_guessed_but_its_company_is_known():
    db = synced([], news(HR, UNCLEAR))
    item = only_item(db)
    assert db.apps == {} and item["type"] == "unmatched_email" and item["payload"]["group"] != "unconfirmed" and named(item) == LOOM


# ---- who is not confirmed ------------------------------------------------------------------------------------------------------


@lookalikes
@pytest.mark.parametrize("text", [REJECTED, INVITED], ids=["rejection", "interview"])
def test_a_lookalike_of_an_unknown_employer_stays_unconfirmed(address, text):
    db = synced([], news(f"{LOOM} <{address}>", text))
    assert db.apps == {} and unconfirmed(db)


@pytest.mark.parametrize("sender", [f"{LOOM} <hr@inboxhub.example>", f'"{LOOM} hr@tesseraloom.example" <hr@inboxhub.example>'])
def test_a_display_name_alone_stays_unconfirmed(sender):
    db = synced([], news(sender, REJECTED))
    assert db.apps == {} and unconfirmed(db)


@pytest.mark.parametrize("auth", ["fail", None])
@pytest.mark.parametrize("known", [False, True], ids=["unknown job", "tracked job"])
def test_an_unverified_sender_on_the_right_domain_stays_unconfirmed(auth, known):
    apps = [tracked(1, LOOM, ROLE)] if known else []
    db = synced(apps, news(HR, REJECTED, auth=auth))
    assert unchanged(db, apps) and unconfirmed(db)


@pytest.mark.parametrize("line", ["Write to Careers@TesseraLoom.example.", "See https://TesseraLoom.example/jobs.", "See www.TesseraLoom.example."])
def test_a_name_only_in_an_address_or_link_stays_unconfirmed(line):
    db = synced([], msg("m1", f"{LOOM} <hr@tesseraloom.example>", "Your application", f"{NAMELESS}\n\n{line}"))
    assert db.apps == {} and unconfirmed(db)


@pytest.mark.parametrize("first", [LOOM, FINCH])
def test_one_address_under_two_company_names_is_confirmed_for_its_own_only(first):
    second = FINCH if first == LOOM else LOOM
    db = synced([], news(HR, REJECTED, first, company=first), news(HR, REJECTED, second, company=second, role="Kiln Operator", at="2026-12-09T11:00:00Z"))
    assert db.apps == {} and draft_of(only_item(db, LOOM))["status"] == "Rejected" and only_item(db, LOOM)["payload"]["group"] == "other"
    assert unconfirmed(db, FINCH)


# ---- a company that is tracked ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("address", ["hr@tesseraloom.example", "hr@mail.tesseraloom.example"])
@pytest.mark.parametrize("text", [REJECTED, NAMELESS], ids=["named", "no name in the mail"])
def test_the_own_domain_of_a_tracked_company_still_acts(address, text):
    db = synced([tracked(1, LOOM, ROLE)], news(address, text))
    assert db.apps["APP-001"]["status"] == "Rejected" and db.emails["m1"]["app_code"] == "APP-001" and len(db.apps) == 1


@lookalikes
@pytest.mark.parametrize("text", [REJECTED, INVITED, RECEIVED, NAMELESS], ids=["rejection", "interview", "acknowledgement", "no name in the mail"])
def test_a_lookalike_of_a_tracked_company_only_suggests(address, text):
    """The last case is the one that wrote until now: the domain contains the name, and nothing else points anywhere."""
    apps = [tracked(1, LOOM, ROLE)]
    db = synced(apps, news(f"{LOOM} <{address}>", text))
    assert unchanged(db, apps) and db.emails["m1"]["app_code"] is None
    assert items_for(db, "m1"), "it must still be shown"


@lookalikes
def test_a_lookalike_only_suggests_whatever_the_ai_says(address):
    apps = [tracked(1, LOOM, ROLE)]
    db = synced(apps, news(f"{LOOM} <{address}>", UNCLEAR), ai=counting_ai("Rejection"))
    assert unchanged(db, apps) and items_for(db, "m1")


@pytest.mark.parametrize("own_tracked", [False, True], ids=["only the other", "both tracked"])
@pytest.mark.parametrize("text", [REJECTED, INVITED], ids=["rejection", "interview"])
def test_an_own_domain_sender_never_touches_the_other_company_it_names(own_tracked, text):
    apps = [tracked(1, FINCH, ROLE), *([tracked(2, LOOM, "Kiln Operator")] if own_tracked else [])]
    db = synced(apps, news(HR, text, company=FINCH))
    assert unchanged(db, apps) and items_for(db, "m1")


def test_a_confirmed_sender_only_suggests_on_an_application_of_another_company():
    """Somebody at Tessera Loom is the contact of a Copperfinch application; this is Tessera Loom's own news."""
    apps = [tracked(1, FINCH, ROLE, contact="dana@tesseraloom.example")]
    db = synced(apps, news(HR, REJECTED))
    assert unchanged(db, apps) and items_for(db, "m1")


def test_a_rejection_for_another_job_at_a_tracked_company_does_not_reject_this_one():
    apps = [tracked(1, LOOM, "Kiln Operator")]
    db = synced(apps, news(HR, REJECTED))
    assert unchanged(db, apps) and items_for(db, "m1")


# ---- earlier rulings still hold -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("holder", [LOOM, FINCH])
def test_a_requisition_number_on_another_application_is_asked_about(holder):
    apps = [tracked(1, holder, "Kiln Operator", job_ref="48213")]
    db = synced(apps, news(HR, REJECTED, subject=f"{ROLE} (Req 48213)"))
    said = only_item(db)["payload"]
    assert unchanged(db, apps) and "APP-001" in (said.get("similar_app_code"), said.get("suggested_app_code"))
    create_all(db)
    assert len(db.apps) == 1


def test_the_proposal_carries_the_requisition_number():
    assert "48213" in str(draft_of(only_item(synced([], news(HR, REJECTED, subject=f"{ROLE} (Req 48213)")))).get("job_ref"))


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("runs", [1, 2])
def test_a_rejection_while_the_acknowledgement_waits_loses_nothing_and_adds_one(runs, newest_first):
    ack, no = news(HR, RECEIVED, "ack", at="2026-12-08T09:00:00Z"), news(HR, REJECTED, "no")
    db = MemDB()
    if runs == 2:
        run_sync(db, [ack], now=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc))
    run_sync(db, [ack, no])
    assert db.apps == {} and "Rejected" in [draft_of(i).get("status") for i in db.open_reviews], "the rejection is not shown"
    assert nothing_new(db, [ack, no])
    create_all(db, sorted((r["id"] for r in db.open_reviews), reverse=newest_first))
    assert len(db.apps) == 1
    assert db.apps["APP-001"]["status"] == "Rejected" or items_for(db, "no"), "the rejection was lost"


# ---- the AI says so ------------------------------------------------------------------------------------------------------------------


def test_the_ais_rejection_goes_the_same_way():
    db = MemDB()
    box = [news(HR, UNCLEAR)]
    ai = counting_ai("Rejection")
    run_sync(db, box, ai=ai)
    item = only_item(db)
    assert db.apps == {} and item["type"] == "new_application" and item["payload"]["event"] == "rejected" and item["payload"]["group"] == "other"
    assert draft_of(item)["status"] == "Rejected" and draft_of(item)["company"] == LOOM
    assert nothing_new(db, box, ai=ai) and len(ai.client.prompts) == 1


def test_the_ais_rejection_of_a_tracked_application_is_about_that_application():
    """Off the thread, the AI's word alone does not move a status: it asks (as before). It is no new application either."""
    db = synced([tracked(1, LOOM, ROLE)], news(HR, UNCLEAR), ai=counting_ai("Rejection"))
    assert db.apps["APP-001"]["status"] == "Rejected" or [i["app_code"] for i in items_for(db, "m1")] == ["APP-001"]
    assert not [i for i in items_for(db, "m1") if i["type"] == "new_application"]


def test_an_unsure_ai_proposes_no_rejection():
    db = synced([], news(HR, UNCLEAR), ai=counting_ai("Rejection", confidence=0.4))
    assert db.apps == {} and draft_of(only_item(db)).get("status") != "Rejected"


@pytest.mark.parametrize("sender,auth", [(f"{LOOM} <hr@tesseraloomhiring.example>", "pass"), (HR, "fail")], ids=["lookalike", "unverified"])
def test_the_ais_rejection_from_nobody_confirmed_stays_unconfirmed(sender, auth):
    db = synced([], news(sender, UNCLEAR, auth=auth), ai=counting_ai("Rejection"))
    assert db.apps == {} and unconfirmed(db)
