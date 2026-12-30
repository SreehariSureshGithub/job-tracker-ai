"""Test 3 of the brief, and sections D: several people syncing at once, the queue, and no AI for members.

One person's error, limit, disconnect or block never touches another. Moments are chosen with holds, never with sleeps.
"""
import json
import threading
from datetime import timedelta

import pytest

import recorded
from accounts_support import ALEX, ANA, BEN, EVERYBODY, FRONT, Someone, Tab, assert_nothing_of, letter, mail_id, three, w  # noqa: F401
from app import sync_job
from disconnect_support import hours_ago, mail, until
from people_db import shown

CLEO = Someone("cleo", "0e0e0e0e-5555-4555-8555-000000000005", "cleo.vance@mail.example", "Cleo Vance", "Otterplum", "555500000000000000005", 5000)
MAIL_TABLES = ("applications", "emails", "review_items", "activity_log")


def sorted_letters(p, now):
    """New mail for one person: a rejection on a tracked thread, a mail that only an AI could read, and one from a stranger. Numbers 20 to 22 for everybody."""
    return [letter(p, 20, at=hours_ago(1.5, now), thread="t-1", subject=f"Your application {p.word}",
                   text=f"Unfortunately we will not be moving forward with your application. {p.word}"),
            letter(p, 21, at=hours_ago(1.4, now), thread="t-2", subject=f"Re: Application {p.word}",
                   text=f"Hello, a quick note about your application from {p.word}. We are still looking at it together with the team here."),
            letter(p, 22, at=hours_ago(1.3, now), thread="t-22", subject=f"Your application {p.word}",
                   text=f"Hi, thanks for the note about your application. Could you share a few more details about the work you did last year? {p.word}")]


@pytest.fixture
def busy(three):
    """Everybody has the same three new mail ids waiting in Gmail, with their own words."""
    for p in EVERYBODY:
        three.deliver(p, *sorted_letters(p, three.clock.now))
    return three


def new_mails(world, p):
    return {r["gmail_message_id"] for r in world.place.rows("emails", user_id=p.id)} & {mail_id(n) for n in (20, 21, 22)}


def results(world, p):
    """What a sync left behind for one person, without numbers and times that depend on when it ran."""
    out = {}
    for t in MAIL_TABLES:
        rows = [{k: v for k, v in r.items() if k not in ("id", "created_at", "updated_at", "processed_at", "resolved_at", "changes")} for r in world.place.rows(t, user_id=p.id)]
        out[t] = sorted(json.dumps(r, sort_keys=True) for r in rows)
    out["away"] = world.state(p, "away_digest")
    out["cursor"] = world.state(p, "last_sync_at")["at"]
    return out


def calm(status):
    assert status["job"]["error"] is None and status["job"]["warning"] is None and status["last_error"] is None, status
    assert status["job"]["summary"]["errors"] == 0 and not status["job"]["summary"]["partial"], status
    return status


def alone(world, p):
    """What this person's sync gives when nobody else does anything. Leaves the world as it was before."""
    tab = world.enter(p)
    world.start(tab)
    calm(world.finish(tab))
    out = results(world, p)
    world.place.wipe()
    world.reset_memory()
    sync_job.JOBS.jobs.clear()
    world.move_in(*EVERYBODY)
    return out


# ---- two at the same time --------------------------------------------------------------------------------------------


def test_two_syncs_at_once_give_what_each_gives_alone(busy):
    want = {p.key: alone(busy, p) for p in (ANA, BEN)}
    ana, ben = busy.enter(ANA), busy.enter(BEN)
    holds = [busy.google.hold("fetch", who=p.email) for p in (ANA, BEN)]
    with busy.untouched(ALEX):
        for t in (ana, ben):
            busy.start(t)
        for h in holds:  # both are in the middle at the same moment
            h.wait()
        for h in holds:
            h.release()
        for t in (ana, ben):
            calm(busy.finish(t))
            assert_nothing_of([p for p in EVERYBODY if p is not t.person], t.http.get("/sync/status"))
    for p in (ANA, BEN):
        assert new_mails(busy, p) == {mail_id(20), mail_id(21), mail_id(22)}
        assert results(busy, p) == want[p.key], p.key


def error_in_gmail(world):
    world.google.failing[ANA.email] = RuntimeError("something odd at Google")


def permission_ended(world):
    world.google.end_permission(ANA.email)


def rate_limited(world):
    world.google.rate_limited = {ANA.email}


@pytest.mark.parametrize("trouble", [error_in_gmail, permission_ended, rate_limited], ids=lambda f: f.__name__)
@pytest.mark.parametrize("moment", ["headers", "fetch"])
def test_her_trouble_in_the_middle_is_not_his(busy, trouble, moment):
    want = alone(busy, BEN)
    ana, ben = busy.enter(ANA), busy.enter(BEN)
    her_hold, his_hold = busy.google.hold(moment, who=ANA.email), busy.google.hold(moment, who=BEN.email)
    busy.start(ana), busy.start(ben)
    her_hold.wait(), his_hold.wait()
    trouble(busy)
    her_hold.release()
    hers = busy.finish(ana)
    assert hers["job"]["error"] or hers["job"]["warning"], hers["job"]
    during = ben.get("/sync/status")
    assert during["syncing"] and during["job"]["error"] is None and during["job"]["warning"] is None and during["last_error"] is None
    his_hold.release()
    calm(busy.finish(ben))
    assert results(busy, BEN) == want
    assert not busy.state(BEN, "last_sync_error")
    assert ben.get("/gmail/status")["state"] == "connected"


@pytest.mark.parametrize("moment", ["refresh", "list", "headers", "fetch"])
def test_her_disconnect_in_the_middle_stops_only_hers(busy, moment):
    want = alone(busy, BEN)
    ana, ben = busy.enter(ANA), busy.enter(BEN)
    her_hold, his_hold = busy.google.hold(moment, who=ANA.email), busy.google.hold(moment, who=BEN.email)
    busy.start(ana), busy.start(ben)
    her_hold.wait(), his_hold.wait()
    busy.short_patience()
    answer = ana.again().post("/gmail/disconnect")
    assert answer["state"] == "disconnected" and answer["withdrawn"] is True
    after = busy.whose(ANA.id)
    her_hold.release()
    st = busy.finish(ana)
    assert (st["job"]["error"], st["job"]["summary"], st["last_error"]) == (None, None, None)
    assert busy.whose(ANA.id) == after, "written after the disconnect was answered"
    assert ben.get("/sync/status")["syncing"] is True
    his_hold.release()
    calm(busy.finish(ben))
    assert results(busy, BEN) == want and busy.state(BEN, "gmail_refresh_token") and busy.google.accounts[BEN.email]


@pytest.mark.parametrize("moment", ["refresh", "list", "headers", "fetch"])
def test_blocking_her_in_the_middle_ends_hers_at_once_and_only_hers(busy, moment):
    want = alone(busy, BEN)
    alex, ana, ben = (busy.enter(p) for p in EVERYBODY)
    her_hold, his_hold = busy.google.hold(moment, who=ANA.email), busy.google.hold(moment, who=BEN.email)
    busy.start(ana), busy.start(ben)
    her_hold.wait(), his_hold.wait()
    busy.short_patience()
    assert alex.post(f"/people/{ANA.id}/block")["status"] == "blocked"
    after = busy.whose(ANA.id)
    assert ana.call("GET", "/sync/status").status_code == 401
    her_hold.release()
    until(lambda: not any(j.running for k, j in sync_job.JOBS.jobs.items() if str(k) == ANA.id), "the blocked sync went on")
    assert busy.whose(ANA.id) == after, "written after the block was answered"
    assert busy.state(ANA, "last_sync_error") in (None, {}) and busy.state(ANA, "gmail_refresh_token"), "the data stays, without an error"
    assert ben.get("/sync/status")["syncing"] is True
    his_hold.release()
    calm(busy.finish(ben))
    assert results(busy, BEN) == want


def test_an_error_a_block_and_a_disconnect_during_one_sync_of_his(busy):
    """All in one evening: the owner's sync fails, Ana is blocked in the middle of hers, Cleo disconnects in the middle of hers. Ben's, which first
    waited in line and then ran beside each of them, gives what it gives when he is alone."""
    want = alone(busy, BEN)
    tabs = join(busy, CLEO)
    holds = {p.key: busy.google.hold("fetch", who=p.email) for p in (*EVERYBODY, CLEO)}
    for p in (ALEX, ANA):
        busy.start(tabs[p.key])
        holds[p.key].wait()
    for p in (BEN, CLEO):
        busy.start(tabs[p.key])
        until(lambda p=p: tabs[p.key].get("/sync/status")["job"]["queued"], "not in line")
    busy.short_patience()

    busy.google.failing[ALEX.email] = RuntimeError("odd")
    holds["owner"].release()
    assert busy.finish(tabs["owner"])["job"]["error"]
    holds["ben"].wait()  # the owner's place is his

    tabs["owner"].post(f"/people/{ANA.id}/block")
    hers = busy.whose(ANA.id)
    holds["ana"].release()
    holds["cleo"].wait()  # and Ana's is Cleo's
    assert tabs["cleo"].post("/gmail/disconnect")["state"] == "disconnected"
    cleos = busy.whose(CLEO.id)
    holds["cleo"].release()
    assert busy.finish(tabs["cleo"])["job"]["error"] is None

    assert tabs["ben"].get("/sync/status")["syncing"] is True
    holds["ben"].release()
    calm(busy.finish(tabs["ben"]))
    assert results(busy, BEN) == want
    assert (busy.whose(ANA.id), busy.whose(CLEO.id)) == (hers, cleos)


def test_her_disconnect_that_waits_for_google_holds_up_nobody_else(busy):
    ana, ben = busy.enter(ANA), busy.enter(BEN)
    revoking = busy.google.hold("revoke", who=ANA.email)
    out = []
    t = threading.Thread(target=lambda: out.append(ana.again().post("/gmail/disconnect")))
    t.start()
    revoking.wait()  # hers stands inside the call to Google
    done = []
    quick = threading.Thread(target=lambda: done.append((ben.again().post("/gmail/disconnect")["state"], busy.connect_at(ben.again()))))
    quick.start()
    quick.join(8)
    held_up = quick.is_alive()
    revoking.release()
    t.join(20), quick.join(20)
    assert not held_up, "one person's disconnect holds up another's"
    assert done == [("disconnected", "connected")] and out[0]["state"] == "disconnected"


# ---- the line --------------------------------------------------------------------------------------------------------


def running(world):
    return {k for k, j in sync_job.JOBS.jobs.items() if j.running}


def join(world, *more):
    """The three and these, all with a browser, mail in Gmail and a connection; these have only that."""
    for p in more:
        world.add_account(p)
        world.deliver(p, *sorted_letters(p, world.clock.now))
    tabs = {p.key: world.enter(p) for p in (*EVERYBODY, *more)}
    for p in more:
        assert world.connect_at(tabs[p.key]) == "connected"
    world.google.who.clear()
    return tabs


@pytest.fixture
def four(busy):
    return busy, join(busy, CLEO)


def reached(world, p, what="refresh"):
    return any(w == what and who == p.email for w, who in world.google.who)


def test_two_run_and_the_others_wait_in_the_order_they_came(four):
    world, tabs = four
    order = [ALEX, ANA, CLEO, BEN]
    holds = {p.key: world.google.hold("fetch", who=p.email) for p in order}
    answers = {}
    for p in order[:2]:
        answers[p.key] = world.start(tabs[p.key])
        holds[p.key].wait()
    for p in order[2:]:
        answers[p.key] = world.start(tabs[p.key])
        until(lambda p=p: tabs[p.key].get("/sync/status")["job"]["queued"], "the third is not said to wait")
    assert not reached(world, CLEO) and not reached(world, BEN), "a waiting sync has asked Google for something"
    for p in order[:2]:
        assert tabs[p.key].get("/sync/status")["job"]["queued"] is False
    waiting = tabs["ben"].http.get("/sync/status")
    st = waiting.json()
    assert st["syncing"] is True and st["job"]["running"] is True and st["job"]["error"] is None
    assert set(st["job"]) == set(answers["owner"]["job"]), "the page gets the same fields"
    assert not [k for k in st["job"] if k in ("position", "ahead", "waiting", "place")], "how many others there are is nobody's business"
    assert_nothing_of([ALEX, ANA, CLEO], waiting)

    holds["ana"].release()
    calm(world.finish(tabs["ana"]))
    holds["cleo"].wait()  # she came before Ben
    assert not reached(world, BEN) and tabs["ben"].get("/sync/status")["job"]["queued"] is True
    holds["owner"].release()
    holds["ben"].wait()
    assert tabs["ben"].get("/sync/status")["job"]["queued"] is False
    holds["cleo"].release(), holds["ben"].release()
    for p in order:
        calm(world.finish(tabs[p.key]))
        assert new_mails(world, p) == {mail_id(20), mail_id(21), mail_id(22)}


def test_never_more_than_two_when_everybody_presses_at_the_same_moment(busy):
    more = [Someone(f"p{n}", f"0f0f0f0f-6666-4666-8666-00000000000{n}", f"person.{n}@mail.example", f"Person {n}x", f"Fernword{n}", f"66660000000000000000{n}", 6000 + 1000 * n)
            for n in range(4)]
    tabs, everybody = join(busy, *more), [*EVERYBODY, *more]
    holds = {p.key: busy.google.hold("fetch", who=p.email) for p in everybody}
    start, over = threading.Barrier(len(everybody)), []

    def press(tab):
        start.wait()
        busy.start(tab)

    threads = [threading.Thread(target=press, args=(tabs[p.key].again(),)) for p in everybody]
    [t.start() for t in threads], [t.join(30) for t in threads]
    while len(over) < len(everybody):
        def inside():
            return [p for p in everybody if p not in over and reached(busy, p)]
        until(lambda: len(inside()) >= min(2, len(everybody) - len(over)), "a free place is not taken")
        now = inside()
        assert len(now) <= 2, [p.key for p in now]
        holds[now[0].key].wait()
        holds[now[0].key].release()
        calm(busy.finish(tabs[now[0].key]))
        over.append(now[0])
    for p in everybody:
        assert new_mails(busy, p) == {mail_id(20), mail_id(21), mail_id(22)}, p.key


def test_one_person_never_takes_two_places(four):
    """Pressing Sync again, on another device too, gives the job that is there, running or waiting."""
    world, tabs = four
    holds = [world.google.hold("fetch", who=p.email) for p in (ALEX, ANA)]
    first = world.start(tabs["owner"])
    phone = world.enter(ALEX)
    again = phone.post("/sync", status=202)
    assert again["started"] is False and again["job"]["id"] == first["job"]["id"]
    world.start(tabs["ana"])
    [h.wait() for h in holds]
    waiting = world.start(tabs["ben"])
    again = world.enter(BEN).post("/sync", status=202)
    assert again["started"] is False and again["job"]["id"] == waiting["job"]["id"]
    assert len(running(world)) == 3
    [h.release() for h in holds]
    for k in ("owner", "ana", "ben"):
        calm(world.finish(tabs[k]))
    assert [who for what, who in world.google.who if what == "refresh"].count(BEN.email) == 1


@pytest.mark.parametrize("how", ["blocked", "disconnected"])
def test_whoever_leaves_while_waiting_never_runs_and_frees_the_place(four, how):
    world, tabs = four
    holds = {p.key: world.google.hold("fetch", who=p.email) for p in (ALEX, CLEO)}
    for k in ("owner", "cleo"):
        world.start(tabs[k])
        holds[k].wait()
    world.start(tabs["ana"])
    until(lambda: tabs["ana"].get("/sync/status")["job"]["queued"], "Ana does not wait")
    world.start(tabs["ben"])
    until(lambda: tabs["ben"].get("/sync/status")["job"]["queued"], "Ben does not wait")
    if how == "blocked":
        tabs["owner"].post(f"/people/{ANA.id}/block")
    else:
        assert tabs["ana"].post("/gmail/disconnect")["state"] == "disconnected"
    until(lambda: len(running(world)) == 3, "her sync still waits")
    after = world.whose(ANA.id)
    holds["cleo"].release()
    calm(world.finish(tabs["ben"]))  # next in line, with the owner's still running
    assert ("refresh", ANA.email) not in world.google.who or how == "disconnected", "it asked Google after all"
    assert not reached(world, ANA, "list") and world.whose(ANA.id) == after
    assert not world.state(ANA, "last_sync_error")
    holds["owner"].release()
    calm(world.finish(tabs["owner"]))


def test_a_place_is_free_again_after_an_error(four):
    world, tabs = four
    for p in (ALEX, ANA):
        world.google.failing[p.email] = RuntimeError("odd")
    for _ in range(3):
        for k in ("owner", "ana"):
            world.start(tabs[k])
            assert world.finish(tabs[k])["job"]["error"]
    for k in ("ben", "cleo"):
        world.start(tabs[k])
        calm(world.finish(tabs[k]))


def test_a_member_blocked_by_another_process_is_noticed_before_the_next_mails(busy):
    """The block came from somewhere this process does not hear of: the sync looks at the row itself before each round and before its cursor moves."""
    ana = busy.enter(ANA)
    hold = busy.google.hold("headers", who=ANA.email)
    busy.start(ana)
    hold.wait()
    busy.place.change("users", {"id": ANA.id}, status="blocked")
    before = busy.whose(ANA.id)
    hold.release()
    busy.finish_all()
    assert not reached(busy, ANA, "fetch") and busy.whose(ANA.id) == before


# ---- the owner's AI is the owner's -----------------------------------------------------------------------------------


@pytest.fixture
def keys(busy, monkeypatch):
    """The owner's Gemini key is configured, and whoever asks gets an answer: a wrong call is seen, not swallowed. Returns every key a client is made with."""
    from app import gemini

    busy.use_ai(summary="They ask when you could start.")
    made, real = [], gemini.GeminiClient.__init__

    def noted(self, key, *a, **kw):
        made.append(key)
        return real(self, key, *a, **kw)

    monkeypatch.setattr(gemini.GeminiClient, "__init__", noted)
    return made


def test_a_member_never_reaches_gemini_whatever_they_call(busy, keys):
    from test_accounts_routes import CASES, send

    with busy.untouched(ALEX):
        for p in (ANA, BEN):
            tab = busy.enter(p)
            for route, make in CASES.items():
                case = make(busy)
                if case.door != "person" or route in ("POST /gmail/disconnect", "POST /ai/key", "POST /account/delete"):
                    continue
                for call in case.own:
                    send(tab, route.split()[0], call)
                busy.finish_all()
            for text in ("Data Analyst wanted.", "x" * 3000):
                tab.http.post("/extract-job", json={"text": text})
            tab.post("/stats/insight/refresh")
    assert busy.google.asked("gemini") == [], "something of a member was sent with the owner's key"
    assert keys == [], "a client with the owner's key was made for a member"


def test_a_members_unclear_mail_waits_and_is_counted(busy, keys):
    ben = busy.enter(BEN)
    was = len(busy.place.rows("emails", user_id=BEN.id, summary_source="pending"))
    busy.start(ben)
    st = calm(busy.finish(ben))
    pending = [r["gmail_message_id"] for r in busy.place.rows("emails", user_id=BEN.id, summary_source="pending")]
    assert len(pending) > was and mail_id(21) in pending
    assert st["ai"] == {"available": False, "waiting": len(pending)}
    usage = ben.get("/ai/usage")
    assert (usage["available"], usage["waiting"], usage["configured"]) == (False, len(pending), False)
    assert (usage["today"]["used"], usage["today"]["limit"], usage["today"]["remaining"]) == (0, 0, 0)
    assert st["job"]["summary"]["ai"]["configured"] is False
    # The next sync does not lose or close them, and does not spend time on them either.
    busy.start(ben)
    calm(busy.finish(ben))
    assert sorted(r["gmail_message_id"] for r in busy.place.rows("emails", user_id=BEN.id, summary_source="pending")) == sorted(pending)


def test_the_owner_keeps_the_ai_and_only_the_owners_mail_goes_there(busy, keys):
    alex, ana = busy.enter(ALEX), busy.enter(ANA)
    before = alex.get("/ai/usage")
    assert before["available"] is True and before["configured"] is True and before["today"]["limit"] == 200
    for t in (alex, ana):
        busy.start(t)
    calm(busy.finish(alex)), calm(busy.finish(ana))
    sent = [text.lower() for text in busy.google.asked("gemini")]
    assert sent and ALEX.word.lower() in " ".join(sent)
    for p in (ANA, BEN):
        assert not [t for t in p.traces if t in " ".join(sent)]
    assert set(keys) == {"test-gemini-key"}
    # in Postgres the rows carry the real time, not the one of this test
    busy.place.change("ai_usage", {"user_id": ALEX.id, "model": "gemini-test"}, called_at=busy.clock.now.isoformat())
    after = alex.get("/ai/usage")
    assert after["today"]["used"] == before["today"]["used"] + len(sent)
    assert not [r for r in busy.place.rows("ai_usage", user_id=ANA.id) if r["model"] == "gemini-test"]
    assert alex.get("/sync/status")["ai"]["available"] is True


def test_what_members_do_uses_up_nothing_of_the_owners_limit(busy, keys):
    alex = busy.enter(ALEX)
    before = alex.get("/ai/usage")["today"]
    now = busy.clock.now
    busy.place.put({"ai_usage": [{"id": 90_000 + n, "user_id": ANA.id, "called_at": now.isoformat(), "model": "m", "purpose": "p", "success": True} for n in range(300)]})
    assert alex.get("/ai/usage")["today"] == before, "Ana's rows are in the owner's meter"
    busy.start(alex)
    calm(busy.finish(alex))
    assert busy.google.asked("gemini"), "the owner's day looks used up"


def test_each_person_has_an_ai_limiter_of_their_own():
    """Only the owner has one for now. With keys of their own later, one person's calls may not slow another down or count for them."""
    from app import ai, config

    s = config.get_settings()
    assert ai.process_limiter(s, ANA.id) is ai.process_limiter(s, ANA.id) is not ai.process_limiter(s, BEN.id)
    ai._limiters.clear()


def test_names_taken_out_of_a_prompt_come_from_the_owners_own_profile(busy, keys):
    """And from nobody else's: a name of Ana's in it is only a word."""
    busy.mp.setenv("OWN_NAME", "")
    from app import config

    config.get_settings.cache_clear()
    busy.google.boxes[ALEX.email].clear()
    busy.deliver(ALEX, mail(mail_id(30), "Omar Vale <omar@tidewell.example>", "Your application", "Hi Alex Morgan, thanks for the note about your application. Could you "
                            "share a few more details about the work you did last year? Regards", at=hours_ago(1, busy.clock.now), thread="t-30", to=ALEX.email))
    alex = busy.enter(ALEX)
    busy.start(alex)
    calm(busy.finish(alex))
    about = [t for t in busy.google.asked("gemini") if "share a few more" in t]
    assert about and "morgan" not in " ".join(about).lower()


def test_an_owner_row_with_another_address_gets_no_key(busy, keys):
    """ALLOWED_EMAIL decides whose key it is, not the row alone."""
    from app import config

    alex = busy.enter(ALEX)
    busy.mp.setenv("ALLOWED_EMAIL", "somebody.new@mail.example")
    config.get_settings.cache_clear()
    busy.reset_memory()
    alex.http.post("/stats/insight/refresh")
    alex.http.post("/extract-job", json={"text": "Data Analyst wanted at Globex."})
    assert keys == [] and busy.google.asked("gemini") == []


# ---- connecting ------------------------------------------------------------------------------------------------------


def test_the_same_mail_id_opens_each_persons_own_mail(busy):
    for p in EVERYBODY:
        tab = busy.enter(p)
        busy.deliver(p, letter(p, 1, at=hours_ago(30, busy.clock.now)))
        r = tab.http.get(f"/review/{shown(p.base + 1, p.id)}/email")
        assert r.status_code == 200 and p.word in r.json()["text"] and r.json()["source"] == "gmail"
        assert_nothing_of([q for q in EVERYBODY if q is not p], r)


def test_a_member_connects_only_the_address_they_signed_in_with(busy):
    ben = busy.enter(BEN)
    ben.post("/gmail/disconnect")
    token = busy.state(BEN, "gmail_refresh_token")
    for other in (ANA.email, ALEX.email, "ben.other@mail.example"):
        with busy.untouched(ALEX, ANA):
            busy.google.refresh_tokens = True
            assert busy.connect_at(ben, other).startswith("wrong_account")
            assert busy.state(BEN, "gmail_refresh_token") == token
    assert ben.get("/gmail/status")["expected_email"].lower() == BEN.email
    assert busy.connect_at(ben) == "connected"
    assert ben.get("/gmail/status")["state"] == "connected"


def test_the_right_address_of_another_google_account_is_not_connected(busy):
    """The address was given to somebody else: Google's own number for the account says so."""
    ben = busy.enter(BEN)
    ben.post("/gmail/disconnect")
    busy.google.profiles[BEN.email]["sub"] = "999900000000000000009"
    before = busy.whose(BEN.id)["sync_state"]
    assert busy.connect_at(ben).startswith("wrong_account")
    assert busy.whose(BEN.id)["sync_state"] == before


def test_a_connect_that_was_begun_by_her_does_not_end_with_him(busy):
    """The same browser: Ana starts connecting, Ben signs in, then her answer from Google arrives."""
    ana = busy.enter(ANA)
    ana.post("/gmail/disconnect")
    begun = busy.google.consent(busy.start_connect(http=ana.http), ANA.email)
    held = dict(ana.http.cookies)
    shared = Tab(busy, busy.browser(held), BEN)
    assert busy.sign_in_at(shared, BEN.email) == f"{FRONT}/"
    with busy.untouched(ANA, ALEX):
        before = busy.whose(BEN.id)["sync_state"]
        r = shared.http.get("/auth/callback", params=begun)
        assert r.status_code == 302 and "connected" not in r.headers["location"]
        assert busy.whose(BEN.id)["sync_state"] == before


def test_the_owners_connection_from_before_there_were_accounts_still_works(w):
    """The token row and the connection record exactly as they are today, and an owner row that has never signed in to the new app."""
    w.move_in(ALEX, google_id=None, joined_at=None, last_sign_in_at=None)
    w.deliver(ALEX, *sorted_letters(ALEX, w.clock.now))
    row = w.state(ALEX, "gmail_refresh_token")
    alex = w.enter(ALEX)
    assert alex.get("/gmail/status")["state"] == "connected"
    w.start(alex)
    calm(w.finish(alex))
    assert w.state(ALEX, "gmail_refresh_token") == row and w.google.asked("exchange") and not w.google.asked("revoke")
    assert new_mails(w, ALEX) == {mail_id(20), mail_id(21), mail_id(22)}


def test_the_statements_of_a_sync_name_the_person_it_runs_for(busy):
    ben = busy.enter(BEN)
    with recorded.since() as made:
        busy.start(ben)
        busy.finish(ben)
    touched = {p for s in made if s.table in recorded.PERSONAL for p in s.people}
    assert touched == {BEN.id} and len(made) > 20


def test_time_passes_and_nobody_catches_up_on_somebody_elses_mail(busy):
    """The cursors are separate: Ana's sync does not move the point from which Ben reads."""
    ana, ben = busy.enter(ANA), busy.enter(BEN)
    cursor = busy.state(BEN, "last_sync_at")
    busy.start(ana)
    calm(busy.finish(ana))
    assert busy.state(BEN, "last_sync_at") == cursor
    busy.clock.now += timedelta(hours=9)
    busy.start(ben)
    calm(busy.finish(ben))
    assert new_mails(busy, BEN) == {mail_id(20), mail_id(21), mail_id(22)}
