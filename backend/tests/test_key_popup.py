"""The pop-up that offers a Gemini key once, after the joining steps: `offer` in the answers of /ai/key, and POST /ai/key/later.

Written from the brief of the pop-up and its contract, not from the code. Everybody and everything is invented."""
import json
import threading
from datetime import datetime, timedelta

import pytest
from postgrest.exceptions import APIError

import recorded
from accounts_support import ALEX, ANA, BEN, EVERYBODY, FRONT, MEMBERS, Memory, seen_by, three, w  # noqa: F401
from disconnect_support import hours_ago, logged  # noqa: F401
from joining_support import (KEY_ROW, OFFER_ROW, OLD_STEP, STEPS, ai_key, ai_world, assert_no_secret, asked_with, gemini_key, key_body, newcomer, owner_has_a_key,  # noqa: F401
                             remembered, save_key, sync, try_key, unclear)
from test_demo import demo, visitor  # noqa: F401
from test_joining_export import download, read, texts
from test_joining_secrets import BAD_BODIES, quiet, tracebacks  # noqa: F401

ANAS, BENS, NEW = gemini_key("ana, pop-up"), gemini_key("ben, pop-up"), gemini_key("ana, pop-up, the second")


def joined(world, p=ANA, **kw):
    """Somebody whose joining steps are over and who has no key."""
    return newcomer(world, p, welcomed=True, **kw)


def offer(tab):
    got = ai_key(tab)["offer"]
    assert isinstance(got, bool), got
    return got


def later(tab):
    """The pop-up is closed. The answer is the one GET gives at that moment."""
    out = tab.post("/ai/key/later")
    assert out == ai_key(tab)
    return out


def offer_row(world, p=ANA):
    rows = world.place.rows("sync_state", user_id=p.id, key=OFFER_ROW)
    assert len(rows) < 2
    return rows[0] if rows else None


def key_row(world, p=ANA):
    rows = world.place.rows("sync_state", user_id=p.id, key=KEY_ROW)
    return rows[0] if rows else None


def forget_the_offer(world, p=ANA):
    """As the rows were left by the backend from before this change: a key, and no word about the pop-up."""
    row = offer_row(world, p)
    assert row, "a saved key did not write that the pop-up is done with"
    if isinstance(world.place, Memory):
        world.place.db.tables["sync_state"] = [r for r in world.place.db.tables["sync_state"] if not (str(r["user_id"]) == p.id and r["key"] == OFFER_ROW)]
    else:
        world.place.c.execute("delete from public.sync_state where user_id = %s and key = %s", (p.id, OFFER_ROW))
    assert offer_row(world, p) is None and key_row(world, p)
    world.reset_memory()


def nowhere_again(world, p=ANA):
    """Not in this visit, not at a new sign-in, not on another device, not after a restart, not a month later."""
    tab, other = world.enter(p), world.enter(p)
    assert not offer(tab) and not offer(other)
    world.reset_memory()
    assert not offer(tab) and not offer(world.enter(p))
    world.clock.now += timedelta(days=30)
    assert not offer(world.enter(p))


# ---- once ------------------------------------------------------------------------------------------------------------


def test_it_is_offered_after_the_steps_and_until_it_is_closed(w):
    """The whole way. Looking does not use it up: a page that was reloaded before anybody could read it may show it again."""
    tab = newcomer(w, ANA)
    for step in STEPS:
        tab.post("/welcome", {"step": step})
        assert not offer(tab), step
    tab.post("/welcome", {"step": "finished"})
    before = w.everything()
    assert offer(tab) and offer(tab) and w.everything() == before, "looking writes something"
    assert later(tab)["offer"] is False
    nowhere_again(w)


def test_people_who_joined_before_the_pop_up_get_it_once_too(three):
    for p in MEMBERS:
        tab = three.enter(p)
        assert offer(tab)
        later(tab)
        nowhere_again(three, p)


def test_closed_on_one_device_is_closed_on_all(w):
    phone, laptop = joined(w), w.enter(ANA)
    assert offer(phone) and offer(laptop)
    later(phone)
    assert not offer(laptop)
    nowhere_again(w)


def test_what_is_kept_is_only_when_it_was_closed(w):
    tab = joined(w)
    later(tab)
    value = offer_row(w)["value"]
    assert set(value) == {"closed_at"} and datetime.fromisoformat(value["closed_at"]).tzinfo
    before = w.everything()
    w.clock.now += timedelta(minutes=5)
    assert tab.call("POST", "/ai/key/later").status_code == 200
    assert w.everything() == before, "closing it a second time writes something"


def test_closing_it_does_nothing_else(w):
    """One row of hers, nothing asked of Google, and she can still save a key."""
    tab = joined(w)
    before = w.whose(ANA.id)
    w.google.calls.clear()
    with recorded.since() as made:
        assert tab.call("POST", "/ai/key/later").status_code == 200
    assert not w.google.calls
    assert len([s for s in made if s.table in recorded.PERSONAL and s.op != "select"]) == 1
    now = w.whose(ANA.id)
    assert [t for t in now if now[t] != before[t]] == ["sync_state"] and len(now["sync_state"]) == len(before["sync_state"]) + 1


def test_a_key_can_be_saved_after_later(ai_world):
    tab = joined(ai_world)
    later(tab)
    assert save_key(ai_world, tab, ANAS)["offer"] is False
    assert tab.post("/ai/key/remove")["offer"] is False
    nowhere_again(ai_world)


def test_closing_it_twice_at_the_same_moment(w):
    tab = joined(w)
    start, got = threading.Barrier(4), []

    def go(t):
        start.wait()
        got.append(t.call("POST", "/ai/key/later").status_code)

    threads = [threading.Thread(target=go, args=(tab.again(),)) for _ in range(4)]
    [t.start() for t in threads], [t.join(30) for t in threads]
    assert got == [200] * 4 and offer_row(w) and not offer(tab)


# ---- the joining steps -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("step", [None, *STEPS, OLD_STEP])
def test_during_the_steps_there_is_none_and_later_does_not_use_it_up(w, step):
    tab = newcomer(w, ANA)
    if step:
        tab.post("/welcome", {"step": step})
    before = w.everything()
    assert not offer(tab) and later(tab)["offer"] is False
    assert w.everything() == before, "a pop-up nobody was shown was noted as closed"
    tab.post("/welcome", {"step": "finished"})
    assert offer(tab), "it was used up before it was shown"


def test_somebody_who_saved_a_key_before_the_steps_were_over_gets_none(ai_world):
    """The steps of an older page, or Settings in another tab."""
    tab = newcomer(ai_world, ANA)
    assert save_key(ai_world, tab, ANAS)["offer"] is False
    tab.post("/welcome", {"step": "finished"})
    assert not offer(tab)
    tab.post("/ai/key/remove")
    nowhere_again(ai_world)


def stored_step(world, step, p=ANA):
    """The row of the steps as an older backend left it, whatever else stands in it."""
    row, = world.place.rows("sync_state", user_id=p.id, key="welcome")
    assert '"gmail"' in json.dumps(row["value"])
    world.place.change("sync_state", {"user_id": p.id, "key": "welcome"}, value=json.loads(json.dumps(row["value"]).replace('"gmail"', json.dumps(step))))
    world.reset_memory()


def test_a_stored_step_key_is_shown_as_done(w):
    tab = newcomer(w, ANA)
    tab.post("/welcome", {"step": "gmail"})
    stored_step(w, OLD_STEP)
    for other in (tab, w.enter(ANA)):
        page = other.get("/welcome")
        assert (page["show"], page["step"]) == (True, "done")
    assert not offer(tab)
    assert tab.post("/welcome", {"step": "finished"})["show"] is False
    assert offer(tab)


def test_a_page_from_before_the_change_may_still_send_the_step_key(w):
    tab = newcomer(w, ANA)
    page = tab.post("/welcome", {"step": OLD_STEP})
    assert (page["show"], page["step"]) == (True, "done")
    kept, = w.place.rows("sync_state", user_id=ANA.id, key="welcome")
    assert kept["value"]["step"] == "done"
    w.reset_memory()
    assert w.enter(ANA).get("/welcome") == page
    assert tab.post("/welcome", {"step": "gmail"})["step"] == "gmail", "and back"


# ---- never -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("server_key", [True, False])
def test_never_for_the_owner_and_later_writes_nothing(three, server_key):
    if server_key:
        owner_has_a_key(three)
    alex = three.enter(ALEX)
    before = three.everything()
    assert not offer(alex)
    assert later(alex)["offer"] is False
    assert alex.call("POST", "/ai/key/remove").status_code in (200, 403) and not offer(alex)
    assert three.everything() == before


def test_never_for_an_owner_with_an_empty_date(w):
    """An owner row made by the first sign-in of a fresh database."""
    tab = w.stranger()
    assert w.sign_in_at(tab, ALEX.email) == f"{FRONT}/"
    tab.post("/welcome", {"step": "finished"})
    before = w.everything()
    assert not tab.get("/ai/key")["offer"] and not tab.post("/ai/key/later")["offer"]
    assert w.everything() == before


def test_never_in_the_demo(demo):  # noqa: F811
    c = visitor(demo)
    for method, path in (("GET", "/ai/key"), ("POST", "/ai/key/later")):
        assert c.request(method, path).status_code == 404, path


def test_never_without_a_session(three):
    ben = three.enter(BEN)
    ben.post("/auth/logout")
    before = three.everything()
    for tab in (three.stranger(), ben):
        for method, path in (("GET", "/ai/key"), ("POST", "/ai/key/later")):
            r = tab.call(method, path)
            assert r.status_code == 401 and "offer" not in r.text, path
    assert three.everything() == before


def test_never_from_another_page(three):
    """Another site cannot close it for her."""
    ana = three.enter(ANA)
    before = three.everything()
    assert ana.call("POST", "/ai/key/later", headers={"Origin": "https://evil.example"}).status_code == 403
    assert three.everything() == before and offer(ana)


# ---- with a key ------------------------------------------------------------------------------------------------------


def test_not_after_saving_a_key(ai_world):
    tab = joined(ai_world)
    assert offer(tab)
    assert save_key(ai_world, tab, ANAS)["offer"] is False
    assert offer_row(ai_world), "that the pop-up is done with was not kept beside the key"
    before = ai_world.everything()
    later(tab)
    assert ai_world.everything() == before
    nowhere_again(ai_world)


def test_not_after_saving_a_key_whose_limit_is_used_up(ai_world):
    tab = joined(ai_world)
    ai_world.google.ai_keys[ANAS] = "used_up"
    out = save_key(ai_world, tab, ANAS)
    assert (out["state"], out["offer"]) == ("used_up", False)


def test_the_key_and_the_word_about_the_pop_up_are_one_statement(ai_world):
    """Otherwise a server that stops between the two leaves one without the other."""
    tab = joined(ai_world)
    body = key_body(tab, ANAS)
    with recorded.since() as made:
        assert tab.call("POST", "/ai/key", json=body).status_code == 200
    assert len([s for s in made if s.table == "sync_state" and s.op != "select"]) == 1
    assert key_row(ai_world) and offer_row(ai_world)


@pytest.mark.parametrize("old", [False, True], ids=["saved now", "saved before the pop-up"])
def test_not_after_removing_a_key(ai_world, old):
    tab = joined(ai_world)
    save_key(ai_world, tab, ANAS)
    if old:
        forget_the_offer(ai_world)
        assert not offer(tab), "somebody with a key is offered one"
        before = ai_world.everything()
        later(tab)
        assert ai_world.everything() == before, "there was no pop-up to close"
    out = tab.post("/ai/key/remove")
    assert (out["saved"], out["offer"]) == (False, False) and key_row(ai_world) is None and offer_row(ai_world)
    assert tab.post("/ai/key/remove")["offer"] is False
    nowhere_again(ai_world)


def test_removing_nothing_does_not_use_it_up(w):
    tab = joined(w)
    before = w.everything()
    assert tab.post("/ai/key/remove")["offer"] is True
    assert w.everything() == before


def test_replacing_a_key_from_before_the_pop_up(ai_world):
    tab = joined(ai_world)
    save_key(ai_world, tab, ANAS)
    forget_the_offer(ai_world)
    assert save_key(ai_world, tab, NEW)["offer"] is False
    tab.post("/ai/key/remove")
    nowhere_again(ai_world)


@pytest.mark.parametrize("old", [False, True], ids=["saved now", "saved before the pop-up"])
def test_a_key_google_refuses_later_brings_no_pop_up(ai_world, old):
    w = ai_world
    tab = joined(w)
    save_key(w, tab, ANAS)
    if old:
        forget_the_offer(w)
    w.google.ai_keys[ANAS] = "wrong"
    w.deliver(ANA, unclear(ANA, 1, at=hours_ago(3, w.clock.now)))
    sync(w, tab)
    out = ai_key(tab)
    assert (out["saved"], out["state"], out["offer"]) == (True, "refused", False)
    assert later(tab)["offer"] is False
    tab.post("/ai/key/remove")
    nowhere_again(w)


@pytest.mark.parametrize("value", [{}, {"v": 99, "ciphertext": "x"}, []], ids=["empty", "another version", "a list"])
def test_a_key_row_that_cannot_be_opened_is_still_a_key(ai_world, value):
    tab = joined(ai_world)
    save_key(ai_world, tab, ANAS)
    forget_the_offer(ai_world)
    ai_world.place.change("sync_state", {"user_id": ANA.id, "key": KEY_ROW}, value=value)
    ai_world.reset_memory()
    assert not offer(ai_world.enter(ANA))


# ---- a try that fails ------------------------------------------------------------------------------------------------

REFUSED = [("wrong", 400), ("expired", 400), ("suspended", 400), ("unknown", 400), ("down", 503), ("slow", 503), ("overloaded", 503)]


@pytest.mark.parametrize("state,status", REFUSED)
def test_a_try_that_fails_leaves_the_offer_as_it_was(ai_world, state, status):
    w = ai_world
    tab = joined(w)
    w.google.ai_keys[ANAS] = state
    assert try_key(w, tab, ANAS).status_code == status
    assert offer(tab) and offer_row(w) is None and key_row(w) is None, "a typing mistake used it up"
    later(tab)
    kept = offer_row(w)
    assert try_key(w, tab, ANAS).status_code == status
    assert not offer(tab) and offer_row(w) == kept


@pytest.mark.parametrize("over", [{"agreed": False}, {"billing": False}, {"version": "1"}, {"key": "hello"}, {"more": 1}], ids=str)
def test_a_form_that_is_refused_leaves_it_too(ai_world, over):
    tab = joined(ai_world)
    before = ai_world.everything()
    assert tab.call("POST", "/ai/key", json={**key_body(tab, ANAS), **over}).status_code == 422
    assert not ai_world.google.ai_calls and offer(tab) and ai_world.everything() == before


def test_the_refusal_about_billing_names_no_step(ai_world):
    """There is none any more, and Settings never had one."""
    r = try_key(ai_world, joined(ai_world), ANAS, billing=False)
    assert r.status_code == 422 and "billing switched on" in r.json()["detail"] and "step" not in r.json()["detail"].lower()


def test_too_many_tries_leave_it_too(ai_world):
    tab = joined(ai_world)
    ai_world.google.ai_keys[ANAS] = "wrong"
    assert [try_key(ai_world, tab, ANAS).status_code for _ in range(11)] == [400] * 10 + [429]
    assert offer(tab) and offer_row(ai_world) is None


@pytest.mark.parametrize("old", [False, True], ids=["saved now", "saved before the pop-up"])
@pytest.mark.parametrize("state,status", [("wrong", 400), ("down", 503)])
def test_a_replacement_that_fails_keeps_the_old_key_and_no_offer(ai_world, old, state, status):
    w = ai_world
    tab = joined(w)
    save_key(w, tab, ANAS)
    if old:
        forget_the_offer(w)
    rows = key_row(w), offer_row(w)
    w.google.ai_keys[NEW] = state
    assert try_key(w, tab, NEW).status_code == status
    assert (key_row(w), offer_row(w)) == rows
    out = ai_key(tab)
    assert (out["saved"], out["last4"], out["offer"]) == (True, ANAS[-4:], False)


@pytest.mark.parametrize("nth", [1, 2, 3])
@pytest.mark.parametrize("what", ["save", "remove a key from before"])
def test_a_database_that_fails_in_the_middle_leaves_no_half(ai_world, monkeypatch, what, nth):
    """The write that fails is the first, the second or the third. Afterwards: never a key gone and the pop-up back, never a key saved without its word."""
    w = ai_world
    if not isinstance(w.place, Memory):
        pytest.skip("the failure is made in the store of this process")
    tab = joined(w)
    if what != "save":
        save_key(w, tab, ANAS)
        forget_the_offer(w)
    body, writes = key_body(tab, ANAS), []

    def fail(table):
        if table == "sync_state":
            writes.append(1)
            if len(writes) == nth:
                raise APIError({"message": "the connection was lost", "code": "08006", "hint": None, "details": None})
    with monkeypatch.context() as mp:
        mp.setattr(w.place.db, "before_write", fail)
        r = quiet(w, tab).post("/ai/key", json=body) if what == "save" else quiet(w, tab).post("/ai/key/remove")
    assert r.status_code == 200 or nth <= len(writes), r.text
    if what == "save":
        assert bool(key_row(w)) == bool(offer_row(w))
    else:
        assert key_row(w) or offer_row(w)
        assert not offer(tab)


def test_later_and_save_at_the_same_moment(ai_world):
    w = ai_world
    tab = joined(w)
    body, start, got = key_body(tab, ANAS), threading.Barrier(4), []

    def go(t, path, sent):
        start.wait()
        got.append(t.call("POST", path, **({"json": sent} if sent else {})).status_code)

    threads = [threading.Thread(target=go, args=(tab.again(), path, sent)) for path, sent in (("/ai/key", body), ("/ai/key/later", None)) * 2]
    [t.start() for t in threads], [t.join(30) for t in threads]
    assert got == [200] * 4
    out = ai_key(tab)
    assert (out["saved"], out["last4"], out["offer"]) == (True, ANAS[-4:], False)


# ---- two members and the owner ---------------------------------------------------------------------------------------


def test_what_one_does_leaves_the_others_as_they_were(w):
    owner_has_a_key(w)
    w.move_in(ALEX)
    alex, ana, ben = w.enter(ALEX), joined(w, ANA), joined(w, BEN)
    owners = alex.get("/ai/usage"), alex.get("/ai/key")
    for do in (lambda: later(ana), lambda: save_key(w, ana, ANAS), lambda: ana.post("/ai/key/remove")):
        with w.untouched(ALEX, BEN):
            do()
        assert offer(ben) and not offer(ana)
    save_key(w, ben, BENS)
    assert ai_key(ana)["last4"] is None and ai_key(ben)["last4"] == BENS[-4:]
    save_key(w, ana, ANAS)
    with w.untouched(ALEX, ANA):
        later(ben), ben.post("/ai/key/remove")
    assert ai_key(ana)["last4"] == ANAS[-4:]
    assert (alex.get("/ai/usage"), alex.get("/ai/key")) == owners


def test_each_sees_only_their_own_ending_and_their_own_usage(w):
    owner_has_a_key(w)
    w.move_in(ALEX)
    alex, ana, ben = w.enter(ALEX), joined(w, ANA), joined(w, BEN)
    owners = alex.http.get("/ai/usage").json()
    save_key(w, ana, ANAS), save_key(w, ben, BENS)
    w.deliver(ANA, *(unclear(ANA, n, at=hours_ago(n, w.clock.now)) for n in range(1, 6)))
    w.deliver(BEN, unclear(BEN, 1, at=hours_ago(1, w.clock.now)))
    sync(w, ana), sync(w, ben)
    seen = {}
    for p, tab in ((ANA, ana), (BEN, ben)):
        # in Postgres the rows carry the real time, not the one of this test
        w.place.change("ai_usage", {"user_id": p.id, "model": "gemini-test"}, called_at=w.clock.now.isoformat())
        use, rows = tab.get("/ai/usage"), w.place.rows("ai_usage", user_id=p.id)
        assert use["configured"] is True and use["today"]["used"] == len(rows) and use["today"]["limit"] > 0
        assert use["today"]["remaining"] == use["today"]["limit"] - len(rows)
        assert len(use["days"]) == 7 and use["days"][-1]["calls"] == len(rows) == sum(d["calls"] for d in use["days"])
        seen[p.key] = use["today"]["used"]
    assert seen["ana"] > seen["ben"] > 0
    pages = ("/ai/key", "/ai/usage", "/auth/me", "/welcome", "/sync/status")
    for tab, others in ((ana, [BENS]), (ben, [ANAS]), (alex, [ANAS, BENS])):
        for path in pages:
            r = tab.http.get(path)
            assert not [k for k in others if k[-4:] in r.text], f"{tab.person.key} sees another one's ending in {path}"
    people = alex.http.get("/people").text
    assert ANAS[-4:] not in people and BENS[-4:] not in people and OFFER_ROW not in people
    assert alex.get("/ai/usage") == owners, "the owner's usage changed"


def test_a_failed_call_is_counted_for_its_person_only(w):
    ana, ben = joined(w, ANA), joined(w, BEN)
    owner_has_a_key(w)
    save_key(w, ana, ANAS), save_key(w, ben, BENS)
    before = ben.get("/ai/usage")
    w.google.ai_keys[ANAS] = "wrong"
    w.deliver(ANA, unclear(ANA, 1, at=hours_ago(1, w.clock.now)))
    sync(w, ana)
    w.place.change("ai_usage", {"user_id": ANA.id, "model": "gemini-test"}, called_at=w.clock.now.isoformat())
    assert ana.get("/ai/usage")["today"]["failed"] == 1 and ben.get("/ai/usage") == before


def test_without_a_key_there_is_no_usage_to_show(ai_world):
    """What the page goes by: `configured`, right after saving and right after removing."""
    tab = joined(ai_world)
    assert tab.get("/ai/usage")["configured"] is False
    save_key(ai_world, tab, ANAS)
    assert tab.get("/ai/usage")["configured"] is True
    tab.post("/ai/key/remove")
    assert tab.get("/ai/usage")["configured"] is False


# ---- the key is nowhere ----------------------------------------------------------------------------------------------


def test_the_key_is_in_no_answer_no_log_line_and_no_row(ai_world, logged, tracebacks):  # noqa: F811
    """Every answer on the way of the pop-up, the refusals included: body and headers, whole, in parts and in other forms."""
    w = ai_world
    tab = joined(w)
    said = []

    def note(r):
        said.append(f"{r.request.method} {r.request.url}\n{seen_by(r)}")
        return r

    for body in BAD_BODIES.values():
        assert 400 <= note(quiet(w, tab).post("/ai/key", json=body(ANAS))).status_code < 500
    for state, status in REFUSED[:4]:
        w.google.ai_keys[ANAS] = state
        assert note(try_key(w, tab, ANAS)).status_code == status
    w.google.ai_keys[ANAS] = "good"
    assert note(try_key(w, tab, ANAS)).status_code == 200
    w.google.ai_keys[NEW] = "wrong"
    assert note(try_key(w, tab, NEW)).status_code == 400
    for path in ("/ai/key", "/ai/usage", "/auth/me", "/welcome", "/sync/status", "/account/export", "/activity", "/notifications"):
        assert note(tab.http.get(path)).status_code == 200
    note(tab.call("POST", "/ai/key/later"))
    rows = {t: json.dumps(w.place.rows(t), ensure_ascii=False) for t in w.place.tables()}
    assert ANAS[-4:] not in json.dumps(offer_row(w))
    note(tab.call("POST", "/ai/key/remove")), note(tab.call("POST", "/ai/key/later"))
    for text in said:
        assert_no_secret(text, ANAS, NEW, where=text.split("\n")[0])
    for t, text in rows.items():
        assert_no_secret(text, ANAS, NEW, where=t)
    assert_no_secret("\n".join(logged + tracebacks), ANAS, NEW, where="the log")
    assert ANAS[-4:] not in "\n".join(logged)
    assert asked_with(w, ANAS), "Google was never asked: this proves nothing"


def test_a_key_sent_to_later_is_neither_kept_nor_repeated(ai_world, logged, tracebacks):  # noqa: F811
    tab = joined(ai_world)
    for kw in ({"json": {"key": ANAS}}, {"content": ANAS}):
        r = quiet(ai_world, tab).post("/ai/key/later", **kw)
        assert r.status_code < 500
        assert_no_secret(seen_by(r) + "\n".join(logged + tracebacks) + json.dumps(ai_world.everything()), ANAS)


# ---- leaving, and taking one's data along ----------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["later", "saved", "removed"])
@pytest.mark.parametrize("who", ["herself", "the owner"])
def test_deleting_the_account_takes_the_word_about_the_pop_up_too(ai_world, how, who):
    w = ai_world
    w.move_in(ALEX)
    ana, ben = joined(w, ANA), joined(w, BEN)
    for tab in (ana, ben):
        later(tab) if how == "later" else save_key(w, tab, {ANA: ANAS, BEN: BENS}[tab.person])
        if how == "removed":
            tab.post("/ai/key/remove")
    assert offer_row(w) and offer_row(w, BEN)
    alex = w.enter(ALEX)
    with w.untouched(BEN):
        if who == "herself":
            ana.post("/account/delete", {"confirm": ANA.email})
        else:
            alex.post(f"/people/{ANA.id}/remove", {"confirm": ANA.email})
    assert not [t for t, rows in w.whose(ANA.id).items() if rows]
    assert not remembered(w, ANAS)
    # Invited again, she is somebody new: the steps, and then the pop-up.
    alex.post("/people", {"email": ANA.email}, status=201)
    again = w.stranger()
    assert w.sign_in_at(again, ANA.email) == f"{FRONT}/"
    assert not again.get("/ai/key")["offer"]
    again.post("/welcome", {"step": "finished"})
    assert again.get("/ai/key")["offer"] is True


def test_the_download_works_and_holds_no_key(ai_world):
    tab = joined(ai_world)
    for do, saved in ((lambda: later(tab), False), (lambda: save_key(ai_world, tab, ANAS), True), (lambda: tab.post("/ai/key/remove"), False)):
        do()
        files = download(tab)
        assert read(files, "settings.json")["gemini_key_saved"] is saved
        assert_no_secret(texts(files), ANAS, where="the download")
        assert "ciphertext" not in texts(files)


def test_every_person_is_told_whether_to_show_it(three):
    """All three answers of all three people have the field, a plain yes or no."""
    owner_has_a_key(three)
    for p in EVERYBODY:
        tab = three.enter(p)
        answers = tab.get("/ai/key"), tab.post("/ai/key/remove"), tab.post("/ai/key/later")
        assert [r["offer"] for r in answers] == ([False] * 3 if p is ALEX else [True, True, False])
