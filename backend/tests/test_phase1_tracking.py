"""Phase 1, what the pages show: bounces ("undelivered"), Ghosted, follow-ups due, the review groups and their actions.

Everything goes through the HTTP routes over an in-memory database, on a day the test chooses, because how a row learns that its application
was never delivered is not part of the agreed interface; what the routes answer is."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from people_db import shown
from phase1_support import FIX, OWNER, MemDB, counting_ai, draft_of, fixture_msg, items_for, msg, run_sync, sent_msg, substitute, tracked, unchanged

from app import actions, config, db as dbmod, feed, gmail, logic
from app.logic import is_ghosted

BOUNCE = FIX["bounce"]


class Site:
    """The app's API over `db`, seen on a chosen day."""

    def __init__(self, monkeypatch):
        self.mp = monkeypatch
        self.http = None

    def open(self, db, today):
        moment = datetime.fromisoformat(f"{today}T09:00:00+00:00")

        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz or timezone.utc)

        for module in (logic, feed, actions):
            self.mp.setattr(module, "datetime", Frozen)
        self.mp.setattr(dbmod, "_real_client", lambda: db)
        if self.http is None:
            from app.main import app

            self.http = TestClient(app, headers={"Origin": "http://localhost:3000"})
        return self

    def get(self, path):
        r = self.http.get(path)
        assert r.status_code == 200, (path, r.text)
        return r.json()

    def post(self, path, body):
        return self.http.post(path, json=body)

    def row(self, code="APP-001"):
        return {a["app_code"]: a for a in self.get("/applications?limit=500")["items"]}[code]

    def due(self):
        """Who is due a follow-up: the dashboard, the list filter and the bell must agree."""
        panel = {f["app_code"] for f in self.get("/stats/actions")["follow_ups_due"]}
        listed = {a["app_code"] for a in self.get("/applications?due=followup&limit=500")["items"]}
        bell = {m.split(":")[1] for n in self.get("/notifications")["items"] for m in n.get("member_ids", [])}
        assert panel == listed == bell
        return panel


@pytest.fixture
def site(monkeypatch):
    for k, v in {"AUTH_DISABLED": "true", "ALLOWED_EMAIL": OWNER, "FRONTEND_URL": "http://localhost:3000", "GHOSTED_AFTER_DAYS": "21", "FOLLOW_UP_AFTER_DAYS": "7"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DEMO_MODE", raising=False)
    config.get_settings.cache_clear()
    yield Site(monkeypatch)
    config.get_settings.cache_clear()


def direct(n=1, applied="2026-12-10", **kw):
    """An application sent by e-mail to hr@globex.example, in thread t0."""
    return tracked(n, kw.pop("company", "Globex"), platform="Direct Email", applied=applied, contact="hr@globex.example", threads=kw.pop("threads", ["t0"]), **kw)


def application_mail(day="2026-12-10", mid="s0", thread="t0"):
    return sent_msg(mid, "hr@globex.example", "Application for AI Engineer", thread=thread, at=f"{day}T06:00:00+00:00")


def bounce(at, mid="b1", thread="t0"):
    return msg(mid, BOUNCE["sender"], BOUNCE["subject"], BOUNCE["text"], thread=thread, at=at)


# ---- fault 9: follow-up due = the scheduled task would send one, and has not (POST_LAUNCH item 3) --------------------


@pytest.mark.parametrize("applied,today,is_due", [
    ("2026-12-07", "2026-12-08", False),  # Monday: one working day later
    ("2026-12-07", "2026-12-09", True),   # two
    ("2026-12-10", "2026-12-11", False),  # Thursday -> Friday
    ("2026-12-10", "2026-12-12", False),  # Saturday does not count
    ("2026-12-10", "2026-12-13", False),  # nor does Sunday
    ("2026-12-10", "2026-12-14", True),   # Monday is the second working day
    ("2026-12-11", "2026-12-14", False),  # Friday -> Monday
    ("2026-12-11", "2026-12-15", True),
    ("2026-12-12", "2026-12-14", False),  # applied on a Saturday
    ("2026-12-12", "2026-12-15", True),
    ("2026-11-15", "2026-11-17", True),   # the first day the new rule covers (a Sunday)
])
def test_the_first_follow_up_is_due_two_working_days_after_applying(site, applied, today, is_due):
    assert site.open(MemDB([direct(applied=applied)]), today).due() == ({"APP-001"} if is_due else set())


@pytest.mark.parametrize("last,today,is_due", [
    ("2026-12-14", "2026-12-18", False),  # Monday -> Friday: four
    ("2026-12-14", "2026-12-20", False),
    ("2026-12-14", "2026-12-21", True),   # the next Monday: five
    ("2026-12-16", "2026-12-22", False),
    ("2026-12-16", "2026-12-23", True),
])
def test_the_second_is_due_five_working_days_after_the_first(site, last, today, is_due):
    db = MemDB([direct(applied="2026-12-10", follow_up_count=1, last_follow_up_date=last)])
    assert site.open(db, today).due() == ({"APP-001"} if is_due else set())


@pytest.mark.parametrize("applied", ["2026-11-10", "2026-12-01"])
@pytest.mark.parametrize("count", [2, 3])
def test_never_due_after_two_follow_ups(site, applied, count):
    db = MemDB([direct(applied=applied, follow_up_count=count, last_follow_up_date="2026-12-04")])
    assert site.open(db, "2026-12-28").due() == set()


@pytest.mark.parametrize("applied", ["2026-11-12", "2026-12-01"])
@pytest.mark.parametrize("subject,text", [
    ("Application received", "Thank you for applying. We have received your application."),
    ("Automatic reply", "I am out of the office until Monday."),
    ("Re: Application for AI Engineer", "Thanks Alex, we will come back to you."),
])
def test_never_due_once_anything_came_back(site, applied, subject, text):
    db = MemDB([direct(applied=applied)])
    run_sync(db, [application_mail(applied), msg("r1", "HR <hr@globex.example>", subject, text, thread="t0", at="2026-12-02T08:00:00+00:00")])
    db.tables["applications"][0]["status"] = "Waiting for Reply"  # whatever the reply was read as: it is the mail that counts
    assert site.open(db, "2026-12-28").due() == set()


def test_mail_on_another_application_does_not_count(site):
    db = MemDB([direct(applied="2026-12-01"), direct(2, company="Initech", applied="2026-12-01", threads=["t9"], )])
    run_sync(db, [msg("r1", "HR <hr@globex.example>", "Application received", "Thank you for applying. We have received your application.", thread="t9",
                      at="2026-12-02T08:00:00+00:00")])
    assert site.open(db, "2026-12-28").due() == {"APP-001"}


@pytest.mark.parametrize("today,is_due", [("2026-11-18", False), ("2026-11-19", True)])
def test_applications_from_before_the_task_keep_the_seven_day_rule(site, today, is_due):
    assert site.open(MemDB([direct(applied="2026-11-12")]), today).due() == ({"APP-001"} if is_due else set())


@pytest.mark.parametrize("change", [{"platform": "LinkedIn"}, {"status": "Rejected"}, {"status": "Under Review"}, {"status": "Withdrawn"}])
def test_only_direct_mail_that_still_waits_is_due(site, change):
    assert site.open(MemDB([{**direct(applied="2026-12-01"), **change}]), "2026-12-28").due() == set()


def test_the_weekly_insight_counts_the_same_follow_ups(site):
    db = MemDB([direct(applied="2026-12-10"), direct(2, applied="2026-12-10", threads=["t2"], follow_up_count=2, last_follow_up_date="2026-12-11")])
    s = site.open(db, "2026-12-28")
    assert len(s.due()) == 1 and s.get("/stats/insight")["numbers"]["follow_ups_due"] == 1


# ---- fault 10: Ghosted counts from your own last follow-up -----------------------------------------------------------


@pytest.mark.parametrize("last_update,follow_up,today,ghosted", [
    ("2026-11-20", None, "2026-12-11", True), ("2026-11-20", None, "2026-12-10", False),
    ("2026-11-20", "2026-11-30", "2026-12-20", False), ("2026-11-20", "2026-11-30", "2026-12-21", True),
    ("2026-12-01", "2026-11-25", "2026-12-21", False),  # an older follow-up does not bring it forward
])
def test_ghosted_counts_from_the_later_of_update_and_follow_up(site, last_update, follow_up, today, ghosted):
    row = direct(applied="2026-11-20", last=last_update, last_follow_up_date=follow_up)
    assert is_ghosted(row, datetime.fromisoformat(today).date(), 21) is ghosted
    shown = site.open(MemDB([row]), today).row()
    assert shown["is_ghosted"] is ghosted and (shown["display_status"] == "Ghosted") is ghosted


# ---- fault 8: bounces ------------------------------------------------------------------------------------------------


def test_a_bounced_application_is_undelivered_and_neither_answered_nor_ghosted(site):
    db = MemDB([direct(applied="2026-11-20")])
    done = run_sync(db, [application_mail("2026-11-20"), bounce("2026-11-20T06:01:00+00:00")])
    assert db.apps["APP-001"]["status"] == "Waiting for Reply" and db.apps["APP-001"]["latest_reply_summary"] is None
    assert db.apps["APP-001"]["last_update_date"] == "2026-11-20" and done["away"] == []
    s = site.open(db, "2026-12-28")  # 38 days later
    row = s.row()
    assert row["undelivered"] is True and row["is_ghosted"] is False and row["display_status"] != "Ghosted"
    assert s.get("/applications/APP-001")["undelivered"] is True
    over = s.get("/stats/overview")
    assert over["ghosted"] == 0 and over["replies"] == 0
    assert s.due() == {"APP-001"}  # a bounce is no answer: by the rule it is still due


def test_other_applications_are_delivered(site):
    db = MemDB([direct(applied="2026-11-20"), direct(2, company="Initech", applied="2026-11-20", threads=["t9"])])
    run_sync(db, [application_mail("2026-11-20"), bounce("2026-11-20T06:01:00+00:00"), bounce("2026-11-21T06:01:00+00:00", "b2", "personal-thread")])
    s = site.open(db, "2026-12-28")
    assert s.row("APP-001")["undelivered"] is True and s.row("APP-002")["undelivered"] is False and s.row("APP-002")["is_ghosted"] is True


def test_an_answer_after_the_bounce_means_it_arrived(site):
    db = MemDB([direct(applied="2026-11-20")])
    run_sync(db, [application_mail("2026-11-20"), bounce("2026-11-20T06:01:00+00:00"),
                  msg("r1", "HR <hr@globex.example>", "Re: Application for AI Engineer", "Thank you for applying. We have received your application.",
                      thread="t0", at="2026-11-25T08:00:00+00:00")])
    assert site.open(db, "2026-11-26").row()["undelivered"] is False


def test_a_bounce_does_not_close_the_follow_up_window(site):
    db = MemDB([direct(applied="2026-12-01")])
    run_sync(db, [application_mail("2026-12-01"), bounce("2026-12-01T06:01:00+00:00"),
                  sent_msg("s1", "hr@globex.example", "Re: Application for AI Engineer", "Following up.", files=(), thread="t0", at="2026-12-03T06:00:00+00:00"),
                  bounce("2026-12-03T06:01:00+00:00", "b2")])
    a = db.apps["APP-001"]
    assert (a["follow_up_count"], a["last_follow_up_date"]) == (1, "2026-12-03")
    assert site.open(db, "2026-12-09").row()["undelivered"] is True  # the follow-up bounced as well


@pytest.mark.parametrize("to", ["hr@globex.example", "jobs@globex.example"], ids=["same-address", "corrected-address"])
def test_mail_sent_again_that_does_not_bounce_was_delivered(site, to):
    db = MemDB([direct(applied="2026-11-20")])
    run_sync(db, [application_mail("2026-11-20"), bounce("2026-11-20T06:01:00+00:00"),
                  sent_msg("s1", to, "Re: Application for AI Engineer", "Sending this again.", thread="t0", at="2026-11-23T06:00:00+00:00")])
    row = site.open(db, "2026-12-28").row()
    assert row["undelivered"] is False and row["is_ghosted"] is True  # it arrived, and nobody answered


def delay(at, mid="d1"):
    return msg(mid, BOUNCE["sender"], "Delivery Status Notification (Delay)",
               "Delivery incomplete\n\nThere was a temporary problem delivering your message to hr@globex.example. Gmail will retry for 46 more hours. "
               "You'll be notified if the delivery fails permanently.", thread="t0", at=at)


def test_a_delay_notice_is_neither_a_failure_nor_an_answer(site):
    apps = [direct(applied="2026-12-01")]
    db = MemDB(apps)
    done = run_sync(db, [application_mail("2026-12-01"), delay("2026-12-01T10:00:00+00:00")], ai=counting_ai("Rejection"))
    assert unchanged(db, apps) and done["away"] == [] and db.open_reviews == []
    s = site.open(db, "2026-12-09")
    assert s.row()["undelivered"] is False and s.due() == {"APP-001"}


def test_a_delay_that_ends_in_a_failure_is_undelivered(site):
    db = MemDB([direct(applied="2026-12-01")])
    run_sync(db, [application_mail("2026-12-01"), delay("2026-12-01T10:00:00+00:00"), bounce("2026-12-03T08:00:00+00:00")])
    assert site.open(db, "2026-12-09").row()["undelivered"] is True


def test_a_delay_notice_does_not_close_the_follow_up_window():
    db = MemDB([direct(applied="2026-12-01")])
    run_sync(db, [application_mail("2026-12-01"), delay("2026-12-01T10:00:00+00:00"),
                  sent_msg("s1", "hr@globex.example", "Re: Application for AI Engineer", "Following up.", files=(), thread="t0", at="2026-12-03T06:00:00+00:00")])
    assert (db.apps["APP-001"]["follow_up_count"], db.apps["APP-001"]["last_follow_up_date"]) == (1, "2026-12-03")


def test_a_bounce_on_a_locked_row_writes_nothing():
    apps = [direct(applied="2026-12-01", locked=True, by="user")]
    db = MemDB(apps)
    run_sync(db, [application_mail("2026-12-01"), bounce("2026-12-01T06:01:00+00:00")])
    assert unchanged(db, apps)


# ---- fault 7: a question on a tracked thread waits for an answer -----------------------------------------------------


def question(at="2026-12-09T09:00:00+00:00"):
    return fixture_msg(FIX["human_questions"], "q1", thread="t0", at=at)


def test_a_question_on_a_tracked_thread_is_shown_until_you_answer(site):
    db = MemDB([tracked(1, "Oryx Loop", "AI Automation Engineer", platform="Direct Email", applied="2026-12-01", threads=["t0"], contact="careers@oryxloop.example")])
    run_sync(db, [question()])  # no AI: the rules alone must see it
    e = db.emails["q1"]
    assert (e["classification"], e["app_code"], e["summary_source"]) == ("Recruiter Reply", "APP-001", "rules")
    s = site.open(db, "2026-12-10")
    (item,) = s.get("/review")["items"]
    assert (item["type"], item["group"], item["app_code"]) == ("unmatched_email", "answer", "APP-001") and item["payload"]["action_needed"]
    assert db.apps["APP-001"]["status"] == "Under Review" and db.apps["APP-001"]["last_update_date"] == "2026-12-09"

    elsewhere = sent_msg("s8", "careers@oryxloop.example", "Something else", "Hello", files=(), thread="t8", at="2026-12-10T07:00:00+00:00")
    run_sync(db, [question(), elsewhere], now=datetime(2026, 12, 10, 10, tzinfo=timezone.utc))
    assert len(db.open_reviews) == 1  # not an answer to this thread
    answer = sent_msg("s9", "careers@oryxloop.example", "Re: Application", "1. Two years. 2. ...", files=(), thread="t0", at="2026-12-10T11:00:00+00:00")
    run_sync(db, [question(), elsewhere, answer], now=datetime(2026, 12, 10, 12, tzinfo=timezone.utc))
    assert db.open_reviews == [] and db.emails["q1"]["needs_review"] is False
    assert db.reviews[0]["status"] != "open" and db.reviews[0]["resolved_at"]


def oryx(**kw):
    return tracked(1, "Oryx Loop", "AI Automation Engineer", platform="Direct Email", applied="2026-12-01", threads=["t0"], **kw)


@pytest.mark.parametrize("sender,person", [
    ("Careers <careers@oryxloop.example>", True), ("hr@oryxloop.example", True), ("Oryx Loop Jobs <jobs@oryxloop.example>", True),
    ("Priya Nair <priya.nair@oryxloop.example>", True),
    ("Oryx Loop <no-reply@oryxloop.example>", False), ("Careers <noreply@oryxloop.example>", False), ("Careers <donotreply@oryxloop.example>", False),
])
def test_a_question_from_a_role_mailbox_counts_as_a_person_unless_nobody_reads_it(sender, person):
    db = MemDB([oryx()])
    f = {**FIX["human_questions"], "sender": sender}
    run_sync(db, [fixture_msg(f, "q1", thread="t0")])
    assert db.emails["q1"]["app_code"] == "APP-001"
    assert db.apps["APP-001"]["status"] == ("Under Review" if person else "Waiting for Reply")
    if person:
        assert [i["payload"]["group"] for i in items_for(db, "q1")] == ["answer"]


def test_a_role_mailbox_that_asks_nothing_is_still_an_acknowledgement():
    db = MemDB([oryx()])
    run_sync(db, [msg("q1", "Careers <careers@oryxloop.example>", "Re: Application", "Dear Alex,\n\nThank you for applying. We have received your application.",
                      thread="t0")])
    assert db.emails["q1"]["classification"] == "Auto-ack" and db.apps["APP-001"]["status"] == "Waiting for Reply" and db.open_reviews == []


@pytest.mark.parametrize("kw", [{"locked": True, "by": "user"}, {"status": "Interview Scheduled", "by": "user"}, {"status": "Rejected"}])
def test_a_question_never_lowers_a_status_or_touches_a_locked_row(kw):
    db = MemDB([oryx(**kw)])
    run_sync(db, [question()])
    assert db.apps["APP-001"]["status"] == kw.get("status", "Waiting for Reply") and items_for(db, "q1")


def test_an_answer_sent_before_the_question_does_not_close_it():
    db = MemDB([tracked(1, "Oryx Loop", "AI Automation Engineer", platform="Direct Email", applied="2026-12-01", threads=["t0"])])
    early = sent_msg("s1", "careers@oryxloop.example", "Application for AI Automation Engineer", thread="t0", at="2026-12-09T08:00:00+00:00")
    run_sync(db, [early, question()])
    assert len(items_for(db, "q1")) == 1


def test_an_answer_already_sent_when_the_question_is_first_synced_leaves_nothing_open():
    db = MemDB([tracked(1, "Oryx Loop", "AI Automation Engineer", platform="Direct Email", applied="2026-12-01", threads=["t0"])])
    late = sent_msg("s1", "careers@oryxloop.example", "Re: Application", "Here you are.", files=(), thread="t0", at="2026-12-09T10:00:00+00:00")
    run_sync(db, [question(), late])
    assert db.open_reviews == []


# ---- the review page: groups, deadline, bulk, the e-mail beside the form ---------------------------------------------


def full_review():
    """One of everything that waits. Returns the database after the sync."""
    db = MemDB([tracked(1, "Cedar Coast Bank", "Junior Data Scientist", applied="2026-12-01"), tracked(2, "Palm Circuit", "AI Engineer", applied="2026-11-12"),
                tracked(3, "Dune Metrics", "Machine Learning Engineer – Vision & Edge", applied="2026-12-01"),
                tracked(4, "Quill Harbor", "Product Analyst", applied="2026-12-01", locked=True, by="user")])
    run_sync(db, [
        fixture_msg(FIX["hirevue_invite"], "invite"), fixture_msg(FIX["li_sent_1"], "dup"), fixture_msg(FIX["indeed_message_14"], "message"),
        fixture_msg(FIX["unverified_interview"], "nobody"), fixture_msg(FIX["ashby_reject"], "locked"),
        fixture_msg(FIX["li_sent_3"], "draft", auth="fail"), fixture_msg(FIX["greenhouse_ack"], "no-role"),
    ])
    return db


def test_every_open_item_has_its_group_and_the_groups_are_counted(site):
    out = site.open(full_review(), "2026-12-10").get("/review")
    group = {(i["gmail_message_id"] or i["payload"].get("source_message_id")): i["group"] for i in out["items"]}
    assert group.pop("draft") in ("other", "unconfirmed") and group.pop("no-role") in ("other", "unconfirmed")
    assert group == {"invite": "answer", "message": "answer", "dup": "duplicate", "nobody": "unconfirmed", "locked": "other"}
    assert sum(out["groups"].values()) == out["total"] == 7 and out["groups"]["answer"] == 2 and out["groups"]["duplicate"] == 1


def test_a_one_way_interview_shows_its_deadline(site):
    out = site.open(full_review(), "2026-12-10").get("/review")
    (invite,) = [i for i in out["items"] if i["gmail_message_id"] == "invite"]
    assert invite["deadline"] == "2026-12-12" and invite["app_code"] == "APP-001" and invite["payload"]["event"] == "assessment"
    assert all(i["deadline"] is None for i in out["items"] if i is not invite)


def test_an_untracked_one_way_interview_is_not_lost_either(site):
    """The video interview of 8 December: a 3-day limit, no application."""
    db = MemDB()
    run_sync(db, [fixture_msg(FIX["hirevue_invite"], "invite")])
    (item,) = site.open(db, "2026-12-10").get("/review")["items"]
    assert db.apps == {} and item["deadline"] == "2026-12-12" and "Cedar Coast Bank" in repr(item)


def test_items_written_before_phase_1_get_a_group_too(site):
    db = MemDB([tracked(1, "Globex")])
    db.tables["emails"] = [{"gmail_message_id": f"m{n}", "gmail_thread_id": "t", "app_code": None, "from_address": "x@y.example", "subject": "s", "received_at": "2026-12-01T08:00:00+00:00",
                            "classification": "Unknown", "confidence": 0.3, "summary": None, "summary_source": "rules", "needs_review": True, "direction": "in"} for n in range(4)]
    old = [("new_application", None, {"draft": {"company": "Hooli", "role": None}}), ("unmatched_email", None, {"classification": "Rejection", "candidates": []}),
           ("blocked_status_change", "APP-001", {"suggested_status": "Rejected"}), ("conflict", "APP-001", {"proposed_changes": {}})]
    db.tables["review_items"] = [{"id": n + 1, "type": t, "app_code": c, "gmail_message_id": f"m{n}", "payload": p, "reason": "r", "status": "open",
                                  "created_at": "2026-12-01T08:00:00+00:00", "resolved_at": None} for n, (t, c, p) in enumerate(old)]
    out = site.open(db, "2026-12-10").get("/review")
    assert len(out["items"]) == 4 and {i["group"] for i in out["items"]} <= {"answer", "duplicate", "unconfirmed", "other"}
    assert all(i["deadline"] is None for i in out["items"]) and sum(out["groups"].values()) == 4


def test_bulk_create_makes_the_complete_drafts_and_leaves_the_rest_open(site):
    db = full_review()
    s = site.open(db, "2026-12-10")
    ids = {i["gmail_message_id"]: i["id"] for i in s.get("/review")["items"]}
    r = s.post("/review/bulk", {"ids": [ids["draft"], ids["no-role"], ids["nobody"], 9999], "action": "create"})
    assert r.status_code == 200, r.text
    new = [a for c, a in db.apps.items() if c > "APP-004"]
    j = FIX["li_sent_3"]["expected"]["jobs"][0]
    assert [(a["company"], a["role"], a["location"], a["platform"], a["updated_by"], a["date_applied"]) for a in new] == [
        (j["company"], j["role"], j["location"], "LinkedIn", "user", "2026-12-07")]  # the day the mail states
    assert {i["gmail_message_id"] for i in db.open_reviews} == set(ids) - {"draft"}
    assert db.emails["draft"]["app_code"] == new[0]["app_code"] and db.emails["draft"]["needs_review"] is False


def test_bulk_dismiss_closes_items_and_changes_nothing_else(site):
    db = full_review()
    before = {c: dict(a) for c, a in db.apps.items()}
    s = site.open(db, "2026-12-10")
    r = s.post("/review/bulk", {"ids": [shown(i["id"]) for i in db.open_reviews], "action": "dismiss"})
    assert r.status_code == 200 and db.open_reviews == [] and db.apps == before
    assert not [e for e in db.emails.values() if e["needs_review"]]


@pytest.mark.parametrize("body", [{"ids": [1], "action": "approve"}, {"ids": "all", "action": "dismiss"}, {"action": "dismiss"}])
def test_bulk_refuses_what_it_does_not_know(site, body):
    db = full_review()
    n = len(db.open_reviews)
    assert site.open(db, "2026-12-10").post("/review/bulk", body).status_code == 422 and len(db.open_reviews) == n


def test_each_job_of_a_summary_can_be_created_on_its_own(site):
    """B8: only the first of the five items can carry the e-mail's id. The others must work just the same."""
    db = MemDB()
    run_sync(db, [fixture_msg(FIX["naukri_summary_15"], "m1", auth="fail")])
    s = site.open(db, "2026-12-10")
    items = s.get("/review")["items"]
    assert len(items) == 5
    for n, i in enumerate(items, 1):
        d = draft_of(i)
        r = s.post(f"/review/{i['id']}/resolve", {"action": "approve", "application": {k: d[k] for k in ("company", "role", "location", "platform")}})
        assert r.status_code == 200, r.text
        assert db.emails["m1"]["needs_review"] is (n < 5), "the mail needs you until its last job is settled"
    assert len(db.apps) == 5 and db.open_reviews == []
    assert all(a["gmail_thread_ids"] == [] for a in db.apps.values()) and db.emails["m1"]["app_code"] is None  # B9


def test_a_draft_from_a_rejection_is_created_as_rejected(site):
    db = MemDB()
    run_sync(db, [fixture_msg(FIX["li_update_6"], "m1")])
    s = site.open(db, "2026-12-10")
    assert s.post("/review/bulk", {"ids": [shown(db.open_reviews[0]["id"])], "action": "create"}).status_code == 200
    (a,) = db.apps.values()
    assert (a["company"], a["role"], a["status"]) == ("Blue Falaj Labs", "Data Engineer", "Rejected")


def connect_gmail(db):
    """A stored token: without one there is no attempt to read from Gmail. (What it says does not matter: the credentials are faked.)"""
    db.mine.table("sync_state").upsert({"key": "gmail_refresh_token", "value": {"v": 1, "ciphertext": "x"}}).execute()


def test_the_email_beside_the_form_comes_from_gmail_and_is_never_stored(site, monkeypatch):
    db = full_review()
    connect_gmail(db)
    f = FIX["li_sent_3"]
    meta, body = fixture_msg(f, "draft")
    monkeypatch.setattr(gmail, "get_credentials", lambda *a, **k: object())
    monkeypatch.setattr(gmail, "gmail_service", lambda *a, **k: object())
    monkeypatch.setattr(gmail.GmailSource, "fetch_full", lambda self, ids: {"draft": (meta, body)})
    before = db.dump()
    (item,) = items_for(db, "draft")
    out = site.open(db, "2026-12-10").get(f"/review/{shown(item['id'])}/email")
    assert out["source"] == "gmail" and out["subject"] == f["subject"] and "jobs-noreply@linkedin.com" in out["from"] and out["received_at"]
    assert "Harbour Nine Tech" in out["text"] and "Lantern Bay" not in out["text"] and "<" not in out["text"]
    assert db.dump() == before


def test_when_gmail_refuses_the_stored_summary_is_shown(site, monkeypatch):
    def refuse(*a, **k):
        raise gmail.ReconnectRequired("expired")

    monkeypatch.setattr(gmail, "get_credentials", refuse)
    db = full_review()
    connect_gmail(db)
    (item,) = items_for(db, "nobody")
    out = site.open(db, "2026-12-10").get(f"/review/{shown(item['id'])}/email")
    assert out["source"] == "summary" and out["text"] == db.emails["nobody"]["summary"] and out["subject"] == FIX["unverified_interview"]["subject"]


def test_an_application_added_by_the_sync_is_announced(site):
    db = MemDB()
    run_sync(db, [fixture_msg(FIX["li_sent_1"], "m1")])
    s = site.open(db, "2026-12-10")
    shown = [n for n in s.get("/notifications")["items"] if "New application added" in n["title"]]
    assert len(shown) == 1 and shown[0]["app_code"] == "APP-001" and "Palm Circuit" in repr(shown[0])


def test_your_own_new_application_is_not_announced(site):
    db = MemDB()
    s = site.open(db, "2026-12-10")
    assert s.post("/applications", {"company": "Globex", "role": "AI Engineer"}).status_code == 201
    assert not [n for n in s.get("/notifications")["items"] if "New application added" in n["title"]]


def test_the_same_job_waiting_twice_can_still_be_told_apart(site):
    """Two unverified confirmations for different roles at one company: two items, each with its own draft."""
    db = MemDB()
    run_sync(db, [fixture_msg(FIX["li_sent_1"], "m1", auth="fail"),
                  fixture_msg(substitute(FIX["li_sent_1"], {"AI Engineer": "Growth Lead"}), "m2", auth="fail", at="2026-12-09T10:00:00+00:00")])
    assert sorted(draft_of(i)["role"] for i in db.open_reviews) == ["AI Engineer", "Growth Lead"]
