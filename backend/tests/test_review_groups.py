"""Needs review: groups, several jobs from one e-mail, bulk create/dismiss and reading the e-mail. No engine needed."""
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from people_db import shown
from phase1_support import OWNER, MemDB

from app import config, gmail, review
from app import db as dbmod

RECEIVED = "2026-12-07T06:00:00+00:00"


def mail(mid="m1", cls="Auto-ack", summary="Three applications were sent.", **kw):
    return {"gmail_message_id": mid, "gmail_thread_id": f"t-{mid}", "app_code": None, "from_address": "Jobs <jobs@board.example>",
            "subject": "Your applications", "received_at": RECEIVED, "classification": cls, "confidence": 0.9, "summary": summary,
            "summary_source": "rules", "direction": "in", "needs_review": True, **kw}


def draft_item(i, company="Globex", role="AI Engineer", *, mid="m1", first=False, **draft):
    """An item as intake writes it for one e-mail with several jobs: only the first also has gmail_message_id."""
    return {"id": i, "type": "new_application", "status": "open", "app_code": None, "reason": "Not on your list.",
            "gmail_message_id": mid if first else None, "created_at": RECEIVED,
            "payload": {"source_message_id": mid, "source_thread_id": f"t-{mid}", "received_at": RECEIVED,
                        "draft": {"company": company, "role": role, "platform": "LinkedIn", **draft}}}


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "true")
    monkeypatch.setenv("ALLOWED_EMAIL", OWNER)
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:3000")
    monkeypatch.delenv("DEMO_MODE", raising=False)
    config.get_settings.cache_clear()
    db = MemDB()
    monkeypatch.setattr(dbmod, "_real_client", lambda: db)
    from app.main import app

    yield db, TestClient(app, headers={"Origin": "http://localhost:3000"})
    config.get_settings.cache_clear()


def connect_gmail(db):
    """A stored token: without one there is no attempt to read from Gmail. (What it says does not matter: the credentials are faked.)"""
    db.tables["sync_state"] = [{"key": "gmail_refresh_token", "value": {"v": 1, "ciphertext": "x"}, "updated_at": RECEIVED}]


def apps(db):
    return {a["app_code"]: a for a in db.tables["applications"]}


@pytest.mark.parametrize("item, group", [
    ({"type": "new_application", "payload": {"group": "duplicate"}}, "duplicate"),
    ({"type": "unmatched_email", "app_code": "APP-001", "payload": {}}, "answer"),
    ({"type": "unmatched_email", "app_code": None, "payload": {"classification": "Interview"}}, "answer"),
    ({"type": "unmatched_email", "app_code": None, "payload": {"classification": "Rejection"}}, "other"),
    ({"type": "blocked_status_change", "app_code": "APP-001", "payload": {}}, "other"),
])
def test_items_written_before_groups_get_one_from_what_they_are(item, group):
    assert review.group_of(item) == group


def test_the_list_counts_the_groups_and_finds_the_shared_email(site):
    db, http = site
    db.tables["emails"] = [mail()]
    second = draft_item(2, "Initech")
    second["payload"].update(group="unconfirmed", deadline="2026-12-12")
    db.tables["review_items"] = [draft_item(1, first=True), second, draft_item(3, role=None)]
    out = http.get("/review").json()
    assert out["groups"] == {"answer": 0, "duplicate": 0, "unconfirmed": 1, "other": 2} and out["total"] == 3
    by_id = {i["id"]: i for i in out["items"]}
    assert all(i["email"]["gmail_message_id"] == "m1" for i in by_id.values())
    assert by_id[shown(2)]["deadline"] == "2026-12-12" and by_id[shown(1)]["deadline"] is None
    assert [by_id[shown(n)]["can_create"] for n in (1, 2, 3)] == [True, True, False]


def test_bulk_create_from_one_shared_email_links_it_to_none_of_them(site):
    db, http = site
    db.tables["emails"] = [mail()]
    db.tables["review_items"] = [draft_item(1, first=True), draft_item(2, "Initech"), draft_item(3, role="")]
    out = http.post("/review/bulk", json={"ids": [shown(n) for n in (1, 2, 3, 3, 99)], "action": "create"}).json()
    assert [(r["id"], r["ok"]) for r in out["results"]] == [(shown(1), True), (shown(2), True), (shown(3), False), (shown(99), False)]
    assert out["done"] == 2 and out["failed"] == 2 and all(r["error"] for r in out["results"] if not r["ok"])
    assert [(a["company"], a["date_applied"], a["updated_by"]) for a in apps(db).values()] == [
        ("Globex", "2026-12-07", "user"), ("Initech", "2026-12-07", "user")]
    assert all(not a.get("gmail_thread_ids") for a in apps(db).values())
    assert db.tables["emails"][0]["app_code"] is None
    assert db.tables["emails"][0]["needs_review"] is True  # the third job still waits
    assert http.post("/review/bulk", json={"ids": [shown(3)], "action": "dismiss"}).json()["done"] == 1
    assert db.tables["emails"][0]["needs_review"] is False


def test_attaching_one_job_of_a_shared_email_does_not_link_its_thread(site):
    db, http = site
    db.tables["emails"] = [mail(cls="Rejection", summary="They declined.")]
    db.tables["review_items"] = [draft_item(1, first=True)]
    db.tables["applications"] = [{"app_code": "APP-001", "company": "Globex", "role": "AI Engineer", "status": "Waiting for Reply",
                                  "platform": "LinkedIn", "date_applied": "2026-12-01",
                                  "gmail_thread_ids": [], "status_locked": False, "last_update_date": "2026-12-01",
                                  "updated_at": RECEIVED, "updated_by": "app"}]
    r = http.post(f"/review/{shown(1)}/resolve", json={"action": "reassign", "app_code": "APP-001"})
    assert r.status_code == 200, r.text
    a = apps(db)["APP-001"]
    assert a["status"] == "Rejected" and a["gmail_thread_ids"] == [] and db.tables["emails"][0]["app_code"] is None


def test_a_draft_made_from_a_rejection_keeps_what_the_mail_said(site):
    db, http = site
    db.tables["emails"] = [mail(cls="Rejection", summary="They declined.")]
    item = draft_item(1, first=True, status="Rejected", date_applied="2026-11-30")
    del item["payload"]["source_message_id"]  # the e-mail's only job
    db.tables["review_items"] = [item]
    assert http.post("/review/bulk", json={"ids": [shown(1)], "action": "create"}).json()["done"] == 1
    (a,) = apps(db).values()
    assert (a["status"], a["date_applied"], a["last_update_date"], a["latest_reply_summary"]) == (
        "Rejected", "2026-11-30", "2026-12-07", "They declined.")
    assert a["gmail_thread_ids"] == ["t-m1"] and db.tables["emails"][0]["app_code"] == a["app_code"]


def test_the_email_is_read_from_gmail_cleaned_and_masked(site, monkeypatch):
    db, http = site
    db.tables["emails"] = [mail()]
    db.tables["review_items"] = [draft_item(1, first=True)]
    connect_gmail(db)
    meta = gmail.MailMeta("m1", "t-m1", "Priya <priya@globex.example>", "Your code", datetime(2026, 12, 7, 6, tzinfo=timezone.utc), [])
    body = gmail.MailBody("Your verification code is 482913. See you Tuesday.", None)
    monkeypatch.setattr(gmail, "get_credentials", lambda *a: object())
    monkeypatch.setattr(gmail, "gmail_service", lambda creds: object())
    monkeypatch.setattr(gmail.GmailSource, "fetch_full", lambda self, ids: {"m1": (meta, body)})
    before = [dict(e) for e in db.tables["emails"]]
    out = http.get(f"/review/{shown(1)}/email").json()
    assert out["source"] == "gmail" and out["gmail_connected"] is True and out["from"].startswith("Priya") and "Tuesday" in out["text"]
    assert "482913" not in out["text"] and db.tables["emails"] == before and not db.tables["activity_log"]


def test_when_gmail_cannot_be_read_the_stored_summary_is_shown(site, monkeypatch):
    db, http = site
    db.tables["emails"] = [mail()]
    db.tables["review_items"] = [draft_item(2)]
    connect_gmail(db)

    def unreadable(*a):
        raise RuntimeError("unreadable")

    monkeypatch.setattr(gmail, "get_credentials", unreadable)
    out = http.get(f"/review/{shown(2)}/email").json()
    assert out == {"subject": "Your applications", "from": "Jobs <jobs@board.example>", "received_at": RECEIVED,
                   "text": "Three applications were sent.", "source": "summary", "gmail_connected": True}
    assert http.get(f"/review/{shown(99)}/email").status_code == 404


def test_marking_an_answer_item_done_changes_nothing_on_its_application(site):
    db, http = site
    db.tables["emails"] = [mail(cls="Interview", app_code="APP-001")]
    db.tables["applications"] = [{"app_code": "APP-001", "company": "Globex", "role": "AI Engineer", "status": "Rejected",
                                  "platform": "LinkedIn", "date_applied": "2026-12-01",
                                  "gmail_thread_ids": [], "status_locked": False, "last_update_date": "2026-12-01",
                                  "updated_at": RECEIVED, "updated_by": "user"}]
    db.tables["review_items"] = [{"id": 1, "type": "unmatched_email", "status": "open", "app_code": "APP-001",
                                  "gmail_message_id": "m1", "payload": {"group": "answer"}, "created_at": RECEIVED}]
    before = dict(apps(db)["APP-001"])
    assert http.post(f"/review/{shown(1)}/resolve", json={"action": "approve"}).status_code == 200
    assert apps(db)["APP-001"] == before and db.tables["review_items"][0]["status"] == "approved"
