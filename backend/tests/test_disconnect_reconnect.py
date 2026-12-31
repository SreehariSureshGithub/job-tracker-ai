"""Connecting again (brief 04, part 4): the next sync reads everything since the last completed one, however long ago. Nothing twice, nothing skipped, no
question asked again, and a sync after that changes nothing."""
import copy
import re
from collections import Counter
from datetime import datetime, timedelta

import pytest
from disconnect_support import (
    CURSOR, four_mails, hours_ago, mail_results, question, rejection, results_after, tracked_two, unsure, world, writes,  # noqa: F401
)
from people_db import shown

FIRST = ["m1", "m2", "m3", "m4"]
pauses = pytest.mark.parametrize("days", [3, 92], ids=["3 days", "3 months"])


def lasting(w):
    """Everything a further sync could change: all but its own cursor, and when it last wrote down the same thing. (Not who is signed in.)"""
    tables = {t: rows for t, rows in w.db.everything().items() if t not in ("users", "sessions", "sign_ins")}
    tables["sync_state"] = [(r["key"], r["value"]) for r in tables["sync_state"] if r["key"] not in (CURSOR, "last_history_id")]
    return tables


def before_the_pause(w):
    w.fill(*tracked_two())
    w.google.add(*four_mails())
    w.connected()
    return w.clean_sync()["last_sync_at"]


def away(w, days):
    """Disconnected an hour after the last sync, with mail arriving all the time. Returns when, and the mails that arrived."""
    synced = w.clock.now
    w.clock.now += timedelta(hours=1)
    w.disconnect()
    later = synced + timedelta(days=days)
    mails = [question("n1", at=synced + timedelta(minutes=20), who="Nadia Holt", domain="larkfield.example"),  # after the sync, before the disconnect
             unsure("n2", at=synced + timedelta(hours=2)),
             question("n3", at=synced + (later - synced) / 2, who="Piet Rook", domain="mossend.example"),
             rejection("n4", at=later - timedelta(minutes=30))]
    w.google.add(*mails)
    w.google.calls.clear()
    w.later(days=days, hours=-1)
    assert w.clock.now == later
    return mails


@pauses
def test_the_first_sync_reads_back_to_the_last_completed_one(world, days):  # noqa: F811
    cursor = datetime.fromisoformat(before_the_pause(world))
    away(world, days)
    assert world.connect() == "connected"
    world.google.calls.clear()
    world.clean_sync()
    after = int(re.search(r"after:(\d+)", world.google.asked("list")[0]).group(1))
    assert cursor.timestamp() - 86400 <= after <= cursor.timestamp()  # and not the whole mailbox again


@pauses
def test_nothing_is_skipped_and_nothing_is_read_twice(world, days):  # noqa: F811
    before_the_pause(world)
    old = {i: dict(e) for i, e in world.db.emails.items()}
    questions = {r["id"]: copy.deepcopy(r) for r in world.db.reviews}
    away(world, days)
    assert world.db.emails == old  # nothing arrives while disconnected
    world.connect()
    world.google.calls.clear()
    st = world.clean_sync()
    ids = [e["gmail_message_id"] for e in world.db.tables["emails"]]
    assert sorted(ids) == sorted([*FIRST, "n1", "n2", "n3", "n4"]) and st["job"]["summary"]["new_messages"] == 4
    assert {i: world.db.emails[i] for i in FIRST} == old  # what was there is as it was
    fetched = Counter(i for ids in world.google.asked("fetch") for i in ids)
    assert all(fetched[n] == 1 for n in ("n1", "n2", "n3", "n4")) and not set(fetched) & {"m1", "m2"}
    assert {r["id"]: r for r in world.db.reviews if r["id"] in questions} == questions
    about = Counter(r["gmail_message_id"] for r in world.db.reviews)
    assert about == {"m3": 1, "m4": 1, "n1": 1, "n2": 1, "n3": 1}  # m4 and n2: could not be read, and the server has no key
    assert Counter(a["company"] for a in world.db.apps.values()) == {"Globex": 1, "Initech": 1, "Palm Circuit": 1}


@pauses
def test_a_second_sync_changes_nothing(world, days):  # noqa: F811
    before_the_pause(world)
    away(world, days)
    world.connect()
    world.clean_sync()
    after = lasting(world)
    world.clock.now += timedelta(minutes=10)
    world.google.calls.clear()
    assert world.clean_sync()["job"]["summary"]["new_messages"] == 0
    assert lasting(world) == after and world.google.asked("fetch") == []


def test_what_you_dismissed_is_not_asked_again(world):  # noqa: F811
    before_the_pause(world)
    assert {r["gmail_message_id"] for r in world.db.open_reviews} == {"m3", "m4"}
    items = list(world.db.open_reviews)
    away(world, 92)
    for item in items:
        world.post(f"/review/{shown(item['id'])}/resolve", {"action": "dismiss"})  # while disconnected
    world.connect()
    world.clean_sync()
    world.clean_sync()
    assert Counter(r["gmail_message_id"] for r in world.db.open_reviews) == {"n1": 1, "n2": 1, "n3": 1}


@pauses
def test_mail_waiting_for_the_ai_waits_through_the_pause_and_is_then_read(world, days):  # noqa: F811
    before_the_pause(world)
    waiting = {i for i, e in world.db.emails.items() if e["summary_source"] == "pending"}
    assert waiting == {"m3", "m4"}
    world.disconnect()
    world.use_ai()
    world.google.calls.clear()
    world.later(days=days)
    assert world.post("/sync", status=202)["started"] is False
    assert {i for i, e in world.db.emails.items() if e["summary_source"] == "pending"} == waiting and world.google.asked("gemini") == []
    world.connect()
    world.clean_sync()
    assert len(world.google.asked("gemini")) == 2 and len(world.db.tables["ai_usage"]) == 2
    assert {world.db.emails[i]["summary_source"] for i in waiting} == {"ai"}
    assert Counter(r["gmail_message_id"] for r in world.db.open_reviews)["m3"] == 1  # still the one question about it
    assert not [r for r in world.db.open_reviews if r["type"] == "unsure_email"]  # and none that says nobody could read it
    after = lasting(world)
    world.clean_sync()
    assert len(world.google.asked("gemini")) == 2 and lasting(world) == after


def test_after_a_stopped_sync_and_three_months_the_tracker_is_what_it_would_have_been(world):  # noqa: F811
    """The sync before the pause got as far as the second of four mails. The cursor is where the last complete sync left it: nowhere."""
    world.fill(*tracked_two())
    world.google.add(*four_mails())
    world.connected()
    point = world.db.hold("after", writes("emails", gmail_message_id="m2"))
    world.start_sync()
    world.disconnect_during(point, answer_within=0.2)
    assert set(world.db.emails) == {"m1", "m2"} and world.db.state(CURSOR) is None
    world.later(days=92)
    late = rejection("n1", at=hours_ago(3, world.clock.now))
    world.google.add(late)
    world.connect()
    world.clean_sync()

    def facts(tables):
        """Without the moments of writing, which differ."""
        return ({e["gmail_message_id"]: (e["app_code"], e["classification"], e["summary"], e["needs_review"]) for e in tables["emails"]},
                [(a["company"], a["role"], a["status"], a["gmail_thread_ids"]) for a in tables["applications"]],
                [(r["type"], r["gmail_message_id"], r["status"]) for r in tables["review_items"]])

    whole = results_after(tracked_two(), [*four_mails(), late], world.clock)
    assert facts(mail_results(world.db.tables)) == facts(whole)


def test_a_connection_that_never_synced_starts_at_the_first_application(world):  # noqa: F811
    world.fill(*tracked_two())
    world.google.add(*four_mails())
    world.disconnected()
    world.later(days=92)
    world.connect()
    world.clean_sync()
    assert set(world.db.emails) == set(FIRST)


def test_the_browser_connects_disconnects_and_connects_in_a_row(world):  # noqa: F811
    """Three times over in one sitting: each connection is a new one and each sync works."""
    world.fill(*tracked_two())
    world.google.add(*four_mails())
    world.sign_in()
    ids = set()
    for _ in range(3):
        assert world.connect() == "connected" and world.gmail()["state"] == "connected"
        ids.add(world.db.state("gmail_connection")["id"])
        world.clean_sync()
        assert world.disconnect()["state"] == "disconnected"
    assert len(ids) == 3 and len(world.db.emails) == 4 and [r["gmail_message_id"] for r in world.db.reviews] == ["m3", "m4"]
