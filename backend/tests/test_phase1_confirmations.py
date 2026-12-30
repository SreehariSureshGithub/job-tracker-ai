"""Phase 1, check 7: every confirmation ends in exactly one of three ways, whatever it says and whatever is already tracked:
an application was created, it is attached to one, or it waits in review. None is dropped silently (brief faults 4, 5 and 6).

Written as a property over (kind of confirmation) x (what the tracker holds); the exact ending of each clear case is below it."""
import pytest
from phase1_support import (
    APPLIED_ON, FIX, MemDB, counting_ai, draft_of, fixture_msg, items_for, msg, new_apps, run_sync, stated, substitute, tracked, unchanged,
)

from app import sync

COMPANY, ROLE = "Palm Circuit", "AI Engineer"


def _about(name, company=COMPANY, role=ROLE):
    """The fixture about this job. A mail that states the day you applied states 9 December, the day it arrives."""
    f = stated(FIX[name], "2026-12-09") if name in APPLIED_ON else FIX[name]
    j = f["expected"]["jobs"][0]
    return substitute(f, {j["company"]: company, j["role"]: role})


def _plain(sender, subject, text):
    return {"name": "plain", "sender": sender, "subject": subject, "text": text, "html": "", "received_at": "2026-12-09T09:00:00Z"}


# Everything that tells you an application went out or arrived. All are about Palm Circuit / AI Engineer, as far as they say.
CONFIRMATIONS = {
    "linkedin": _about("li_sent_1"),
    "linkedin-no-similar-jobs": _about("li_sent_2"),
    "linkedin-similar-jobs-same-company": {**_about("li_sent_1"), "html": _about("li_sent_1")["html"].replace("Lantern Bay", COMPANY).replace("Marlin Peak", COMPANY)},
    "linkedin-plain-part-only": {**_about("li_sent_1"), "html": ""},
    "linkedin-new-layout": {**_about("li_sent_1"), "text": None, "html": f"<html><body><h1>Sent!</h1><p>Your application was sent to {COMPANY}</p></body></html>"},
    "indeed": _about("indeed_sent_9"),
    "indeed-plain-part-only": {**_about("indeed_sent_9"), "html": ""},
    "naukrigulf": _about("naukri_summary_16"),
    "workable": _about("workable_ack"),
    "ashby": _about("ashby_ack"),
    "teamtailor": _about("teamtailor_ack"),
    "oracle": _about("oracle_ack"),
    "greenhouse-no-role": substitute(FIX["greenhouse_ack"], {"Mirage Stack": COMPANY}),
    "applytojob-no-role": substitute(FIX["applytojob_ack"], {"Northwind Souk": COMPANY}),
    "greenhouse-new-wording": _plain("no-reply@us.greenhouse-mail.io", "We have your application", "We have received your application. Thank you for applying."),
    "employer": _plain("Palm Circuit Careers <careers@palmcircuit.example>", "Thank you for your application",
                       "Dear Alex,\n\nThank you for applying for the AI Engineer position at Palm Circuit. We have received your application."),
    "unknown-sender": _plain("Recruiting <no-reply@some-new-ats.example>", "Thank you for applying to Palm Circuit",
                             "Dear Alex,\n\nThank you for applying for the AI Engineer position at Palm Circuit. We have received your application."),
    "no-names-at-all": _plain("Recruiting <no-reply@some-new-ats.example>", "Your application was received",
                              "Thank you for applying. We have received your application and will be in touch."),
    "hidden-employer": _about("indeed_sent_11", "Confidential", ROLE),
    "stealth": _about("li_sent_1", "Stealth Startup", ROLE),
}

TRACKER = {
    "empty": [],
    "same-job-just-now": [tracked(1, COMPANY, ROLE, applied="2026-12-08")],
    "same-job-long-ago": [tracked(1, COMPANY, ROLE, applied="2026-11-12")],
    "same-job-rejected": [tracked(1, COMPANY, ROLE, applied="2026-11-12", status="Rejected")],
    "same-job-locked": [tracked(1, COMPANY, ROLE, applied="2026-12-08", locked=True, by="user")],
    "other-role": [tracked(1, COMPANY, "Payroll Accountant", applied="2026-12-08")],
    "two-other-roles": [tracked(1, COMPANY, "Payroll Accountant"), tracked(2, COMPANY, "Growth Lead")],
    "same-job-twice": [tracked(1, COMPANY, ROLE, applied="2026-11-12"), tracked(2, COMPANY, ROLE, applied="2026-12-08")],
    "similar-role": [tracked(1, COMPANY, "Senior AI Engineer")],
    "similar-company": [tracked(1, "Palm Circuits Holding LLC", ROLE), tracked(2, "Palm", ROLE)],
    "only-named-under-similar-jobs": [tracked(1, "Lantern Bay", "Machine Learning Engineer – Vision & Edge"), tracked(2, "Marlin Peak", ROLE)],
    "placeholders": [tracked(1, "Confidential", ROLE), tracked(2, "Confidential", "Growth Lead", platform="Indeed"), tracked(3, "Confidential Company", ROLE)],
}


def endings(db, mid, before):
    """How one confirmation ended: some of {created, attached, review}."""
    code, new = db.emails[mid]["app_code"], {a["app_code"] for a in new_apps(db, before)}
    out = {"created"} if new else set()
    if code and code not in new:
        out.add("attached")
    if items_for(db, mid):
        out.add("review")
    return out


@pytest.mark.parametrize("ai", [False, True], ids=["no-ai", "ai"])
@pytest.mark.parametrize("auth", ["pass", "fail"])
@pytest.mark.parametrize("state", TRACKER)
@pytest.mark.parametrize("kind", CONFIRMATIONS)
def test_check_7_every_confirmation_is_created_attached_or_in_review(kind, state, auth, ai):
    before = TRACKER[state]
    db = MemDB(before)
    run_sync(db, [fixture_msg(CONFIRMATIONS[kind], "m1", auth=auth)], ai=counting_ai("Application Confirmation", 0.95, "Received.", None) if ai else None)
    assert "m1" in db.emails, "ignored: never stored at all"
    ends = endings(db, "m1", before)
    assert len(ends) == 1, ends or "dropped silently"
    # and it did no harm on the way: a confirmation never changes what is known about another application
    for a in before:
        now = db.apps[a["app_code"]]
        assert {k: v for k, v in now.items() if k not in ("gmail_thread_ids", "updated_at", "updated_by")} == \
               {k: v for k, v in a.items() if k not in ("gmail_thread_ids", "updated_at", "updated_by")}
    if auth == "fail":
        assert unchanged(db, before), "an unverified sender wrote to the tracker"


# ---- the clear cases, exactly ----------------------------------------------------------------------------------------

BOARD = ["linkedin", "linkedin-no-similar-jobs", "linkedin-similar-jobs-same-company", "indeed", "naukrigulf"]
EMPLOYER = ["workable", "ashby", "teamtailor", "oracle"]
PLATFORM = {"indeed": "Indeed", "naukrigulf": "Naukrigulf"}


def end(kind, before, *, last_sync=None):
    db = MemDB(before)
    if last_sync:
        sync.SupabaseStore(db.mine).set_state(sync.KEY_LAST_SYNC, {"at": last_sync})
    run_sync(db, [fixture_msg(CONFIRMATIONS[kind], "m1")])
    return db, endings(db, "m1", before)


@pytest.mark.parametrize("state", ["empty", "other-role", "two-other-roles", "only-named-under-similar-jobs", "placeholders"])
@pytest.mark.parametrize("kind", BOARD + EMPLOYER)
def test_a_new_job_is_created(kind, state):
    db, ends = end(kind, TRACKER[state])
    (a,) = new_apps(db, TRACKER[state])
    assert ends == {"created"} and (a["company"], a["role"]) == (COMPANY, ROLE) and db.emails["m1"]["app_code"] == a["app_code"]


@pytest.mark.parametrize("applied", ["2026-12-06", "2026-12-08", "2026-12-09", "2026-12-10"])
@pytest.mark.parametrize("kind", BOARD)
def test_within_three_days_on_the_same_platform_it_is_the_confirmation_of_that_application(kind, applied):
    before = [tracked(1, COMPANY, ROLE, applied=applied, platform=PLATFORM.get(kind, "LinkedIn"))]
    # synced before: a first run would start at the only application's date, which is after the mail in the last case
    db, ends = end(kind, before, last_sync="2026-12-09T06:00:00+00:00")
    assert ends == {"attached"} and db.emails["m1"]["app_code"] == "APP-001" and "t-m1" in db.apps["APP-001"]["gmail_thread_ids"]


@pytest.mark.parametrize("applied,platform", [("2026-12-05", None), ("2026-11-12", None), ("2026-12-08", "Direct Email")], ids=["4-days", "4-weeks", "other-platform"])
@pytest.mark.parametrize("kind", BOARD)
def test_applying_again_for_the_same_job_is_a_possible_duplicate(kind, applied, platform):
    before = [tracked(1, COMPANY, ROLE, applied=applied, platform=platform or PLATFORM.get(kind, "LinkedIn"))]
    db, ends = end(kind, before)
    assert ends == {"review"} and unchanged(db, before) and db.emails["m1"]["app_code"] is None
    (item,) = items_for(db, "m1")
    assert item["payload"]["group"] == "duplicate" and "APP-001" in repr(item)
    assert (draft_of(item)["company"], draft_of(item)["role"]) == (COMPANY, ROLE)  # so that "Create" can still be the answer


@pytest.mark.parametrize("applied", ["2026-12-08", "2026-11-12"])
@pytest.mark.parametrize("kind", EMPLOYER)
def test_an_acknowledgement_belongs_to_the_application_however_old(kind, applied):
    before = [tracked(1, COMPANY, ROLE, applied=applied, platform="Company Website")]
    db, ends = end(kind, before)
    assert ends == {"attached"} and db.emails["m1"]["app_code"] == "APP-001"
    assert db.apps["APP-001"]["status"] == "Waiting for Reply" and db.apps["APP-001"]["last_update_date"] == applied  # not a reply


@pytest.mark.parametrize("role,platform,attached", [(ROLE, "Indeed", True), (ROLE, "LinkedIn", False), ("Senior AI Engineer", "Indeed", False), ("Growth Lead", "Indeed", False)])
def test_two_hidden_employers_are_the_same_only_with_the_same_role_on_the_same_board(role, platform, attached):
    before = [tracked(1, "Confidential", role, applied="2026-12-08", platform=platform)]
    db, ends = end("hidden-employer", before)
    assert (ends == {"attached"}) == attached
    assert attached or db.apps["APP-001"] == before[0]


def test_two_new_jobs_at_one_company_in_one_sync_are_two_applications():
    second = _about("li_sent_2", COMPANY, "Payroll Accountant")
    db = MemDB()
    run_sync(db, [fixture_msg(CONFIRMATIONS["linkedin"], "m1"), fixture_msg(second, "m2", at="2026-12-09T09:05:00+00:00")])
    assert sorted(a["role"] for a in db.apps.values()) == ["AI Engineer", "Payroll Accountant"] and db.open_reviews == []


def test_a_weak_match_keeps_everything_the_confirmation_said():
    """Fault 4: a confirmation that only weakly matched was passed over. Now the draft carries what was read."""
    before = [tracked(1, "Lantern Bay", "Growth Lead")]
    db = MemDB(before)
    run_sync(db, [msg("m1", "Lantern Jobs <no-reply@some-new-ats.example>", "Thank you for applying to Palm Circuit",
                      "Thank you for applying for the AI Engineer position at Palm Circuit. We have received your application.\n\nAlso hiring: Lantern Bay.")])
    (item,) = items_for(db, "m1")
    assert unchanged(db, before) and COMPANY in repr(item["payload"])
