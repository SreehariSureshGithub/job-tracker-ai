"""Disconnecting while a sync runs (brief 04, part 2): no half-written mail, and nothing written after the disconnect was answered.

The sync is stopped at a chosen point (`Hold`), Gmail is disconnected from a second tab, the sync goes on. `World.disconnect_during` checks for
every one of these tests that from the moment of the answer no statement reaches ANY table."""
import json
import threading

import pytest
from disconnect_support import (
    AWAY, CAUGHT_UP, CONNECTION, CURSOR, ERROR, OWNER, TOKEN, Hold, four_mails, hours_ago, mail, mail_results, results_after, tracked_two, until,
    logged, unsure, world, writes, writes_state,  # noqa: F401
)
from people_db import OWNER_ID

from app import gmail, sync

MAILS = ["m1", "m2", "m3", "m4"]


def ready(w, *mails):
    """Connected, with mail waiting to be read."""
    w.fill(*tracked_two())
    w.google.add(*(mails or four_mails()))
    w.connected()
    return w


def after_mails(w, n):
    return results_after(tracked_two(), four_mails()[:n], w.clock)


def mails_done(w, tables):
    """How many mails the stopped sync has written. Fails when one of them is not complete, or one is missing in between."""
    n = len(tables["emails"])
    assert mail_results(tables) == after_mails(w, n), f"after {n} mails the tracker does not hold what {n} mails say"
    return n


# ---- while a mail is being written -----------------------------------------------------------------------------------

INSIDE = {  # after this write the mail is not complete yet, or only just: (the write, which mail it belongs to)
    "the application it adds": (writes("applications", company="Palm Circuit"), 1),
    "its e-mail row": (writes("emails", gmail_message_id="m1"), 1),
    "its away line": (writes_state(AWAY), 1),
    "the application it changes": (writes("applications", status="Rejected"), 2),
    "the e-mail row after that": (writes("emails", gmail_message_id="m2"), 2),
    "an e-mail row that needs review": (writes("emails", gmail_message_id="m3"), 3),
    "its review item": (writes("review_items", gmail_message_id="m3"), 3),
    "an e-mail row nobody could read": (writes("emails", gmail_message_id="m4"), 4),
    "the question about it": (writes("review_items", gmail_message_id="m4"), 4),
}


@pytest.mark.parametrize("where", INSIDE)
def test_the_mail_being_written_is_finished_and_no_other_is_begun(world, where):  # noqa: F811
    match, number = INSIDE[where]
    ready(world)
    point = world.db.hold("after", match)
    world.start_sync()
    answer, early, tables = world.disconnect_during(point, answer_within=0.2)
    assert not early, "the disconnect was answered while a mail was half written"
    assert mails_done(world, tables) == number
    world.assert_calm(answer)
    assert world.db.state(CURSOR) is None and world.db.state(CAUGHT_UP) is None


def sent(mid, day, subject, company="initech"):
    return mail(mid, f"Alex Morgan <{OWNER}>", subject, "Dear team, please find my CV attached.", thread=f"t-{company}", labels=("SENT",),
                to=f"jobs@{company}.example", files=("Alex_Morgan_CV.pdf",), at=f"{day}T06:00:00+00:00")


def test_a_sent_follow_up_is_still_counted_after_connecting_again(world):  # noqa: F811
    """What a mail leaves to be done at the end of the sync is remembered with the mail."""
    ready(world, sent("s1", "2026-12-21", "Application for AI Engineer"), sent("s2", "2026-12-28", "Re: Application for AI Engineer"))
    point = world.db.hold("after", writes("emails", gmail_message_id="s2"))
    world.start_sync()
    answer, _, _ = world.disconnect_during(point, answer_within=0.2)
    world.assert_calm(answer)
    assert set(world.db.emails) == {"s1", "s2"} and world.db.apps["APP-002"]["follow_up_count"] == 0
    world.connect()
    world.clean_sync()
    assert (world.db.apps["APP-002"]["follow_up_count"], world.db.apps["APP-002"]["last_follow_up_date"]) == (1, "2026-12-28")


def test_counting_follow_ups_stops_half_way_and_is_done_again(world):  # noqa: F811
    """After the last mail: each count is a write of its own, and the ones that did not happen are remembered."""
    ready(world, *(sent(f"{c}{n}", day, subject, c) for c in ("globex", "initech")
                   for n, day, subject in ((1, "2026-12-21", "Application for AI Engineer"), (2, "2026-12-28", "Re: Application for AI Engineer"))))
    point = world.db.hold("after", writes("applications", follow_up_count=1))
    world.start_sync()
    answer, _, _ = world.disconnect_during(point, answer_within=0.2)
    world.assert_calm(answer)
    assert sorted(a["follow_up_count"] for a in world.db.apps.values()) == [0, 1] and world.db.state(CURSOR) is None
    world.connect()
    world.clean_sync()
    assert [(a["follow_up_count"], a["last_follow_up_date"]) for a in world.db.apps.values()] == [(1, "2026-12-28")] * 2


def test_clearing_old_junk_stops_too(world):  # noqa: F811
    """Before the first mail: stored mail that waits for the AI and turns out to be junk is closed, one write each."""
    ready(world)
    world.clean_sync()
    for mid in ("m3", "m4"):
        world.db.emails[mid]["subject"] = "10 new jobs for you: your daily job alert"
    point = world.db.hold("after", writes("emails", classification="Irrelevant"))
    world.start_sync()
    world.assert_calm(world.disconnect_during(point, answer_within=0.2)[0])
    assert sorted(world.db.emails[mid]["summary_source"] for mid in ("m3", "m4")) == ["pending", "rules"]


def test_how_far_a_sync_got_is_written_whole_or_not_at_all(world):  # noqa: F811
    ready(world)
    point = world.db.hold("after", writes_state(CURSOR))
    world.start_sync()
    _, early, _ = world.disconnect_during(point, answer_within=0.2)
    assert not early and world.db.state("last_history_id") and world.db.state(CAUGHT_UP)
    assert mails_done(world, world.db.everything()) == 4


# ---- while the sync waits for Gmail ----------------------------------------------------------------------------------


@pytest.mark.parametrize("in_flight", [False, True], ids=["Gmail refuses", "the answer still arrives"])
@pytest.mark.parametrize("call", ["refresh", "profile", "list", "headers", "fetch"])
def test_a_sync_waiting_for_gmail_writes_nothing_more(world, call, in_flight):  # noqa: F811
    """Withdrawing the permission makes Gmail refuse the running sync. That is not "please reconnect": it was on purpose."""
    ready(world)
    world.google.in_flight = in_flight
    before = mail_results(world.db.everything())
    point = world.google.hold(call)
    world.start_sync()
    answer, _, tables = world.disconnect_during(point)
    assert mail_results(tables) == before and answer["withdrawn"] is True
    world.assert_calm(answer)
    assert world.db.state(CURSOR) is None and world.db.state(CAUGHT_UP) is None


def test_the_second_chunk_is_not_begun(world):  # noqa: F811
    """40 mails to a chunk, 20 to a request."""
    ready(world, *(unsure(f"n{i:02d}", at=hours_ago(60 - i)) for i in range(45)))
    point = world.google.hold("fetch", nth=3)
    world.start_sync()
    answer, _, tables = world.disconnect_during(point)
    assert len(tables["emails"]) == 40
    world.assert_calm(answer)
    assert world.db.state(CURSOR) is None


def test_a_gmail_that_never_answers_does_not_hold_up_the_disconnect(world):  # noqa: F811
    ready(world)
    point = world.google.hold("fetch")
    world.start_sync()
    answer, early, _ = world.disconnect_during(point, answer_within=15)
    assert early, "the disconnect waited for a sync that hangs"
    assert answer["withdrawn"] is True
    world.assert_calm(answer)


# ---- while the AI is asked -------------------------------------------------------------------------------------------


def test_the_sync_is_over_when_the_disconnect_is_answered(world):  # noqa: F811
    """If Gmail answers in time. So that the page does not say "not connected" and "syncing" at once."""
    ready(world)
    point = world.google.hold("fetch")
    world.start_sync()
    point.wait()
    tab, out = world.same_browser(), {}

    def disconnect():
        out["r"] = tab.post("/gmail/disconnect")
        out["running"] = sync.is_running(OWNER_ID)

    t = threading.Thread(target=disconnect)
    t.start()
    until(lambda: (world.db.state(CONNECTION) or {}).get("disconnected_at"), "the disconnect was never written down")
    t.join(0.3)
    assert t.is_alive() and world.google.asked("revoke") == [], "it did not wait for the sync"
    point.release()
    t.join()
    assert out["r"].json()["state"] == "disconnected" and out["running"] is False


def test_the_ais_answer_comes_too_late(world):  # noqa: F811
    """Two mails are complete, the third is with the AI. Its answer is not stored any more, nor is the use of the AI."""
    ready(world)
    world.use_ai()
    point = world.google.hold("gemini")
    world.start_sync()
    answer, _, tables = world.disconnect_during(point)
    assert mails_done(world, tables) == 2 and tables["ai_usage"] == []
    assert len(world.google.asked("gemini")) == 1, "another mail was sent to the AI after the disconnect"
    world.assert_calm(answer)
    assert world.db.state(CURSOR) is None


def test_waiting_for_the_ais_rate_limit(world):  # noqa: F811
    """One call a minute: the third mail used it, the fourth waits. Disconnecting ends the wait."""
    ready(world)
    world.use_ai(rpm=1)
    world.start_sync()

    class NextMinute(Hold):
        def wait(self):
            until(lambda: (world.get("/sync/status")["job"]["ai_wait"] or {}).get("reason") == "minute", "the sync never waited")

        def release(self):
            world.clock.now = world.clock.now.replace(minute=5)

    answer, _, tables = world.disconnect_during(NextMinute())
    assert [e["gmail_message_id"] for e in tables["emails"]] == MAILS[:3] and tables["emails"][2]["summary_source"] == "ai"
    assert len(tables["ai_usage"]) == 1 and len(world.google.asked("gemini")) == 1
    world.assert_calm(answer)
    assert world.db.state(CURSOR) is None


# ---- at the end ------------------------------------------------------------------------------------------------------


def test_the_cursor_does_not_move_after_the_disconnect(world):  # noqa: F811
    """Every mail is written, only the summary and the cursor are left."""
    ready(world)
    point = world.db.hold("before", lambda st: st.op == "select" and st.table == "emails" and st.count == "exact")
    world.start_sync()
    answer, _, tables = world.disconnect_during(point)
    assert mails_done(world, tables) == 4
    world.assert_calm(answer)
    assert world.db.state(CURSOR) is None and world.db.state("last_history_id") is None and world.db.state(CAUGHT_UP) is None


def test_a_later_sync_keeps_the_cursor_of_the_last_complete_one(world):  # noqa: F811
    ready(world)
    first = world.clean_sync()["last_sync_at"]
    row = world.db.state_row(CURSOR)
    world.later(hours=3)
    world.google.add(unsure("m5", at=world.clock.now))
    point = world.google.hold("fetch")
    world.start_sync()
    world.disconnect_during(point)
    st = world.get("/sync/status")
    assert st["last_sync_at"] == first and world.db.state_row(CURSOR) == row and "m5" not in world.db.emails


# ---- races -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("round_", range(8))
def test_a_sync_and_a_disconnect_started_together(world, round_):  # noqa: F811
    ready(world)
    line, out = threading.Barrier(2), {}
    tabs = [world.same_browser(), world.same_browser()]

    def disconnect():
        line.wait()
        out["r"] = tabs[0].post("/gmail/disconnect")
        out["n"], out["db"] = len(world.db.statements), world.db.everything()

    def start():
        line.wait()
        out["s"] = tabs[1].post("/sync")

    both = [threading.Thread(target=f) for f in (disconnect, start)]
    [t.start() for t in both]
    [t.join() for t in both]
    world.join_sync()
    assert out["s"].status_code == 202 and out["r"].status_code == 200
    late = world.db.statements[out["n"]:]
    assert not late, [(s.table, s.payload) for s in late]
    assert not world.db.state(ERROR) and not world.db.state(TOKEN)
    assert mails_done(world, world.db.everything()) <= 4
    assert world.gmail()["state"] == "disconnected" and world.get("/sync/status")["last_error"] is None


def test_a_sync_asked_for_while_disconnecting_does_not_start(world):  # noqa: F811
    ready(world)
    slow = world.google.hold("revoke")
    tab, out = world.same_browser(), {}
    t = threading.Thread(target=lambda: out.update(r=tab.post("/gmail/disconnect")))
    t.start()
    slow.wait()
    answer = world.post("/sync", status=202)
    slow.release()
    t.join()
    world.join_sync()
    assert answer["started"] is False and out["r"].json()["withdrawn"] is True
    assert world.db.emails == {} and world.google.asked("list") == []


@pytest.mark.parametrize("where", ["between two chunks", "before the cursor"])
def test_a_disconnect_handled_by_another_process_is_noticed(world, where):  # noqa: F811
    """The other process can only leave its record in the database."""
    ready(world, *(unsure(f"n{i:02d}", at=hours_ago(60 - i)) for i in range(45)))
    if where == "between two chunks":
        point = world.google.hold("fetch")
        world.google.in_flight = True
    else:
        point = world.db.hold("before", lambda st: st.op == "select" and st.table == "emails" and st.count == "exact")
    world.start_sync()
    point.wait()
    record = {**world.db.state(CONNECTION), "disconnected_at": world.clock.now.isoformat(), "paused_on": world.clock.day, "withdrawn": True}
    with world.db.lock:
        world.db.put_state(TOKEN, {})
        world.db.put_state(CONNECTION, record)
    point.release()
    world.join_sync()
    assert len(world.db.emails) <= (40 if where == "between two chunks" else 45)
    assert len(world.google.asked("fetch")) == (2 if where == "between two chunks" else 3)
    assert world.db.state(CONNECTION) == record and not world.db.state(CAUGHT_UP)
    world.assert_calm(world.gmail())
    assert world.db.state(CURSOR) is None


def gone_elsewhere(w):
    """Another process disconnects: all this one can see of it is the record."""
    with w.db.lock:
        w.db.put_state(TOKEN, {})
        w.db.put_state(CONNECTION, {**w.db.state(CONNECTION), "disconnected_at": w.clock.now.isoformat(), "paused_on": w.clock.day, "withdrawn": True})


def test_another_processs_disconnect_is_noticed_before_the_follow_ups_are_counted(world):  # noqa: F811
    ready(world, sent("s1", "2026-12-21", "Application for AI Engineer"), sent("s2", "2026-12-28", "Re: Application for AI Engineer"))
    point = world.db.hold("after", writes("emails", gmail_message_id="s2"))
    world.start_sync()
    point.wait()
    gone_elsewhere(world)
    point.release()
    world.join_sync()
    assert world.db.apps["APP-002"]["follow_up_count"] == 0 and world.db.state("followups_dirty")["codes"] == ["APP-002"]
    world.assert_calm(world.gmail())


def test_another_processs_disconnect_is_noticed_before_old_mail_is_read_again(world):  # noqa: F811
    ready(world)
    world.clean_sync()  # without AI: m3 and m4 wait for it
    world.use_ai()
    world.google.calls.clear()
    world.google.in_flight = True
    point = world.google.hold("list")
    world.start_sync()
    point.wait()
    gone_elsewhere(world)
    point.release()
    world.join_sync()
    assert world.google.asked("fetch") == [] and world.google.asked("gemini") == []
    world.assert_calm(world.gmail())


def test_the_refusal_after_another_processs_disconnect_is_no_error(world):  # noqa: F811
    """This process was not told: it only sees Google refuse the token that the other one withdrew."""
    ready(world)
    point = world.google.hold("fetch")
    world.start_sync()
    point.wait()
    gone_elsewhere(world)
    world.google.end_permission(OWNER)
    point.release()
    world.join_sync()
    assert world.db.emails == {}
    world.assert_calm(world.gmail())


def test_an_error_being_recorded_while_you_disconnect(world):  # noqa: F811
    """The sync has failed by itself; its error must not arrive after the disconnect, to be shown with the next connection."""
    ready(world)
    world.mp.setattr(gmail.GmailSource, "list_refs", lambda *a, **k: 1 / 0)
    point = world.db.hold("before", writes_state(ERROR))
    world.start_sync()
    world.disconnect_during(point)


# ---- afterwards ------------------------------------------------------------------------------------------------------


def test_after_a_stopped_sync_connecting_again_reads_the_rest(world):  # noqa: F811
    ready(world)
    point = world.db.hold("after", writes("emails", gmail_message_id="m2"))
    world.start_sync()
    _, _, tables = world.disconnect_during(point, answer_within=0.2)
    assert mails_done(world, tables) == 2
    assert world.connect() == "connected"
    assert world.clean_sync()["job"]["summary"]["new_messages"] == 2
    assert mails_done(world, world.db.everything()) == 4 and world.db.state(CURSOR)


def test_a_sync_that_outlived_its_connection_writes_nothing_into_the_next_one(world):  # noqa: F811
    """It hung in Gmail all along: disconnected, connected again, and only then does the old answer arrive."""
    ready(world)
    world.google.in_flight = True
    point = world.google.hold("fetch")
    world.start_sync()
    point.wait()
    world.short_patience()
    world.disconnect()
    assert world.connect() == "connected"
    before = world.db.everything()
    point.release()
    world.join_sync()
    assert world.db.everything() == before
    st = world.get("/sync/status")
    assert st["gmail"]["first_sync_pending"] is True and st["last_error"] is None and st["job"]["error"] is None
    world.google.in_flight = False
    world.clean_sync()
    assert mails_done(world, world.db.everything()) == 4
    assert world.get("/sync/status")["gmail"]["first_sync_pending"] is False


def test_a_sync_vouches_only_for_the_connection_it_began_with(world):  # noqa: F811
    """Another process disconnected and connected again while this one was finishing: the new connection has still to be read."""
    ready(world)
    point = world.db.hold("before", lambda st: st.op == "select" and st.table == "emails" and st.count == "exact")
    world.start_sync()
    point.wait()
    world.db.put_state(CONNECTION, {"id": "the-next-one", "email": OWNER, "connected_at": world.clock.now.isoformat(), "paused_on": world.clock.day})
    point.release()
    world.join_sync()
    assert world.get("/sync/status")["gmail"]["first_sync_pending"] is True
    assert world.gmail()["reminders_paused_on"] == world.clock.day
    assert world.db.state(CURSOR) is None and world.db.state(CAUGHT_UP) is None


def test_a_stopped_sync_says_nothing_about_itself_in_the_log(world, logged):  # noqa: F811
    ready(world)
    point = world.google.hold("fetch")
    world.start_sync()
    world.disconnect_during(point)
    assert not [line for line in logged if "failed" in line or "error" in line], logged
    text = json.dumps(world.db.tables["sync_state"])
    assert "stopped" not in text  # nor in the database
