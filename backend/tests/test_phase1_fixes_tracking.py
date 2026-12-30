"""Phase 1, second round, what the mail DOES: one job under two names (ruling 28), nothing created twice (29), the order of the repair (30),
one open item per job (31), what clears "not delivered" (35), and what attacking the sync turned up. Everything here is invented.

Ruling 29 is also asserted after every sync of every phase 1 test: see `created_twice` in phase1_support."""
import copy
from datetime import date

import pytest
from phase1_support import (
    FIX, ME, NOW, Killed, Mailbox, MemDB, created_twice, draft_of, fixture_msg, items_for, msg, run_sync, sent_msg, stated, substitute, tracked, unchanged,
)
from test_dry_run import preview, section

from app import review, sync
from app.followups import mail_facts
from app.matcher import DIFFERENT, SAME, UNCLEAR, compare_company

FULL, SHORT, ROLE, REF = "Amber QRT Holdings Group", "AQRT", "Tidal Data Engineer", "48213"
# (company as tracked, the same employer as an e-mail signs it)
SHORTENED = [("Amber QRT Group", "AQRT"), ("Crescent Vale OMT Bank", "CVOMT"), ("Harbour Lumen", "HLumen"), ("North Pier XKD Energy", "NPXKD")]
OTHER_NAME = "Lantern Bay"  # nothing in common with FULL


def oracle(company, role, ref, mid, event="ack", **kw):
    """A hiring system's mail that states company, role and requisition number."""
    f = substitute(FIX["oracle_ack"], {"Cedar Coast Bank": company, "Junior Data Scientist": role, "7316": ref or "7316"})
    if ref is None:
        f = substitute(f, {" - 7316": ""})
    if event == "rejection":
        f["text"] = f["text"].split(" As part of")[0] + "\n\nWe will not be moving forward with your application."
    elif event == "ack":
        f["text"] = f["text"].split(" As part of")[0]
    return fixture_msg(f, mid, **kw)


def card(name, company, role, day=None):
    """A LinkedIn mail about this job."""
    f = stated(FIX[name], day) if day else FIX[name]
    job = f["expected"]["jobs"][0]
    return substitute(f, {job["company"]: company, job["role"]: role})


def confirmed(company, role, mid, day="2026-12-09", **kw):
    return fixture_msg(card("li_sent_1", company, role, day), mid, **kw)


def rejected(company, role, mid, **kw):
    return fixture_msg(card("li_update_6", company, role), mid, **kw)


def asked_about(db, code, mid=None):
    """The open possible-duplicate questions that point at `code`."""
    return [r for r in db.open_reviews if r["payload"].get("group") == "duplicate" and r["payload"].get("similar_app_code") == code
            and (mid is None or r in items_for(db, mid))]


# ---- ruling 28: one employer, two spellings -------------------------------------------------------------------------------


@pytest.mark.parametrize("full,short", [*SHORTENED, (FULL, SHORT)])
def test_an_abbreviation_of_initials_and_whole_words_is_unclear(full, short):
    assert compare_company(full, short) == compare_company(short, full) == UNCLEAR


@pytest.mark.parametrize("a,b", [("Amber QRT Group", "BQRT"), ("Amber QRT Group", "AQRS"), ("Crescent Vale OMT Bank", "CVOTM"), ("Palm Circuit", "Dune Metrics"),
                                 ("Harbour Lumen", "Lumenaria"), ("North Pier XKD Energy", "SPXKD")])
def test_other_short_names_are_still_another_company(a, b):
    assert compare_company(a, b) == compare_company(b, a) == DIFFERENT


WHERE_THE_NUMBER_IS = {"reference": {"job_ref": REF}, "reference with words": {"job_ref": f"Oracle Recruiting req. {REF}"}, "role": {}}


def amber(where="reference", threads=("t1",), role=ROLE, **kw):
    return tracked(1, FULL, f"{role} - {REF}" if where == "role" else role, threads=threads, platform="Company Website", **WHERE_THE_NUMBER_IS[where], **kw)


@pytest.mark.parametrize("event", ["ack", "rejection"])
@pytest.mark.parametrize("where", WHERE_THE_NUMBER_IS)
@pytest.mark.parametrize("company", [SHORT, OTHER_NAME])
def test_same_number_same_role_on_its_thread_is_attached_whatever_the_company_is_called(company, where, event):
    before = [amber(where)]
    db = MemDB(before)
    run_sync(db, [oracle(company, ROLE, REF, "m1", event, thread="t1")])
    assert len(db.apps) == 1 and db.emails["m1"]["app_code"] == "APP-001"
    assert db.apps["APP-001"]["status"] == ("Rejected" if event == "rejection" else "Waiting for Reply")
    assert not db.open_reviews and db.apps["APP-001"]["company"] == FULL


@pytest.mark.parametrize("full,short", SHORTENED)
def test_same_number_same_role_on_its_thread_for_every_kind_of_abbreviation(full, short):
    db = MemDB([{**amber(), "company": full}])
    run_sync(db, [oracle(short, ROLE, REF, "m1", thread="t1")])
    assert len(db.apps) == 1 and db.emails["m1"]["app_code"] == "APP-001" and not db.open_reviews


TWO_OF_THREE = {  # (the application's thread, its number, the mail's number)
    "number and role, another thread": ((), REF, REF),
    "thread and role, no number in the mail": (("t1",), REF, None),
    "thread and role, no number on the application": (("t1",), None, REF),
}


NUMBER_AND_ROLE, *THREAD_AND_ROLE = TWO_OF_THREE


@pytest.mark.parametrize("event", ["ack", "rejection"])
@pytest.mark.parametrize("company,two", [(SHORT, NUMBER_AND_ROLE), *((OTHER_NAME, two) for two in TWO_OF_THREE)])
def test_two_of_the_three_are_asked_and_nothing_is_created(company, two, event):
    threads, ours, theirs = TWO_OF_THREE[two]
    before = [{**amber(threads=threads), "job_ref": ours}]
    db = MemDB(before)
    run_sync(db, [oracle(company, ROLE, theirs, "m1", event, thread="t1")])
    assert unchanged(db, before) and len(db.open_reviews) == 1
    assert asked_about(db, "APP-001", "m1"), [r["payload"] for r in db.open_reviews]


@pytest.mark.parametrize("event", ["ack", "rejection"])
@pytest.mark.parametrize("two", THREAD_AND_ROLE)
def test_a_short_name_on_the_tracked_thread_with_the_same_role_is_attached(two, event):
    _, ours, theirs = TWO_OF_THREE[two]
    db = MemDB([{**amber(), "job_ref": ours}])
    run_sync(db, [oracle(SHORT, ROLE, theirs, "m1", event, thread="t1")])
    assert len(db.apps) == 1 and db.emails["m1"]["app_code"] == "APP-001" and not db.open_reviews
    assert db.apps["APP-001"]["status"] == ("Rejected" if event == "rejection" else "Waiting for Reply")


@pytest.mark.parametrize("thread", ["t1", "t2"], ids=["tracked thread", "another thread"])
@pytest.mark.parametrize("company", [FULL, OTHER_NAME])
def test_the_same_number_alone_is_asked_whatever_company_and_role_say(company, thread):
    before = [amber()]
    db = MemDB(before)
    run_sync(db, [oracle(company, "Payroll Accountant", REF, "m1", thread=thread)])
    assert unchanged(db, before) and asked_about(db, "APP-001", "m1"), [r["payload"] for r in db.open_reviews]


def test_a_linkedin_thread_is_no_evidence_the_same_title_at_another_company_is_created():
    """LinkedIn puts mail about several employers in one thread."""
    before = [tracked(1, "Umber Works", "Data Engineer", threads=["t1"], applied="2026-12-08")]
    db = MemDB(before)
    run_sync(db, [confirmed("Quill Harbor", "Data Engineer", "m1", thread="t1")])
    assert db.apps["APP-001"] == before[0] and not db.open_reviews
    assert [(a["company"], a["role"]) for a in db.apps.values()][1:] == [("Quill Harbor", "Data Engineer")]


@pytest.mark.parametrize("company", [FULL, SHORT])
@pytest.mark.parametrize("event", ["ack", "rejection"])
def test_two_different_numbers_are_two_jobs(event, company):
    before = [amber("role", threads=("t9",))]
    db = MemDB(before)
    run_sync(db, [oracle(company, ROLE, "77120", "m1", event, thread="t2")])
    assert db.emails["m1"]["app_code"] != "APP-001" and db.apps["APP-001"] == before[0]
    assert len(db.apps) == 2 or db.open_reviews, "the mail about the other job was lost"


def test_a_thread_alone_with_another_role_means_nothing():
    before = [amber()]
    db = MemDB(before)
    run_sync(db, [oracle(OTHER_NAME, "Payroll Accountant", "77120", "m1", thread="t1")])
    assert db.apps["APP-001"] == before[0] and db.emails["m1"]["app_code"] != "APP-001"


NOT_A_REQUISITION = {"phone": f"Recruiter: +971 4 {REF}", "salary": f"Asked for {REF} a year", "plain": REF}


@pytest.mark.parametrize("notes", NOT_A_REQUISITION.values(), ids=NOT_A_REQUISITION)
def test_the_same_digits_in_the_notes_are_not_a_requisition_number(notes):
    before = [tracked(1, FULL, ROLE, notes=notes, platform="Company Website")]
    db = MemDB(before)
    run_sync(db, [oracle(OTHER_NAME, ROLE, REF, "m1", thread="t2"), sent_msg("s1", "jobs@umberworks.example", f"Application for Payroll Accountant ({REF}9)")])
    assert db.apps["APP-001"] == before[0] and len(db.apps) == 3 and not db.open_reviews


@pytest.mark.parametrize("notes", NOT_A_REQUISITION.values(), ids=NOT_A_REQUISITION)
def test_digits_in_the_notes_are_not_the_third_piece_of_evidence(notes):
    """Its thread and its role are two of the three: another company's name is asked about, not attached."""
    before = [amber(notes=notes)]
    before[0]["job_ref"] = None
    db = MemDB(before)
    run_sync(db, [oracle(OTHER_NAME, ROLE, REF, "m1", thread="t1")])
    assert unchanged(db, before) and asked_about(db, "APP-001", "m1")


CV_TO = {"abbreviated domain": "jobs@aqrt.example", "another name": "jobs@lanternbay.example"}


@pytest.mark.parametrize("to", CV_TO.values(), ids=CV_TO)
def test_a_cv_sent_for_a_tracked_number_is_asked_not_added(to):
    before = [amber(threads=())]
    db = MemDB(before)
    run_sync(db, [sent_msg("s1", to, f"Application for {ROLE} ({REF})")])
    assert len(db.apps) == 1 and asked_about(db, "APP-001", "s1")


def test_a_cv_sent_on_the_tracked_thread_is_attached():
    db = MemDB([amber()])
    run_sync(db, [sent_msg("s1", CV_TO["abbreviated domain"], f"Application for {ROLE} ({REF})", thread="t1")])
    assert len(db.apps) == 1 and db.emails["s1"]["app_code"] == "APP-001" and not db.open_reviews


def test_a_cv_sent_for_another_number_at_the_same_employer_is_not_the_tracked_job():
    before = [amber(threads=())]
    db = MemDB(before)
    run_sync(db, [sent_msg("s1", "jobs@amberqrt.example", f"Application for {ROLE} (77120)")])
    assert db.emails["s1"]["app_code"] != "APP-001" and (len(db.apps) == 2 or db.open_reviews)


@pytest.mark.parametrize("company", [SHORT, OTHER_NAME])
def test_the_repair_leaves_a_job_under_another_name_where_it_is(company):
    text, _, _ = preview([amber()], [oracle(company, ROLE, REF, "m1", thread="t1")])
    assert section(text, "APPLICATIONS TO CREATE").strip() == "0"
    assert section(text, "LINKS TO MOVE OR REMOVE").strip() == "0"


@pytest.mark.parametrize("company", [SHORT, OTHER_NAME])
def test_the_repair_asks_about_the_same_number_and_role_on_another_thread(company):
    text, _, _ = preview([amber(threads=())], [oracle(company, ROLE, REF, "m1", thread="t1")])
    assert section(text, "APPLICATIONS TO CREATE").strip() == "0"
    assert "[duplicate]" in text and "APP-001" in section(text, "FOR YOU TO DECIDE")


@pytest.mark.parametrize("two", THREAD_AND_ROLE)
def test_the_repair_has_nothing_to_say_about_a_short_name_on_the_tracked_thread(two):
    _, ours, theirs = TWO_OF_THREE[two]
    text, _, _ = preview([{**amber(), "job_ref": ours}], [oracle(SHORT, ROLE, theirs, "m1", thread="t1")])
    for part in ("COMPANY / ROLE TO CORRECT", "APPLICATIONS TO CREATE", "LINKS TO MOVE OR REMOVE"):
        assert section(text, part).strip() == "0", part
    assert section(text, "FOR YOU TO DECIDE").strip().startswith("0")


@pytest.mark.parametrize("two", THREAD_AND_ROLE)
def test_the_repair_corrects_or_asks_about_another_company_on_the_tracked_thread(two):
    """A confirmation linked to the application that names another company is a correction (ruling 30) or a question, never a new application."""
    _, ours, theirs = TWO_OF_THREE[two]
    text, _, _ = preview([{**amber(), "job_ref": ours}], [oracle(OTHER_NAME, ROLE, theirs, "m1", thread="t1")])
    assert section(text, "APPLICATIONS TO CREATE").strip() == "0"
    assert f"company -> {OTHER_NAME}" in section(text, "COMPANY / ROLE TO CORRECT") or "APP-001" in section(text, "FOR YOU TO DECIDE")


def test_the_repair_keeps_two_numbers_apart():
    text, store, _ = preview([amber("role", threads=())], [oracle(FULL, ROLE, "77120", "m1", thread="t2")])
    assert not section(text, "FOR YOU TO DECIDE").strip().startswith("0") or len(store.would_insert) == 1


# ---- ruling 29: the same number twice in one run ---------------------------------------------------------------------------


def test_two_mails_in_one_run_about_one_number_create_one_application():
    db = MemDB()
    run_sync(db, [oracle(FULL, ROLE, REF, "m1", at="2026-12-08T09:00:00Z"), oracle(SHORT, ROLE, REF, "m2", at="2026-12-08T10:00:00Z")])
    assert len(db.apps) == 1


def test_the_sent_cv_and_the_acknowledgement_create_one_application():
    db = MemDB()
    run_sync(db, [sent_msg("s1", "jobs@amberqrt.example", f"Application for {ROLE} ({REF})", at="2026-12-08T09:00:00+00:00"),
                  oracle(SHORT, ROLE, REF, "m1", at="2026-12-08T10:00:00Z")])
    assert len(db.apps) == 1


def test_the_check_itself_sees_a_copy():
    db = MemDB([tracked(1, "Umber Works", "Data Engineer"), tracked(2, "Umber Works LLC", "Data Engineer"), tracked(3, FULL, ROLE, job_ref=REF),
                tracked(4, OTHER_NAME, f"Engineer - {REF}"), tracked(5, "Umber Works", "Payroll Accountant")])
    assert len(created_twice(db, ["APP-001", "APP-003"])) == 2 and not created_twice(db, db.apps)


# ---- ruling 30: corrections come first ----------------------------------------------------------------------------------------


def wrong_company(**kw):
    return tracked(1, "Marlin Peak", "Tidal Data Engineer", applied="2026-12-09", threads=["t-m"], **kw)


def test_a_corrected_company_is_not_also_a_new_application():
    text, store, _ = preview([wrong_company()], [confirmed("Umber Works", "Tidal Data Engineer", "m", thread="t-m")])
    assert "company -> Umber Works" in section(text, "COMPANY / ROLE TO CORRECT")
    assert section(text, "APPLICATIONS TO CREATE").strip() == "0" and not store.would_insert


def test_a_corrected_role_is_not_also_a_new_application():
    apps = [tracked(1, "Umber Works", "Payroll Accountant", applied="2026-12-09", threads=["t-m"])]
    text, store, _ = preview(apps, [confirmed("Umber Works", "Tidal Data Engineer", "m", thread="t-m")])
    assert "role -> Tidal Data Engineer" in section(text, "COMPANY / ROLE TO CORRECT")
    assert section(text, "APPLICATIONS TO CREATE").strip() == "0" and not store.would_insert


def test_later_mail_is_judged_against_the_corrected_company():
    text, _, _ = preview([wrong_company()], [confirmed("Umber Works", "Tidal Data Engineer", "m", thread="t-m"),
                                             rejected("Umber Works", "Tidal Data Engineer", "no", at="2026-12-09T15:00:00Z")])
    assert section(text, "APPLICATIONS TO CREATE").strip() == "0"
    assert section(text, "FOR YOU TO DECIDE").strip().startswith("0")
    assert "APP-001" in section(text, "STATUS CHANGES") and "-> Rejected" in section(text, "STATUS CHANGES")


def test_another_job_at_the_corrected_company_is_still_created():
    text, _, _ = preview([wrong_company()], [confirmed("Umber Works", "Tidal Data Engineer", "m", thread="t-m"), confirmed("Umber Works", "Payroll Accountant", "n")])
    created = section(text, "APPLICATIONS TO CREATE")
    assert created.strip().startswith("1") and "Payroll Accountant" in created and "Tidal" not in created


def test_the_preview_with_corrections_still_writes_nothing():
    _, _, db = preview([wrong_company()], [confirmed("Umber Works", "Tidal Data Engineer", "m", thread="t-m")])
    assert db.writes == 0 and db.apps["APP-001"]["company"] == "Marlin Peak"


def test_nothing_in_the_preview_is_listed_as_new_and_as_existing():
    """Ruling 29 on the preview's own result, corrections applied."""
    apps = [wrong_company(), tracked(2, FULL, ROLE, threads=["t1"], job_ref=REF), tracked(3, "Quill Harbor", "Product Analyst")]
    text, store, _ = preview(apps, [confirmed("Umber Works", "Tidal Data Engineer", "m", thread="t-m"), oracle(SHORT, ROLE, REF, "a", thread="t1"),
                                    confirmed("Saffron Grid", "Payroll Accountant", "n")])
    assert [a["company"] for a in store.would_insert] == ["Saffron Grid"]
    after = MemDB([{**wrong_company(), "company": "Umber Works"}, *apps[1:], *({**a, "app_code": f"APP-{n:03d}"} for n, a in enumerate(store.would_insert, 90))])
    assert not created_twice(after, [a["app_code"] for a in apps])


# ---- ruling 31: one open item per job --------------------------------------------------------------------------------------------

BANK, BANK_SHORT, JOB = "Crescent Vale OMT Bank", "CVOMT", "Junior Risk Modeller"


def hirevue(name, company, mid, at, *, role=JOB, until=None, thread=None):
    f = substitute(FIX[name], {"Cedar Coast Bank": company, "Junior Data Scientist": role})
    if name == "hirevue_reminder":
        f["text"] = f["text"].replace("expired on .", f"expired on {until}.")
    return fixture_msg(f, mid, at=at, thread=thread)


def one_job(role=JOB, tag="", short=BANK_SHORT):
    """An acknowledgement, an invitation (three days) and three reminders, under two spellings of the employer."""
    return [
        oracle(BANK, role, "91" + str(300 + len(role)), f"{tag}ack", at="2026-12-07T08:00:00Z"),
        hirevue("hirevue_invite", short, f"{tag}inv", "2026-12-07T09:00:00Z", role=role),
        hirevue("hirevue_reminder", BANK, f"{tag}r1", "2026-12-08T09:00:00Z", role=role, until="11 December 2026"),
        hirevue("hirevue_reminder", short, f"{tag}r2", "2026-12-08T15:00:00Z", role=role, until="12 December 2026"),
        hirevue("hirevue_reminder", BANK, f"{tag}r3", "2026-12-09T09:00:00Z", role=role, until="14 December 2026"),
    ]


NEEDS_YOU = ["inv", "r1", "r2", "r3"]
START = {"nothing tracked": [], "tracked": [tracked(1, BANK, JOB, applied="2026-12-07", platform="Company Website")]}
from_each_start = pytest.mark.parametrize("start", START)


def soon_after(mail):
    """The moment of a sync that has just seen this mail. The next sync only looks six hours further back than that."""
    return mail[0].received_at.replace(minute=30)


def related_ids(item):
    return [x["id"] for x in item["payload"].get("related") or []]


def about_the_job(db):
    return [(r["type"], r["payload"].get("company"), r["payload"].get("subject")) for r in db.open_reviews]


def check_one_item(db, ids=NEEDS_YOU, deadline="2026-12-14"):
    assert len(db.open_reviews) == 1, about_the_job(db)
    item = db.open_reviews[0]
    assert item["payload"]["group"] == "answer" and item["payload"]["deadline"] == deadline, item["payload"]
    listed = related_ids(item)
    assert len(listed) == len(set(listed)), "a mail is listed twice"
    assert set(ids) <= {*listed, item["gmail_message_id"]}, listed
    assert all(x.get("date") and x.get("subject") for x in item["payload"]["related"])
    assert len(db.apps) <= 1 and compare_company((item["payload"].get("draft") or item["payload"]).get("company"), BANK) != DIFFERENT


@from_each_start
def test_an_invitation_and_its_reminders_are_one_open_item_with_the_newest_deadline(start):
    db = MemDB(START[start])
    run_sync(db, one_job())
    check_one_item(db)


@from_each_start
def test_the_same_mails_over_several_syncs_are_one_item(start):
    db = MemDB(START[start])
    box = one_job()
    for n in range(1, len(box) + 1):
        run_sync(db, box[:n], now=soon_after(box[n - 1]))
    check_one_item(db)
    before = db.snapshot()
    run_sync(db, box)
    assert db.snapshot() == before, "a second sync changed something"


@from_each_start
def test_one_item_also_when_the_reminders_are_read_before_the_invitation(start):
    """The invitation arrives late: with the first reminder already asked about."""
    db = MemDB(START[start])
    box = one_job()
    box[1] = hirevue("hirevue_invite", BANK_SHORT, "inv", "2026-12-08T14:00:00Z")
    run_sync(db, [box[0], box[2]], now=soon_after(box[2]))
    run_sync(db, box)
    check_one_item(db)
    assert len(db.open_reviews) == 1 and db.open_reviews[0]["payload"]["deadline"] == "2026-12-14", about_the_job(db)


@from_each_start
def test_one_item_when_the_run_is_cut_short_anywhere(start):
    clean = MemDB(START[start])
    run_sync(clean, one_job())
    check_one_item(clean)
    for n in range(clean.writes):
        db = MemDB(START[start])
        db.kill_after = n
        with pytest.raises(Killed):
            list(sync.run_sync(sync.SupabaseStore(db.mine), Mailbox(one_job()), own_address="me@example.com", now=NOW))
        db.kill_after = None
        run_sync(db, one_job())
        check_one_item(db)


@from_each_start
def test_two_jobs_at_one_employer_are_two_items(start):
    db = MemDB(START[start])
    run_sync(db, one_job() + one_job("Branch Operations Trainee", "x"))
    assert len(db.open_reviews) == 2, about_the_job(db)
    for item in db.open_reviews:
        about = {*related_ids(item), item["gmail_message_id"]}
        assert not any(i.startswith("x") for i in about) or all(i.startswith("x") for i in about), "two jobs share an item"


def test_two_employers_with_one_job_title_are_two_items():
    db = MemDB()
    run_sync(db, one_job()[1:] + [hirevue("hirevue_invite", "Umber Works", "u", "2026-12-08T09:00:00Z")])
    assert len(db.open_reviews) == 2, about_the_job(db)


HIREVUE_ADDRESS = "noreply@mail.hirevue-app.eu"  # one address for every employer that uses it
OWN_ADDRESS = "assessments@umberworks.example"


def nameless(mid, at, sender, thread=None):
    """An invitation to a recorded interview that states the role and names no employer."""
    return msg(mid, sender, "Your recorded interview", f"Hello Alex,\n\nYou are invited to complete a video interview for the {JOB} position.\n\n"
               "Please complete the video interview within 3 days.", at=at, thread=thread)


def test_two_nameless_employers_behind_one_shared_mailer_are_two_items():
    db = MemDB()
    run_sync(db, [nameless("a", "2026-12-08T09:00:00Z", HIREVUE_ADDRESS), nameless("b", "2026-12-09T09:00:00Z", HIREVUE_ADDRESS)])
    assert len(db.open_reviews) == 2 and items_for(db, "a") and items_for(db, "b"), about_the_job(db)


@pytest.mark.parametrize("sender,threads", [(HIREVUE_ADDRESS, ("t", "t")), (OWN_ADDRESS, ("t", "u"))], ids=["shared mailer, same thread", "an employer's own address"])
def test_nameless_mail_is_joined_by_its_thread_or_by_an_address_of_one_employer(sender, threads):
    db = MemDB()
    run_sync(db, [nameless("a", "2026-12-08T09:00:00Z", sender, threads[0]), nameless("b", "2026-12-09T09:00:00Z", sender, threads[1])])
    assert len(db.open_reviews) == 1 and {*related_ids(db.open_reviews[0]), db.open_reviews[0]["gmail_message_id"]} == {"a", "b"}, about_the_job(db)


HIDDEN_NAMES = [("Confidential Company", "Confidential Company"), ("Confidential", "Undisclosed Employer")]
hidden_names = pytest.mark.parametrize("names", HIDDEN_NAMES, ids=["same words", "other words"])


def hidden_employers(names, roles=(JOB, JOB), threads=(None, None)):
    return [hirevue("hirevue_invite", names[0], "a", "2026-12-08T09:00:00Z", role=roles[0], thread=threads[0]),
            hirevue("hirevue_invite", names[1], "b", "2026-12-09T09:00:00Z", role=roles[1], thread=threads[1])]


@hidden_names
def test_two_hidden_employers_with_one_job_title_are_two_items(names):
    db = MemDB()
    run_sync(db, hidden_employers(names))
    assert len(db.open_reviews) == 2 and items_for(db, "a") and items_for(db, "b"), about_the_job(db)


@hidden_names
def test_two_hidden_employers_with_two_requisition_numbers_are_two_items(names):
    db = MemDB()
    run_sync(db, hidden_employers(names, roles=(f"{JOB} (Req. {REF})", f"{JOB} (Req. 77120)")))
    assert len(db.open_reviews) == 2, about_the_job(db)


@hidden_names
@pytest.mark.parametrize("by", ["requisition number", "thread"])
def test_a_hidden_employer_is_the_same_by_requisition_number_or_thread(by, names):
    db = MemDB()
    same_number = by == "requisition number"
    run_sync(db, hidden_employers(names, **({"roles": (f"{JOB} (Req. {REF})",) * 2} if same_number else {"threads": ("t", "t")})))
    assert len(db.open_reviews) == 1 and db.open_reviews[0]["payload"]["deadline"] == "2026-12-12", about_the_job(db)


@pytest.mark.parametrize("how", ["create", "attach", "dismiss"])
def test_resolving_the_item_covers_every_related_mail(how):
    db = MemDB([tracked(1, "Umber Works", "Payroll Accountant", applied="2026-12-07")])  # the first sync starts on that day
    run_sync(db, one_job()[1:])  # no acknowledgement: the job is not tracked
    check_one_item(db)
    item, store = db.open_reviews[0], review.SupabaseReviewStore(db.mine)
    if how == "create":
        done = review.resolve(store, item["id"], "approve", application=review.application_from_draft(item, date(2026, 12, 10)))
    elif how == "attach":
        done = review.resolve(store, item["id"], "reassign", app_code="APP-001")
    else:
        done = review.resolve(store, item["id"], "dismiss")
    assert not db.open_reviews
    assert {db.emails[i]["app_code"] for i in NEEDS_YOU} == {done["app_code"]}
    assert not [i for i in NEEDS_YOU if db.emails[i]["needs_review"]]
    before = db.snapshot()
    run_sync(db, one_job()[1:])
    assert db.snapshot() == before, "resolved mail came back"


@from_each_start
def test_what_was_dismissed_does_not_return(start):
    db = MemDB(START[start])
    run_sync(db, one_job())
    check_one_item(db)
    review.resolve(review.SupabaseReviewStore(db.mine), db.open_reviews[0]["id"], "dismiss")
    for _ in range(2):
        run_sync(db, one_job())
        assert not db.open_reviews


def test_a_new_reminder_after_the_item_was_dismissed_asks_again():
    db = MemDB(START["tracked"])
    run_sync(db, one_job()[:3], now=soon_after(one_job()[2]))
    assert len(db.open_reviews) == 1, about_the_job(db)
    review.resolve(review.SupabaseReviewStore(db.mine), db.open_reviews[0]["id"], "dismiss")
    run_sync(db, one_job()[:4])
    assert len(db.open_reviews) == 1 and "inv" not in related_ids(db.open_reviews[0])


def test_a_possible_duplicate_and_an_invitation_about_one_job_are_one_item():
    db = MemDB([tracked(1, BANK, JOB, applied="2026-11-02")])
    run_sync(db, [confirmed(BANK, JOB, "again", day="2026-12-07", at="2026-12-07T08:00:00Z"), hirevue("hirevue_invite", BANK, "inv", "2026-12-07T09:00:00Z")])
    assert len(db.open_reviews) == 1 and db.open_reviews[0]["payload"]["group"] == "answer", about_the_job(db)


# ---- ruling 35: what clears "not delivered" -----------------------------------------------------------------------------------------


def row(mid, thread, at, *, out=False, bounce=False, delay=False, code="APP-001", subject="Application for Data Engineer"):
    daemon = "Mail Delivery Subsystem <mailer-daemon@googlemail.com>"
    return {"gmail_message_id": mid, "gmail_thread_id": thread, "app_code": code, "direction": "out" if out else "in", "received_at": f"2026-12-{at}:00+00:00",
            "from_address": ME if out else daemon if bounce or delay else "Priya <hr@umberworks.example>",
            "subject": "Delivery Status Notification (Failure)" if bounce else "Delivery Status Notification (Delay)" if delay else subject}


FIRST = [row("s1", "t1", "01T06:00", out=True), row("b1", "t1", "01T06:01", bounce=True)]
STILL_LOST = {
    "nothing after it": [],
    "an earlier send elsewhere": [row("s0", "t0", "01T05:00", out=True)],
    "the later send bounced too": [row("s2", "t2", "02T06:00", out=True), row("b2", "t2", "02T06:01", bounce=True)],
    "two later sends, both bounced": [row("s2", "t2", "02T06:00", out=True), row("b2", "t2", "02T06:01", bounce=True),
                                                              row("s3", "t3", "03T06:00", out=True), row("b3", "t3", "03T06:05", bounce=True)],
    "a later send for another application": [row("s2", "t2", "02T06:00", out=True, code="APP-002")],
    "forwarded to a friend": [row("s2", "t2", "02T06:00", out=True, subject="Fwd: Application for Data Engineer")],
}
ARRIVED = {
    "sent again on another thread": [row("s2", "t2", "02T06:00", out=True)],
    "sent again on the same thread": [row("s2", "t1", "02T06:00", out=True)],
    "the second bounced, the third did not": [row("s2", "t2", "02T06:00", out=True), row("b2", "t2", "02T06:01", bounce=True), row("s3", "t3", "03T06:00", out=True)],
    "only delayed": [row("s2", "t2", "02T06:00", out=True), row("d2", "t2", "02T09:00", delay=True)],
    "they wrote back": [row("in", "t5", "02T06:00")],
}


@pytest.mark.parametrize("linked", [True, False], ids=["linked mail", "tracked thread"])
@pytest.mark.parametrize("later,undelivered", [*((v, True) for v in STILL_LOST.values()), *((v, False) for v in ARRIVED.values())], ids=[*STILL_LOST, *ARRIVED])
def test_what_clears_not_delivered(later, undelivered, linked):
    rows = [r if linked or r["app_code"] == "APP-002" else {**r, "app_code": None} for r in FIRST + later]
    threads = sorted({r["gmail_thread_id"] for r in rows if r["app_code"] != "APP-002"})
    apps = [tracked(1, "Umber Works", "Data Engineer", threads=["t1"] if linked else threads), tracked(2, "Umber Works", "Payroll Accountant")]
    assert mail_facts(apps, rows)["APP-001"]["undelivered"] is undelivered


@pytest.mark.parametrize("again", [True, False], ids=["sent again", "not sent again"])
def test_sending_it_again_to_the_right_address_clears_it_end_to_end(again):
    db = MemDB([tracked(1, "Umber Works", "Data Engineer", platform="Direct Email", applied="2026-12-01", threads=["t1"], contact="hr@umberworks.example")])
    box = [sent_msg("s1", "hr@umberworks.example", "Application for Data Engineer", thread="t1", at="2026-12-01T06:00:00+00:00"),
           msg("b1", FIX["bounce"]["sender"], FIX["bounce"]["subject"], FIX["bounce"]["text"], thread="t1", at="2026-12-01T06:01:00+00:00")]
    if again:
        box.append(sent_msg("s2", "jobs@umberworks.example", "Application for Data Engineer", thread="t2", at="2026-12-02T06:00:00+00:00"))
    run_sync(db, box)
    assert mail_facts(list(db.apps.values()), list(db.emails.values()))["APP-001"]["undelivered"] is not again


# ---- attack: which application a rejection is about -----------------------------------------------------------------------------------


def test_a_rejection_for_a_title_that_is_not_clearly_the_threads_is_asked():
    """Ruling 26: "unclear" goes to you, a shared thread does not decide it."""
    before = [tracked(1, "Umber Works", "Senior Data Engineer", threads=["t1"], applied="2026-11-20")]
    db = MemDB(before)
    run_sync(db, [rejected("Umber Works", "Data Engineer", "m1", thread="t1")])
    assert db.apps["APP-001"]["status"] == "Waiting for Reply" and db.open_reviews


def test_a_rejection_goes_to_the_exact_title_not_to_a_similar_one_on_the_thread():
    db = MemDB([tracked(1, "Umber Works", "Senior Data Engineer", threads=["t1"], applied="2026-11-20"),
                tracked(2, "Umber Works", "Data Engineer", threads=["t2"], applied="2026-11-20")])
    run_sync(db, [rejected("Umber Works", "Data Engineer", "m1", thread="t1")])
    assert db.apps["APP-001"]["status"] == "Waiting for Reply", "the wrong application was rejected"


def test_a_rejection_that_says_when_you_applied_never_closes_the_earlier_attempt():
    """The second attempt still waits in review; the mail says "Applied on Dec 9"."""
    db = MemDB([tracked(1, "Umber Works", "Data Engineer", applied="2026-11-12")])
    run_sync(db, [confirmed("Umber Works", "Data Engineer", "m0", day="2026-12-09", at="2026-12-09T09:00:00Z"),
                  rejected("Umber Works", "Data Engineer", "m1", at="2026-12-09T15:00:00Z")])
    assert db.apps["APP-001"]["status"] == "Waiting for Reply"


@pytest.mark.parametrize("runs", [1, 2])
def test_a_rejection_read_before_its_confirmation_is_not_lost(runs):
    """The rejection waits as a draft; the confirmation then adds the application and closes that draft: the news must go with it."""
    box = [rejected("Umber Works", "Data Engineer", "m1", at="2026-12-09T12:00:00Z"), confirmed("Umber Works", "Data Engineer", "m2", at="2026-12-09T13:00:00Z")]
    db = MemDB()
    if runs == 2:
        run_sync(db, box[:1], now=soon_after(box[0]))
    run_sync(db, box)
    assert len(db.apps) == 1
    assert db.apps["APP-001"]["status"] == "Rejected" or items_for(db, "m1")


def test_an_acknowledgement_after_a_rejection_is_not_filed_silently_on_the_old_application():
    db = MemDB([tracked(1, "Dune Metrics", "Data Engineer", applied="2026-11-12", status="Rejected")])
    run_sync(db, [fixture_msg(FIX["workable_ack"], "m1")])
    assert len(db.apps) == 2 or db.open_reviews, "a new attempt was lost"


# ---- attack: added twice, or not at all ---------------------------------------------------------------------------------------------------


def test_creating_every_draft_of_one_unconfirmed_job_adds_it_once():
    db = MemDB()
    run_sync(db, [confirmed("Umber Works", "Data Engineer", "m1", auth="fail"), confirmed("Umber Works", "Data Engineer", "m2", auth="fail", at="2026-12-09T11:00:00Z")])
    review.bulk(review.SupabaseReviewStore(db.mine), [r["id"] for r in db.open_reviews], "create", today=date(2026, 12, 10))
    assert len(db.apps) == 1 and not created_twice(db, [])


def test_two_jobs_with_one_title_at_hidden_employers_in_one_summary_are_not_one():
    f = FIX["naukri_summary_15"]
    a, b = f["expected"]["jobs"][1], f["expected"]["jobs"][2]
    f = substitute(f, {a["company"]: "Confidential Company", b["company"]: "Confidential Company", a["role"]: "Graduate Analyst", b["role"]: "Graduate Analyst"})
    db = MemDB()
    run_sync(db, [fixture_msg(f, "m1")])
    said = [a["role"] for a in db.apps.values()] + [draft_of(r).get("role") for r in db.open_reviews]
    assert said.count("Graduate Analyst") == 2, said


@pytest.mark.parametrize("label", ["jobalerts", "alerts", "news"])
def test_an_employers_confirmation_from_a_marketing_subdomain_is_not_lost(label):
    db = MemDB()
    run_sync(db, [msg("m1", f"Umber Works Careers <recruiting@{label}.umberworks.example>", "Thank you for applying to Umber Works",
                      "Dear Alex,\n\nThank you for applying for the Data Engineer position at Umber Works. We have received your application.")])
    assert db.apps or db.open_reviews


@pytest.mark.parametrize("label", ["jobalerts", "alerts", "news"])
def test_marketing_from_that_subdomain_is_still_ignored(label):
    db = MemDB()
    run_sync(db, [msg("m1", f"Umber Works <hello@{label}.umberworks.example>", "Umber Works is hiring in Dubai", "See the new jobs of this week.")])
    assert not db.apps and not db.reviews


def test_one_cv_sent_to_two_employers_loses_neither():
    db = MemDB()
    run_sync(db, [sent_msg("s1", "hr@umberworks.example, hr@quillharbor.example", "Application for Data Engineer")])
    said = " ".join([*(a["company"] for a in db.apps.values()), *(str(r["payload"]) for r in db.open_reviews)]).lower().replace(" ", "")
    assert "umberworks" in said and "quillharbor" in said


def test_a_cv_sent_to_a_friend_for_advice_is_not_an_application():
    db = MemDB()
    run_sync(db, [sent_msg("s1", "noor@friendsfirm.example", "Please review my Data Engineer CV", "Hi Noor, what do you think of it?")])
    assert not db.apps


@pytest.mark.parametrize("name", ["li_sent_1", "workable_ack"])
def test_a_huge_role_name_is_not_stored_whole(name):
    """The form takes 300 characters."""
    f = FIX[name]
    db = MemDB()
    run_sync(db, [fixture_msg(substitute(f, {f["expected"]["jobs"][0]["role"]: "Data Engineer " + "x" * 5000}), "m1")])
    assert all(len(a["role"]) <= 300 for a in db.apps.values()) and all(len(draft_of(r).get("role") or "") <= 300 for r in db.reviews)


def test_a_nul_character_never_reaches_the_application():
    """Postgres refuses it, so the e-mail would fail in every run."""
    db = MemDB([tracked(1, "Umber Works", "Data Engineer", threads=["t1"])])
    run_sync(db, [msg("m1", "Priya Nair <priya.nair@umberworks.example>", "Re: Application", "Could you please send\x00 your notice period?", thread="t1")])
    assert db.apps["APP-001"]["latest_reply_summary"] and "\\u0000" not in db.dump()


# ---- attack: killed where a waiting draft becomes an application ----------------------------------------------------------------------------

CLOSES_A_DRAFT = {
    "unverified, then verified": [confirmed("Umber Works", "Data Engineer", "m1", auth="fail", at="2026-12-09T12:00:00Z"),
                                  confirmed("Umber Works", "Data Engineer", "m2", at="2026-12-09T13:00:00Z")],
    "rejected, then confirmed": [rejected("Umber Works", "Data Engineer", "m1", at="2026-12-09T12:00:00Z"),
                                 confirmed("Umber Works", "Data Engineer", "m2", at="2026-12-09T13:00:00Z")],
}


@pytest.mark.parametrize("name", CLOSES_A_DRAFT)
def test_a_run_cut_short_leaves_no_question_about_an_application_that_exists(name):
    box = CLOSES_A_DRAFT[name]
    clean = MemDB()
    run_sync(clean, copy.deepcopy(box))
    wrong = []
    for n in range(clean.writes):
        db = MemDB()
        db.kill_after = n
        with pytest.raises(Killed):
            list(sync.run_sync(sync.SupabaseStore(db.mine), Mailbox(copy.deepcopy(box)), own_address="me@example.com", now=NOW))
        db.kill_after = None
        run_sync(db, copy.deepcopy(box))
        if (len(db.apps), len(db.open_reviews)) != (len(clean.apps), len(clean.open_reviews)):
            wrong.append(f"after write {n}: {len(db.apps)} applications, {len(db.open_reviews)} open")
    assert not wrong, wrong
