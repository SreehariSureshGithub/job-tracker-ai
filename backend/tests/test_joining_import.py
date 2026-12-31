"""The first import of the brief (part 1c): how far back it reads, that it survives being cut short, and that it adds nothing twice."""
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from accounts_support import ALEX, ANA, BEN, letter, mail_id, three, w  # noqa: F401
from disconnect_support import AWAY, confirmation, hours_ago, mail, until
from joining_support import gemini_key, newcomer, nothing_waits_invisibly, save_key, sync, tracked_app, unclear, use_ai

MAIL_TABLES = ("applications", "emails", "review_items", "activity_log")
ZONE = ZoneInfo(ANA.zone)


class Killed(BaseException):
    """The process ends here: nothing that runs after it, and nothing of the app may catch it."""


def today(world, zone=ZONE):
    return world.clock.now.astimezone(zone).date()


def order(tab, body, status=202):
    r = tab.call("POST", "/import", json=body)
    assert r.status_code == status, (body, r.status_code, r.text)
    return r.json()


def imported(world, tab, body):
    order(tab, body)
    st = world.finish(tab)
    assert st["job"]["error"] is None and st["import"]["finished_at"], st
    return st


def asked_since(world):
    """The moments from which Gmail was asked for mail, oldest question first."""
    return [datetime.fromtimestamp(int(re.search(r"after:(\d+)", q).group(1)), timezone.utc) for q in world.google.asked("list")]


def start_of(day, zone=ZONE):
    return datetime(day.year, day.month, day.day, tzinfo=zone)


def stored(world, p=ANA):
    return {r["gmail_message_id"] for r in world.place.rows("emails", user_id=p.id)}


def tracker(world, p=ANA):
    """What the mail did, without numbers and times that depend on when it was read."""
    out = {}
    for t in MAIL_TABLES:
        rows = [{k: v for k, v in r.items() if k not in ("id", "created_at", "updated_at", "processed_at", "resolved_at", "changes")} for r in world.place.rows(t, user_id=p.id)]
        out[t] = sorted(json.dumps(r, sort_keys=True) for r in rows)
    return out


def mailbox(world, p=ANA, n=100):
    """A hundred mails over 85 days: applications confirmed, answers to one of them, rejections, and mail nobody can read. Three rounds of a sync."""
    out = [confirmation("m-sent", world.clock.now - timedelta(days=84))]
    for i in range(1, n):
        at = world.clock.now - timedelta(days=83 - i * 80 / n)
        if i % 5 == 0:
            out.append(letter(p, i, at=at, subject="Your application", text=f"Unfortunately we will not be moving forward with your application. {p.word}"))
        else:
            out.append(unclear(p, i, at=at))
    world.deliver(p, *out)
    return {m["id"] for m in out}


# ---- how far back ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("days", [30, 60, 90])
def test_mail_of_exactly_these_days_is_read(w, days):
    """The day the choice names counts from its first minute, in the person's own time zone; the evening before does not."""
    tab = newcomer(w, ANA)
    first = today(w) - timedelta(days=days)
    begin = start_of(first)
    w.deliver(ANA, unclear(ANA, 1, at=begin + timedelta(minutes=5)), unclear(ANA, 2, at=begin - timedelta(minutes=5)), unclear(ANA, 3, at=w.clock.now - timedelta(hours=1)),
              unclear(ANA, 4, at=begin - timedelta(days=30)))
    st = imported(w, tab, {"days": days})
    assert st["import"]["since"] == first.isoformat()
    assert stored(w) == {mail_id(1), mail_id(3)}
    assert min(asked_since(w)) == begin


def test_a_date_of_ones_own(w):
    tab = newcomer(w, ANA)
    first = today(w) - timedelta(days=200)
    w.deliver(ANA, unclear(ANA, 1, at=start_of(first)), unclear(ANA, 2, at=start_of(first) - timedelta(minutes=1)))
    st = imported(w, tab, {"since": first.isoformat()})
    assert st["import"]["since"] == first.isoformat() and stored(w) == {mail_id(1)}


def test_the_limits_are_told_and_90_days_is_the_default(w):
    limits = newcomer(w, ANA).get("/welcome")["import_limits"]
    assert limits == {"earliest": (today(w) - timedelta(days=365)).isoformat(), "today": today(w).isoformat(), "default_days": 90}


def test_the_limits_hold_to_the_day(w):
    tab = newcomer(w, ANA)
    for days_back, status in ((366, 422), (-1, 422), (5000, 422), (365, 202), (0, 202)):
        since = (today(w) - timedelta(days=days_back)).isoformat()
        r = tab.call("POST", "/import", json={"since": since})
        assert r.status_code == status, (days_back, r.text)
        if status == 202:
            assert r.json()["import"]["since"] == since
        w.finish(tab)


def test_today_is_the_persons_own_day(w):
    """Late in the evening in London it is already tomorrow in Auckland: her today is allowed for her, and not for him."""
    w.clock.now = datetime(2026, 12, 29, 20, 0, tzinfo=timezone.utc)
    ana, ben = newcomer(w, ANA, time_zone="Pacific/Auckland"), newcomer(w, BEN, time_zone="America/Los_Angeles")
    assert ana.get("/welcome")["import_limits"]["today"] == "2026-12-30" and ben.get("/welcome")["import_limits"]["today"] == "2026-12-29"
    order(ana, {"since": "2026-12-30"})
    order(ben, {"since": "2026-12-30"}, 422)
    order(ben, {"since": "2025-12-29"})
    order(ben, {"since": "2025-12-28"}, 422)


WRONG = [{}, {"days": 45}, {"days": 0}, {"days": -30}, {"days": 91}, {"days": None}, {"days": "thirty"}, {"days": 30.5}, {"days": [30]}, {"days": 30, "since": "2026-12-01"},
         {"since": "2026-02-30"}, {"since": "29.12.2026"}, {"since": ""}, {"since": "yesterday"}, {"since": None}, {"since": 5}, {"since": "0000-00-00"}, {"since": "99999-01-01"},
         {"since": "2026-12-01", "user_id": BEN.id}, None, []]


@pytest.mark.parametrize("body", WRONG, ids=str)
def test_anything_else_is_refused_and_starts_nothing(w, body):
    tab = newcomer(w, ANA)
    before = w.everything()
    order(tab, body, 422)
    st = tab.get("/sync/status")
    assert st["import"] is None and st["job"] is None and w.everything() == before


def test_without_gmail_there_is_nothing_to_import(w):
    tab = newcomer(w, ANA, gmail=False)
    before = w.everything()
    order(tab, {"days": 30}, 409)
    assert w.everything() == before
    assert w.connect_at(tab) == "connected"
    tab.post("/gmail/disconnect")
    before = w.everything()
    order(tab, {"days": 30}, 409)
    assert w.everything() == before


def test_it_is_not_for_the_owner(three):
    alex = three.enter(ALEX)
    before = three.everything()
    for body in ({"days": 30}, {"since": "2026-12-01"}, {}):
        r = alex.call("POST", "/import", json=body)
        assert r.status_code in (403, 422) and (body == {} or r.status_code == 403), r.text
    assert three.everything() == before
    assert alex.get("/sync/status")["import"] is None and alex.get("/welcome")["import"] is None


# ---- beside the normal start -----------------------------------------------------------------------------------------


def test_on_the_very_first_sync_the_chosen_day_counts(w):
    """Five days chosen, and an application of three weeks ago was typed in: the person decides how far back is read."""
    tab = newcomer(w, ANA, tracked_app(ANA, 1, "Umber Works", days=21))
    w.deliver(ANA, unclear(ANA, 1, at=w.clock.now - timedelta(days=18), thread="t-1"), unclear(ANA, 2, at=w.clock.now - timedelta(days=4)))
    first = today(w) - timedelta(days=5)
    imported(w, tab, {"since": first.isoformat()})
    assert stored(w) == {mail_id(2)} and min(asked_since(w)) == start_of(first)


def test_a_short_import_later_on_never_reads_less_than_a_normal_sync_would(w):
    """A week without the app, then "since yesterday" is chosen: the mail in between is not jumped over."""
    tab = newcomer(w, ANA)
    sync(w, tab)
    w.clock.now += timedelta(days=7)
    w.reset_memory()
    tab = w.enter(ANA)
    w.deliver(ANA, unclear(ANA, 1, at=w.clock.now - timedelta(days=5)))
    imported(w, tab, {"since": (today(w) - timedelta(days=1)).isoformat()})
    assert stored(w) == {mail_id(1)}


def test_somebody_who_is_set_up_can_import_older_mail_and_what_is_there_stays(three):
    """Ana has mail and applications already. Older mail is added; not one row of what she has changes."""
    old = [letter(ANA, n, at=three.clock.now - timedelta(days=n)) for n in range(1, 8)]
    three.deliver(ANA, *old, unclear(ANA, 40, at=three.clock.now - timedelta(days=60)))
    before = three.place.rows("emails", user_id=ANA.id)
    ana = three.enter(ANA)
    with three.untouched(ALEX, BEN):
        imported(three, ana, {"days": 90})
    now = {r["gmail_message_id"]: r for r in three.place.rows("emails", user_id=ANA.id)}
    assert set(now) == {r["gmail_message_id"] for r in before} | {mail_id(40)}
    assert [now[r["gmail_message_id"]] for r in before] == before
    assert min(asked_since(three)) <= three.clock.now - timedelta(days=89)


# ---- progress --------------------------------------------------------------------------------------------------------


def test_progress_is_shown_and_the_choice_stays_open_until_the_end(w):
    tab = newcomer(w, ANA)
    ids = mailbox(w)
    hold = w.google.hold("fetch", nth=3, who=ANA.email)
    out = order(tab, {"days": 90})
    assert out["started"] is True and out["job"]["running"] is True
    assert set(out["import"]) == {"since", "chosen_at", "finished_at"} and out["import"]["finished_at"] is None
    hold.wait()
    st = tab.get("/sync/status")
    assert st["syncing"] is True and st["import"] == out["import"] and set(st["job"]) == set(out["job"])
    assert 0 < st["job"]["progress"]["done"] < st["job"]["progress"]["total"] == len(ids)
    assert tab.get("/welcome")["import"] == out["import"]
    hold.release()
    st = w.finish(tab)
    assert st["import"]["finished_at"] and st["job"]["summary"] and stored(w) == ids
    nothing_waits_invisibly(w, ANA)


# ---- cut short -------------------------------------------------------------------------------------------------------


def whole(world, ids):
    """What an import that nothing disturbed leaves behind, from the same mail."""
    tab = newcomer(world, ANA)
    assert mailbox(world) == ids
    imported(world, tab, {"days": 90})
    out = tracker(world)
    world.place.wipe()
    world.reset_memory()
    world.google.boxes[ANA.email].clear()
    world.google.accounts.clear()
    world.google.calls.clear()
    return out


def killed(world):
    """The server is restarted in the middle: the thread is gone, and so is everything the process knew."""
    world.google.failing[ANA.email] = Killed()


def refused_by_google(world):
    world.google.rate_limited = {ANA.email}


def broken(world):
    world.google.failing[ANA.email] = RuntimeError("something odd at Google")


@pytest.mark.parametrize("trouble", [killed, refused_by_google, broken], ids=lambda f: f.__name__)
@pytest.mark.parametrize("nth", [1, 3, 5])  # mail is fetched in twos of twenty and written after each two
@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_an_import_cut_short_goes_on_with_the_next_sync(w, trouble, nth):
    ids = {"m-sent", *(mail_id(n) for n in range(1, 100))}
    want = whole(w, ids)
    tab = newcomer(w, ANA)
    mailbox(w)
    hold = w.google.hold("fetch", nth=nth, who=ANA.email)
    chosen = order(tab, {"days": 90})["import"]
    hold.wait()
    trouble(w)
    hold.release()
    until(lambda: not any(t.is_alive() for t in w.sync_threads()), "the sync never ended")
    some = stored(w)
    assert len(some) < len(ids) and (nth == 1) == (not some)
    w.reset_memory()
    w.google.failing.clear()
    w.google.rate_limited = False

    tab = w.enter(ANA)  # the page is opened again later
    assert tab.get("/sync/status")["import"] == chosen, "the choice is forgotten, or counts as done"
    assert tab.get("/welcome")["import"] == chosen
    w.clock.now += timedelta(hours=2)
    w.google.calls.clear()
    st = sync(w, tab)  # an ordinary sync, as the app starts by itself
    assert st["import"]["since"] == chosen["since"] and st["import"]["finished_at"]
    assert stored(w) == ids
    fetched = [m for part in w.google.asked("fetch") for m in part]
    assert not set(fetched) & some, "mail that was stored is fetched again"
    got = tracker(w)
    assert {t: len(got[t]) for t in got} == {t: len(want[t]) for t in want}
    assert got["emails"] == want["emails"] and got["applications"] == want["applications"]
    nothing_waits_invisibly(w, ANA)


def test_cut_short_twice_and_disconnected_in_between(w):
    """However often it is stopped, the choice stands until one run came through."""
    tab = newcomer(w, ANA)
    ids = mailbox(w)
    order(tab, {"days": 90})
    until(lambda: stored(w), "nothing was read")
    tab.post("/gmail/disconnect")
    w.finish_all()
    first = stored(w)
    if first != ids:  # the disconnect came in time
        assert tab.get("/sync/status")["import"]["finished_at"] is None
        assert w.connect_at(tab) == "connected"
        w.google.failing[ANA.email] = RuntimeError("odd")
        w.start(tab)
        w.finish(tab)
        assert tab.get("/sync/status")["import"]["finished_at"] is None
        w.google.failing.clear()
        sync(w, tab)
    assert stored(w) == ids and tab.get("/sync/status")["import"]["finished_at"]


def test_closing_the_tab_does_not_stop_it(w):
    tab = newcomer(w, ANA)
    ids = mailbox(w, n=50)
    order(tab, {"days": 90})
    del tab
    w.finish_all()
    assert stored(w) == ids and w.enter(ANA).get("/sync/status")["import"]["finished_at"]


# ---- the same again, and two at once ---------------------------------------------------------------------------------


def test_the_same_import_twice_adds_nothing(w):
    tab = newcomer(w, ANA)
    mailbox(w)
    imported(w, tab, {"days": 90})
    before, away = {t: w.place.rows(t, user_id=ANA.id) for t in MAIL_TABLES}, w.state(ANA, AWAY)
    for body in ({"days": 90}, {"days": 60}, {"since": today(w).isoformat()}, {"days": 90}):
        w.clock.now += timedelta(minutes=5)
        st = imported(w, tab, body)
        assert st["job"]["summary"]["new_messages"] == 0
        assert {t: w.place.rows(t, user_id=ANA.id) for t in MAIL_TABLES} == before, body
        assert w.state(ANA, AWAY) == away


def test_a_longer_import_afterwards_adds_only_the_older_mail(w):
    tab = newcomer(w, ANA)
    w.deliver(ANA, *(unclear(ANA, n, at=w.clock.now - timedelta(days=n * 20)) for n in (1, 2, 3, 4)))
    imported(w, tab, {"days": 30})
    assert stored(w) == {mail_id(1)}
    first = w.place.rows("emails", user_id=ANA.id)
    imported(w, tab, {"days": 90})
    assert stored(w) == {mail_id(n) for n in (1, 2, 3, 4)}
    assert [r for r in w.place.rows("emails", user_id=ANA.id) if r["gmail_message_id"] == mail_id(1)] == first
    nothing_waits_invisibly(w, ANA)


def test_two_at_the_same_moment_are_one(w):
    """Two tabs press the button together: one import runs, the other is told so, and nothing is there twice."""
    tab = newcomer(w, ANA)
    ids = mailbox(w, n=50)
    got, start = [], threading.Barrier(4)

    def press(t):
        start.wait()
        r = t.call("POST", "/import", json={"days": 90})
        got.append((r.status_code, r.json().get("started")))

    threads = [threading.Thread(target=press, args=(tab.again(),)) for _ in range(4)]
    [t.start() for t in threads], [t.join(30) for t in threads]
    ran = got.count((202, True))
    assert ran >= 1 and {code for code, _ in got} <= {202, 409}, got  # what (202, False) means has its own test below
    w.finish_all()
    assert w.google.who.count(("refresh", ANA.email)) == ran, "two syncs of one person ran"
    if not tab.get("/sync/status")["import"]["finished_at"]:
        sync(w, tab)
    assert stored(w) == ids and tab.get("/sync/status")["import"]["finished_at"]
    assert len(w.place.rows("emails", user_id=ANA.id)) == len(ids)
    nothing_waits_invisibly(w, ANA)


def test_the_second_press_does_not_undo_the_first(w):
    """One tab looks whether an import is there. Before it goes on, the other starts one. Whoever is told "started" gets their day read, and it is remembered."""
    from app import welcome

    tab, other = newcomer(w, ANA), w.enter(ANA)
    ids = mailbox(w, n=20)
    hold, real = w.google.hold("refresh", who=ANA.email), welcome.stored_import  # the sync reads the day after both were answered
    looked, answered, got = threading.Event(), threading.Event(), {}

    def slow(client):
        found = real(client)
        if not looked.is_set():
            looked.set()
            answered.wait(3)  # shorter than for ever: the second may be made to wait for the first
        return found
    w.mp.setattr(welcome, "stored_import", slow)

    def press(t, days):
        got[days] = t.call("POST", "/import", json={"days": days}).status_code
    first, second = threading.Thread(target=press, args=(tab, 60)), threading.Thread(target=lambda: (press(other, 90), answered.set()))
    first.start()
    assert looked.wait(10)
    second.start()
    first.join(30), second.join(30)
    hold.release()
    w.finish_all()
    assert sorted(got.values()) == [202, 409], got
    days = next(d for d, code in got.items() if code == 202)
    rec = tab.get("/sync/status")["import"]
    assert rec and rec["since"] == (today(w) - timedelta(days=days)).isoformat() and rec["finished_at"], rec
    assert stored(w) == ids if days == 90 else stored(w) < ids


def test_a_sync_that_begins_in_the_same_moment(w):
    """The other tab starts a sync after the import looked whether one runs and before it starts its own: that sync does not know the chosen day. The
    contract knows two answers, "started" and 409; "202, not started" would leave the person looking at an import that nobody runs."""
    from app import welcome

    tab, other = newcomer(w, ANA), w.enter(ANA)
    mailbox(w, n=3)
    hold, real = w.google.hold("list", who=ANA.email), welcome.open_import

    def late(*a, **kw):
        w.mp.setattr(welcome, "open_import", real)
        w.start(other)
        hold.wait()
        return real(*a, **kw)
    w.mp.setattr(welcome, "open_import", late)
    r = tab.call("POST", "/import", json={"days": 90})
    hold.release()
    w.finish_all()
    assert r.status_code == 409 or r.json()["started"] is True, (r.status_code, r.text)
    if r.status_code == 409:
        assert tab.get("/sync/status")["import"] is None, "a refused import is remembered"


def test_while_a_sync_runs_there_is_no_import_and_no_second_sync_beside_one(w):
    tab = newcomer(w, ANA)
    mailbox(w, n=50)
    hold = w.google.hold("fetch", who=ANA.email)
    w.start(tab)
    hold.wait()
    order(tab, {"days": 90}, 409)
    assert tab.get("/sync/status")["import"] is None, "a refused import is remembered"
    hold.release()
    w.finish(tab)
    hold = w.google.hold("fetch", who=ANA.email)
    job = order(tab, {"days": 90})["job"]
    hold.wait()
    again = tab.post("/sync", status=202)
    assert again["started"] is False and again["job"]["id"] == job["id"]
    order(tab, {"days": 30}, 409)
    assert tab.get("/sync/status")["import"]["since"] == (today(w) - timedelta(days=90)).isoformat()
    hold.release()
    w.finish(tab)


def test_her_import_and_his_sync_side_by_side(w):
    ana, ben = newcomer(w, ANA), newcomer(w, BEN)
    ids = mailbox(w, n=50)
    w.deliver(BEN, unclear(BEN, 1, at=hours_ago(3, w.clock.now)))
    his = w.google.hold("fetch", who=BEN.email)
    w.start(ben)
    his.wait()
    imported(w, ana, {"days": 90})
    assert ben.get("/sync/status")["import"] is None
    his.release()
    assert w.finish(ben)["import"] is None
    assert stored(w) == ids and stored(w, BEN) == {mail_id(1)}


# ---- afterwards ------------------------------------------------------------------------------------------------------


def test_after_it_a_sync_starts_where_it_would_without_it(w):
    """The import is over: the next sync looks at the last hours, not at ninety days again."""
    tab = newcomer(w, ANA)
    mailbox(w, n=30)
    done = imported(w, tab, {"days": 90})["import"]
    w.google.calls.clear()
    w.clock.now += timedelta(days=1)
    w.deliver(ANA, unclear(ANA, 500, at=hours_ago(2, w.clock.now)))
    st = sync(w, tab)
    assert min(asked_since(w)) >= w.clock.now - timedelta(days=2)
    assert mail_id(500) in stored(w) and st["import"] == done


def test_an_open_import_reaches_further_than_the_last_sync(three):
    """Ana synced two hours ago. The import is cut short before it read anything; the next sync still goes back ninety days."""
    three.deliver(ANA, unclear(ANA, 60, at=three.clock.now - timedelta(days=75)))
    ana = three.enter(ANA)
    three.google.failing[ANA.email] = RuntimeError("odd")
    order(ana, {"days": 90})
    st = three.finish(ana)
    assert st["import"]["finished_at"] is None and st["job"]["error"]
    three.google.failing.clear()
    three.google.calls.clear()
    st = sync(three, ana)
    assert st["import"]["finished_at"] and mail_id(60) in stored(three)
    assert min(asked_since(three)) <= three.clock.now - timedelta(days=89)


def test_with_a_key_the_ai_failing_loses_nothing(w):
    """Gemini cannot be reached during the import: every mail is stored all the same and waits as a question."""
    use_ai(w)
    tab, key = newcomer(w, ANA), gemini_key("ana")
    save_key(w, tab, key)
    ids = mailbox(w, n=50)
    w.google.ai_keys[key] = "down"
    order(tab, {"days": 90})
    st = w.finish(tab)
    assert st["job"]["error"] is None and stored(w) == ids
    assert nothing_waits_invisibly(w, ANA)
    w.google.ai_keys[key] = "good"
    st = sync(w, tab)
    assert st["import"]["finished_at"]
    assert not nothing_waits_invisibly(w, ANA)


def test_an_application_confirmed_long_ago_comes_in_once(w):
    """The same job confirmed in two mails, imported in two pieces: one application."""
    tab = newcomer(w, ANA)
    w.deliver(ANA, confirmation("m-a", w.clock.now - timedelta(days=80)))
    imported(w, tab, {"days": 90})
    apps = w.place.rows("applications", user_id=ANA.id)
    assert len(apps) == 1
    w.deliver(ANA, mail("m-b", "Globex HR <hr@globex.example>", "Hello", "Nothing about a job here.", at=w.clock.now - timedelta(days=70)))
    imported(w, tab, {"days": 90})
    assert len(w.place.rows("applications", user_id=ANA.id)) == 1
