"""Follow-up reminders and the computed "Ghosted" pause with the connection (brief 04, parts 3 and 4): as of the day of disconnecting, the same on
every page, and held back after connecting again until the first complete sync."""
from datetime import datetime, timezone

import pytest
from disconnect_support import CONNECTION, CURSOR, OWNER, hours_ago, rejection, tracked, unsure, world, writes  # noqa: F401
from people_db import shown

WAITING = "Waiting for Reply"
ANSWERED = "APP-007"  # an open review item is about it


def search():
    """Seen on the day of disconnecting, 29 December 2026, a Tuesday. Ghosted after 21 days."""
    direct = dict(platform="Direct Email", contact="jobs@firm.example")
    return [
        tracked(1, "Globex", applied="2026-12-09"),  # 20 days: ghosted tomorrow
        tracked(2, "Initech", applied="2026-12-08"),  # 21 days: ghosted today
        tracked(3, "Umber Works", applied="2026-12-24", **direct),  # its first follow-up is due since yesterday
        tracked(4, "Tidewell", applied="2026-12-29", **direct),  # due on the 31st
        tracked(5, "Harbourline", applied="2026-12-16", follow_up_count=1, last_follow_up_date="2026-12-23", **direct),  # the second: the 30th
        tracked(6, "Lark Field", applied="2026-12-01", status="Rejected"),
        tracked(7, "Moss End", applied="2026-12-15"),
    ]


GHOSTED_THEN, DUE_THEN = {"APP-002"}, {"APP-003"}
GHOSTED_LATER, DUE_LATER = {f"APP-00{n}" for n in (1, 2, 3, 4, 5, 7)}, {"APP-003", "APP-004", "APP-005"}  # 60 days on, without a pause


def seen(w):
    """What every page says about reminders and Ghosted. The places are compared with each other here, the days by the tests."""
    rows = w.get("/applications", limit=500)["items"]
    ghosted = {r["app_code"] for r in rows if r["is_ghosted"]}
    assert ghosted == {r["app_code"] for r in rows if r["display_status"] == "Ghosted"}
    assert ghosted == {r["app_code"] for r in w.get("/applications", limit=500, status="Ghosted")["items"]}
    details = {c: w.get(f"/applications/{c}") for c in w.db.apps}
    assert ghosted == {c for c, r in details.items() if r["is_ghosted"]}
    written = {c: w.patch(c, notes=f"Looked at on {w.clock.day}.") for c in w.db.apps}
    assert ghosted == {c for c, r in written.items() if r["is_ghosted"]}
    overview, charts, insight = w.get("/stats/overview"), w.get("/stats/charts"), w.get("/stats/insight")["numbers"]
    assert overview["ghosted"] == insight["ghosted"] == len(ghosted)
    assert sum(s["count"] for s in charts["status_breakdown"] if s["status"] == "Ghosted") == len(ghosted)

    panel = [{k: v for k, v in f.items() if k != "updated_at"} for f in w.get("/stats/actions")["follow_ups_due"]]
    due = {f["app_code"] for f in panel}
    assert due == {r["app_code"] for r in w.get("/applications", limit=500, due="followup")["items"]}
    bell = [{k: v for k, v in n.items() if k != "read"} for n in w.get("/notifications")["items"] if n["kind"] == "followup"]
    assert due == {m.split(":")[1] for n in bell for m in n["member_ids"]} and insight["follow_ups_due"] == len(due)
    return {"ghosted": ghosted, "due": due, "panel": panel, "bell": bell, "status": {r["app_code"]: r["display_status"] for r in rows},
            "overview": {k: v for k, v in overview.items() if k not in ("this_week", "as_of")},
            "charts": {k: v for k, v in charts.items() if k != "per_week"},
            "insight": {k: v for k, v in insight.items() if k not in ("applied_this_week", "applied_last_week")}}


def look(w):
    s = seen(w)
    return s["ghosted"], s["due"]


def paused(w):
    """Disconnected on day 0. Returns what the pages said just then."""
    w.fill(*search()).connected()
    w.clean_sync()
    assert look(w) == (GHOSTED_THEN, DUE_THEN)
    w.disconnect()
    return seen(w)


# ---- while disconnected ----------------------------------------------------------------------------------------------


def test_without_a_pause_sixty_days_change_a_lot(world):  # noqa: F811
    """The control: the same search, still connected."""
    world.fill(*search()).connected()
    world.clean_sync()
    world.later(days=1)
    assert look(world) == ({"APP-001", "APP-002"}, {"APP-003", "APP-005"})
    world.later(days=59)
    assert look(world) == (GHOSTED_LATER, DUE_LATER)


@pytest.mark.parametrize("days", [1, 60])
def test_nothing_new_becomes_due_or_ghosted(world, days):  # noqa: F811
    then = paused(world)
    assert (then["ghosted"], then["due"]) == (GHOSTED_THEN, DUE_THEN)  # disconnecting itself changes nothing
    world.later(days=days)
    assert seen(world) == then
    assert world.gmail()["reminders_paused_on"] == "2026-12-29" == world.gmail()["since"]


def test_the_weekly_numbers_move_on(world):  # noqa: F811
    paused(world)
    assert world.get("/stats/overview")["this_week"] == 1
    world.later(days=60)
    overview = world.get("/stats/overview")
    assert (overview["as_of"], overview["this_week"]) == ("2027-02-27", 0)
    assert world.get("/stats/charts")["per_week"][-1] == {"week_start": "2027-02-22", "count": 0}
    added = world.post("/applications", {"company": "New Company", "role": "Analyst", "platform": "Indeed"}, status=201)
    assert added["date_applied"] == "2027-02-27"
    assert world.get("/stats/overview")["this_week"] == 1
    assert world.get("/stats/insight")["numbers"]["applied_this_week"] == 1


def test_an_application_added_during_the_pause_waits_too(world):  # noqa: F811
    paused(world)
    world.later(days=20)
    first = world.post("/applications", {"company": "New Company", "role": "Analyst", "platform": "Direct Email"}, status=201)
    assert (first["date_applied"], first["display_status"], first["is_ghosted"]) == ("2027-01-18", WAITING, False)
    world.later(days=40)
    late = world.post("/applications", {"company": "Newer Company", "role": "Analyst", "platform": "Direct Email", "date_applied": "2027-01-20",
                                        "last_update_date": "2027-01-20"}, status=201)
    assert (late["display_status"], late["is_ghosted"]) == (WAITING, False), "38 days old, but nobody could see an answer"
    assert look(world) == (GHOSTED_THEN, DUE_THEN)
    world.connect()
    assert look(world) == (GHOSTED_THEN, DUE_THEN)
    world.clean_sync()
    assert look(world) == (GHOSTED_LATER | {"APP-008", "APP-009"}, DUE_LATER | {"APP-008", "APP-009"})


def test_an_old_application_added_during_the_pause_is_judged_as_of_that_day(world):  # noqa: F811
    paused(world)
    world.later(days=10)
    old = world.post("/applications", {"company": "Old Company", "role": "Analyst", "platform": "Indeed", "date_applied": "2026-11-20",
                                       "last_update_date": "2026-11-20"}, status=201)
    assert old["display_status"] == "Ghosted"
    assert look(world) == (GHOSTED_THEN | {"APP-008"}, DUE_THEN)


def test_the_answer_of_a_review_action_pauses_too(world):  # noqa: F811
    paused(world)
    item = world.db.mine.table("review_items").insert({"type": "unmatched_email", "app_code": ANSWERED, "payload": {"group": "answer"},
                                                  "reason": "They asked you something."}).execute().data[0]
    world.later(days=60)
    out = world.post(f"/review/{shown(item['id'])}/resolve", {"action": "approve"})
    assert out["application"]["app_code"] == ANSWERED and out["application"]["display_status"] == WAITING


@pytest.mark.parametrize("utc,ghosted", [("2026-12-29T19:59:00", GHOSTED_THEN), ("2026-12-29T20:01:00", GHOSTED_THEN | {"APP-001"})])
def test_the_pause_begins_on_the_day_in_dubai(world, utc, ghosted):  # noqa: F811
    world.clock.now = datetime.fromisoformat(utc).replace(tzinfo=timezone.utc)
    world.fill(*search()).connected()
    world.clean_sync()
    assert look(world)[0] == ghosted
    world.disconnect()
    world.later(days=30)
    assert look(world)[0] == ghosted


def test_a_status_you_set_yourself_is_not_held_back(world):  # noqa: F811
    paused(world)
    world.later(days=60)
    assert world.patch("APP-007", status="Ghosted")["display_status"] == "Ghosted"
    assert look(world)[0] == GHOSTED_THEN | {"APP-007"}
    assert world.patch("APP-003", follow_up_count=2, last_follow_up_date="2027-02-27")["display_status"] == WAITING
    assert look(world)[1] == set()


def test_never_connected_is_not_a_pause(world):  # noqa: F811
    world.fill(*search())
    world.later(days=60)
    assert world.gmail()["state"] == "not_connected" and look(world) == (GHOSTED_LATER, DUE_LATER)


def test_a_pause_is_never_in_the_future(world):  # noqa: F811
    paused(world)
    world.db.put_state(CONNECTION, {**world.db.state(CONNECTION), "paused_on": "2027-06-01"})
    assert look(world) == (GHOSTED_THEN, DUE_THEN)


# ---- after connecting again ------------------------------------------------------------------------------------------


def back_after_sixty_days(w):
    then = paused(w)
    w.later(days=60)
    w.google.add(unsure("m9", at=hours_ago(1, w.clock.now), thread="t-9"), rejection("m8", at=hours_ago(2, w.clock.now)))
    assert w.connect() == "connected"
    held(w, then)
    return then


def held(w, then):
    assert seen(w) == then, "the reminders came back before the mail was read"
    assert w.gmail()["reminders_paused_on"] == "2026-12-29" and w.gmail()["since"] is None
    assert w.get("/sync/status")["gmail"] == {"state": "connected", "since": None, "first_sync_pending": True}


def released(w):
    assert w.gmail()["reminders_paused_on"] is None and w.get("/sync/status")["gmail"]["first_sync_pending"] is False
    ghosted, due = look(w)
    assert "APP-007" in ghosted and due >= {"APP-003", "APP-004"}


def test_connecting_again_holds_them_back_until_the_first_complete_sync(world):  # noqa: F811
    then = back_after_sixty_days(world)
    world.reset_memory()  # also over a restart of the server
    held(world, then)
    world.clean_sync()
    released(world)
    world.later(days=1)
    released(world)


def test_a_sync_cut_short_by_a_rate_limit_does_not_release_them(world):  # noqa: F811
    then = back_after_sixty_days(world)
    world.google.rate_limited = True
    assert world.sync()["job"]["summary"]["partial"] is True
    held(world, then)
    world.google.rate_limited = False
    world.clean_sync()
    released(world)


def test_a_sync_that_fails_does_not_release_them(world):  # noqa: F811
    then = back_after_sixty_days(world)
    world.google.down = True
    assert world.sync()["job"]["error"]
    world.google.down = False
    held(world, then)


def test_one_mail_that_cannot_be_stored_does_not_hold_them_back_for_ever(world):  # noqa: F811
    """The mailbox was read to the end. The cursor stays, so that the mail is tried again, but the reminders run."""
    back_after_sixty_days(world)
    cursor = world.db.state_row(CURSOR)
    world.db.refuse(writes("emails", gmail_message_id="m8"))
    summary = world.sync()["job"]["summary"]
    assert summary["errors"] == 1 and not summary["partial"] and world.db.state_row(CURSOR) == cursor
    released(world)


def test_a_sync_stopped_by_the_next_disconnect_keeps_the_older_day(world):  # noqa: F811
    then = back_after_sixty_days(world)
    world.later(days=1)
    point = world.google.hold("list")
    world.start_sync()
    answer, _, _ = world.disconnect_during(point)
    assert (answer["since"], answer["reminders_paused_on"]) == ("2027-02-28", "2026-12-29")
    assert seen(world) == then
    world.later(days=5)
    assert world.connect() == "connected"
    held(world, then)
    world.clean_sync()
    released(world)


def test_the_next_pause_after_a_complete_sync_has_its_own_day(world):  # noqa: F811
    back_after_sixty_days(world)
    world.clean_sync()
    world.later(days=2)
    now = seen(world)
    answer = world.disconnect()
    assert (answer["since"], answer["reminders_paused_on"]) == ("2027-03-01", "2027-03-01")
    world.later(days=30)
    assert seen(world) == now


def test_connecting_after_the_permission_expired_is_not_a_pause(world):  # noqa: F811
    """Nobody disconnected: the reminders ran all the time and go on, before the next sync too."""
    world.fill(*search()).connected()
    world.clean_sync()
    world.google.end_permission(OWNER)
    world.later(days=60)
    assert world.gmail()["state"] == "reconnect" and look(world) == (GHOSTED_LATER, DUE_LATER)
    assert world.connect() == "connected"
    assert world.gmail()["reminders_paused_on"] is None and look(world) == (GHOSTED_LATER, DUE_LATER)


def test_an_earlier_pause_does_not_come_back(world):  # noqa: F811
    """A pause that ended stays over, also when the permission expires later and you connect again."""
    world.fill(*search()).connected()
    world.disconnect()
    world.connect()
    world.clean_sync()
    world.google.end_permission(OWNER)
    world.later(days=60)
    assert world.connect() == "connected"
    assert world.gmail()["reminders_paused_on"] is None and look(world) == (GHOSTED_LATER, DUE_LATER)


def test_the_days_of_a_pause_are_whole_days(world):  # noqa: F811
    """Connected again within the same day: the pause was no pause, and nothing changes either way."""
    then = paused(world)
    world.later(hours=2)
    assert world.connect() == "connected" and seen(world) == then
    world.clean_sync()
    assert seen(world) == then
