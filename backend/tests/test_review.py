"""Needs review: every action on every item type, against an in-memory store."""
import pytest

from app import review


def app_row(code="APP-001", status="Waiting for Reply", threads=("t0",), locked=False, last="2026-11-10", **kw):
    return {"app_code": code, "company": "Globex", "role": "AI Engineer", "status": status, "gmail_thread_ids": list(threads),
            "status_locked": locked, "last_update_date": last, "latest_reply_summary": None, "updated_at": f"{code}-v1", **kw}


def email(mid="m1", thread="tx", cls="Rejection", at="2026-11-20T08:00:00+00:00", direction="in", summary="They declined."):
    return {"gmail_message_id": mid, "gmail_thread_id": thread, "classification": cls, "received_at": at,
            "direction": direction, "summary": summary, "app_code": None}


class Store:
    def __init__(self, items, apps, emails):
        self.items = {i["id"]: dict(i) for i in items}
        self.apps = {a["app_code"]: dict(a) for a in apps}
        self.emails = {e["gmail_message_id"]: dict(e) for e in emails}
        self.updates, self.inserts, self.cleared = [], [], []
        self.race_on = set()
        self._n = 1

    def get_item(self, i):
        return self.items.get(i)

    def close_item(self, i, status):
        if self.items[i]["status"] != "open":
            return False
        self.items[i].update(status=status, resolved_at="now")
        return True

    def get_email(self, mid):
        return self.emails.get(mid)

    def link_email(self, mid, code):
        self.emails[mid]["app_code"] = code

    def clear_needs_review_if_done(self, mid):
        self.cleared.append(mid)

    def get_app(self, code):
        return dict(self.apps[code]) if code in self.apps else None

    def update_app(self, code, changes, expected):
        self.updates.append((code, dict(changes)))
        if code in self.race_on or self.apps[code]["updated_at"] != expected:
            return None
        self._n += 1
        self.apps[code].update(changes, updated_at=f"{code}-v{self._n}", updated_by="user")
        return dict(self.apps[code])

    def insert_app(self, data):
        code = f"APP-{170 + len(self.inserts)}"
        row = {"app_code": code, "updated_at": f"{code}-v1", "status": "Waiting for Reply", **data}
        self.inserts.append(row)
        self.apps[code] = row
        return row


def item(kind, i=1, app_code=None, mid="m1", **payload):
    return {"id": i, "type": kind, "status": "open", "app_code": app_code, "gmail_message_id": mid, "payload": payload}


# ---- unmatched e-mail ----------------------------------------------------------------------------------------------


def test_approving_an_unmatched_reply_attaches_it_and_applies_its_status():
    s = Store([item("unmatched_email", suggested_app_code="APP-001")], [app_row()], [email()])
    out = review.resolve(s, 1, "approve")
    a = s.apps["APP-001"]
    assert out["status"] == "approved" and out["app_code"] == "APP-001"
    assert a["status"] == "Rejected" and a["gmail_thread_ids"] == ["t0", "tx"] and a["last_update_date"] == "2026-11-20"
    assert a["latest_reply_summary"] == "They declined." and a["updated_by"] == "user"
    assert s.emails["m1"]["app_code"] == "APP-001" and s.items[1]["status"] == "approved" and s.cleared == ["m1"]


def test_approving_without_a_suggestion_asks_you_to_pick_one():
    s = Store([item("unmatched_email")], [app_row()], [email()])
    with pytest.raises(review.ReviewError, match="Choose an application"):
        review.resolve(s, 1, "approve")
    assert s.items[1]["status"] == "open"


def test_reassign_attaches_to_the_application_you_pick():
    s = Store([item("unmatched_email", suggested_app_code="APP-001")], [app_row(), app_row("APP-002", threads=())],
              [email(cls="Interview")])
    review.resolve(s, 1, "reassign", app_code="APP-002")
    assert s.apps["APP-002"]["status"] == "Interview Scheduled" and s.apps["APP-001"]["status"] == "Waiting for Reply"
    assert s.items[1]["status"] == "reassigned" and s.emails["m1"]["app_code"] == "APP-002"


def test_attaching_never_moves_a_status_backwards_or_touches_a_locked_one():
    s = Store([item("unmatched_email", suggested_app_code="APP-001")], [app_row(status="Interview Scheduled")],
              [email(cls="Recruiter Reply")])
    review.resolve(s, 1, "approve")
    assert s.apps["APP-001"]["status"] == "Interview Scheduled"
    s2 = Store([item("unmatched_email", suggested_app_code="APP-001")], [app_row(locked=True)], [email()])
    review.resolve(s2, 1, "approve")
    assert s2.apps["APP-001"]["status"] == "Waiting for Reply" and s2.apps["APP-001"]["gmail_thread_ids"] == ["t0", "tx"]


def test_attaching_an_acknowledgement_links_it_and_nothing_more():
    s = Store([item("unmatched_email", suggested_app_code="APP-001")], [app_row()], [email(cls="Auto-ack")])
    review.resolve(s, 1, "approve")
    assert s.updates == [("APP-001", {"gmail_thread_ids": ["t0", "tx"]})]


def test_an_older_reply_does_not_overwrite_the_latest_one():
    s = Store([item("unmatched_email", suggested_app_code="APP-001")], [app_row(last="2026-11-22")], [email(at="2026-11-12T08:00:00+00:00")])
    review.resolve(s, 1, "approve")
    a = s.apps["APP-001"]
    assert a["last_update_date"] == "2026-11-22" and a["latest_reply_summary"] is None


# ---- blocked status change -----------------------------------------------------------------------------------------


def test_approving_a_blocked_change_applies_it_even_to_a_locked_row_and_keeps_the_lock():
    s = Store([item("blocked_status_change", app_code="APP-001", suggested_status="Interview Scheduled")], [app_row(locked=True)], [email()])
    review.resolve(s, 1, "approve")
    a = s.apps["APP-001"]
    assert a["status"] == "Interview Scheduled" and a["status_locked"] is True
    assert s.updates == [("APP-001", {"status": "Interview Scheduled"})]


# ---- conflict ------------------------------------------------------------------------------------------------------


def test_approving_a_conflict_reapplies_on_top_of_the_current_row_and_merges_threads():
    current = app_row(threads=("t0", "claude-added"))
    s = Store([item("conflict", app_code="APP-001", proposed_changes={"status": "Rejected", "gmail_thread_ids": ["t0", "tx"],
                                                                        "updated_by": "app"})], [current], [email()])
    review.resolve(s, 1, "approve")
    a = s.apps["APP-001"]
    assert a["status"] == "Rejected" and a["gmail_thread_ids"] == ["t0", "claude-added", "tx"]
    assert "updated_by" not in s.updates[0][1]  # only writable columns are passed on


def test_a_conflict_cannot_be_reassigned():
    s = Store([item("conflict", app_code="APP-001")], [app_row()], [email()])
    with pytest.raises(review.ReviewError):
        review.resolve(s, 1, "reassign", app_code="APP-001")


# ---- new application -----------------------------------------------------------------------------------------------


def test_approving_a_new_application_creates_it_from_your_edited_draft_and_links_the_email():
    s = Store([item("new_application", draft={"company": "Hooli"})], [app_row()], [email(cls="Application Confirmation", thread="tnew")])
    out = review.resolve(s, 1, "approve", application={"company": "Hooli", "role": "ML Engineer", "platform": "LinkedIn"})
    (new,) = s.inserts
    assert new["company"] == "Hooli" and new["gmail_thread_ids"] == ["tnew"] and out["app_code"] == new["app_code"]
    assert s.emails["m1"]["app_code"] == new["app_code"]


def test_a_new_application_needs_the_form():
    s = Store([item("new_application")], [], [email()])
    with pytest.raises(review.ReviewError, match="Fill in"):
        review.resolve(s, 1, "approve")


def test_a_new_application_that_already_exists_is_reassigned_instead():
    s = Store([item("new_application")], [app_row()], [email(cls="Application Confirmation")])
    review.resolve(s, 1, "reassign", app_code="APP-001")
    assert s.inserts == [] and s.emails["m1"]["app_code"] == "APP-001"


# ---- dismiss, races, errors ----------------------------------------------------------------------------------------


def test_dismiss_changes_nothing_but_the_item():
    s = Store([item("unmatched_email", suggested_app_code="APP-001")], [app_row()], [email()])
    review.resolve(s, 1, "dismiss")
    assert s.updates == [] and s.items[1]["status"] == "dismissed" and s.emails["m1"]["app_code"] is None


def test_an_item_cannot_be_resolved_twice():
    s = Store([item("unmatched_email", suggested_app_code="APP-001")], [app_row()], [email()])
    review.resolve(s, 1, "dismiss")
    with pytest.raises(review.ReviewError) as e:
        review.resolve(s, 1, "approve")
    assert e.value.status == 409


def test_an_application_changed_elsewhere_is_a_409_and_the_item_stays_open():
    s = Store([item("unmatched_email", suggested_app_code="APP-001")], [app_row()], [email()])
    s.race_on.add("APP-001")
    with pytest.raises(review.ReviewError) as e:
        review.resolve(s, 1, "approve")
    assert e.value.status == 409 and s.items[1]["status"] == "open" and s.emails["m1"]["app_code"] is None


def test_unknown_items_and_actions():
    s = Store([], [], [])
    with pytest.raises(review.ReviewError) as e:
        review.resolve(s, 99, "dismiss")
    assert e.value.status == 404
    with pytest.raises(review.ReviewError):
        review.resolve(s, 99, "delete")
