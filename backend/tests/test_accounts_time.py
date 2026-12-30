"""Section D, time: each person's day is their own. Near midnight three people are on two different dates, and every page, reminder, week and sync of
theirs follows their own; the owner's stays Dubai's."""
import json
import threading
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from accounts_support import ALEX, ANA, BEN, EVERYBODY, code, letter, mail_id, three, w  # noqa: F401
from app import config, sync_job  # noqa: F401

LATE = datetime(2026, 12, 29, 21, 30, tzinfo=timezone.utc)  # Dubai: 30 December, half past one at night
SUNDAY = datetime(2026, 12, 27, 21, 30, tzinfo=timezone.utc)  # Dubai: Monday already
ZONES = {ALEX.key: "Asia/Dubai", ANA.key: "America/Los_Angeles", BEN.key: "Pacific/Auckland"}


def local(p, at):
    return at.astimezone(ZoneInfo(ZONES[p.key])).date()


@pytest.fixture(params=[LATE, SUNDAY], ids=["tuesday night", "sunday night"])
def world(request, w):
    return at_night(w, request.param)


def at_night(w, now):
    w.clock.now = now
    for p in EVERYBODY:
        w.move_in(p, time_zone=ZONES[p.key])
    return w


def application(p, n, day, **more):
    return {"app_code": code(n), "user_id": p.id, "company": f"Firm {n}", "role": "Analyst", "platform": "Direct Email", "status": "Waiting for Reply",
            "date_applied": day.isoformat(), "last_update_date": day.isoformat(), "gmail_thread_ids": [], "follow_up_count": 0, "status_locked": False, "updated_by": "user",
            "created_at": "2026-11-01T00:00:00+00:00", "updated_at": "2026-11-01T00:00:00+00:00", **more}


def test_the_three_are_on_two_dates():
    assert {p.key: local(p, LATE).isoformat() for p in EVERYBODY} == {"owner": "2026-12-30", "ana": "2026-12-29", "ben": "2026-12-30"}
    assert {p.key: local(p, SUNDAY).weekday() for p in EVERYBODY} == {"owner": 0, "ana": 6, "ben": 0}


def test_a_new_application_carries_the_day_it_is_where_they_are(world):
    for p in EVERYBODY:
        made = world.enter(p).post("/applications", {"company": "Wonka", "role": "Taster"}, status=201)
        assert (made["date_applied"], made["last_update_date"]) == (local(p, world.clock.now).isoformat(),) * 2, p.key


def newest_due(today):
    """The follow-up rule as actions.py describes it: due on the second working day after applying. Here counted the other way round."""
    day = today
    while sum((day + timedelta(days=n)).weekday() < 5 for n in range(1, (today - day).days + 1)) < 2:
        day -= timedelta(days=1)
    return day


def test_silence_is_counted_in_their_own_days(world):
    """One application for each of 50 past days, the same for everybody: who counts as ghosted and whose follow-up is due shifts with the date."""
    first = date(2026, 11, 16)
    for p in EVERYBODY:
        world.place.put({"applications": [application(p, 100 + n, first + timedelta(days=n)) for n in range(50)]})
    seen = {}
    for p in EVERYBODY:
        tab, today = world.enter(p), local(p, world.clock.now)
        rows = {r["app_code"]: r for r in tab.get("/applications", limit=500)["items"] if r["company"].startswith("Firm")}
        ghosted = max(date.fromisoformat(r["last_update_date"]) for r in rows.values() if r["display_status"] == "Ghosted")
        due = {f["app_code"]: f for f in tab.get("/stats/actions")["follow_ups_due"] if f["app_code"] in rows}
        assert ghosted == today - timedelta(days=21), p.key
        assert max(date.fromisoformat(f["last_contact"]) for f in due.values()) == newest_due(today), p.key
        assert all(f["days_since"] == (today - date.fromisoformat(f["last_contact"])).days for f in due.values()), p.key
        seen[p.key] = (ghosted, max(due))
    assert seen["owner"] == seen["ben"] and seen["ana"][0] == seen["owner"][0] - timedelta(days=1) and seen["ana"][1] < seen["owner"][1]


def test_the_week_begins_on_their_own_monday(w):
    """Applied on Sunday the 27th: last week for Dubai and Auckland, where it is Monday, and still this week in Los Angeles."""
    w.clock.now = SUNDAY
    for p in EVERYBODY:
        w.add_account(p, time_zone=ZONES[p.key])
        w.place.put({"applications": [application(p, 1, date(2026, 12, 27)), application(p, 2, date(2026, 12, 21))]})
    got = {p.key: w.enter(p).get("/stats/overview")["this_week"] for p in EVERYBODY}
    assert got == {"owner": 0, "ana": 2, "ben": 0}
    charts = {p.key: json.dumps(w.enter(p).get("/stats/charts")) for p in EVERYBODY}
    assert charts["owner"] == charts["ben"] != charts["ana"]


def test_three_syncs_at_the_same_moment_each_write_their_own_dates(world):
    """The sync runs in its own thread, two at a time: it must know whose clock it goes by."""
    at = world.clock.now - timedelta(minutes=20)
    for p in EVERYBODY:
        world.deliver(p, letter(p, 20, at=at, thread="t-2", subject="Your application", text="Unfortunately we will not be moving forward with your application."))
        world.place.change("applications", {"user_id": p.id, "app_code": code(2)}, status="Waiting for Reply")
    tabs = [world.enter(p) for p in EVERYBODY]
    for t in tabs:
        world.start(t)
    for t in tabs:
        world.finish(t)
        row = world.place.rows("applications", user_id=t.person.id, app_code=code(2))[0]
        assert row["status"] == "Rejected", t.person.key
        assert row["last_update_date"] == local(t.person, at).isoformat(), t.person.key


def test_requests_at_the_same_moment_do_not_borrow_each_others_day(world):
    tabs, wrong, start = {p.key: world.enter(p) for p in EVERYBODY}, [], threading.Barrier(9)

    def work(p):
        tab, want = tabs[p.key].again(), local(p, world.clock.now).isoformat()
        start.wait()
        for _ in range(6):
            got = tab.post("/applications", {"company": "Wonka", "role": "Taster"}, status=201)["date_applied"]
            if got != want:
                wrong.append((p.key, got, want))

    threads = [threading.Thread(target=work, args=(p,)) for p in EVERYBODY * 3]
    [t.start() for t in threads], [t.join(60) for t in threads]
    assert not wrong


def test_a_disconnect_is_dated_where_they_are(world):
    for p in EVERYBODY:
        got = world.enter(p).post("/gmail/disconnect")
        assert (got["since"], got["reminders_paused_on"]) == (local(p, world.clock.now).isoformat(),) * 2, p.key


def test_changing_the_zone_moves_the_day_at_once(world):
    ana = world.enter(ANA)
    for zone in ("Pacific/Kiritimati", "Pacific/Pago_Pago", "Asia/Kathmandu"):
        assert ana.call("PATCH", "/auth/me", json={"time_zone": zone}).status_code == 200
        made = ana.post("/applications", {"company": "Wonka", "role": "Taster"}, status=201)
        assert made["date_applied"] == world.clock.now.astimezone(ZoneInfo(zone)).date().isoformat(), zone
    assert world.enter(ALEX).post("/applications", {"company": "Wonka", "role": "Taster"}, status=201)["date_applied"] == local(ALEX, world.clock.now).isoformat()


def test_when_the_ai_day_starts_again_is_said_in_their_own_time(w):
    """Midnight in Los Angeles is eight o'clock UTC: noon in Dubai."""
    w.move_in(ALEX)
    alex = w.enter(ALEX)
    today = alex.get("/ai/usage")["today"]
    assert today["resets_at_local"] == "12:00 PM" and "resets_at_dubai" not in today
    alex.call("PATCH", "/auth/me", json={"time_zone": "Europe/Lisbon"})
    assert alex.get("/ai/usage")["today"]["resets_at_local"] == "8:00 AM"


def test_the_first_day_of_reading_mail_is_theirs(w):
    """A first sync starts at midnight of the first application, in the person's own zone."""
    w.clock.now = LATE
    asked = {}
    for p in EVERYBODY:
        w.move_in(p, time_zone=ZONES[p.key])
        for key in ("last_sync_at", "sent_backfill_done"):
            w.place.change("sync_state", {"user_id": p.id, "key": key}, value={})
        w.place.change("applications", {"user_id": p.id}, date_applied="2026-12-01")
        tab = w.enter(p)
        n = len(w.google.asked("list"))
        w.start(tab)
        w.finish(tab)
        asked[p.key] = w.google.asked("list")[n]
    for p in EVERYBODY:
        midnight = datetime(2026, 12, 1, tzinfo=ZoneInfo(ZONES[p.key]))
        assert f"after:{int(midnight.timestamp())}" in asked[p.key], p.key


def test_nothing_of_the_app_still_goes_by_a_fixed_zone():
    """`zone.current()` is asked at the moment of use. A zone fixed when a module is loaded would be everybody's. people.py names Dubai as what a
    new person's row gets, which is data; it may not make a clock of it."""
    import ast
    from pathlib import Path

    app = Path(__file__).resolve().parents[1] / "app"
    fixed = []
    for f in sorted(app.rglob("*.py")):
        rel = f.relative_to(app).as_posix()
        if rel.startswith("demo/") or rel in ("zone.py", "constants.py"):
            continue
        tree = ast.parse(f.read_text(encoding="utf-8"))
        if rel == "people.py":
            assert "ZoneInfo" not in ast.unparse(tree) and "astimezone" not in ast.unparse(tree)
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.Name, ast.Attribute)) and (getattr(node, "id", None) or getattr(node, "attr", None)) in ("DISPLAY_TZ", "DUBAI"):
                fixed.append(f"{rel}:{node.lineno}")
            if isinstance(node, ast.Constant) and node.value == "Asia/Dubai":
                fixed.append(f"{rel}:{node.lineno}")
        for node in tree.body:  # module level only
            if "zone.current" in ast.unparse(node) and not isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.Expr)):
                fixed.append(f"{rel}:{node.lineno} at import time")
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fixed += [f"{rel}:{d.lineno} as a default" for d in [*node.args.defaults, *(x for x in node.args.kw_defaults if x)]
                          if any(s in ast.unparse(d) for s in ("current()", "today_local()"))]
    assert not fixed


def test_mail_numbers_stay_the_same_whatever_the_zone(three):
    assert mail_id(1) in {r["gmail_message_id"] for r in three.place.rows("emails", user_id=ANA.id)}
