"""Phase 1, check 8: the same mailbox synced twice changes nothing the second time. And its harder half: a process killed between any
two writes, then run again, ends exactly where an uninterrupted sync does: nothing lost, nothing twice."""
import copy

import pytest
from people_db import OWNER_ID
from phase1_support import (
    FIX, KEY, NOW, Killed, Mailbox, MemDB, counting_ai, created_twice, draft_of, fixture_msg, items_for, msg, run_sync, sent_msg, stated, substitute, tracked,
)

from app import review, sync

BLUE = {"Data Engineer": "AI Engineer", "Blue Falaj Labs": "Palm Circuit"}


def apps():
    return [
        tracked(1, "Dune Metrics", "Forward Deployed Engineer", applied="2026-11-20", threads=["t0"]),  # gets a rejection
        tracked(2, "Oryx Loop", "Junior Data Analyst", platform="Naukrigulf", applied="2026-11-12"),  # possible duplicate in the summary
        tracked(3, "Quill Harbor", "Product Analyst", applied="2026-11-20", locked=True, by="user"),  # locked: only a question
        tracked(4, "Globex", "Data Engineer", platform="Direct Email", applied="2026-12-01", threads=["g"], contact="hr@globex.example"),
        tracked(5, "Cedar Coast Bank", "Junior Data Scientist", applied="2026-12-01"),
    ]


def mails():
    """A bit of everything phase 1 adds."""
    return [
        sent_msg("a1", "hr@globex.example", "Application for Data Engineer", thread="g", at="2026-12-01T06:00:00+00:00"),
        sent_msg("a2", "hr@globex.example", "Re: Application for Data Engineer", "Just following up.", files=(), thread="g", at="2026-12-03T06:00:00+00:00"),
        sent_msg("a3", "jobs@coralworks.example", "Application for Payroll Accountant", at="2026-12-04T06:00:00+00:00"),
        msg("a4", FIX["bounce"]["sender"], FIX["bounce"]["subject"], FIX["bounce"]["text"], thread="t-a3", at="2026-12-04T06:01:00+00:00"),
        fixture_msg(stated(FIX["li_sent_1"], "2026-12-07"), "b1", at="2026-12-07T09:00:00+00:00"),  # created...
        fixture_msg(substitute(FIX["li_update_6"], BLUE), "b2", at="2026-12-08T09:00:00+00:00"),  # ...and rejected
        fixture_msg(FIX["naukri_summary_15"], "b3", at="2026-12-08T10:00:00+00:00"),
        fixture_msg(FIX["naukri_summary_15"], "b4", at="2026-12-08T11:00:00+00:00", auth="fail"),
        fixture_msg(FIX["workable_reject"], "b5"), fixture_msg(FIX["ashby_reject"], "b6"), fixture_msg(FIX["hirevue_invite"], "b7"),
        fixture_msg(FIX["li_sent_2"], "c1", auth="fail", at="2026-12-08T12:00:00+00:00"),  # waits in review...
        fixture_msg(substitute(FIX["li_update_7"], {"Applied AI Engineer": FIX["li_sent_2"]["expected"]["jobs"][0]["role"], "Marlin Peak": "Dune Metrics"}),
                    "c2", at="2026-12-09T12:00:00+00:00"),  # ...until this rejection resolves it
        fixture_msg(FIX["teamtailor_reject"], "c3"), fixture_msg(FIX["greenhouse_ack"], "c4"), fixture_msg(FIX["unverified_interview"], "c5"),
        fixture_msg(FIX["oracle_otp"], "c6"), fixture_msg(FIX["bayt_digest_17"], "c7"), fixture_msg(FIX["li_viewed_5"], "c8"),
    ]


def state(db):
    """What the user sees, without ids and times that differ between any two runs."""
    def name(code):
        a = db.apps.get(code)
        return a and (a["company"], a["role"])

    def item(r):
        p = r["payload"] or {}
        d = draft_of(r)
        return repr((r["type"], r["status"], name(r["app_code"]), r["gmail_message_id"] or p.get("source_message_id"), p.get("group"), p.get("deadline"),
                     p.get("suggested_status"), d.get("company"), d.get("role"), d.get("status")))

    return {
        "applications": sorted(repr((a["company"], a["role"], a["status"], a["location"], a["platform"], a["date_applied"], a["last_update_date"],
                                     a["latest_reply_summary"], sorted(a["gmail_thread_ids"]), a["follow_up_count"], a["last_follow_up_date"],
                                     a["updated_by"])) for a in db.apps.values()),
        "e-mails": sorted(repr((e["gmail_message_id"], name(e["app_code"]), e["classification"], e["direction"], e["summary"], e["needs_review"]))
                          for e in db.emails.values()),
        "open review items": sorted(item(r) for r in db.open_reviews),
    }


@pytest.mark.parametrize("ai", [False, True], ids=["no-ai", "ai"])
@pytest.mark.parametrize("cursor", ["kept", "lost"])
def test_check_8_the_second_run_changes_nothing(cursor, ai):
    db = MemDB(apps())
    run_sync(db, mails(), ai=counting_ai() if ai else None)
    before = db.snapshot()
    for _ in range(2):
        if cursor == "lost":  # everything is listed again from the first day
            db.tables["sync_state"] = []
        done = run_sync(db, mails(), ai=counting_ai() if ai else None)
        assert db.snapshot() == before
        assert done["away"] == [] and done["summary"]["applications_updated"] == 0 and done["summary"]["review_items"] == 0


def test_check_8_with_the_whole_answer_key():
    db = MemDB()
    run_sync(db, [fixture_msg(f) for f in KEY])
    before = db.snapshot()
    db.tables["sync_state"] = []
    run_sync(db, [fixture_msg(f) for f in KEY])
    assert db.snapshot() == before and db.apps


def test_a_dismissed_question_does_not_come_back():
    db = MemDB()
    box = [fixture_msg(FIX["naukri_summary_15"], "m1", auth="fail"), fixture_msg(FIX["li_sent_1"], "m2", auth="fail")]
    run_sync(db, box)
    assert len(db.open_reviews) == 6
    for r in list(db.open_reviews):
        review.resolve(review.SupabaseReviewStore(db.mine), r["id"], "dismiss")
    db.tables["sync_state"] = []
    run_sync(db, box)
    assert db.open_reviews == [] and db.apps == {}


def test_a_dismissed_question_does_not_come_back_even_if_the_flag_on_its_mail_stayed():
    """Killed between closing the item and clearing `needs_review`: the item exists, so the mail is finished."""
    db = MemDB([tracked(1, "Oryx Loop", "AI Automation Engineer", platform="Direct Email", applied="2026-12-01", threads=["t0"])])
    box = [fixture_msg(FIX["li_sent_1"], "m1", auth="fail"), fixture_msg(FIX["unverified_interview"], "m2"),
           fixture_msg(FIX["human_questions"], "m3", thread="t0")]
    run_sync(db, box)
    assert len(db.open_reviews) == 3
    before = db.apps["APP-001"].copy()
    for r in db.reviews:
        r.update(status="dismissed", resolved_at="2026-12-10T08:00:00+00:00")
    assert {e["needs_review"] for e in db.emails.values()} == {True}
    for cursor in ("kept", "lost"):
        if cursor == "lost":
            db.tables["sync_state"] = []
        run_sync(db, box)
        assert db.open_reviews == [] and len(db.reviews) == 3 and db.apps == {"APP-001": before}, cursor


@pytest.mark.parametrize("cursor", ["kept", "lost"])
def test_a_mail_stored_without_its_question_gets_it_on_the_next_run(cursor):
    db = MemDB()
    box = [fixture_msg(FIX["li_sent_1"], "m1", auth="fail"), fixture_msg(FIX["unverified_interview"], "m2"), fixture_msg(FIX["li_update_6"], "m3")]
    run_sync(db, box)
    want = sorted((r["type"], r["gmail_message_id"], draft_of(r).get("company"), draft_of(r).get("role"), draft_of(r).get("status")) for r in db.open_reviews)
    assert len(want) == 3
    db.tables["review_items"] = []  # as if the process had died just before each of them
    if cursor == "lost":
        db.tables["sync_state"] = []
    run_sync(db, box)
    got = sorted((r["type"], r["gmail_message_id"], draft_of(r).get("company"), draft_of(r).get("role"), draft_of(r).get("status")) for r in db.open_reviews)
    assert got == want and db.apps == {}


@pytest.mark.parametrize("n", range(1, 6))
def test_five_questions_from_one_mail_cut_off_after_n_of_them_are_five_in_the_end(n):
    """Some of the items exist, so "no item of any status" does not notice what is missing."""
    db = MemDB()
    box = [fixture_msg(FIX["naukri_summary_15"], "m1", auth="fail")]
    real, made = db.before_write, []

    def before_write(table):
        if table == "review_items":
            made.append(1)
        if len(made) > n:
            raise Killed("after some of the questions")
        real(table)

    db.before_write = before_write
    try:
        list(sync.run_sync(sync.SupabaseStore(db.mine), Mailbox(copy.deepcopy(box)), own_address="me@example.com", now=NOW))
    except Killed:
        pass
    db.before_write = real
    run_sync(db, box)
    want = sorted((j["company"], j["role"]) for j in FIX["naukri_summary_15"]["expected"]["jobs"])
    assert sorted((draft_of(i)["company"], draft_of(i)["role"]) for i in db.open_reviews) == want and db.apps == {}


def test_syncing_mail_as_it_arrives_or_all_at_once_gives_the_same_applications():
    whole = MemDB(apps())
    run_sync(whole, mails())
    daily = MemDB(apps())
    box = sorted(mails(), key=lambda m: m[0].received_at)
    for n in range(1, len(box) + 1):
        run_sync(daily, box[:n], now=box[n - 1][0].received_at.replace(microsecond=1))
    assert state(daily) == state(whole)




def test_a_sync_killed_between_any_two_writes_is_finished_by_the_next_one():
    clean = MemDB(apps())
    run_sync(clean, mails())
    want, total, wrong = state(clean), clean.writes, []
    assert total > 30, "the scenario should write a lot"
    for n in range(total):
        db = MemDB(apps())
        db.kill_after = n
        with pytest.raises(Killed):
            list(sync.run_sync(sync.SupabaseStore(db.mine), Mailbox(mails()), own_address="me@example.com", now=NOW))
        assert not sync.is_running(OWNER_ID)  # the lock is released, or no sync would ever run again
        db.kill_after = None
        run_sync(db, mails())
        got = state(db)
        assert not created_twice(db, apps()), f"killed after write {n}"
        for part in want:
            lost = [x for x in want[part] if want[part].count(x) > got[part].count(x)]
            extra = [x for x in got[part] if got[part].count(x) > want[part].count(x)]
            if lost or extra:
                wrong.append(f"killed after write {n}: {part}\n    lost:  {lost}\n    extra: {extra}")
    assert not wrong, f"{len(wrong)} of {total} places differ\n" + "\n".join(wrong[:12])


@pytest.mark.parametrize("n", range(1, 6))
def test_a_summary_of_five_jobs_cut_off_after_n_of_them_never_loses_or_repeats_one(n):
    """The likeliest crash: some of the five were created, the e-mail itself is not stored yet."""
    db = MemDB()
    box = [fixture_msg(FIX["naukri_summary_15"], "m1")]
    real, made = db.before_write, []

    def before_write(table):
        if table == "applications":
            if len(made) == n:
                raise Killed("after some of the jobs")
            made.append(1)
        elif len(made) == n and table == "emails":
            raise Killed("before the e-mail")
        real(table)

    db.before_write = before_write
    with pytest.raises(Killed):
        list(sync.run_sync(sync.SupabaseStore(db.mine), Mailbox(copy.deepcopy(box)), own_address="me@example.com", now=NOW))
    db.before_write = real
    run_sync(db, box)
    want = sorted((j["company"], j["role"]) for j in FIX["naukri_summary_15"]["expected"]["jobs"])
    assert sorted((a["company"], a["role"]) for a in db.apps.values()) == want
    assert items_for(db, "m1") == [] and "m1" in db.emails
