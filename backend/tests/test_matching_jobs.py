"""Matching by the company and role an e-mail states. Every company and person here is invented."""
from datetime import date

import pytest

from phase1_support import FIX, NOW, Mailbox, MemDB, fixture_msg, msg, run_sync, sent_msg, substitute, tracked
from test_phase1_fixes_tracking import FULL, OTHER_NAME, REF, ROLE, amber, asked_about, confirmed, oracle

from app import review, sync
from app.demo.store import DemoDB
from app.followups import mail_facts
from app.mail_templates import JobEvent
from app.matcher import build_index, compare_company, compare_role, match_job, requisitions
from app.noise import is_bounce
from app.sync import SupabaseStore
from scripts import repair_preview
from scripts.sync_dry_run import DryRunStore, Recording


@pytest.mark.parametrize("a,b", [
    ("Brine", "Brine LLC"), ("Brine", "Brine, SARL"), ("Brine", "BRINE FZ-LLC"), ("Brine", "Brine | Managed Services, Staffing"),
    ("Brine Labs", "BrineLabs"), ("Brine & Sons", "Brine and Sons"), ("Brine (client: a hidden AI firm)", "Brine"),
])
def test_companies_spelled_two_ways_are_the_same(a, b):
    assert compare_company(a, b) == "same" and compare_company(b, a) == "same"


@pytest.mark.parametrize("a,b", [
    ("Brine", "Brine Labs"), ("Brine Labs", "Brine Lab"), ("Brinelabs", "Brine Labs Middle East"), ("BNL", "Brine North Labs"),
    ("Confidential", "Confidential"), ("Brine", "Confidential"), ("Brine", ""), ("The Company", "Brine"),
])
def test_companies_that_might_be_the_same_are_unclear(a, b):
    assert compare_company(a, b) == "unclear" and compare_company(b, a) == "unclear"


@pytest.mark.parametrize("a,b", [("Brine", "Copper Finch"), ("Gulf Data", "Gulf Analytics"), ("Brightwave", "Brightwater")])
def test_other_companies_are_different(a, b):
    assert compare_company(a, b) == "different" and compare_company(b, a) == "different"


@pytest.mark.parametrize("a,b", [
    ("AI Engineer", "ai engineer"), ("AI Engineer", "AI Engineer (REQ-20417)"), ("AI Engineer", "AI Engineer - JR12345"),
    ("AI Engineer", "AI Engineer #88"), ("AI Engineer", "AI Engineer (m/f/d)"), ("AI Engineer", "AI Engineer - Dubai, UAE"),
    ("AI Engineer", "AI Engineer (Hybrid)"), ("ML Engineer", "Machine Learning Engineer"), ("Sr. Data Scientist", "Data Scientist (Senior)"),
    ("Fullstack Developer", "Full Stack Developer"), ("Forward Deployed Engineer, Platform", "Forward Deployed Engineer - Platform"),
    ("Data Engineer | Remote", "Data Engineer"),
])
def test_one_title_written_two_ways_is_the_same_role(a, b):
    assert compare_role(a, b) == "same" and compare_role(b, a) == "same"


@pytest.mark.parametrize("a,b", [
    ("AI Engineer", "Senior AI Engineer"), ("Data Engineer", "Data Engineer II"), ("AI Engineer", "Applied AI Engineer"),
    ("AI Engineer", "AI Engineer (Internal Tools)"), ("Machine Learning Engineer - Vision", "Machine Learning Engineer - Speech"),
    ("AI Engineer (REQ-1001)", "AI Engineer (REQ-2002)"), ("AI Engineer - Dubai", "AI Engineer - Sharjah"),
    ("AI Developer", "AI Engineer"), ("Data Anaylst", "Data Analyst"), ("Graduate Programme", "Graduate Programme 2027"),
    ("AI Engineer", ""), ("AI Engineer", None),
])
def test_titles_that_only_look_alike_are_unclear(a, b):
    assert compare_role(a, b) == "unclear" and compare_role(b, a) == "unclear"


@pytest.mark.parametrize("a,b", [
    ("AI Engineer", "Data Engineer"), ("Backend Developer", "Frontend Developer"), ("AI Engineer", "Payroll Accountant"),
    ("AI Engineer", "Machine Learning Engineer - Vision & Edge"), ("Automation Specialist (n8n / Agents)", "Data Engineer"),
])
def test_other_titles_are_different_roles(a, b):
    assert compare_role(a, b) == "different" and compare_role(b, a) == "different"


def app(n, company="Brine", role="AI Engineer", *, status="Waiting for Reply", applied="2026-12-08", platform="LinkedIn"):
    return {"app_code": f"APP-{n:03d}", "company": company, "role": role, "status": status, "date_applied": applied,
            "platform": platform, "gmail_thread_ids": [], "contact": None}


def match(apps, company="Brine", role="AI Engineer", platform="LinkedIn", event="applied", on="2026-12-09"):
    m = match_job(build_index(apps), company, role, platform, event=event, applied_on=date.fromisoformat(on))
    return m.outcome, m.app_code, m.candidates


def test_nothing_tracked_for_the_job_is_new():
    assert match([])[0] == "new"
    assert match([app(1, "Copper Finch"), app(2, role="Payroll Accountant")])[0] == "new"
    assert match([app(1, "Brine Labs", "Payroll Accountant")])[0] == "new"  # a near name, but another job anyway


@pytest.mark.parametrize("applied,attached", [("2026-12-05", False), ("2026-12-06", True), ("2026-12-12", True), ("2026-12-13", False)])
def test_a_confirmation_belongs_to_the_application_of_those_days(applied, attached):
    assert match([app(1, applied=applied)])[:2] == ("attach" if attached else "duplicate", "APP-001")


def test_applying_again_on_another_board_is_a_possible_duplicate():
    assert match([app(1, platform="Direct Email")])[:2] == ("duplicate", "APP-001")
    assert match([app(1, platform="Company Website")])[:2] == ("attach", "APP-001")  # the employer's system saw it first


def test_the_recent_one_of_two_applications_for_one_job_gets_the_confirmation():
    assert match([app(1, applied="2026-11-12"), app(2)])[:2] == ("attach", "APP-002")


def test_an_acknowledgement_or_reply_attaches_however_old_and_prefers_the_open_application():
    assert match([app(1, applied="2026-11-12", platform="Direct Email")], event="acknowledged")[:2] == ("attach", "APP-001")
    assert match([app(1, status="Rejected"), app(2)], event="rejected")[:2] == ("attach", "APP-002")
    assert match([app(1), app(2)], event="rejected") == ("unclear", None, ["APP-001", "APP-002"])


def test_a_job_that_may_be_a_tracked_one_is_unclear():
    assert match([app(1, role="Senior AI Engineer")]) == ("unclear", None, ["APP-001"])
    assert match([app(1, "Brine Labs")]) == ("unclear", None, ["APP-001"])


@pytest.mark.parametrize("apps,expected", [
    ([], ("new", None)),
    ([app(1)], ("attach", "APP-001")),
    ([app(1, status="Rejected"), app(2, role="Data Engineer")], ("attach", "APP-002")),
    ([app(1), app(2, role="Data Engineer")], ("unclear", None)),
    ([app(1, status="Rejected")], ("unclear", None)),
    ([app(1), app(2, "Brine Labs")], ("unclear", None)),
])
def test_without_a_role_only_the_one_open_application_at_that_company(apps, expected):
    assert match(apps, role=None, event="acknowledged")[:2] == expected


def test_hidden_employers_need_the_identical_role_on_the_same_board():
    tracked = [app(1, "Confidential")]
    assert match(tracked, "Confidential")[:2] == ("attach", "APP-001")
    assert match(tracked, "Confidential", platform="Indeed")[0] == "new"
    assert match(tracked, "Confidential", role="Senior AI Engineer")[0] == "new"
    assert match(tracked, "Brine")[0] == "new"  # a named employer is never matched to a hidden one


def test_no_company_is_never_new():
    assert match([app(1)], company=None)[0] == "unclear" and match([], company=" ")[0] == "unclear"


# ---- what the stored mail says about an application --------------------------------------------------------------


def stored(mid, thread, direction="in", sender="HR <hr@brine.example>", subject="Re: AI Engineer", at=1, code=None):
    return {"gmail_message_id": mid, "gmail_thread_id": thread, "app_code": code, "direction": direction,
            "from_address": sender, "subject": subject, "received_at": f"2026-12-{at:02d}T08:00:00+00:00"}


FAILED = {"sender": "Mail Delivery Subsystem <mailer-daemon@mail.example>", "subject": "Delivery Status Notification (Failure)"}


@pytest.mark.parametrize("subject,bounced", [
    ("Delivery Status Notification (Failure)", True), ("Undeliverable: AI Engineer", True), ("Undelivered Mail Returned to Sender", True),
    ("Mail delivery failed: returning message to sender", True), ("Delivery Status Notification (Delay)", False),
    ("Delayed Mail (still being retried)", False), ("Delivery Status Notification (Relay)", False),
])
def test_only_a_permanent_failure_from_the_mail_system_is_a_bounce(subject, bounced):
    assert is_bounce("postmaster@brine.example", subject) is bounced
    assert is_bounce("HR <hr@brine.example>", subject) is False  # a person writing those words is not a bounce


def test_a_bounce_on_the_thread_of_a_linked_mail_counts_even_if_the_row_does_not_track_it():
    rows = [stored("s1", "t9", "out", code="APP-001"), stored("b1", "t9", **FAILED, at=2)]
    assert mail_facts([app(1), app(2)], rows) == {
        "APP-001": {"has_incoming": False, "undelivered": True}, "APP-002": {"has_incoming": False, "undelivered": False}}


@pytest.mark.parametrize("later,undelivered", [
    (stored("r1", "t9", at=3), False), (stored("s2", "t9", "out", at=3), False),
    (stored("s2", "t9", "out", subject="Fwd: AI Engineer", at=3), True), (stored("s2", "t8", "out", at=3, code="APP-001"), False),  # any thread (ruling 18 amended)
])
def test_what_clears_a_bounce(later, undelivered):
    rows = [stored("s1", "t9", "out", code="APP-001"), stored("b1", "t9", **FAILED, at=2), later]
    assert mail_facts([app(1)], rows)["APP-001"]["undelivered"] is undelivered


# ---- the store's new methods ------------------------------------------------------------------------------------


class ReadOnlyDB(DemoDB):
    """Refuses every statement that is not a select."""

    def table(self, name):
        query = super().table(name)
        for write in ("insert", "update", "upsert"):
            setattr(query, write, lambda *a, _w=write, **k: pytest.fail(f"a preview tried to {_w} {name}"))
        return query


def asked(mid="m1", app_code="APP-001", item=1, at="2026-12-09T09:00:00+00:00"):
    """An answer item and its e-mail."""
    mail = stored(mid, "t1") | {"received_at": at, "needs_review": True}
    return mail, {"id": item, "type": "unmatched_email", "app_code": app_code, "gmail_message_id": mid, "status": "open",
                  "payload": {"group": "answer"}, "resolved_at": None}


def database(cls, mails=(), items=(), apps=()):
    tables = {"applications": list(apps), "emails": list(mails), "review_items": list(items), "activity_log": [],
              "ai_usage": [], "sync_state": []}
    return cls(tables, app_seq=len(apps), ids={"review_items": len(items)})


def test_a_dry_run_plans_every_new_write_and_makes_none():
    mail, item = asked()
    orphan = stored("m2", "t2") | {"needs_review": True}
    draft = {"id": 2, "type": "new_application", "app_code": None, "gmail_message_id": None, "status": "open",
             "payload": {"source_message_id": "m1"}, "resolved_at": None}
    store = DryRunStore(database(ReadOnlyDB, [mail, orphan], [item, draft]), replay=False, assume_cleaned=False)
    store.fetch_apps()
    new = store.insert_app({"company": "Brine", "role": "AI Engineer"})
    assert new["app_code"] == "NEW-1" and store.update_app("NEW-1", {"location": "Dubai"}, new["updated_at"])["location"] == "Dubai"
    assert [i["id"] for i in store.open_new_applications()] == [2]
    assert store.close_review_item(2, "approved") is True and store.close_review_item(2, "approved") is False
    assert store.open_new_applications() == []
    assert store.close_answer_items("t1", "2026-12-10T00:00:00+00:00") == 1
    assert [e["gmail_message_id"] for e in store.unfinished_emails(10)] == ["m2"]


def test_writing_on_the_thread_closes_what_waited_there_and_nothing_else():
    first, late, elsewhere = asked(), asked("m2", item=2, at="2026-12-11T09:00:00+00:00"), asked("m3", None, item=3)
    db = database(DemoDB, [m for m, _ in (first, late, elsewhere)], [i for _, i in (first, late, elsewhere)])
    store = SupabaseStore(db)
    assert store.close_answer_items("t9", "2026-12-10T00:00:00+00:00") == 0
    assert store.close_answer_items("t1", "2026-12-10T00:00:00+00:00") == 1
    assert [i["status"] for i in db.tables["review_items"]] == ["approved", "open", "open"]
    assert [e["needs_review"] for e in db.tables["emails"]] == [False, True, True]


def test_an_email_is_unfinished_only_while_no_item_of_any_status_names_it():
    mail, item = asked()
    second = stored("m2", "t1") | {"needs_review": True}
    dismissed = {"id": 2, "type": "new_application", "gmail_message_id": None, "status": "dismissed",
                 "payload": {"source_message_id": "m2"}}
    lost = stored("m3", "t1") | {"needs_review": True}
    store = SupabaseStore(database(DemoDB, [mail, second, lost], [item, dismissed]))
    # m2 names several jobs and the item carrying its id (written last) is missing: the run was cut short, so it is
    # done again (what was already asked is recognised and not asked twice)
    assert [e["gmail_message_id"] for e in store.unfinished_emails(10)] == ["m2", "m3"]


# ---- requisition numbers -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("job_ref", [
    "https://www.linkedin.com/jobs/view/4400000001", "Indeed app ID 1k00a000bcde0000", "Naukrigulf job ID 200000000001",
    "careers.umberworks.example/jobs/9100000", "Bayt job 5500000",
])
def test_a_job_boards_posting_id_is_not_a_requisition_number(job_ref):
    """The reference column also holds what a board calls its own posting. An employer's number never equals it, and it
    must not make the employer's mail look like another job."""
    assert requisitions(job_ref) == frozenset()


@pytest.mark.parametrize("job_ref,number", [("Oracle Recruiting req. 48213", "48213"), ("SAP SuccessFactors req. 5400", "5400"), ("H4821", "h4821"),
                                            ("Indeed app ID 1k00a000; Oracle Recruiting req. 48213", "48213")])
def test_an_employers_number_is_taken_out_of_the_reference(job_ref, number):
    assert requisitions(job_ref) == {number}


def numbered(n, job_ref="Oracle Recruiting req. 48213"):
    return {**app(n, "Umber Works", "Data Engineer", applied="2026-11-01", platform="Company Website"), "job_ref": job_ref}


def with_number(company="Umber Works", role="Data Engineer", event="rejected", apps=(), **kw):
    """A mail stating APP-001's requisition number, on a thread nothing tracks."""
    index = build_index([numbered(1), *apps])
    return match_job(index, company, role, "Company Website", event=event, applied_on=date(2026, 12, 9), refs=frozenset({"48213"}),
                     thread="untracked", **kw)


@pytest.mark.parametrize("event", ["rejected", "acknowledged", "interview"])
def test_with_company_and_title_plainly_the_same_too_the_name_rules_decide(event):
    """Ruling 37: nothing to ask, on any thread."""
    found = with_number(event=event)
    assert (found.outcome, found.app_code, found.why) == ("attach", "APP-001", "")


def test_with_company_and_title_the_same_a_late_confirmation_is_a_second_attempt():
    found = with_number(event="applied")
    assert (found.outcome, found.app_code, found.why) == ("duplicate", "APP-001", "")


@pytest.mark.parametrize("company,role", [("Umber", "Data Engineer"), ("Lantern Bay", "Data Engineer"), ("Confidential", "Data Engineer"),
                                          ("Umber Works", "Senior Data Engineer"), ("Umber Works", "Payroll Accountant"), ("Umber Works", None),
                                          (None, "Data Engineer")])
def test_a_number_with_a_company_or_title_that_does_not_plainly_agree_is_asked(company, role):
    found = with_number(company, role)
    assert (found.outcome, found.app_code) == ("duplicate", "APP-001") and found.why


def test_the_number_picks_between_two_rows_with_one_name():
    found = with_number(apps=[numbered(2, job_ref=None)])
    assert (found.outcome, found.app_code) == ("attach", "APP-001")


@pytest.mark.parametrize("event,status", [("rejection", "Rejected"), ("ack", "Waiting for Reply")])
def test_such_a_mail_on_a_new_thread_acts_without_a_question(event, status):
    db = MemDB([amber(threads=("t9",))])
    run_sync(db, [oracle(FULL, ROLE, REF, "m1", event, thread="t2")])
    assert len(db.apps) == 1 and not db.open_reviews and db.emails["m1"]["app_code"] == "APP-001"
    assert db.apps["APP-001"]["status"] == status


@pytest.mark.parametrize("subject", ["Application for Data Engineer REF60482G", "Data Engineer (REF60482G)", "Ref: REF60482G"])
def test_a_reference_ending_in_a_letter_is_read_alike_wherever_it_stands(subject):
    theirs = requisitions("SmartRecruiters ref REF60482G")
    assert theirs == {"60482"}
    assert requisitions(subject=subject) == requisitions(role=subject) == requisitions(job_ref=subject) == theirs


@pytest.mark.parametrize("title", ["Engineer 5000m", "A320F Licensed Engineer", "D365 Consultant", "Graduate Programme 2026"])
def test_a_title_with_digits_and_letters_states_no_reference(title):
    assert requisitions(role=title) == requisitions(subject=title) == frozenset()


# ---- rulings 41 and 42 -----------------------------------------------------------------------------------------------------


def test_two_listed_jobs_of_hidden_employers_are_asked_about_two_applications():
    f = FIX["naukri_summary_15"]
    jobs = f["expected"]["jobs"][1:3]
    f = substitute(f, {k: v for job in jobs for k, v in ((job["company"], "Confidential Company"), (job["role"], "Graduate Analyst"))})
    day = f["received_at"][:10]
    db = MemDB([tracked(n, "Confidential Company", "Graduate Analyst", platform="Naukrigulf", applied=day) for n in (1, 2)])
    run_sync(db, [fixture_msg(f, "m1")])
    asked = [r["payload"].get("similar_app_code") for r in db.open_reviews if r["payload"].get("company") == "Confidential Company"]
    assert sorted(asked) == ["APP-001", "APP-002"], asked


def test_an_item_on_an_application_shows_its_names_when_the_mail_states_none():
    db = MemDB([tracked(1, "Umber Works", "Tidal Data Engineer", threads=["t1"])])
    run_sync(db, [msg("m1", "Priya Nair <priya@umberworks.example>", "Re: a question", "Hi Alex, what is your notice period? Priya", thread="t1")])
    assert [(r["app_code"], r["payload"].get("company"), r["payload"].get("role")) for r in db.open_reviews] == \
        [("APP-001", "Umber Works", "Tidal Data Engineer")]


def test_a_cv_sent_while_the_question_is_open_is_asked_not_added():
    db = MemDB([amber(threads=("t9",), applied="2026-12-07")])
    run_sync(db, [oracle(OTHER_NAME, ROLE, REF, "ack", at="2026-12-08T08:00:00Z"),
                  sent_msg("s1", "jobs@lanternbay.example", f"Application for {ROLE}", at="2026-12-08T14:00:00Z")])
    assert len(db.apps) == 1 and all(r["payload"].get("similar_app_code") == "APP-001" for r in db.open_reviews)


def test_ticking_a_draft_with_another_number_does_not_attach_it_to_the_one_with_the_same_name():
    db = MemDB([tracked(1, "Umber Works", ROLE, job_ref="REQ-48213", applied="2026-12-08")])
    other = {"company": "Umber Works", "role": ROLE, "platform": "LinkedIn", "job_ref": "REQ-99001", "date_applied": "2026-12-09"}
    assert review._already_listed(review.SupabaseReviewStore(db.mine), other) is None


@pytest.mark.parametrize("company,role,said", [("Lantern Bay", "Tidal Data Engineer", True), ("Lantern Bay", "Senior Tidal Data Engineer", False),
                                               ("Umber", "Senior Tidal Data Engineer", True)])
def test_the_preview_takes_another_employers_number_only_with_the_same_title(company, role, said):
    job = JobEvent("rejected", company=company, role=role, job_ref="48213")
    assert repair_preview.about(job, tracked(1, "Umber Works", "Tidal Data Engineer", job_ref="48213")) is said


# ---- ruling 44: while "did you apply to this again?" is open ---------------------------------------------------------------


def applied_again():
    return [tracked(1, "Quill Harbor", ROLE, applied="2026-11-20", threads=("t1",))]


def the_second(mid="again"):
    return confirmed("Quill Harbor", ROLE, mid, day="2026-12-08", at="2026-12-08T08:00:00Z")


def test_an_undated_rejection_is_asked_when_the_question_is_from_an_earlier_sync():
    db = MemDB(applied_again())
    run_sync(db, [the_second()])
    run_sync(db, [oracle("Quill Harbor", ROLE, None, "m", "rejection", at="2026-12-10T12:00:00Z")], now=NOW.replace(day=11))
    assert db.apps["APP-001"]["status"] == "Waiting for Reply" and [r for r in db.open_reviews if r["gmail_message_id"] == "m"]


def test_a_question_raised_by_a_sent_application_holds_news_back_too():
    db = MemDB(applied_again())
    run_sync(db, [sent_msg("s1", "jobs@quillharbor.example", f"Application for {ROLE}", at="2026-12-08T08:00:00Z"),
                  oracle("Quill Harbor", ROLE, None, "m", "rejection", at="2026-12-08T12:00:00Z")])
    assert db.apps["APP-001"]["status"] == "Waiting for Reply" and [r for r in db.open_reviews if r["gmail_message_id"] == "m"]


def test_a_persons_reply_on_the_first_thread_is_asked_while_the_question_is_open():
    db = MemDB(applied_again())
    run_sync(db, [the_second(), msg("m", "Priya Nair <priya@quillharbor.example>", "Re: your application",
                                    "Hi Alex,\n\nUnfortunately we will not be moving forward with your application.\n\nPriya", thread="t1",
                                    at="2026-12-08T12:00:00Z")])
    assert db.apps["APP-001"]["status"] == "Waiting for Reply"
    assert [r["payload"]["suggested_app_code"] for r in db.open_reviews if r["gmail_message_id"] == "m"] == ["APP-001"]


def test_the_preview_proposes_no_status_while_the_question_is_open():
    db = MemDB(applied_again())
    store = DryRunStore(db.mine, replay=True, assume_cleaned=False)
    source = Recording(Mailbox([the_second(), oracle("Quill Harbor", ROLE, None, "m", "rejection", at="2026-12-08T12:00:00Z")]))
    list(sync.run_sync(store, source, own_address="me@example.com", now=NOW))
    said: list[str] = []
    repair_preview.report(store, store.stored_links(), source.opened, out=said.append)
    assert "\nSTATUS CHANGES: 0" in "\n".join(said)


# ---- ruling 44: the number is one application's, the company and title another's --------------------------------------------


def number_and_name(**kw):
    return [tracked(1, "Umber Works", ROLE, job_ref=REF, applied="2026-12-07"), tracked(2, "Quill Harbor", ROLE, applied="2026-12-07", **kw)]


def test_the_question_names_both_the_company_and_title_first():
    found = match_job(build_index(number_and_name()), "Quill Harbor", ROLE, "LinkedIn", event="rejected", refs=frozenset({REF}))
    assert (found.outcome, found.app_code, found.candidates) == ("duplicate", "APP-002", ["APP-002", "APP-001"]) and found.why


def test_a_persons_reply_on_that_thread_with_anothers_number_is_asked():
    db = MemDB(number_and_name(threads=("t2",)))
    text = "Hi Alex,\n\nUnfortunately we will not be moving forward with your application.\n\nPriya"
    run_sync(db, [msg("m", "Priya Nair <priya@quillharbor.example>", f"Re: your application (Req. {REF})", text, thread="t2")])
    assert [a["status"] for a in db.apps.values()] == ["Waiting for Reply"] * 2
    assert [(r["payload"]["suggested_app_code"], r["payload"]["candidates"]) for r in db.open_reviews] == [("APP-002", ["APP-002", "APP-001"])]


def test_a_cv_sent_with_anothers_number_names_both():
    db = MemDB(number_and_name())
    run_sync(db, [sent_msg("s1", "jobs@quillharbor.example", f"Application for {ROLE} (Req. {REF})", at="2026-12-08T09:00:00Z")])
    assert len(db.apps) == 2
    assert [(r["payload"]["similar_app_code"], r["payload"]["candidates"]) for r in db.open_reviews] == [("APP-002", ["APP-002", "APP-001"])]


# ---- ruling 44: a waiting draft is matched again ----------------------------------------------------------------------------


def test_a_waiting_draft_with_another_number_is_not_closed_by_the_same_name():
    db = MemDB()
    run_sync(db, [oracle("Quill Harbor", ROLE, "55102", "r", "rejection", at="2026-12-08T08:00:00Z"),
                  oracle("Quill Harbor", ROLE, REF, "ack", at="2026-12-08T10:00:00Z")])
    assert [a["status"] for a in db.apps.values()] == ["Waiting for Reply"] and [r["gmail_message_id"] for r in db.open_reviews] == ["r"]


def test_a_board_confirmation_under_a_name_the_application_has_already_heard_is_asked():
    db = MemDB([amber(threads=("t1",), applied="2026-12-07")])
    run_sync(db, [oracle(OTHER_NAME, ROLE, REF, "ack", thread="t1", at="2026-12-08T08:00:00Z")])
    assert db.emails["ack"]["app_code"] == "APP-001" and not db.open_reviews
    run_sync(db, [confirmed(OTHER_NAME, ROLE, "li", day="2026-12-10", at="2026-12-10T12:00:00Z")], now=NOW.replace(day=11))
    assert len(db.apps) == 1 and asked_about(db, "APP-001", "li")


def test_a_receipt_of_the_day_you_applied_again_joins_that_question():
    db = MemDB(applied_again())
    run_sync(db, [the_second(), oracle("Quill Harbor", ROLE, None, "ack", at="2026-12-08T09:00:00Z")])
    assert len(db.apps) == 1 and len(db.open_reviews) == 1
    assert {db.open_reviews[0]["gmail_message_id"], *(r["id"] for r in db.open_reviews[0]["payload"]["related"])} == {"again", "ack"}
    assert db.open_reviews[0]["payload"]["again"]
