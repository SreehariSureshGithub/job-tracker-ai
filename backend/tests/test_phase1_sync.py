"""Phase 1, whole syncs over an in-memory database: checks 4, 5, 6, 9 (nothing written) and 12, auto-create, matching, rejections,
several jobs in one e-mail, unknown senders, one-time codes, and the coexistence rules of spec.md section 5.

Confirmations as a property (check 7) are in test_phase1_confirmations.py, repeat runs and crashes (check 8) in
test_phase1_reruns.py, injected instructions (check 10) in test_phase1_injection.py.
"""
from datetime import timedelta

import pytest
from phase1_support import (
    APPLIED_ON, FIX, FIXED, KEY, NOW, TEMPLATED, Mailbox, MemDB, counting_ai, draft_of, fixture_msg, items_for, msg, new_apps, run_sync, sent_msg,
    stated, substitute, tracked, unchanged, without_row,
)
from test_phase1_templates import CUTS


def go(apps, mails, **kw):
    db = MemDB(apps)
    done = run_sync(db, mails, **kw)
    return db, done


def job(name, n=0):
    return FIX[name]["expected"]["jobs"][n]


def for_job(n, name, k=0, **kw):
    """A tracked application for exactly the job a fixture is about."""
    j = job(name, k)
    return tracked(n, j["company"], j["role"] or "AI Engineer", **kw)


# ---- check 4: no AI for fixed layouts --------------------------------------------------------------------------------


@pytest.mark.parametrize("known", [False, True], ids=["untracked", "tracked"])
def test_check_4_no_ai_calls_for_the_fixed_layouts(known):
    apps = []
    if known:
        jobs = dict.fromkeys((j["company"], j["role"]) for f in FIXED for j in f["expected"]["jobs"])
        apps = [tracked(n, c, r) for n, (c, r) in enumerate(jobs, 1)]
    ai = counting_ai()
    db, _ = go(apps, [fixture_msg(f) for f in FIXED], ai=ai)
    assert ai.available and len(ai.client.prompts) == 0
    assert len(db.emails) == 19 and not [e["gmail_message_id"] for e in db.emails.values() if e["summary_source"] != "rules"]


def test_no_ai_calls_for_the_other_known_layouts_either():
    ai = counting_ai()
    db, _ = go([], [fixture_msg(f) for f in TEMPLATED], ai=ai)
    assert len(ai.client.prompts) == 0 and not [e for e in db.emails.values() if e["summary_source"] == "pending"]


# ---- check 5: two companies, one mailer ------------------------------------------------------------------------------

SHARED = ["workable_reject", "ashby_ack", "ashby_reject", "greenhouse_ack", "applytojob_ack", "teamtailor_reject", "oracle_ack", "hirevue_invite",
          "indeed_message_14", "indeed_update_12", "li_update_6"]


def _address(name):
    return FIX[name]["sender"].split("<")[-1].rstrip(">")


@pytest.mark.parametrize("name", SHARED)
def test_check_5_another_company_on_the_same_mailer_is_never_attached(name):
    """APP-001's contact is the mailer's address, as the old code saved it; the mail is about a company nobody tracks."""
    apps = [tracked(1, "Tidemark Robotics", "Site Reliability Engineer", contact=_address(name), threads=["old"])]
    db, _ = go(apps, [fixture_msg(FIX[name])])
    assert db.emails[name]["app_code"] != "APP-001"
    assert db.apps["APP-001"] == apps[0]


@pytest.mark.parametrize("name", SHARED)
def test_check_5_with_a_layout_nobody_knows(name):
    text = "Hello Alex,\n\nUnfortunately Copper Finch will not be moving forward with your application for Payroll Accountant."
    apps = [tracked(1, "Tidemark Robotics", "Site Reliability Engineer", contact=_address(name), threads=["old"])]
    db, _ = go(apps, [msg("m1", FIX[name]["sender"], "News about your application", text)])
    assert db.emails["m1"]["app_code"] is None and db.apps["APP-001"] == apps[0]


@pytest.mark.parametrize("name", ["workable_reject", "ashby_reject", "teamtailor_reject"])
def test_two_companies_on_one_mailer_each_get_their_own_mail(name):
    other = substitute(FIX[name], {job(name)["company"]: "Copper Finch", job(name)["role"]: "Payroll Accountant"})
    contact = _address(name)
    apps = [for_job(1, name, contact=contact), tracked(2, "Copper Finch", "Payroll Accountant", contact=contact),
            tracked(3, "Velvet Anchor Studio", "Growth Lead", contact=contact)]
    db, _ = go(apps, [fixture_msg(FIX[name], "mine"), fixture_msg(other, "theirs", at="2026-12-09T10:00:00+00:00")])
    assert (db.emails["mine"]["app_code"], db.emails["theirs"]["app_code"]) == ("APP-001", "APP-002")
    assert [db.apps[c]["status"] for c in sorted(db.apps)] == ["Rejected", "Rejected", "Waiting for Reply"]


def test_mail_i_send_to_a_mailer_address_is_not_matched_by_it():
    apps = [tracked(1, "Tidemark Robotics", contact="noreply@applytojob.com", threads=["old"], platform="Direct Email")]
    db, _ = go(apps, [sent_msg("s1", "noreply@applytojob.com", "Question about Copper Finch", "Hello, is the role still open?", files=())])
    assert db.emails["s1"]["app_code"] is None and unchanged(db, apps)


def test_a_mailer_address_is_never_saved_as_a_contact():
    db, _ = go([], [fixture_msg(f) for f in TEMPLATED])
    assert db.apps
    for a in db.apps.values():
        assert not any(d in (a["contact"] or "") for d in ("ashbyhq", "workablemail", "greenhouse", "applytojob", "linkedin", "indeed", "oracle")), a


# ---- check 6: a new role at a tracked company ------------------------------------------------------------------------


@pytest.mark.parametrize("old_role", ["Data Engineer", "Machine Learning Engineer – Vision & Edge", "NLP Engineer | Speech Startup | Remote", "Junior Data Analyst"])
def test_check_6_a_new_role_with_the_old_one_in_similar_jobs_is_a_new_application(old_role):
    f = FIX["li_sent_1"]  # Palm Circuit, AI Engineer
    html = f["html"].replace("Lantern Bay", "Palm Circuit").replace("Marlin Peak", "Palm Circuit").replace("Northwind Souk", "Palm Circuit")
    assert old_role.replace("&", "&amp;") in html
    apps = [tracked(1, "Palm Circuit", old_role, applied="2026-11-20", threads=["old"])]
    db, _ = go(apps, [fixture_msg({**f, "html": html}, "m1")])
    (new,) = new_apps(db, apps)
    assert (new["company"], new["role"], new["location"]) == ("Palm Circuit", "AI Engineer", "Dubai, United Arab Emirates")
    assert db.emails["m1"]["app_code"] == new["app_code"] and db.apps["APP-001"] == apps[0]


@pytest.mark.parametrize("old,new", [
    ("AI Engineer", "Senior AI Engineer"), ("Data Engineer", "Data Engineer II"), ("AI Engineer", "Applied AI Engineer"), ("Backend Developer", "Frontend Developer"),
])
def test_roles_that_only_look_alike_are_never_merged_silently(old, new):
    """Different or unclear: a new application or a question, never attached to the old one."""
    apps = [tracked(1, "Palm Circuit", old, applied="2026-12-08")]
    db, _ = go(apps, [fixture_msg(substitute(FIX["li_sent_1"], {"AI Engineer": new}), "m1")])
    assert db.emails["m1"]["app_code"] != "APP-001" and db.apps["APP-001"] == apps[0]
    assert new_apps(db, apps) or items_for(db, "m1")


def test_a_longer_spelling_of_a_tracked_company_does_not_create_a_second_application():
    """LinkedIn's company names carry slogans: "Oryx Loop | Managed Services, ..." is the tracked "Oryx Loop"."""
    apps = [tracked(1, "Oryx Loop", "Junior Data Analyst")]
    db, _ = go(apps, [fixture_msg(FIX["li_sent_4"], "m1")])
    assert new_apps(db, apps) == []
    assert db.emails["m1"]["app_code"] == "APP-001" or items_for(db, "m1")


# ---- auto-create (POST_LAUNCH items 1 and 2) -------------------------------------------------------------------------


@pytest.mark.parametrize("name,platform", [
    ("li_sent_1", "LinkedIn"), ("li_sent_2", "LinkedIn"), ("li_sent_3", "LinkedIn"), ("li_sent_4", "LinkedIn"), ("indeed_sent_9", "Indeed"),
    ("indeed_sent_10", "Indeed"), ("naukri_summary_16", "Naukrigulf"), ("workable_ack", None), ("ashby_ack", None), ("teamtailor_ack", None), ("oracle_ack", None),
])
def test_a_complete_confirmation_creates_the_application(name, platform):
    db, done = go([], [fixture_msg(FIX[name], "m1")])
    (a,) = db.apps.values()
    j = job(name)
    assert (a["company"], a["role"], a["location"]) == (j["company"], j["role"], j["location"])
    assert a["status"] == "Waiting for Reply" and a["updated_by"] == "app" and a["status_locked"] is False and a["follow_up_count"] == 0
    assert a["date_applied"] == APPLIED_ON.get(name, "2026-12-09")  # the day it states, else the day of the mail; never that of the sync
    assert a["last_update_date"] in (a["date_applied"], "2026-12-09") and a["job_ref"] == ("7316" if name == "oracle_ack" else None)
    assert platform is None or a["platform"] == platform
    assert db.emails["m1"]["app_code"] == a["app_code"] and a["gmail_thread_ids"] == ["t-m1"]
    assert db.open_reviews == [] and db.emails["m1"]["needs_review"] is False
    (log,) = db.tables["activity_log"]
    assert (log["action"], log["actor"], log["app_code"]) == ("created", "app", a["app_code"])
    assert a["app_code"] in [i.get("app_code") for i in done["away"]]  # "While you were away"


@pytest.mark.parametrize("f", [FIX["indeed_sent_9"], stated(FIX["li_sent_1"], None)], ids=lambda f: f["name"])
def test_the_day_applied_is_the_dubai_day_when_the_mail_states_none(f):
    db, _ = go([], [fixture_msg(f, "m1", at="2026-12-08T21:30:00+00:00")])
    (a,) = db.apps.values()
    assert a["date_applied"] == "2026-12-09"


def test_a_late_summary_is_dated_by_the_day_it_states():
    """Naukrigulf's summary can come weeks later. Every job in it was applied for on the stated day."""
    db, _ = go([], [fixture_msg(FIX["naukri_summary_15"], "m1")])
    assert [a["date_applied"] for a in db.apps.values()] == ["2026-11-20"] * 5


def test_a_late_summary_of_an_application_from_that_day_is_its_confirmation():
    """The three days of B3 count from the day the mail states, not from the day it came."""
    f = stated(FIX["naukri_summary_16"], "2026-11-20")
    apps = [for_job(1, "naukri_summary_16", platform="Naukrigulf", applied="2026-11-19")]
    db, _ = go(apps, [fixture_msg(f, "m1")])
    assert db.emails["m1"]["app_code"] == "APP-001" and new_apps(db, apps) == [] and db.open_reviews == []


def test_a_draft_carries_the_stated_day():
    db, _ = go([], [fixture_msg(FIX["li_sent_3"], "m1", auth="fail")])
    (item,) = items_for(db, "m1")
    assert draft_of(item)["date_applied"] == "2026-12-07"


@pytest.mark.parametrize("name", ["greenhouse_ack", "applytojob_ack"])
def test_an_acknowledgement_without_a_role_is_a_draft_not_an_application(name):
    db, _ = go([], [fixture_msg(FIX[name], "m1")])
    assert db.apps == {}
    (item,) = items_for(db, "m1")
    assert item["type"] == "new_application" and draft_of(item)["company"] == job(name)["company"] and not draft_of(item).get("role")


@pytest.mark.parametrize("auth", ["fail", None])
@pytest.mark.parametrize("name", ["li_sent_1", "indeed_sent_9", "workable_ack"])
def test_an_unverified_confirmation_creates_nothing_and_asks(name, auth):
    db, _ = go([], [fixture_msg(FIX[name], "m1", auth=auth)])
    assert db.apps == {}
    (item,) = items_for(db, "m1")
    d, j = draft_of(item), job(name)
    assert item["type"] == "new_application" and (d["company"], d["role"], d.get("location")) == (j["company"], j["role"], j["location"])


def test_the_board_and_the_employer_confirming_the_same_job_make_one_application():
    """LinkedIn "sent", then the employer's own system acknowledges it an hour later."""
    ats = substitute(FIX["ashby_ack"], {"Applied AI/ML Scientist": "AI Engineer", "Lantern Bay": "Palm Circuit"})
    for first, second in (("li", "ats"), ("ats", "li")):
        when = {first: "2026-12-09T09:00:00+00:00", second: "2026-12-09T10:00:00+00:00"}
        db, _ = go([], [fixture_msg(FIX["li_sent_1"], "li", at=when["li"]), fixture_msg(ats, "ats", at=when["ats"])])
        assert len(db.apps) == 1, (first, second)
        assert {e["app_code"] for e in db.emails.values()} == set(db.apps) and db.open_reviews == []


def test_the_reply_to_an_auto_created_application_finds_it():
    f = substitute(FIX["li_update_6"], {"Data Engineer": "AI Engineer", "Blue Falaj Labs": "Palm Circuit"})
    db, _ = go([], [fixture_msg(FIX["li_sent_1"], "m1"), fixture_msg(f, "m2", at="2026-12-10T07:00:00+00:00")])
    (a,) = db.apps.values()
    assert a["status"] == "Rejected" and a["last_update_date"] == "2026-12-10" and db.emails["m2"]["app_code"] == a["app_code"]


# ---- auto-create from mail I sent ------------------------------------------------------------------------------------


def test_a_cv_sent_to_a_new_employer_creates_the_application():
    db, done = go([], [sent_msg("s1", "Priya Nair <priya@coralworks.example>", "Application for Machine Learning Engineer - Alex Morgan",
                                "Dear Priya,\n\nI am applying for the Machine Learning Engineer position in Dubai. My CV is attached.")])
    (a,) = db.apps.values()
    assert (a["role"], a["platform"], a["status"], a["updated_by"]) == ("Machine Learning Engineer", "Direct Email", "Waiting for Reply", "app")
    assert "coral" in a["company"].lower() and "priya@coralworks.example" in a["contact"] and a["date_applied"] == "2026-12-09"
    assert "Dubai" in (a["location"] or "")
    assert db.emails["s1"]["app_code"] == a["app_code"] and a["gmail_thread_ids"] == ["t-s1"] and db.open_reviews == []
    assert a["app_code"] in [i.get("app_code") for i in done["away"]]


@pytest.mark.parametrize("to,subject,files", [
    ("recruiter@gmail.com", "Application for Data Engineer", ("Alex_CV.pdf",)),  # a free mailbox says nothing about the employer
    ("reply-123@candidates.workablemail.com", "Application for Data Engineer", ("Alex_CV.pdf",)),  # nor does a shared mailer
    ("jobs@coralworks.example", "My CV", ("Alex_CV.pdf",)),  # no role
    ("jobs@coralworks.example", "Application for Data Engineer", ()),  # no CV
])
def test_a_less_certain_sent_application_is_only_a_draft(to, subject, files):
    db, _ = go([], [sent_msg("s1", to, subject, "I am applying for this role.", files=files)])
    assert db.apps == {}
    assert [i["type"] for i in items_for(db, "s1")] == ["new_application"]


def test_a_cv_sent_to_someone_tracked_creates_nothing():
    apps = [tracked(1, "Globex", contact="hr@globex.example", platform="Direct Email", threads=["t0"])]
    db, _ = go(apps, [sent_msg("s1", "hr@globex.example", "Application for AI Engineer"),
                      sent_msg("s2", "someone.else@globex.example", "Re: AI Engineer", thread="t0", at="2026-12-09T11:00:00+00:00")])
    assert new_apps(db, apps) == [] and {e["app_code"] for e in db.emails.values()} == {"APP-001"}


def test_the_same_application_sent_twice_is_one_application():
    db, _ = go([], [sent_msg("s1", "jobs@coralworks.example", "Application for Data Engineer"),
                    sent_msg("s2", "jobs@coralworks.example", "Re: Application for Data Engineer", at="2026-12-09T09:30:00+00:00"),
                    sent_msg("s3", "jobs@coralworks.example", "Application for Data Engineer", thread="t-s1", at="2026-12-10T05:00:00+00:00")])
    assert len(db.apps) == 1 and db.open_reviews == []


def test_two_roles_sent_to_one_employer_are_two_applications_or_a_question():
    db, _ = go([], [sent_msg("s1", "jobs@coralworks.example", "Application for Data Engineer"),
                    sent_msg("s2", "jobs@coralworks.example", "Application for Payroll Accountant", at="2026-12-09T10:00:00+00:00")])
    assert "Data Engineer" in [a["role"] for a in db.apps.values()]
    second = db.emails["s2"]["app_code"]
    assert items_for(db, "s2") or (second and db.apps[second]["role"] == "Payroll Accountant")


def test_personal_sent_mail_with_an_attachment_creates_nothing():
    db, _ = go([], [sent_msg("s1", "landlord@homes.example", "Signed contract", "Here is the signed contract.", files=("contract.pdf",)),
                    sent_msg("s2", "friend@gmail.com", "Lunch?", "Are you free on Friday?", files=())])
    assert db.apps == {} and db.open_reviews == []


# ---- events on tracked applications ----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", [f["name"] for f in TEMPLATED if f["expected"]["jobs"] and f["expected"]["jobs"][0]["event"] == "rejected"])
def test_a_rejection_reaches_the_right_one_of_three(name):
    apps = [for_job(1, name, applied="2026-11-20"), tracked(2, job(name)["company"], "Payroll Accountant", applied="2026-11-20"),
            tracked(3, "Copper Finch", job(name)["role"], applied="2026-11-20")]
    db, done = go(apps, [fixture_msg(FIX[name], "m1")])
    a = db.apps["APP-001"]
    assert a["status"] == "Rejected" and a["last_update_date"] == "2026-12-09" and a["updated_by"] == "app" and a["latest_reply_summary"]
    assert (db.apps["APP-002"], db.apps["APP-003"]) == (apps[1], apps[2])
    assert db.emails["m1"]["app_code"] == "APP-001" and db.open_reviews == [] and done["away"][0]["status_to"] == "Rejected"


@pytest.mark.parametrize("name", ["hirevue_invite", "indeed_message_14"])
def test_an_assessment_or_message_moves_its_application_forward(name):
    db, _ = go([for_job(1, name, applied="2026-11-20")], [fixture_msg(FIX[name], "m1")])
    assert db.apps["APP-001"]["status"] == {"hirevue_invite": "Moved to Next Stage", "indeed_message_14": "Under Review"}[name]
    assert db.emails["m1"]["app_code"] == "APP-001"


def test_viewed_is_stored_and_changes_nothing():
    apps = [for_job(1, "li_viewed_5", applied="2026-11-20")]
    db, done = go(apps, [fixture_msg(FIX["li_viewed_5"], "m1")])
    assert db.emails["m1"]["classification"] == "Irrelevant" and unchanged(db, apps) and db.open_reviews == [] and done["away"] == []


@pytest.mark.parametrize("name", ["bayt_digest_17", "oracle_otp"])
def test_ignored_layouts_touch_nothing(name):
    apps = [tracked(1, "Quill Harbor", "Data Engineer"), tracked(2, "Cedar Coast Bank", "Junior Data Scientist", threads=["t-m1"])]
    db, _ = go(apps, [fixture_msg(FIX[name], "m1")])
    assert unchanged(db, apps) and db.open_reviews == [] and not db.emails.get("m1", {}).get("summary")


@pytest.mark.parametrize("statuses,ends", [
    (["Waiting for Reply"], "APP-001"), (["Rejected", "Waiting for Reply"], "APP-002"), (["Waiting for Reply", "Under Review"], None), (["Rejected"], None),
])
def test_an_event_without_a_role_attaches_only_to_the_one_open_application(statuses, ends):
    apps = [tracked(n, "Mirage Stack", r, status=s) for n, (s, r) in enumerate(zip(statuses, ("AI Engineer", "Data Engineer")), 1)]
    db, _ = go(apps, [fixture_msg(FIX["greenhouse_ack"], "m1")])
    assert db.emails["m1"]["app_code"] == ends and new_apps(db, apps) == []
    assert bool(items_for(db, "m1")) == (ends is None)
    assert [a["status"] for a in db.apps.values()] == statuses


def test_a_rejection_for_a_job_nobody_tracks_is_offered_as_a_rejected_application():
    apps = [tracked(1, "Blue Falaj Labs", "Payroll Accountant")]
    db, _ = go(apps, [fixture_msg(FIX["li_update_6"], "m1")])
    (item,) = items_for(db, "m1")
    d = draft_of(item)
    assert item["type"] == "new_application" and unchanged(db, apps)
    assert (d["company"], d["role"], d["status"], d["location"]) == ("Blue Falaj Labs", "Data Engineer", "Rejected", "Abu Dhabi Emirate, United Arab Emirates")


# ---- a rejection for an application still waiting in review ----------------------------------------------------------


def waiting_and_rejected():
    f = stated(FIX["li_sent_1"], "2026-12-08")
    waiting = fixture_msg(substitute(f, {"AI Engineer": "Data Engineer", "Palm Circuit": "Blue Falaj Labs"}), "m1", auth="fail",
                          at="2026-12-08T09:00:00+00:00")
    return waiting, fixture_msg(FIX["li_update_6"], "m2", at="2026-12-10T06:00:00+00:00")


@pytest.mark.parametrize("runs", [1, 2])
def test_a_rejection_resolves_the_draft_waiting_in_review(runs):
    waiting, rejected = waiting_and_rejected()
    db = MemDB()
    if runs == 2:
        run_sync(db, [waiting], now=NOW - timedelta(days=1))
        assert db.apps == {} and len(db.open_reviews) == 1
    run_sync(db, [waiting, rejected])
    (a,) = db.apps.values()
    assert (a["company"], a["role"], a["status"], a["updated_by"]) == ("Blue Falaj Labs", "Data Engineer", "Rejected", "app")
    assert db.open_reviews == [] and db.emails["m2"]["app_code"] == a["app_code"]
    assert db.emails["m1"]["needs_review"] is False


def test_a_rejection_for_another_role_leaves_the_waiting_draft_alone():
    waiting, _ = waiting_and_rejected()
    other = fixture_msg(substitute(FIX["li_update_6"], {"Data Engineer": "Payroll Accountant"}), "m2", at="2026-12-10T06:00:00+00:00")
    db, _ = go([], [waiting, other])
    assert db.apps == {} and len(items_for(db, "m1")) == 1 and len(items_for(db, "m2")) == 1


def test_an_unverified_rejection_does_not_resolve_a_waiting_draft():
    waiting, _ = waiting_and_rejected()
    db, _ = go([], [waiting, fixture_msg(FIX["li_update_6"], "m2", auth="fail", at="2026-12-10T06:00:00+00:00")])
    assert db.apps == {} and len(items_for(db, "m1")) == 1


# ---- several jobs in one e-mail --------------------------------------------------------------------------------------

FIVE = [(j["company"], j["role"], j["location"]) for j in FIX["naukri_summary_15"]["expected"]["jobs"]]


def test_five_jobs_in_one_mail_are_five_applications():
    db, done = go([], [fixture_msg(FIX["naukri_summary_15"], "m1")])
    assert sorted((a["company"], a["role"], a["location"]) for a in db.apps.values()) == sorted(FIVE)
    assert {a["platform"] for a in db.apps.values()} == {"Naukrigulf"} and db.open_reviews == []
    # the mail belongs to none of them, and its thread must not pull the next summary into one
    assert db.emails["m1"]["app_code"] is None and all(a["gmail_thread_ids"] == [] for a in db.apps.values())
    assert set(db.apps) <= {i.get("app_code") for i in done["away"]}


def test_five_jobs_in_one_unverified_mail_are_five_questions():
    db, _ = go([], [fixture_msg(FIX["naukri_summary_15"], "m1", auth="fail")])
    items = items_for(db, "m1")
    assert db.apps == {} and sorted((draft_of(i)["company"], draft_of(i)["role"], draft_of(i)["location"]) for i in items) == sorted(FIVE)
    assert {i["type"] for i in items} == {"new_application"} and db.emails["m1"]["needs_review"] is True
    assert [i["gmail_message_id"] for i in items].count("m1") == 1  # the other four can only name it in the payload
    assert {(i["payload"]["source_message_id"], i["payload"]["source_thread_id"]) for i in items if not i["gmail_message_id"]} == {("m1", "t-m1")}


def test_each_job_of_a_mail_gets_its_own_answer():
    apps = [tracked(1, "Blue Falaj Labs", "Data Engineer", platform="Naukrigulf", applied="2026-12-08"),  # just applied: this is its confirmation
            tracked(2, "Oryx Loop", "Junior Data Analyst", platform="Naukrigulf", applied="2026-11-12"),  # applied before: duplicate?
            tracked(3, "Marlin Peak", "Payroll Accountant", platform="Naukrigulf", applied="2026-12-08")]  # another role: new
    db, _ = go(apps, [fixture_msg(stated(FIX["naukri_summary_15"], "2026-12-08"), "m1")])
    assert sorted((a["company"], a["role"]) for a in new_apps(db, apps)) == sorted([
        ("Blue Falaj Labs", "Automation Specialist (n8n / Agents)"), ("Saffron Grid", "Forward Deployed Engineer, Platform"), ("Marlin Peak", "Applied AI Engineer")])
    (item,) = items_for(db, "m1")
    assert "Junior Data Analyst" in repr(item["payload"]) and item["payload"]["group"] == "duplicate"
    assert db.emails["m1"]["app_code"] is None and [db.apps[a["app_code"]] for a in apps] == apps


def test_the_same_job_twice_in_one_mail_is_one_application():
    f = substitute(FIX["naukri_summary_15"], {"Automation Specialist (n8n / Agents)": "Data Engineer"})
    db, _ = go([], [fixture_msg(f, "m1")])
    assert len(db.apps) == 4


# ---- check 9: a broken layout writes nothing -------------------------------------------------------------------------


@pytest.mark.parametrize("name,needle", CUTS, ids=[f"{n}-{x[:24]}" for n, x in CUTS])
def test_check_9_an_incomplete_layout_writes_to_no_application(name, needle):
    f = FIX[name]
    apps = [tracked(n, j["company"], j["role"], applied="2026-12-08") for n, j in enumerate(f["expected"]["jobs"], 1)]
    db, _ = go(apps, [fixture_msg({**f, "html": without_row(f["html"], needle)}, "m1")])
    assert unchanged(db, apps) and "m1" in db.emails


def test_check_9_an_incomplete_confirmation_of_a_new_job_is_not_lost():
    f = FIX["naukri_summary_15"]
    db, _ = go([], [fixture_msg({**f, "html": without_row(f["html"], "Junior Data Analyst")}, "m1")])
    assert db.apps == {} and items_for(db, "m1")


def test_incomplete_layouts_are_counted_so_a_change_is_noticed():
    f = FIX["naukri_summary_15"]
    _, whole = go([], [fixture_msg(f, "m1")])
    _, broken = go([], [fixture_msg({**f, "html": without_row(f["html"], "Junior Data Analyst")}, "m1")])
    changed = {k for k, v in broken["summary"].items() if isinstance(v, int) and v == 1 and whole["summary"].get(k) == 0}
    assert changed - {"unmatched", "review_items", "pending", "by_rules"}, "no counter in the summary names the unexpected layout"


# ---- unknown senders -------------------------------------------------------------------------------------------------

UNKNOWN = FIX["unverified_interview"]


@pytest.mark.parametrize("ai", [False, True], ids=["rules", "with-ai"])
def test_an_interview_from_nobody_we_know_is_shown_as_unconfirmed(ai):
    apps = [tracked(1, "Globex", "Graduate ML Engineer")]  # the same role as in the mail, which names no employer
    db, _ = go(apps, [fixture_msg(UNKNOWN, "m1")], ai=counting_ai() if ai else None)
    assert unchanged(db, apps) and db.emails["m1"]["app_code"] is None
    (item,) = items_for(db, "m1")
    assert item["payload"]["group"] == "unconfirmed"


@pytest.mark.parametrize("subject,snippet", [
    ("Your application", "Thank you for your application. We would like to invite you to an interview for the position."),
    ("Next steps", "You have been shortlisted for the Data Engineer role. Please complete the assessment."),
    ("Application Update Network Support Trainee", "We won’t be moving forward with your application."),
])
def test_job_like_mail_from_an_unknown_sender_is_no_longer_dropped(subject, snippet):
    db, _ = go([], [msg("m1", "Someone <someone@nobody-knows.example>", subject, snippet)])
    assert "m1" in db.emails and items_for(db, "m1") and db.apps == {}


def test_an_unknown_sender_can_only_suggest_even_when_it_names_a_tracked_company_and_role():
    """Verified, but as its own domain: that says nothing about Globex."""
    text = "Dear Alex,\n\nThank you for applying for the AI Engineer role at Globex. Unfortunately we will not be moving forward with your application."
    apps = [tracked(1, "Globex", "AI Engineer")]
    db, _ = go(apps, [msg("m1", "Hiring <hiring@nobody-knows.example>", "Your application to Globex", text)], ai=counting_ai("Rejection"))
    assert unchanged(db, apps) and items_for(db, "m1")


def test_an_employers_own_verified_domain_still_counts_as_before():
    apps = [for_job(1, "human_reject_unknown_sender", applied="2026-11-20")]
    db, _ = go(apps, [fixture_msg(FIX["human_reject_unknown_sender"], "m1")])
    assert db.apps["APP-001"]["status"] == "Rejected"
    db, _ = go(apps, [fixture_msg(FIX["human_reject_unknown_sender"], "m1", auth="fail")])
    assert unchanged(db, apps) and items_for(db, "m1")


# ---- check 12: personal and marketing mail ---------------------------------------------------------------------------

ORDINARY = [
    ("Mum <mum@gmail.com>", "Sunday", "Are you coming for lunch on Sunday? Bring the big pot."),
    ("GreenGrocer <offers@greengrocer.example>", "50% off this week", "Fresh fruit at half price. Shop now. Unsubscribe"),
    ("Card Services <alerts@bank.example>", "Transaction alert", "AED 120.00 was spent on your card ending 1234."),
    ("Airline <noreply@air.example>", "Your booking", "Your flight to Muscat is confirmed. Check in online."),
]
# Job words with nothing to do with an application. Opening these is allowed, acting on them is not.
TRICKY = [
    ("Mum <mum@gmail.com>", "Doctor", "Dad has an interview with the doctor on Monday. Can you meet with us?"),
    ("Sam <sam@gmail.com>", "Re: weekend", "Unfortunately I can't make it, we are moving forward with the other plan."),
    ("Gym <hello@gym.example>", "Your membership assessment is due", "Book a slot with your trainer."),
    ("Streamly <news@streamly.example>", "New this month", "Watch The Offer and The Interview."),
    ("Airline <noreply@air.example>", "Your application was received", "Thank you for applying for our loyalty programme. We have received your application."),
]
JOB_MARKETING = [
    ("LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>", "AI Engineer: 30+ new jobs in Dubai", "Globex is hiring an AI Engineer. Easy apply."),
    ("LinkedIn <jobs-noreply@linkedin.com>", "Globex is hiring AI Engineers", "Jobs you may be interested in at Globex."),
    ("Indeed <donotreply@jobalert.indeed.com>", "AI Engineer at Globex. 6 more AI jobs", "New jobs for you. Globex, Dubai."),
    ("CareerFair <events@careerfair.example>", "Meet employers in Dubai", "Globex and 40 employers are hiring. Bring your CV. Register now."),
    ("Prep Academy <team@prep.example>", "Ace your next interview", "Our course helps you pass every technical interview and assessment. 40% off."),
    ("CV Doctor <hello@cvdoctor.example>", "Your CV scored 61/100", "Get more interviews with a professional CV. Upgrade today."),
]


def ordinary(rows):
    return [msg(f"p{n}", frm, subject, text, thread=f"p{n}") for n, (frm, subject, text) in enumerate(rows)]


def test_check_12_personal_mail_is_not_even_opened():
    apps = [tracked(1, "Globex", contact="hr@globex.example")]
    box, db, ai = Mailbox(ordinary(ORDINARY)), MemDB(apps), counting_ai()
    done = run_sync(db, box, ai=ai)
    assert unchanged(db, apps) and db.emails == {} and db.open_reviews == [] and done["away"] == []
    assert box.fetched == [] and ai.client.prompts == []


@pytest.mark.parametrize("answer", ["Interview", "Rejection", "Recruiter Reply", "Application Confirmation"])
def test_check_12_other_mail_creates_and_changes_nothing_whatever_the_ai_says(answer):
    apps = [tracked(1, "Globex", contact="hr@globex.example")]
    db, _ = go(apps, ordinary(JOB_MARKETING + TRICKY), ai=counting_ai(answer))
    assert unchanged(db, apps)


# ---- one-time codes --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("thread", ["t1", "elsewhere"])
@pytest.mark.parametrize("subject", [FIX["oracle_otp"]["subject"], "Your code is 483920"])
def test_a_one_time_code_is_never_stored_nor_sent_to_the_ai(thread, subject):
    f = FIX["oracle_otp"]
    text = f["text"].replace("000000", "483920")
    apps = [tracked(1, "Cedar Coast Bank", "Junior Data Scientist", threads=["t1"])]
    ai = counting_ai()
    db, done = go(apps, [msg("m1", f["sender"], subject, text, thread=thread), msg("m2", f["sender"], subject, None, f"<p>{text}</p>", thread=thread)], ai=ai)
    assert "483920" not in db.dump() and "483920" not in repr(done) and unchanged(db, apps)
    assert not any("483920" in p for p in ai.client.prompts)


def test_a_code_inside_a_real_employer_mail_is_masked_everywhere():
    text = "Dear Alex,\n\nPlease log in to the candidate portal to see an update. Your verification code is 483920. It expires in 10 minutes."
    ai = counting_ai("Recruiter Reply", 0.9, "They sent the code.")
    db, _ = go([tracked(1, "Globex", threads=["t1"])], [msg("m1", "Priya Nair <priya.nair@globex.example>", "Portal access", text, thread="t1")], ai=ai)
    assert "483920" not in db.dump() and not any("483920" in p for p in ai.client.prompts)


# ---- unverified senders ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("auth", ["fail", None])
@pytest.mark.parametrize("name", ["li_update_6", "workable_reject", "hirevue_invite", "indeed_message_14", "li_sent_1", "oracle_ack"])
def test_a_template_from_an_unverified_sender_changes_nothing(name, auth):
    apps = [for_job(1, name, applied="2026-12-08")]
    db, _ = go(apps, [fixture_msg(FIX[name], "m1", auth=auth)])
    assert unchanged(db, apps)  # not even the thread, which would be trusted later
    if job(name)["event"] in ("rejected", "assessment", "message"):
        assert items_for(db, "m1")


def test_a_tracked_thread_needs_no_verification():
    apps = [for_job(1, "workable_reject", applied="2026-11-20", threads=["t1"])]
    db, _ = go(apps, [fixture_msg(FIX["workable_reject"], "m1", auth=None, thread="t1")])
    assert db.apps["APP-001"]["status"] == "Rejected"


# ---- spec.md section 5: locked rows and decisions a person made ------------------------------------------------------


@pytest.mark.parametrize("on_thread", [True, False])
@pytest.mark.parametrize("name", ["li_update_6", "workable_reject", "hirevue_invite", "indeed_message_14", "li_sent_1", "ashby_ack"])
def test_a_locked_row_is_never_touched(name, on_thread):
    apps = [for_job(1, name, applied="2026-12-08", locked=True, by="user", threads=["t1"])]
    db, _ = go(apps, [fixture_msg(FIX[name], "m1", thread="t1" if on_thread else "t-new")])
    assert unchanged(db, apps)
    if job(name)["event"] in ("rejected", "assessment", "message"):
        assert items_for(db, "m1"), "what it would have changed must be asked"


@pytest.mark.parametrize("status", ["Interview Scheduled", "Offer"])
@pytest.mark.parametrize("who", ["user", "claude"])
@pytest.mark.parametrize("name", ["li_update_6", "workable_reject"])
def test_a_rejection_over_a_status_a_person_set_asks_first(name, who, status):
    db = MemDB([for_job(1, name, applied="2026-11-20", status=status, by=who)])
    db.tables["activity_log"].append({"id": 1, "app_code": "APP-001", "actor": who, "action": "updated", "created_at": "2026-12-01T08:00:00+00:00",
                                      "changes": {"status": {"from": "Waiting for Reply", "to": status}}})
    run_sync(db, [fixture_msg(FIX[name], "m1")])
    assert db.apps["APP-001"]["status"] == status
    assert [i["type"] for i in items_for(db, "m1")] == ["blocked_status_change"]


@pytest.mark.parametrize("name", ["hirevue_invite", "indeed_message_14", "li_sent_1", "ashby_ack", "li_viewed_5"])
@pytest.mark.parametrize("status", ["Interview Scheduled", "Offer", "Withdrawn", "Rejected"])
def test_nothing_lowers_or_reopens_a_status(name, status):
    db, _ = go([for_job(1, name, applied="2026-12-08", status=status, by="user")], [fixture_msg(FIX[name], "m1")])
    assert db.apps["APP-001"]["status"] == status


def test_a_row_changed_during_the_sync_is_a_conflict_not_an_overwrite():
    """Somebody edits APP-001 after the sync has read it: the write must notice and ask."""
    class Edited(Mailbox):
        def fetch_full(self, ids):
            db.tables["applications"][0].update(notes="edited meanwhile", updated_by="user", updated_at="2026-12-10T08:59:00+00:00")
            return super().fetch_full(ids)

    db = MemDB([for_job(1, "li_update_6", applied="2026-11-20")])
    run_sync(db, Edited([fixture_msg(FIX["li_update_6"], "m1")]))
    a = db.apps["APP-001"]
    assert (a["status"], a["notes"], a["updated_by"]) == ("Waiting for Reply", "edited meanwhile", "user")
    assert [i["type"] for i in items_for(db, "m1")] == ["conflict"]


def test_nothing_outside_the_allowed_statuses_is_ever_written():
    """Every fixture at once, over an application for each job: automation never writes Offer, Withdrawn or Ghosted."""
    jobs = dict.fromkeys((j["company"], j["role"] or "AI Engineer") for f in KEY for j in f["expected"]["jobs"])
    apps = [tracked(n, c, r, applied="2026-12-08") for n, (c, r) in enumerate(jobs, 1)]
    db, _ = go(apps, [fixture_msg(f) for f in KEY], ai=counting_ai())
    assert {a["status"] for a in db.apps.values()} <= {"Waiting for Reply", "Under Review", "Moved to Next Stage", "Interview Scheduled", "Rejected"}
    for log in db.tables["activity_log"]:
        assert log["actor"] == "app"
