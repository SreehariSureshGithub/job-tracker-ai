"""Notifications, activity feed, text tidying, follow-up filter."""
from datetime import date, datetime, timezone

from app import feed
from app.mail_text import clean_body
from app.textclean import tidy

TODAY = date(2026, 11, 26)


def app(code, company="Globex", status="Waiting for Reply", platform="LinkedIn", applied="2026-11-10", **kw):
    return {"app_code": code, "company": company, "role": "AI Engineer", "status": status, "display_status": status, "platform": platform,
            "date_applied": applied, "last_follow_up_date": None, "follow_up_count": 0, "updated_at": "v1", "contact": None, **kw}


def email(mid, cls, frm="Priya Nair <priya.nair@globex.example>", app_code="APP-001", direction="in", summary="Can you share your notice period?",
          at="2026-11-24T08:00:00+00:00"):
    return {"gmail_message_id": mid, "classification": cls, "from_address": frm, "subject": "Re: application", "app_code": app_code,
            "direction": direction, "summary": summary, "received_at": at}


def build(emails=(), reviews=(), apps=None, read=None):
    apps = apps or [app("APP-001")]
    return feed.build_notifications(emails=list(emails), review_items=list(reviews), apps={a["app_code"]: a for a in apps}, app_rows=apps,
                                    today=TODAY, follow_up_after_days=7, read=read or {})


# ---- notifications -------------------------------------------------------------------------------------------------


def test_only_action_needed_mail_notifies():
    items = build([email("i", "Interview"), email("a", "Assessment"), email("r", "Recruiter Reply"),
                   email("x", "Rejection"), email("k", "Auto-ack"), email("o", "Recruiter Reply", direction="out")])
    assert sorted(i["id"] for i in items) == ["email:a", "email:i", "email:r"]
    assert {i["kind"] for i in items} == {"interview", "assessment", "reply"}


def test_an_automated_recruiter_reply_never_notifies():
    items = build([email("r", "Recruiter Reply", frm="Matchly Talent Team <shortlist@matchly.example>")])
    assert items == []


def test_the_current_status_is_shown_not_what_the_email_implied():
    """Real case: the old panel showed '→ Under Review' for applications that had been reverted to Waiting."""
    items = build([email("r", "Recruiter Reply")], apps=[app("APP-001", status="Waiting for Reply")])
    assert items[0]["status"] == "Waiting for Reply" and items[0]["href"] == "/applications/APP-001"


def closed_build(emails, apps, closed_at):
    return feed.build_notifications(emails=emails, review_items=[], apps={a["app_code"]: a for a in apps}, app_rows=apps,
                                    today=TODAY, follow_up_after_days=7, read={}, closed_at=closed_at)


def test_mail_from_before_an_application_was_rejected_or_withdrawn_is_muted():
    apps = [app("APP-001", status="Rejected"), app("APP-002", status="Withdrawn"), app("APP-003", status="Under Review")]
    closed_at = {"APP-001": datetime(2026, 11, 22, 9, 0, tzinfo=timezone.utc), "APP-002": datetime(2026, 11, 23, 9, 0, tzinfo=timezone.utc)}
    items = closed_build([email("r1", "Recruiter Reply", app_code="APP-001", at="2026-11-21T08:00:00+00:00"),
                          email("a2", "Assessment", app_code="APP-002", at="2026-11-23T09:00:00+00:00"),  # same moment: muted
                          email("i3", "Interview", app_code="APP-003")], apps, closed_at)
    assert [i["id"] for i in items] == ["email:i3"]


def test_a_reply_after_the_application_was_closed_still_notifies():
    """A recruiter may write again after a rejection, e.g. offering a different role."""
    apps = [app("APP-001", status="Rejected"), app("APP-002", status="Withdrawn")]
    closed_at = {"APP-001": datetime(2026, 11, 22, 9, 0, tzinfo=timezone.utc), "APP-002": datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)}
    items = closed_build([email("r1", "Recruiter Reply", app_code="APP-001", at="2026-11-24T08:00:00+00:00"),
                          email("r2", "Recruiter Reply", app_code="APP-002", at="2026-11-21T08:00:00+00:00")], apps, closed_at)
    assert sorted(i["id"] for i in items) == ["email:r1", "email:r2"]
    assert all(i["status"] in ("Rejected", "Withdrawn") for i in items)  # shown with the current status


def test_when_an_application_was_closed():
    rej = app("APP-001", status="Rejected", last_update_date="2026-11-22")
    log = [{"app_code": "APP-001", "changes": {"status": {"from": "Waiting for Reply", "to": "Rejected"}}, "created_at": "2026-11-23T10:00:00+00:00"},
           {"app_code": "APP-001", "changes": {"notes": {}}, "created_at": "2026-11-25T10:00:00+00:00"}]
    mails = [{"app_code": "APP-001", "received_at": "2026-11-22T07:30:00+00:00"}]
    # the rejection e-mail's arrival wins over the (later) sync that logged it
    assert feed.closed_since(rej, log, mails) == datetime(2026, 11, 22, 7, 30, tzinfo=timezone.utc)
    # no rejection e-mail: the logged status change
    assert feed.closed_since(rej, log, []) == datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)
    # imported already closed (no log, no e-mail): the end of the last-update day, Dubai time
    wd = app("APP-002", status="Withdrawn", last_update_date="2026-11-18")
    assert feed.closed_since(wd, [], []).isoformat() == "2026-11-19T00:00:00+04:00"


def test_without_a_known_close_date_closed_applications_stay_muted():
    items = build([email("r1", "Recruiter Reply", app_code="APP-001")], apps=[app("APP-001", status="Rejected")])
    assert items == []


def test_open_review_items_and_follow_ups_due_notify_with_links():
    apps = [app("APP-001"), app("APP-002", company="Hooli", platform="Direct Email", applied="2026-11-10")]
    items = build(reviews=[{"id": 7, "type": "new_application", "app_code": None, "payload": {"subject": "Indeed Application: X"},
                            "reason": "r", "created_at": "2026-11-25T08:00:00+00:00"}], apps=apps)
    by = {i["id"]: i for i in items}
    assert by["review:7"]["href"] == "/review#item-7" and by["review:7"]["title"].startswith("New application detected")
    group = by["followups"]
    assert group["href"] == "/applications?due=followup" and group["title"] == "1 follow-up due" and group["count"] == 1


def test_all_follow_ups_due_are_one_grouped_notification():
    apps = [app(f"APP-{i:03d}", company=f"Co {i}", platform="Direct Email", applied=f"2026-11-{i:02d}") for i in range(1, 13)]
    items = build(apps=apps)
    assert len(items) == 1 and items[0]["kind"] == "followup" and items[0]["title"] == "12 follow-ups due"
    assert items[0]["href"] == "/applications?due=followup" and items[0]["detail"].startswith("Oldest: Co 1, 25 days.")


def test_order_is_interview_reply_assessment_review_then_follow_ups():
    apps = [app("APP-001"), app("APP-002", company="Hooli", platform="Direct Email", applied="2026-11-01")]
    items = build([email("a", "Assessment", at="2026-11-25T08:00:00+00:00"), email("r", "Recruiter Reply", at="2026-11-24T08:00:00+00:00"),
                   email("i", "Interview", at="2026-11-20T08:00:00+00:00")],
                  reviews=[{"id": 7, "type": "unmatched_email", "app_code": None, "payload": {}, "reason": "r",
                            "created_at": "2026-11-26T08:00:00+00:00"}], apps=apps, read={"email:i": "x"})
    assert [i["kind"] for i in items] == ["interview", "reply", "assessment", "review", "followup"]  # read state does not reorder


def test_read_state_is_reported_per_item():
    items = build([email("i", "Interview", at="2026-11-25T08:00:00+00:00"), email("j", "Interview", at="2026-11-20T08:00:00+00:00")],
                  read={"email:i": "2026-11-25T09:00:00+00:00"})
    assert [(i["id"], i["read"]) for i in items] == [("email:i", True), ("email:j", False)]


def test_a_new_follow_up_due_makes_the_group_unread_again_but_dealing_with_one_does_not():
    a = app("APP-002", platform="Direct Email", applied="2026-11-10")
    b = app("APP-003", platform="Direct Email", applied="2026-11-12")
    first = build(apps=[a, b])[0]
    seen = {m: "x" for m in first["member_ids"]}  # what the bell posts when opened
    assert build(apps=[a, b], read=seen)[0]["read"] is True
    fewer = build(apps=[a, {**b, "status": "Rejected", "display_status": "Rejected"}], read=seen)[0]
    assert fewer["title"] == "1 follow-up due" and fewer["read"] is True  # dealing with the newest one keeps it read
    newer = build(apps=[a, b, app("APP-004", platform="Direct Email", applied="2026-11-18")], read=seen)[0]
    assert newer["title"] == "3 follow-ups due" and newer["read"] is False


def test_read_marks_older_than_the_keep_window_are_pruned():
    now = datetime(2026, 11, 26, tzinfo=timezone.utc)
    kept = feed.prune_read({"old": "2026-06-01T00:00:00+00:00", "new": "2026-11-20T00:00:00+00:00"}, now)
    assert list(kept) == ["new"]


def test_summaries_are_tidied_for_display():
    items = build([email("r", "Recruiter Reply", summary="------------------ Thanks͏ ‌͏ for applying ͏ ‌ ")])
    assert items[0]["detail"] == "Thanks for applying"


# ---- activity ------------------------------------------------------------------------------------------------------


def log(i, actor, action, changes=None, at="2026-11-25T08:00:00+00:00", code="APP-001"):
    return {"id": i, "app_code": code, "actor": actor, "action": action, "changes": changes or {}, "created_at": at}


def test_activity_feed_events_and_order():
    apps = {"APP-001": app("APP-001")}
    events = feed.build_activity(
        log=[log(1, "claude", "created", at="2026-11-10T08:00:00+00:00"),
             log(2, "user", "updated", {"status": {"from": "Waiting for Reply", "to": "Under Review"}}, at="2026-11-20T08:00:00+00:00"),
             log(3, "app", "updated", {"follow_up_count": {"from": 0, "to": 1}, "last_follow_up_date": {}}, at="2026-11-21T08:00:00+00:00"),
             log(4, "app", "updated", {"gmail_thread_ids": {"from": [], "to": ["t"]}, "updated_by": {}}, at="2026-11-22T08:00:00+00:00"),
             log(5, "claude", "updated", {"follow_up_count": {"from": 2, "to": 1}}, at="2026-11-23T08:00:00+00:00")],
        emails=[email("in1", "Interview", at="2026-11-24T08:00:00+00:00"), email("out1", None, direction="out", at="2026-11-19T08:00:00+00:00"),
                email("junk", "Irrelevant", at="2026-11-24T09:00:00+00:00")],
        reviews=[{"id": 9, "type": "unmatched_email", "app_code": "APP-001", "status": "approved", "payload": {}, "resolved_at": "2026-11-25T10:00:00+00:00"}],
        apps=apps, limit=50)
    assert [(e["kind"], e["actor"]) for e in events] == [
        ("review", "user"), ("email_in", "email"), ("edit", "claude"), ("followup", "app"),
        ("status", "user"), ("email_out", "user"), ("created", "claude")]
    assert events[2]["title"] == "Follow-up count corrected (2 → 1)" and events[4]["title"] == "Status: Waiting for Reply → Under Review"
    assert all(e["company"] == "Globex" for e in events)


def test_activity_events_carry_a_group_key_for_collapsing():
    apps = {f"APP-00{i}": app(f"APP-00{i}") for i in range(1, 4)}
    events = feed.build_activity(
        log=[log(i, "claude", "updated", {"follow_up_count": {"from": 1, "to": 0}}, code=f"APP-00{i}", at=f"2026-11-25T08:0{i}:00+00:00")
             for i in range(1, 4)] + [log(9, "user", "updated", {"follow_up_count": {"from": 0, "to": 1}}, at="2026-11-25T09:00:00+00:00")],
        emails=[], reviews=[], apps=apps, limit=50)
    assert [e["group"] for e in events] == ["followup_recorded", "followup_corrected", "followup_corrected", "followup_corrected"]
    assert events[1]["group_title"].format(n=3) == "Claude corrected follow-up counts on 3 applications"
    assert events[0]["group_title"].format(n=2) == "You recorded follow-ups on 2 applications"


def test_rows_from_the_initial_import_read_as_imported():
    events = feed.build_activity(log=[log(1, "claude", "created"), log(2, "user", "created", code="APP-002"), log(3, "app", "created", code="APP-003")],
                                 emails=[], reviews=[], apps={}, limit=10)
    titles = {e["id"]: e["title"] for e in events}
    assert titles == {"log:1": "Imported from tracker sheet", "log:2": "Application added", "log:3": "Application added"}


def test_activity_limit():
    events = feed.build_activity(log=[log(i, "app", "created", at=f"2026-11-{10 + i:02d}T08:00:00+00:00") for i in range(10)],
                                 emails=[], reviews=[], apps={}, limit=3)
    assert len(events) == 3 and events[0]["id"] == "log:9"


# ---- text tidying --------------------------------------------------------------------------------------------------


def test_tidy_and_clean_body_remove_invisible_padding_and_separators():
    assert tidy("------------------------- Thank you so much") == "Thank you so much"
    assert tidy("​͏­ ") is None
    assert clean_body("Hello ͏ ‌͏​ world", None) == "Hello world"


def test_an_email_waiting_in_needs_review_is_one_notification_not_two():
    unmatched = {"id": 3, "type": "unmatched_email", "app_code": None, "gmail_message_id": "amb",
                 "payload": {"subject": "Your profile", "from": "Daniel Okafor <daniel@agency.example>"},
                 "reason": "two candidates", "created_at": "2026-11-25T09:00:00+00:00"}
    items = build([email("amb", "Recruiter Reply", frm="Daniel Okafor <daniel@agency.example>", app_code=None)], reviews=[unmatched])
    assert [i["id"] for i in items] == ["review:3"]
    assert items[0]["title"] == "E-mail needs matching · Daniel Okafor" and items[0]["href"] == "/review#item-3"
