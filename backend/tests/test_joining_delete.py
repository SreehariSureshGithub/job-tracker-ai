"""Deleting an account (brief, part 6, and the test "delete one person while two others are syncing")."""
import json
import threading

import httpx
import pytest

from accounts_support import ALEX, ANA, BEN, NOBODY, assert_nothing_of, code, three, traces_of, w  # noqa: F401
from disconnect_support import FRONT, cookie_of, hours_ago, logged, until  # noqa: F401
from joining_support import asked_with, gemini_key, newcomer, owner_has_a_key, remembered, rows_naming, save_key, unclear, use_ai
from test_accounts_sync import calm, results, sorted_letters

KEY, BENS_KEY = gemini_key("ana"), gemini_key("ben")
WANTED = {"confirm": ANA.email}


@pytest.fixture
def full(three):
    """Everybody has mail waiting, Ana has a key, an import behind her, two devices and something in every table."""
    owner_has_a_key(three)
    three.ana = three.enter(ANA)
    save_key(three, three.ana, KEY)
    three.phone = three.enter(ANA)
    for p in (ALEX, ANA, BEN):
        three.deliver(p, *sorted_letters(p, three.clock.now), unclear(p, 30, at=hours_ago(1, three.clock.now)))
    assert all(three.whose(ANA.id).values()), "she must have something in every table"
    return three


def hers(world):
    """Texts that are hers alone, wherever they stand."""
    return [*ANA.traces, KEY]


def nothing_left(world, *, tokens=()):
    left = {t: rows for t, rows in world.whose(ANA.id).items() if rows}
    assert not left, f"rows of hers in {sorted(left)}"
    assert not rows_naming(world, *hers(world)), [t for t, _ in rows_naming(world, *hers(world))]
    ids = {r["id"] for r in world.place.rows("users")}
    for t in world.place.tables():
        assert not [r for r in world.place.rows(t) if r.get("user_id", ALEX.id) not in ids], t
    known = {r["id_hash"] for r in world.place.rows("sessions")}
    assert not [r for r in world.place.rows("sign_ins") if r["session_hash"] and r["session_hash"] not in known], "a connection she began is still open"
    until(lambda: not remembered(world, *hers(world), *tokens), f"still in memory: {remembered(world, *hers(world), *tokens)}")


# ---- the plain case --------------------------------------------------------------------------------------------------


def test_everything_of_hers_goes_and_nothing_of_anybody_else(full):
    token = next(iter(full.google.accounts[ANA.email]))
    with full.untouched(ALEX, BEN):
        r = full.ana.call("POST", "/account/delete", json=WANTED)
    assert r.status_code == 200 and r.json() == {"deleted": True, "permission_withdrawn": True}, r.text
    assert not cookie_of(full.ana.http).get("sid"), "the cookie is still there"
    nothing_left(full, tokens=[token])
    assert not full.google.accounts[ANA.email], "the permission at Google is still there"
    for tab in (full.ana, full.phone):
        assert not tab.signed_in and tab.call("GET", "/applications").status_code == 401
    assert full.google.accounts[ALEX.email] and full.google.accounts[BEN.email]


@pytest.mark.parametrize("who", ["herself", "the owner"])
def test_a_connection_she_had_begun_goes_too(full, who):
    """She had opened Google's permission screen and not come back. The row of `sign_ins` for it belongs to her session, and goes; Ben's stays and works."""
    ben, alex = full.enter(BEN), full.enter(ALEX)
    ben.post("/gmail/disconnect")
    his = full.google.consent(full.start_connect(http=ben.http), BEN.email)
    hers_begun = full.google.consent(full.start_connect(http=full.phone.http), ANA.email)
    assert len(full.place.rows("sign_ins")) == 2
    if who == "herself":
        full.ana.post("/account/delete", WANTED)
    else:
        alex.post(f"/people/{ANA.id}/remove", WANTED)
    left = full.place.rows("sign_ins")
    assert len(left) == 1, "the attempt she had begun is still there"
    assert "connected" not in full.phone.http.get("/auth/callback", params=hers_begun).headers["location"]
    assert not full.place.rows("sync_state", user_id=ANA.id)
    assert full.come_back(his, http=ben.http) == f"{FRONT}/settings?gmail=connected"


@pytest.mark.parametrize("text", ["  Ana.Finch@Mail.Example ", ANA.email.upper(), f"\t{ANA.email}\n"])
def test_spaces_and_capitals_do_not_matter(full, text):
    assert full.ana.call("POST", "/account/delete", json={"confirm": text}).status_code == 200
    nothing_left(full)


@pytest.mark.parametrize("text", ["", " ", "delete", "ana.finch@mail", BEN.email, ALEX.email, f"{ANA.email}.", f"x{ANA.email}", "ana finch@mail.example"])
def test_another_text_deletes_nothing(full, text):
    before = full.everything()
    asked = len(full.google.calls)
    r = full.ana.call("POST", "/account/delete", json={"confirm": text})
    assert r.status_code == 400, r.text
    assert full.everything() == before and len(full.google.calls) == asked and full.ana.signed_in and full.phone.signed_in


@pytest.mark.parametrize("body", [{}, None, {"confirm": None}, {"confirm": 5}, {"confirm": [ANA.email]}, {"confirm": ANA.email, "user_id": BEN.id}, {"confirm": "x" * 5000}], ids=str)
def test_a_malformed_request_deletes_nothing(full, body):
    before = full.everything()
    assert full.ana.call("POST", "/account/delete", json=body).status_code in (400, 422)
    assert full.everything() == before


def test_the_owner_cannot_delete_himself(full):
    alex = full.enter(ALEX)
    before = full.everything()
    for body in ({"confirm": ALEX.email}, {"confirm": "x"}):
        assert alex.call("POST", "/account/delete", json=body).status_code == 403
    for confirm in (ALEX.email, "x"):
        assert alex.call("POST", f"/people/{ALEX.id}/remove", json={"confirm": confirm}).status_code == 400
    assert full.everything() == before and alex.signed_in and full.google.accounts[ALEX.email]


def test_afterwards_she_is_not_invited(full):
    """And a new invitation is a new beginning: the welcome steps, and nothing of before."""
    full.ana.post("/account/delete", WANTED)
    tab = full.stranger()
    never = full.stranger()
    assert full.sign_in_at(tab, ANA.email) == full.sign_in_at(never, "never.there@mail.example") == f"{FRONT}/login?error=not_allowed"
    assert not tab.signed_in
    nothing_left(full)
    alex = full.enter(ALEX)
    assert ANA.email not in json.dumps(alex.get("/people"))
    alex.post("/people", {"email": ANA.email}, status=201)
    again = full.stranger()
    assert full.sign_in_at(again, ANA.email) == f"{FRONT}/"
    page = again.get("/welcome")
    assert page["show"] is True and page["found"] == {"applications": 0, "mails": 0, "questions": 0} and page["import"] is None
    assert again.get("/applications")["total"] == 0 and again.get("/ai/key")["saved"] is False and again.get("/gmail/status")["state"] == "not_connected"
    assert again.post("/applications", {"company": "Wonka", "role": "Taster"}, status=201)["app_code"] == code(1)
    assert again.get("/auth/me")["id"] != ANA.id


# ---- what Google says ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", [httpx.ConnectError("x"), (500, {"error": "internal"}), (400, {"error": "invalid_token"})], ids=["unreachable", "500", "already ended"])
def test_a_google_that_does_not_confirm_stops_nothing(full, answer):
    import requests

    full.google.revoke_answer = requests.ConnectionError("no route") if isinstance(answer, Exception) else answer
    out = full.ana.post("/account/delete", WANTED)
    assert out["deleted"] is True and out["permission_withdrawn"] in (False, True)
    if answer != (400, {"error": "invalid_token"}):
        assert out["permission_withdrawn"] is False, "it says the permission has ended although nobody knows"
    nothing_left(full)


def test_without_a_connection_there_was_nothing_to_withdraw(w):
    tab = newcomer(w, ANA, gmail=False)
    assert tab.post("/account/delete", WANTED) == {"deleted": True, "permission_withdrawn": None}
    assert not w.google.asked("revoke")
    nothing_left(w)


def test_after_a_disconnect_there_is_nothing_left_to_withdraw(full):
    full.ana.post("/gmail/disconnect")
    n = len(full.google.asked("revoke"))
    assert full.ana.post("/account/delete", WANTED) == {"deleted": True, "permission_withdrawn": None}
    assert len(full.google.asked("revoke")) == n
    nothing_left(full)


# ---- while others sync -----------------------------------------------------------------------------------------------


def alone(world, people, fill):
    """What the syncs of these people give when nobody is deleted. Leaves the world as `fill` made it."""
    tabs = [world.enter(p) for p in people]
    for t in tabs:
        world.start(t)
    for t in tabs:
        calm(world.finish(t))
    return {p.key: results(world, p) for p in people}


MOMENTS = ["idle", "refresh", "list", "headers", "fetch", "gemini"]


@pytest.mark.parametrize("moment", MOMENTS)
def test_one_is_deleted_while_two_others_are_syncing(w, moment):
    """Ana goes at every moment of a sync of her own (and with none), with the owner and Ben in the middle of theirs. What theirs leave behind is what they
    leave behind without her; no row, key, session, job, limiter or token of hers is left, and nothing of hers is written or sent afterwards."""
    def furnish():
        w.move_in(ALEX, ANA, BEN)
        owner_has_a_key(w)
        for p in (ALEX, ANA, BEN):
            w.deliver(p, *sorted_letters(p, w.clock.now), unclear(p, 30, at=hours_ago(1, w.clock.now)))

    furnish()
    want = alone(w, (ALEX, BEN), furnish)
    w.place.wipe(), w.reset_memory(), w.google.ai_calls.clear()
    furnish()
    alex, ana, ben = (w.enter(p) for p in (ALEX, ANA, BEN))
    save_key(w, ana, KEY)
    phone, token = w.enter(ANA), [t for t in w.google.accounts[ANA.email]]
    her_hold = None
    if moment != "idle":  # two run at a time: hers and Ben's; the owner's waits for a free place
        her_hold = w.google.hold(moment, who=ANA.email)
        w.start(ana)
        her_hold.wait()
    ben_hold = w.google.hold("fetch", who=BEN.email)
    w.start(ben)
    ben_hold.wait()
    alex_hold = w.google.hold("fetch", who=ALEX.email)
    w.start(alex)
    if moment == "idle":
        alex_hold.wait()
    w.short_patience()
    before = {p.id: {t: rows for t, rows in w.whose(p.id).items() if t != "ai_usage"} for p in (ALEX, BEN)}
    out = phone.post("/account/delete", WANTED)
    assert out["deleted"] is True
    assert not any(w.whose(ANA.id).values())
    assert {p.id: {t: rows for t, rows in w.whose(p.id).items() if t != "ai_usage"} for p in (ALEX, BEN)} == before or moment != "idle"
    calls, sent = len(w.google.who), len(asked_with(w, KEY))
    if her_hold:
        her_hold.release()
        alex_hold.wait()  # her place is free: the owner's turn
    assert ben.get("/sync/status")["syncing"] is True and alex.get("/sync/status")["syncing"] is True
    ben_hold.release(), alex_hold.release()
    for t in (alex, ben):
        calm(w.finish(t))
    w.finish_all()
    until(lambda: not any(t.is_alive() for t in w.sync_threads()), "a sync of hers goes on")
    assert {p.key: results(w, p) for p in (ALEX, BEN)} == want
    nothing_left(w, tokens=token)
    assert not [c for c in w.google.who[calls:] if c[1] == ANA.email and c[0] not in ("revoke",)], "Google was asked for her afterwards"
    assert len(asked_with(w, KEY)) <= sent + (moment == "gemini"), "her key was used afterwards"
    assert not ana.signed_in and not phone.signed_in


def test_one_who_waits_in_line_is_deleted_and_frees_the_place(full):
    alex, ben = full.enter(ALEX), full.enter(BEN)
    holds = {p.key: full.google.hold("fetch", who=p.email) for p in (ALEX, BEN)}
    for tab, k in ((alex, "owner"), (ben, "ben")):
        full.start(tab)
        holds[k].wait()
    full.start(full.ana)
    until(lambda: full.ana.get("/sync/status")["job"]["queued"], "she does not wait")
    full.short_patience()
    full.phone.post("/account/delete", WANTED)
    holds["owner"].release(), holds["ben"].release()
    calm(full.finish(alex)), calm(full.finish(ben))
    full.finish_all()
    assert ("list", ANA.email) not in full.google.who
    nothing_left(full)


def test_deleted_during_an_import(w):
    use_ai(w)
    ana = newcomer(w, ANA)
    w.deliver(ANA, *(unclear(ANA, n, at=hours_ago(30 * n, w.clock.now)) for n in range(1, 60)))
    hold = w.google.hold("fetch", nth=3, who=ANA.email)
    assert ana.call("POST", "/import", json={"days": 90}).status_code == 202
    hold.wait()
    w.short_patience()
    assert ana.again().post("/account/delete", WANTED)["deleted"] is True
    hold.release()
    w.finish_all()
    until(lambda: not any(t.is_alive() for t in w.sync_threads()), "the import goes on")
    nothing_left(w)


# ---- several things at once ------------------------------------------------------------------------------------------


def test_pressed_on_two_devices_at_the_same_moment(full):
    got, start = [], threading.Barrier(2)

    def go(tab):
        start.wait()
        got.append(tab.call("POST", "/account/delete", json=WANTED).status_code)

    with full.untouched(ALEX, BEN):
        threads = [threading.Thread(target=go, args=(t,)) for t in (full.ana.again(), full.phone.again())]
        [t.start() for t in threads], [t.join(30) for t in threads]
    assert 200 in got and set(got) <= {200, 401}, got
    nothing_left(full)


def test_signing_in_again_while_it_is_under_way_does_not_bring_her_back(full):
    """Google is asked to withdraw the permission, which takes its time. Meanwhile she signs in on a third device."""
    hold = full.google.hold("revoke", who=ANA.email)
    out = []
    t = threading.Thread(target=lambda: out.append(full.ana.again().call("POST", "/account/delete", json=WANTED)))
    t.start()
    hold.wait()
    assert not full.phone.signed_in, "her other device still works while she is being deleted"
    third = full.stranger()
    where = full.sign_in_at(third, ANA.email)
    assert where == f"{FRONT}/login?error=not_allowed", where
    assert third.call("POST", "/sync").status_code == 401
    hold.release()
    t.join(30)
    assert out[0].status_code == 200
    assert not third.signed_in
    nothing_left(full)


def test_a_deletion_that_waits_for_google_holds_up_nobody_else(full):
    ben = full.enter(BEN)
    hold = full.google.hold("revoke", who=ANA.email)
    t = threading.Thread(target=lambda: full.ana.again().call("POST", "/account/delete", json=WANTED))
    t.start()
    hold.wait()
    done = []
    quick = threading.Thread(target=lambda: done.append([ben.again().get("/applications")["total"], full.start(ben.again()), ben.again().post("/ai/key/remove")]))
    quick.start()
    quick.join(8)
    held_up = quick.is_alive()
    hold.release()
    t.join(30), quick.join(20)
    assert not held_up and done
    full.finish(ben)


# ---- the database fails ----------------------------------------------------------------------------------------------


def test_a_database_that_fails_deletes_nothing_by_halves_and_it_can_be_tried_again(full):
    """503, every application, mail and question still there, and the way to try again is open to her: her session, or a new sign-in."""
    data = {t: full.whose(ANA.id)[t] for t in ("applications", "emails", "review_items", "activity_log", "ai_usage", "app_code_counters")}

    class Down:
        def execute(self):
            raise httpx.ConnectError("the database cannot be reached: " + ANA.email)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(full.db, "rpc", lambda *a, **kw: Down(), raising=False)
        with full.untouched(ALEX, BEN):
            r = full.ana.call("POST", "/account/delete", json=WANTED)
        assert r.status_code == 503 and ANA.email not in r.text, (r.status_code, r.text)
    assert {t: full.whose(ANA.id)[t] for t in data} == data
    tab = full.ana
    if not tab.signed_in:
        tab = full.stranger()
        assert full.sign_in_at(tab, ANA.email) == f"{FRONT}/", "she can neither use her account nor delete it"
    assert tab.post("/account/delete", WANTED)["deleted"] is True
    nothing_left(full)


def test_the_owner_can_try_again_too(full):
    alex = full.enter(ALEX)

    class Down:
        def execute(self):
            raise httpx.ReadTimeout("no answer")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(full.db, "rpc", lambda *a, **kw: Down(), raising=False)
        assert alex.call("POST", f"/people/{ANA.id}/remove", json=WANTED).status_code == 503
    assert full.whose(ANA.id)["applications"] and ANA.id in {p["id"] for p in alex.get("/people")["people"]}
    assert alex.post(f"/people/{ANA.id}/remove", WANTED) == {"removed": True}
    nothing_left(full)


# ---- the owner removes somebody --------------------------------------------------------------------------------------


def test_the_owner_removes_a_person_with_their_data_and_sees_none_of_it(full, logged):  # noqa: F811
    alex, ben = full.enter(ALEX), full.enter(BEN)
    logged.clear()
    with full.untouched(BEN):
        r = alex.call("POST", f"/people/{ANA.id}/remove", json={"confirm": f" {ANA.email.upper()} "})
    assert r.status_code == 200 and r.json() == {"removed": True}, r.text
    assert_nothing_of([ANA], r)
    assert not traces_of(ANA, "\n".join(logged)) and KEY not in "\n".join(logged)
    nothing_left(full)
    assert not full.ana.signed_in and ben.signed_in and alex.signed_in
    assert not full.google.accounts[ANA.email]
    assert alex.call("POST", f"/people/{ANA.id}/remove", json=WANTED).status_code == 404


def test_the_wrong_text_or_person_removes_nobody(full):
    alex = full.enter(ALEX)
    before = full.everything()
    for who, confirm, status in ((ANA.id, BEN.email, 400), (ANA.id, "", 400), (ANA.id, ALEX.email, 400), (BEN.id, ANA.email, 400), (NOBODY, ANA.email, 404), ("not-an-id", ANA.email, 404),
                                 (ALEX.id, ALEX.email, 400)):
        r = alex.call("POST", f"/people/{who}/remove", json={"confirm": confirm})
        assert r.status_code == status, (who, confirm, r.status_code, r.text)
        assert ANA.word.lower() not in r.text.lower() and ANA.name not in r.text
    assert full.everything() == before


@pytest.mark.parametrize("how", ["never came", "blocked", "joined only"])
def test_anybody_on_the_list_can_be_removed(three, how):
    alex = three.enter(ALEX)
    if how == "blocked":
        alex.post(f"/people/{BEN.id}/block")
        who, address = BEN.id, BEN.email
    else:
        address = "new.one@mail.example"
        who = alex.post("/people", {"email": address}, status=201)["id"]
        if how == "joined only":
            assert three.sign_in_at(three.stranger(), address) == f"{FRONT}/"
    with three.untouched(ALEX, ANA):
        assert alex.post(f"/people/{who}/remove", {"confirm": address}) == {"removed": True}
    assert not rows_naming(three, who, address)
    assert three.sign_in_at(three.stranger(), address) == f"{FRONT}/login?error=not_allowed"


def test_a_member_removes_nobody(full):
    ben = full.enter(BEN)
    before = full.everything()
    for who in (ANA.id, BEN.id, ALEX.id, NOBODY):
        for body in (WANTED, {"confirm": BEN.email}, {}, None):
            assert ben.call("POST", f"/people/{who}/remove", json=body).status_code == 403
    assert full.everything() == before


def test_the_owner_removes_her_while_she_and_ben_sync(full):
    alex, ben = full.enter(ALEX), full.enter(BEN)
    holds = {p.key: full.google.hold("fetch", who=p.email) for p in (ANA, BEN)}
    full.start(full.ana), full.start(ben)
    [h.wait() for h in holds.values()]
    full.short_patience()
    assert alex.post(f"/people/{ANA.id}/remove", WANTED) == {"removed": True}
    [h.release() for h in holds.values()]
    calm(full.finish(ben))
    full.finish_all()
    until(lambda: not any(t.is_alive() for t in full.sync_threads()), "her sync goes on")
    nothing_left(full)
