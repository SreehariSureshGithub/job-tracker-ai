"""Test 6 of the brief and section C: who gets in, as whom, and for how long; the list of people; and that nothing about it is told or logged."""
import hashlib
import threading
from datetime import timedelta

import pytest

from accounts_support import (ALEX, ANA, BEN, EVERYBODY, FRONT, NOBODY, UNINVITED, Accounts, Memory, Tab, assert_nothing_of, code, letter, needs_postgres, seen_by,  # noqa: F401
                              three, w)
from app import config
from disconnect_support import cookie_of, forged_cookie, logged, until  # noqa: F401
from people_db import PeopleQuery, email_key

IN, OUT = f"{FRONT}/", f"{FRONT}/login?error=not_allowed"
LONG = "an.invented.person.nobody.could.ever.register"  # longer than Google allows: nobody's address


def users(world):
    return {u["email"]: u for u in world.place.rows("users")}


def stored(world):
    """Everything but the sign-ins under way, which come and go."""
    return {t: rows for t, rows in world.everything().items() if t != "sign_ins"}


def invite(world, address):
    return world.enter(ALEX).post("/people", {"email": address}, status=201)


# ---- the first time --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("asked, kept", [("Europe/Lisbon", "Europe/Lisbon"), ("America/Argentina/Buenos_Aires", "America/Argentina/Buenos_Aires"), (None, "Asia/Dubai"),
                                         ("Mars/Phobos", "Asia/Dubai"), ("../../etc/passwd", "Asia/Dubai"), ("x" * 5000, "Asia/Dubai"), ("", "Asia/Dubai")])
def test_an_invited_person_joins_at_the_first_sign_in(three, asked, kept):
    address = "new.one@mail.example"
    made = invite(three, address)
    assert (made["status"], made["joined_at"], made["last_sign_in_at"], made["role"]) == ("invited", None, None, "member")
    three.google.profiles[address] = {"name": "Nia One", "picture": "https://pictures.example/nia.png"}
    tab = three.stranger()
    assert three.sign_in_at(tab, address, zone=asked) == IN
    row = users(three)[address]
    assert (row["status"], row["time_zone"], row["name"], row["google_id"]) == ("active", kept, "Nia One", three.google.profile(address)["sub"])
    assert row["joined_at"] and row["last_sign_in_at"]
    assert tab.get("/auth/me") == {"id": made["id"], "email": address, "name": "Nia One", "picture": "https://pictures.example/nia.png", "role": "member", "time_zone": kept,
                                   "welcome": True}
    assert tab.get("/applications") == {"total": 0, "items": []} and tab.get("/notifications")["items"] == []
    assert tab.post("/applications", {"company": "Globex", "role": "Analyst"}, status=201)["app_code"] == code(1)
    assert tab.get("/gmail/status")["state"] == "not_connected"


def test_the_browsers_zone_counts_only_the_first_time(three):
    three.sign_in_at(three.stranger(), ANA.email, zone="America/New_York")
    three.sign_in_at(three.stranger(), ALEX.email, zone="America/New_York")
    assert {users(three)[p.email]["time_zone"] for p in (ANA, ALEX)} == {"Asia/Dubai"}


def test_the_owners_zone_is_not_taken_from_the_browser_even_the_first_time(w):
    w.move_in(ALEX, google_id=None, joined_at=None, last_sign_in_at=None)
    w.enter(ALEX, zone="America/New_York")
    row = users(w)[ALEX.email]
    assert row["time_zone"] == "Asia/Dubai" and row["google_id"] == ALEX.google_id and row["joined_at"]


def test_the_owner_of_a_new_project_is_made_at_the_first_sign_in_and_nobody_else(w):
    assert w.sign_in_at(w.stranger(), ANA.email) == OUT and w.place.rows("users") == []
    alex = w.stranger()
    assert w.sign_in_at(alex, ALEX.email.upper(), zone="Europe/Lisbon") == IN
    row, = w.place.rows("users")
    assert (row["role"], row["status"], row["time_zone"]) == ("owner", "active", "Asia/Dubai")
    assert alex.get("/auth/me")["role"] == "owner"


def test_a_second_owner_is_never_made(w):
    """The owner row holds another address than ALLOWED_EMAIL: neither of the two gets in by accident."""
    w.add_account(ALEX, email="earlier.owner@mail.example", google_id="777")
    before = stored(w)
    assert w.sign_in_at(w.stranger(), ALEX.email) == OUT
    w.google.profiles["earlier.owner@mail.example"] = {"sub": "777"}
    assert w.sign_in_at(w.stranger(), "earlier.owner@mail.example") == OUT
    assert stored(w) == before


# ---- refused, and not told why ---------------------------------------------------------------------------------------


def _blocked(world):
    world.place.change("users", {"id": ANA.id}, status="blocked")
    return ANA.email, {}


def _other_google_account(world):
    world.google.profiles[ANA.email]["sub"] = "999900000000000000009"
    return ANA.email, {}


def _google_account_of_another_row(world):
    invite(world, "new.one@mail.example")
    world.google.profiles["new.one@mail.example"] = {"sub": BEN.google_id}
    return "new.one@mail.example", {}


def _unverified(_world):
    return ANA.email, {"verified": False}


def _unverified_owner(_world):
    return ALEX.email, {"verified": False}


REFUSED = {
    "not on the list": lambda _w: (UNINVITED, {}), "blocked": _blocked, "another google account": _other_google_account,
    "a google account of somebody else": _google_account_of_another_row, "address not verified": _unverified, "owner not verified": _unverified_owner,
    "dots outside gmail": lambda _w: (ANA.email.replace(".finch", "finch"), {}), "plus outside gmail": lambda _w: (ANA.email.replace("@", "+x@"), {}),
    "looks like the owner": lambda _w: ("\u0430lex.morgan@mail.example", {}), "looks like ana": lambda _w: ("ana.f\u0131nch@mail.example", {}),
    "full width": lambda _w: ("\uff41na.finch@mail.example", {}), "same name elsewhere": lambda _w: ("ana.finch@mail.example.org", {}),
}


@pytest.mark.parametrize("why", REFUSED)
def test_every_refusal_is_the_same_and_leaves_nothing(three, why, logged):
    def attempt(address, consent):
        tab, start = three.stranger(), len(logged)
        r = tab.http.get("/auth/login")
        back = tab.http.get("/auth/callback", params=three.google.consent(r.headers["location"], address, **consent))
        return back, cookie_of(tab.http), logged[start:]

    address, consent = REFUSED[why](three)
    before = stored(three)
    got, cookie, lines = attempt(address, consent)
    assert (got.status_code, got.headers["location"]) == (302, OUT)
    assert stored(three) == before and "sid" not in cookie
    assert_nothing_of(EVERYBODY, got)
    plain, same_cookie, same_lines = attempt("nobody.at.all@mail.example", {})
    assert got.text == plain.text and cookie == same_cookie and lines == same_lines
    assert {k: v for k, v in got.headers.items() if k != "set-cookie"} == {k: v for k, v in plain.headers.items() if k != "set-cookie"}


def test_a_refused_attempt_ends_nobodys_session(three):
    """Somebody tries another account in a browser where Ana is signed in on another tab: her other devices stay."""
    phone, shared = three.enter(ANA), three.enter(ANA)
    assert three.sign_in_at(shared, UNINVITED) == OUT
    assert phone.signed_in and not shared.signed_in


def test_the_way_to_google_names_nobody(three):
    r = three.stranger().http.get("/auth/login")
    assert "login_hint" not in r.headers["location"]
    assert_nothing_of(EVERYBODY, r)


# ---- one person, however the address is written ----------------------------------------------------------------------


@pytest.mark.parametrize("listed, google_says", [
    (f"{LONG}+list@Gmail.com", f"{LONG.replace('.', '')}@gmail.com"), (f"{LONG.replace('.', '')}@googlemail.com", f"{LONG.title()}@gmail.com"),
    ("New.One@Mail.Example", "new.one@mail.example"), ("new.one@mail.example", "NEW.ONE@mail.example")])
def test_other_dots_and_capitals_are_the_same_person(three, listed, google_says):
    made = invite(three, listed)
    tab = three.stranger()
    assert three.sign_in_at(tab, google_says) == IN
    me = tab.get("/auth/me")
    assert me["id"] == made["id"] and me["email"] == google_says, "Google's own spelling is kept"
    assert len([u for u in users(three) if email_key(u) == email_key(listed)]) == 1
    again = three.stranger()  # and the way it was listed leads to the same row
    three.google.profiles[listed.lower()] = {"sub": three.google.profile(google_says)["sub"]}
    assert three.sign_in_at(again, listed) == IN and again.get("/auth/me")["id"] == made["id"]


def test_the_owners_address_in_capitals_is_the_owner(three):
    three.google.profiles[ALEX.email.lower()]["sub"] = ALEX.google_id
    tab = three.stranger()
    assert three.sign_in_at(tab, ALEX.email.upper()) == IN
    assert tab.get("/auth/me")["role"] == "owner" and tab.get("/people")["people"]


# ---- two at once -----------------------------------------------------------------------------------------------------


def at_once(world, addresses, **profiles):
    """Everybody comes back from Google at the same moment. Returns (tab, where it ends) in order."""
    tabs, params, out = [world.stranger() for _ in addresses], [], {}
    for tab, a in zip(tabs, addresses):
        r = tab.http.get("/auth/login")
        params.append(world.google.consent(r.headers["location"], a))
    start = threading.Barrier(len(tabs))

    def back(n):
        start.wait()
        out[n] = tabs[n].http.get("/auth/callback", params=params[n]).headers["location"]

    threads = [threading.Thread(target=back, args=(n,)) for n in range(len(tabs))]
    [t.start() for t in threads], [t.join(30) for t in threads]
    return [(tabs[n], out.get(n)) for n in range(len(tabs))]


def test_one_person_joining_on_two_devices_at_once_is_one_person(three):
    made = invite(three, "new.one@mail.example")
    got = at_once(three, ["new.one@mail.example"] * 4)
    assert [where for _, where in got] == [IN] * 4
    assert {tab.get("/auth/me")["id"] for tab, _ in got} == {made["id"]}
    assert len(three.place.rows("sessions", user_id=made["id"])) == 4


def test_of_two_google_accounts_with_one_listed_address_only_one_gets_in(three):
    """The first one fixes who it is; the other is refused, also when both arrive at the same moment."""
    plain, plus = f"{LONG}@gmail.com", f"{LONG.replace('.', '')}@gmail.com"
    three.google.profiles[plain], three.google.profiles[plus] = {"sub": "1001"}, {"sub": "1002"}
    made = invite(three, plain)
    got = at_once(three, [plain, plus])
    assert sorted(where for _, where in got) == sorted([IN, OUT])
    winner = next(tab for tab, where in got if where == IN)
    assert winner.get("/auth/me")["id"] == made["id"]
    row = three.place.rows("users", id=made["id"])[0]
    assert row["google_id"] == ("1001" if winner is got[0][0] else "1002")
    assert len(three.place.rows("sessions", user_id=made["id"])) == 1


def test_two_first_sign_ins_of_the_owner_make_one_owner(w):
    got = at_once(w, [ALEX.email] * 4)
    assert [where for _, where in got] == [IN] * 4
    assert [u["role"] for u in w.place.rows("users")] == ["owner"]


def meanwhile(world, monkeypatch, n, something):
    """`something` happens right after the n-th statement on `users` that the app makes from now on. In memory, where the moment can be chosen.
    Returns a list that holds what it returned, if the moment came."""
    real, seen, out = PeopleQuery.execute, [], []

    def execute(self):
        result = real(self)
        if self.name == "users" and len(seen) < n:
            seen.append(self.op)
            if len(seen) == n:
                out.append(something())
        return result

    monkeypatch.setattr(PeopleQuery, "execute", execute)
    return out


@pytest.fixture
def quiet(monkeypatch):
    world = Accounts(monkeypatch, Memory())
    yield world
    world.close()


def back(world, tab, address):
    """Everything up to the callback, which is left to the test."""
    params = world.google.consent(tab.http.get("/auth/login").headers["location"], address)
    return lambda: tab.http.get("/auth/callback", params=params).headers["location"]


@pytest.mark.parametrize("who", ["a new owner", "a new member"])
@pytest.mark.parametrize("n", range(1, 10))
def test_the_other_device_signs_in_between_any_two_statements(quiet, monkeypatch, who, n):
    """Two at once again, without luck: the whole second sign-in falls into every gap of the first one."""
    address = ALEX.email if who == "a new owner" else "new.one@mail.example"
    if who == "a new member":
        quiet.move_in(ALEX)
        invite(quiet, address)
    first, second = quiet.stranger(), quiet.stranger()
    mine, other = back(quiet, first, address), back(quiet, second, address)
    out = meanwhile(quiet, monkeypatch, n, other)
    assert mine() == IN and out in ([], [IN]) and (out or n > 5)
    people = {t.get("/auth/me")["id"] for t in ((first, second) if out else (first,))}
    assert len(people) == 1 and len(quiet.place.rows("users")) == (1 if who == "a new owner" else 2)


@pytest.mark.parametrize("n", range(1, 10))
def test_another_google_account_with_the_same_address_never_gets_in_beside_the_first(quiet, monkeypatch, n):
    """An invited Gmail address, two Google accounts that both claim it: whoever is written into the row gets in, the other one does not."""
    quiet.move_in(ALEX)
    addresses = f"{LONG}@gmail.com", f"{LONG.replace('.', '')}@gmail.com"
    for a, sub in zip(addresses, ("1001", "1002")):
        quiet.google.profiles[a] = {"sub": sub}
    made = invite(quiet, addresses[0])
    first, second = quiet.stranger(), quiet.stranger()
    mine, other = (back(quiet, t, a) for t, a in zip((first, second), addresses))
    out = meanwhile(quiet, monkeypatch, n, other)
    ends = [mine(), *out]
    row = quiet.place.rows("users", id=made["id"])[0]
    if out:
        assert sorted(ends) == sorted([IN, OUT])
    assert [t.signed_in for t in (first, second)] == [row["google_id"] == "1001", row["google_id"] == "1002"]
    assert len(quiet.place.rows("sessions", user_id=made["id"])) == 1


@pytest.mark.parametrize("n", range(1, 10))
def test_a_block_between_any_two_statements_of_a_sign_in_holds(quiet, monkeypatch, n):
    quiet.move_in(*EVERYBODY)
    alex, tab = quiet.enter(ALEX), quiet.stranger()
    alex.get("/people")
    mine = back(quiet, tab, ANA.email)
    out = meanwhile(quiet, monkeypatch, n, lambda: alex.post(f"/people/{ANA.id}/block")["status"])
    mine()
    assert (out or n > 5) and (not out or not tab.signed_in)
    if out:
        assert users(quiet)[ANA.email]["status"] == "blocked" and quiet.place.rows("sessions", user_id=ANA.id) == []


def test_two_people_at_once_each_become_themselves(three):
    got = at_once(three, [ANA.email, BEN.email, ALEX.email] * 2)
    assert [tab.get("/auth/me")["id"] for tab, _ in got] == [ANA.id, BEN.id, ALEX.id] * 2


# ---- cookies ---------------------------------------------------------------------------------------------------------


def test_a_changed_cookie_is_nobody(three):
    ana = three.enter(ANA)
    raw = ana.http.cookies["jt_session"]
    value, stamp, signature = raw.split(".")
    other = three.enter(BEN).http.cookies["jt_session"].split(".")
    for bad in (raw[:-2], f"{other[0]}.{stamp}.{signature}", f"{value}.{stamp}.{other[2]}", f"{value}.{other[1]}.{signature}x", value, "", "a.b.c", raw + "x", raw.swapcase()):
        assert not three.stranger({"jt_session": bad}).signed_in, bad


def test_what_the_database_holds_opens_no_door(three):
    """Somebody who has read the table of sessions, or a person's id, cannot make a cookie of it, not even with the signing key."""
    three.enter(ANA)
    row = three.place.rows("sessions", user_id=ANA.id)[0]
    for sid in (row["id_hash"], ANA.id, ANA.email, ANA.google_id, "", None, 0, True, [row["id_hash"]], {"a": 1}, "%", "*", "eq." + row["id_hash"]):
        for payload in ({"sid": sid}, {"sid": sid, "user_id": ANA.id, "email": ANA.email, "user": ANA.id}):
            r = three.stranger({"jt_session": forged_cookie(payload)}).http.get("/applications")
            assert r.status_code == 401, (sid, r.status_code)


def test_the_cookie_says_nothing_and_the_table_holds_only_a_hash(three):
    ana = three.enter(ANA)
    held = cookie_of(ana.http)
    assert set(held) == {"sid"} and not any(t in str(held).lower() for t in ANA.traces)
    row, = three.place.rows("sessions", user_id=ANA.id)
    assert row["id_hash"] == hashlib.sha256(held["sid"].encode()).hexdigest()
    assert held["sid"] not in str(three.everything())


def test_a_copied_cookie_ends_with_the_session_it_was_copied_from(three):
    ana, phone = three.enter(ANA), three.enter(ANA)
    copied = three.stranger(dict(ana.http.cookies))
    assert copied.get("/auth/me")["id"] == ANA.id
    assert ana.post("/auth/logout") == {"ok": True}
    assert not copied.signed_in and phone.signed_in, "signing out ends this device and no other"


def test_an_added_user_in_the_cookie_or_the_address_changes_nothing(three):
    ben = three.enter(BEN)
    held = {**cookie_of(ben.http), "user_id": ANA.id, "email": ANA.email, "id": ANA.id}
    tab = three.stranger({"jt_session": forged_cookie(held)})
    assert tab.get("/auth/me")["id"] == BEN.id
    for extra in ({"user_id": ANA.id}, {"user_id": f"eq.{ANA.id}"}, {"user": ANA.email}, {"email": ANA.email}):
        r = ben.http.get("/applications", params=extra)
        assert r.status_code == 422 or r.json()["total"] == 3
        assert_nothing_of([ANA], r)
    for body in ({"user_id": ANA.id}, {"app_code": code(6)}):
        r = ben.call("POST", "/applications", json={"company": "a", "role": "b", **body})
        assert r.status_code == 422, r.text


def test_ten_devices_each_and_not_ten_for_everybody(three):
    ben, alex = three.enter(BEN), three.enter(ALEX)
    hers = []
    for _ in range(12):
        hers.append(three.enter(ANA))
        three.clock.now += timedelta(seconds=1)
    three.reset_memory()
    assert [t.signed_in for t in hers] == [False] * 2 + [True] * 10
    assert ben.signed_in and alex.signed_in
    assert len(three.place.rows("sessions", user_id=ANA.id)) == 10


def test_a_session_ends_by_itself(three):
    ana = three.enter(ANA)
    three.clock.now += timedelta(days=13)
    three.reset_memory()
    assert ana.signed_in
    three.clock.now += timedelta(days=13)
    three.reset_memory()
    assert ana.signed_in, "used within a fortnight"
    three.clock.now += timedelta(days=5)
    three.reset_memory()
    assert not ana.signed_in, "a month is the end, however often it is used"


def test_answers_from_google_cannot_be_swapped_between_browsers(three):
    """Ana's answer brought by Ben's browser, and his by hers: the attempt belongs to the browser that began it."""
    ana, ben = three.stranger(), three.stranger()
    hers = three.google.consent(ana.http.get("/auth/login").headers["location"], ANA.email)
    his = three.google.consent(ben.http.get("/auth/login").headers["location"], BEN.email)
    for tab, params in ((ben, hers), (ana, his)):
        assert tab.http.get("/auth/callback", params=params).headers["location"].startswith(f"{FRONT}/login?error=")
        assert not tab.signed_in
    before = stored(three)
    late = three.stranger()
    assert late.http.get("/auth/callback", params=hers).headers["location"].startswith(f"{FRONT}/login?error=")
    assert stored(three) == before


@pytest.mark.parametrize("who", [BEN, ANA], ids=["somebody else", "herself, signed in anew"])
def test_a_gmail_permission_counts_only_in_the_session_that_asked_for_it(three, who):
    """Signing in empties the cookie, so no browser gets here by itself. A cookie with one session and the request of another
    must still connect nothing: not even the right address, and Google is not asked."""
    ana, later = three.enter(ANA), three.enter(who)
    later.post("/gmail/disconnect")
    way = three.start_connect(http=ana.http)
    mixed = three.stranger({"jt_session": forged_cookie({"sid": cookie_of(later.http)["sid"], "oauth": cookie_of(ana.http)["oauth"]})})
    assert mixed.get("/auth/me")["id"] == who.id
    three.google.calls.clear()
    with three.untouched(*EVERYBODY):
        assert three.code(three.come_back(three.google.consent(way, who.email), http=mixed.http)) == "expired"
    assert not three.google.asked("exchange") and later.get("/gmail/status")["state"] == "disconnected"


def test_a_thousand_sign_ins_under_way_push_out_only_the_oldest(three):
    """The one limit that is shared by everybody: whoever began just now can still finish, and nobody's session or data is touched."""
    ana = three.enter(ANA)
    early, late = three.stranger(), three.stranger()
    first = back(three, early, BEN.email)
    three.clock.now += timedelta(seconds=1)
    three.place.put({"sign_ins": [{"id_hash": f"{n:064x}", "state": f"s{n}", "verifier": "v", "purpose": "login", "session_hash": None, "time_zone": None,
                                   "created_at": (three.clock.now + timedelta(milliseconds=n)).isoformat()} for n in range(999)]})
    three.clock.now += timedelta(seconds=2)
    with three.untouched(*EVERYBODY):
        second = back(three, late, BEN.email)
    assert len(three.place.rows("sign_ins")) == 1000
    assert first() == f"{FRONT}/login?error=state" and second() == IN and ana.signed_in


def test_a_new_person_in_the_same_browser_is_only_the_new_person(three):
    tab = three.enter(ANA)
    old = three.stranger(dict(tab.http.cookies))
    shared = Tab(three, tab.http, BEN)
    assert three.sign_in_at(shared, BEN.email) == IN
    assert shared.get("/auth/me")["id"] == BEN.id
    assert_nothing_of([ANA], shared.http.get("/applications"))
    assert not old.signed_in, "a copy of Ana's cookie still opens her account"


@pytest.mark.parametrize("who", [BEN, ANA], ids=lambda p: p.key)
def test_a_sign_in_ends_the_session_the_browser_had_and_no_other(three, who):
    tab, phone, ben = three.enter(ANA), three.enter(ANA), three.enter(BEN)
    old = three.stranger(dict(tab.http.cookies))
    assert old.signed_in
    assert three.sign_in_at(Tab(three, tab.http, who), who.email) == IN
    assert not old.signed_in and phone.signed_in and ben.signed_in
    assert tab.get("/auth/me")["id"] == who.id
    assert "previous_sid" not in cookie_of(tab.http)


def test_a_sign_in_that_leads_nowhere_ends_no_session(three):
    """A link on another site can open /auth/login: if that ended the session, anybody could sign people out."""
    tab = three.enter(ANA)
    old = three.stranger(dict(tab.http.cookies))
    with three.untouched(ANA):
        way = tab.http.get("/auth/login").headers["location"]  # only opened
        assert old.signed_in and not tab.signed_in
        params = three.google.consent(way, ANA.email)
        r = tab.http.get("/auth/callback", params={"state": params["state"], "error": "access_denied"})  # cancelled
        assert r.headers["location"] == f"{FRONT}/login?error=denied" and old.signed_in
        assert three.sign_in_at(tab, UNINVITED) == OUT and old.signed_in and not tab.signed_in  # refused
    assert three.sign_in_at(Tab(three, tab.http, BEN), BEN.email) == IN
    assert not old.signed_in, "forgotten on the way through the failed attempts"


def test_the_remembered_session_signs_nobody_in(three):
    tab = three.enter(ANA)
    sid = cookie_of(tab.http)["sid"]
    held = three.stranger({"jt_session": forged_cookie({"previous_sid": sid})})
    for path in ("/auth/me", "/applications", "/review"):
        assert held.http.get(path).status_code == 401
    assert held.http.get("/auth/connect-gmail").headers["location"] == f"{FRONT}/login"
    assert tab.signed_in


def test_signing_out_after_a_sign_in_was_given_up_ends_the_session_from_before(three):
    """The page is open, the login page was opened in another tab and left again: "Sign out" must mean it all the same."""
    tab, phone = three.enter(ANA), three.enter(ANA)
    old = three.stranger(dict(tab.http.cookies))
    tab.http.get("/auth/login")
    assert old.signed_in
    assert tab.post("/auth/logout") == {"ok": True}
    assert not old.signed_in and phone.signed_in


# ---- the owner's other mailbox ---------------------------------------------------------------------------------------

OTHER_BOX = "alex.second@mail.example"


def recorded_as(world, person, address):
    """This person's Gmail is disconnected, and the record names this address as the one that was connected."""
    tab = world.enter(person)
    tab.post("/gmail/disconnect")
    rec = world.state(person, "gmail_connection")
    world.place.change("sync_state", {"user_id": person.id, "key": "gmail_connection"}, value={**rec, "email": address})
    world.google.calls.clear()
    return tab


def not_connected(world, tab, address):
    """Refused, nothing stored for anybody. Returns whether the permission just given was withdrawn."""
    def state():  # signing in and out aside
        return {t: rows for t, rows in stored(world).items() if t not in ("users", "sessions")}
    before = state()
    answer = world.connect_at(tab, address)
    assert answer.startswith("wrong_account") and state() == before
    assert tab.get("/gmail/status")["state"] == "disconnected"
    return bool(world.google.asked("revoke"))


def test_the_owner_may_reconnect_the_other_mailbox_that_was_connected(three):
    alex = recorded_as(three, ALEX, OTHER_BOX)
    three.google.profiles[OTHER_BOX] = {"sub": "888800000000000000008"}
    assert three.connect_at(alex, OTHER_BOX) == "connected"
    assert three.state(ALEX, "gmail_connection")["email"] == OTHER_BOX and alex.get("/auth/me")["email"] == ALEX.email


@pytest.mark.parametrize("status", ["active", "blocked", "invited"])
@pytest.mark.parametrize("behind", ["her address", "her google account"])
def test_but_never_one_of_somebody_on_the_list(three, behind, status):
    """The record names Ana's address, or a mailbox of the Google account she signs in with. Her own connection must survive the attempt."""
    address = ANA.email if behind == "her address" else OTHER_BOX
    three.google.profiles[address] = {"sub": ANA.google_id if behind == "her google account" else "888800000000000000008"}
    three.place.change("users", {"id": ANA.id}, status=status)
    alex = recorded_as(three, ALEX, address)
    with three.untouched(ANA, BEN):
        assert not_connected(three, alex, address) is False, "her permission at Google was withdrawn"
    assert three.google.accounts[ANA.email]


def test_a_member_never_connects_another_address_whatever_their_record_says(three):
    three.google.profiles[OTHER_BOX] = {"sub": "888800000000000000008"}
    ben = recorded_as(three, BEN, OTHER_BOX)
    not_connected(three, ben, OTHER_BOX)
    three.google.profiles[OTHER_BOX] = {"sub": BEN.google_id}
    not_connected(three, ben, OTHER_BOX)
    three.place.change("sync_state", {"user_id": BEN.id, "key": "gmail_connection"}, value={**three.state(BEN, "gmail_connection"), "email": ANA.email})
    three.google.calls.clear()
    with three.untouched(ANA, ALEX):
        assert not_connected(three, ben, ANA.email) is False


def test_the_owners_own_address_of_another_google_account_is_refused(three):
    alex = recorded_as(three, ALEX, ALEX.email)
    three.google.profiles[ALEX.email]["sub"] = "888800000000000000008"
    not_connected(three, alex, ALEX.email)


GMAIL_BOX = f"{LONG}@gmail.com"  # a mailbox of the owner that has more than one spelling
SPELLINGS = [GMAIL_BOX, GMAIL_BOX.upper(), f"{LONG.replace('.', '')}+jobs@googlemail.com"]


@pytest.fixture(params=["connected", "disconnected"])
def owners_box(three, request):
    """The owner's Gmail connection names a mailbox that is not the address they sign in with, and nobody on the list has it."""
    three.google.profiles[GMAIL_BOX] = {"sub": "888800000000000000008"}
    alex = recorded_as(three, ALEX, GMAIL_BOX)
    if request.param == "connected":
        assert three.connect_at(alex, GMAIL_BOX) == "connected"
        three.google.calls.clear()
    return alex


@pytest.mark.parametrize("address", SPELLINGS)
def test_the_owners_mailbox_cannot_be_added_as_a_person(three, owners_box, address):
    """Whoever has that mailbox would connect it as theirs, while the owner's sync goes on reading it into the owner's account."""
    before = stored(three)
    r = owners_box.call("POST", "/people", json={"email": address})
    assert r.status_code == 409 and "connected to your own tracker" in r.json()["detail"], r.text
    assert stored(three) == before
    assert three.sign_in_at(three.stranger(), GMAIL_BOX) == OUT


def test_a_mailbox_the_owner_no_longer_uses_can_be_added(three, owners_box):
    if owners_box.get("/gmail/status")["state"] == "connected":
        owners_box.post("/gmail/disconnect")
    rec = three.state(ALEX, "gmail_connection")
    three.place.change("sync_state", {"user_id": ALEX.id, "key": "gmail_connection"}, value={**rec, "email": ALEX.email})
    assert three.connect_at(owners_box, ALEX.email) == "connected"
    assert invite(three, GMAIL_BOX)["status"] == "invited"


@pytest.mark.parametrize("address", SPELLINGS)
def test_a_member_who_shows_the_owners_mailbox_ends_nothing_of_the_owners(three, owners_box, address):
    """Google withdraws a permission for the whole account: the owner's connection would end with the member's attempt."""
    three.google.profiles[address.lower()] = {"sub": "888800000000000000008"}
    ben = three.enter(BEN)
    ben.post("/gmail/disconnect")
    three.google.calls.clear()
    with three.untouched(ALEX, ANA):
        assert not_connected(three, ben, address) is False, "the owner's permission at Google was withdrawn"
    assert_nothing_of([ALEX], ben.http.get("/gmail/status"))


def test_any_other_mailbox_a_member_shows_is_withdrawn_again(three, owners_box):
    ben = three.enter(BEN)
    ben.post("/gmail/disconnect")
    three.google.calls.clear()
    assert not_connected(three, ben, "ben.other@mail.example") is True


@pytest.mark.parametrize("state", ["connected", "disconnected"])
def test_when_the_owners_record_names_a_members_address_neither_reaches_the_other(three, state):
    """The app lets it come to this in no order: such an address is neither added nor connected. If it stands in the database all the same,
    one mailbox never serves two accounts: a connection Ana has stays hers and works, and until the record is put right neither makes a new one."""
    alex, ana = recorded_as(three, ALEX, ANA.email), three.enter(ANA)
    if state == "disconnected":
        ana.post("/gmail/disconnect")
        three.google.calls.clear()
    with three.untouched(ANA, BEN):
        assert not_connected(three, alex, ANA.email) is False
    assert alex.call("POST", "/people", json={"email": ANA.email}).status_code == 409
    with three.untouched(*EVERYBODY):
        assert three.connect_at(ana) == "wrong_account_not_withdrawn" and not three.google.asked("revoke")
        assert ana.get("/gmail/status")["state"] == state and alex.get("/gmail/status")["state"] == "disconnected"
    if state == "connected":
        three.start(ana)
        assert three.finish(ana)["last_error"] is None


# ---- the list of people ----------------------------------------------------------------------------------------------

FIELDS = {"id", "email", "role", "status", "invited_at", "joined_at", "last_sign_in_at"}


def test_the_list_shows_who_there_is_and_nothing_of_what_they_have(three):
    alex = three.enter(ALEX)
    invite(three, "new.one@mail.example")
    r = alex.http.get("/people")
    people = r.json()["people"]
    assert set(r.json()) == {"people"} and all(set(p) == FIELDS for p in people)
    assert people[0]["id"] == ALEX.id and [p["role"] for p in people] == ["owner", "member", "member", "member"]
    assert {p["email"]: p["status"] for p in people} == {ALEX.email: "active", ANA.email: "active", BEN.email: "active", "new.one@mail.example": "invited"}
    text = seen_by(r).lower()
    for p in (ANA, BEN):
        assert p.word.lower() not in text and p.name.lower() not in text and p.google_id not in text


def test_the_owner_sees_nothing_of_the_others_anywhere(three):
    alex = three.enter(ALEX)
    for path in ("/applications?limit=500", "/activity", "/notifications", "/review", "/stats/overview", "/stats/charts", "/ai/usage", "/sync/status", "/gmail/status"):
        assert_nothing_of([ANA, BEN], alex.http.get(path))


@pytest.mark.parametrize("address, status", [
    ("not an address", 422), ("", 422), ("a@b@c.example", 422), ("gr\u00fcn@mail.example", 422), ("x" * 400 + "@mail.example", 422), ("two@mail.example, three@mail.example", 422),
    (ANA.email, 409), (ANA.email.upper(), 409), (ALEX.email, 409), (f"  {BEN.email} ", 409)])
def test_what_cannot_be_added(three, address, status):
    alex, before = three.enter(ALEX), None
    before = stored(three)
    r = alex.call("POST", "/people", json={"email": address})
    assert r.status_code == status, r.text
    assert stored(three) == before


def test_the_same_gmail_address_is_not_added_twice(three):
    alex = three.enter(ALEX)
    alex.post("/people", {"email": f"{LONG}@gmail.com"}, status=201)
    for again in (f"{LONG.replace('.', '')}@gmail.com", f"{LONG}+x@googlemail.com"):
        assert alex.call("POST", "/people", json={"email": again}).status_code == 409


def test_two_owners_tabs_adding_the_same_address_add_it_once(three):
    alex, got = three.enter(ALEX), []
    start = threading.Barrier(4)

    def add():
        tab = alex.again()
        start.wait()
        got.append(tab.call("POST", "/people", json={"email": "new.one@mail.example"}).status_code)
    threads = [threading.Thread(target=add) for _ in range(4)]
    [t.start() for t in threads], [t.join(30) for t in threads]
    assert sorted(got) == [201, 409, 409, 409]


def test_blocking_ends_every_device_at_once_and_keeps_the_data(three):
    alex, laptop, phone, ben = three.enter(ALEX), three.enter(ANA), three.enter(ANA), three.enter(BEN)
    assert laptop.signed_in and phone.signed_in  # both in the cache now
    kept = {t: rows for t, rows in three.whose(ANA.id).items() if t not in ("users", "sessions")}
    assert alex.post(f"/people/{ANA.id}/block")["status"] == "blocked"
    assert not laptop.signed_in and not phone.signed_in and ben.signed_in and alex.signed_in
    assert three.place.rows("sessions", user_id=ANA.id) == []
    assert {t: rows for t, rows in three.whose(ANA.id).items() if t not in ("users", "sessions")} == kept
    assert three.sign_in_at(three.stranger(), ANA.email) == OUT

    assert alex.post(f"/people/{ANA.id}/unblock")["status"] == "active"
    assert not laptop.signed_in and not phone.signed_in, "an old cookie does not come back to life"
    again = three.enter(ANA)
    assert again.get("/applications")["total"] == 6


def test_a_sign_in_under_way_when_the_block_comes_does_not_get_in(three):
    """Block falls between Google's answer and the new session."""
    alex, tab = three.enter(ALEX), three.stranger()
    params = three.google.consent(tab.http.get("/auth/login").headers["location"], ANA.email)
    hold, out = three.google.hold("exchange"), []
    t = threading.Thread(target=lambda: out.append(tab.http.get("/auth/callback", params=params)))
    t.start()
    hold.wait()
    alex.post(f"/people/{ANA.id}/block")
    hold.release()
    t.join(30)
    three.reset_memory()
    assert out[0].headers["location"] == OUT and not tab.signed_in
    assert three.place.rows("sessions", user_id=ANA.id) == []


def test_unblocking_somebody_who_never_joined_leaves_them_invited(three):
    alex = three.enter(ALEX)
    made = alex.post("/people", {"email": "new.one@mail.example"}, status=201)
    assert alex.post(f"/people/{made['id']}/block")["status"] == "blocked"
    assert three.sign_in_at(three.stranger(), "new.one@mail.example") == OUT
    assert alex.post(f"/people/{made['id']}/unblock")["status"] == "invited"
    assert three.sign_in_at(three.stranger(), "new.one@mail.example") == IN


def test_blocking_twice_and_unblocking_twice_is_harmless(three):
    alex = three.enter(ALEX)
    for verb, status in (("block", "blocked"), ("block", "blocked"), ("unblock", "active"), ("unblock", "active")):
        assert alex.post(f"/people/{ANA.id}/{verb}")["status"] == status


def test_the_owner_cannot_lock_himself_out(three):
    alex = three.enter(ALEX)
    for verb in ("block", "unblock"):
        assert alex.call("POST", f"/people/{ALEX.id}/{verb}").status_code == 422
    assert alex.signed_in and users(three)[ALEX.email]["status"] == "active"


def test_somebody_who_is_not_on_the_list_is_not_found(three):
    alex = three.enter(ALEX)
    before = stored(three)
    for verb in ("block", "unblock"):
        assert alex.call("POST", f"/people/{NOBODY}/{verb}").status_code == 404
        assert alex.call("POST", f"/people/not-an-id/{verb}").status_code in (404, 422)
    assert stored(three) == before


def test_the_role_in_the_row_is_not_enough_to_be_the_owner(three):
    """ALLOWED_EMAIL has the last word: an owner row with another address is a guest on the owner's page."""
    alex = three.enter(ALEX)
    three.mp.setenv("ALLOWED_EMAIL", "somebody.new@mail.example")
    config.get_settings.cache_clear()
    three.reset_memory()
    r = alex.http.get("/people")
    assert r.status_code in (401, 403)
    me = alex.http.get("/auth/me")
    assert me.status_code == 401 or me.json()["role"] == "member"


# ---- the zone in Settings --------------------------------------------------------------------------------------------


def test_the_time_zone_can_be_changed_and_only_ones_own(three):
    ana, phone = three.enter(ANA), three.enter(ANA)
    phone.get("/auth/me")
    with three.untouched(ALEX, BEN):
        r = ana.call("PATCH", "/auth/me", json={"time_zone": "Pacific/Auckland"})
    assert r.status_code == 200 and r.json() == {**ana.get("/auth/me")} and r.json()["time_zone"] == "Pacific/Auckland"
    assert phone.get("/auth/me")["time_zone"] == "Pacific/Auckland", "her other device sees it at once"
    before = three.everything()
    for body in ({"time_zone": "Mars/Phobos"}, {"time_zone": ""}, {"time_zone": None}, {"time_zone": "../UTC"}, {}, {"time_zone": "UTC", "role": "owner"},
                 {"time_zone": "UTC", "id": BEN.id}, {"time_zone": "UTC", "email": ALEX.email}):
        assert ana.call("PATCH", "/auth/me", json=body).status_code == 422, body
    assert three.everything() == before


# ---- a developer's machine -------------------------------------------------------------------------------------------


def test_without_sign_in_a_local_server_works_as_the_owner(three):
    three.mp.setenv("AUTH_DISABLED", "true")
    config.get_settings.cache_clear()
    tab = three.stranger()
    assert tab.get("/auth/me")["id"] == ALEX.id
    assert_nothing_of([ANA, BEN], tab.http.get("/applications"))


# ---- the log ---------------------------------------------------------------------------------------------------------


def test_no_log_line_names_anybody(three, logged):
    """Signing in and out, being refused, syncs that work and fail, a block, and errors in the middle of requests."""
    from app import db as dbmod

    for p in EVERYBODY:
        three.deliver(p, *(letter(p, n, at=three.clock.now - timedelta(hours=1)) for n in (20, 21)))
    alex, ana, ben = (three.enter(p) for p in EVERYBODY)
    three.sign_in_at(three.stranger(), UNINVITED)
    made = alex.post("/people", {"email": "new.one@mail.example"}, status=201)
    for t in (alex, ana):
        three.start(t)
        three.finish(t)
    three.google.failing[BEN.email] = RuntimeError(f"no mail for {BEN.email}")
    three.start(ben)
    three.finish(ben)
    ben.http.get("/gmail/status")
    three.google.failing.clear()
    alex.post(f"/people/{ANA.id}/block")

    class Broken:
        def table(self, name):
            raise RuntimeError(f"{name} of {BEN.id} {BEN.email} {BEN.word} is gone")

    real = dbmod._real_client
    three.mp.setattr(dbmod, "_real_client", lambda: Broken())
    failed = [tab.call(m, path, json=body) for tab, m, path, body in (
        (ben, "GET", "/applications", None), (ben, "GET", f"/applications/{code(1)}", None), (ben, "POST", "/sync", None), (alex, "POST", f"/people/{ANA.id}/unblock", None),
        (alex, "POST", f"/people/{made['id']}/block", None), (alex, "POST", "/people", {"email": "third@mail.example"}), (alex, "GET", "/people", None))]
    three.mp.setattr(dbmod, "_real_client", real)
    assert {r.status_code for r in failed} == {500}
    for r in failed:
        assert_nothing_of(EVERYBODY, r)
    said = "\n".join(logged).lower()
    assert said, "nothing was logged at all: this test proves nothing"
    for words in (*(p.traces for p in EVERYBODY), [UNINVITED, "new.one@mail.example", "third@mail.example", made["id"]]):
        assert not [x for x in words if x in said], [line for line in logged if any(x in line.lower() for x in words)]


# ---- the hour between the two database steps -------------------------------------------------------------------------


@needs_postgres
def test_the_new_backend_works_between_step_1_and_step_2(monkeypatch):
    """The release puts it on the database after step 1: the owner notices nothing, nobody else can be added yet, and step 2 changes nothing for it."""
    import accounts_support as support
    from accounts_support import Postgres, Rest, belongings
    from disconnect_support import TOKEN_KEY
    from test_accounts_migrations import STEP_1, STEP_2, Db

    db = Db()
    rows = None
    try:
        from app import crypto
        from disconnect_support import DAY0

        rows = belongings(ALEX, DAY0, rooted=False)
        for t in rows.values():
            for r in t:
                del r["user_id"]
        support.put(db.c, rows)
        db.c.execute("select setval('public.app_code_seq', 8)")
        db.run(STEP_1)
        place = Postgres.__new__(Postgres)
        place.name, place.c, place.lock = db.name, db.c, threading.RLock()
        place.rest = Rest(db.name)
        place.client, place.names = place.rest.client(), db.tables()
        world = Accounts(monkeypatch, place)
        try:
            owner = str(db.one("select id from users"))
            token = world.google.issue(ALEX.email)
            db.insert("sync_state", key="gmail_refresh_token", value={"v": 2, "ciphertext": crypto.encrypt(token, TOKEN_KEY, 2)})
            world.google.boxes[ALEX.email] = {}
            world.deliver(ALEX, letter(ALEX, 20, at=world.clock.now - timedelta(hours=1), thread="t-1"))
            alex = world.stranger()
            alex.person = ALEX
            assert world.sign_in_at(alex, ALEX.email) == IN
            assert alex.get("/auth/me")["id"] == owner and alex.get("/applications")["total"] == 8
            assert alex.get("/health/ready") == {"ok": True, "db": True}
            assert alex.post("/applications", {"company": "Wonka", "role": "Taster"}, status=201)["app_code"] == code(9)
            world.start(alex)
            assert world.finish(alex)["job"]["error"] is None
            r = alex.call("POST", "/people", json={"email": ANA.email})
            assert r.status_code == 409 and r.json()["detail"] == "People can be added once the second database step is done."
            pages = {p: alex.get(p) for p in ("/applications", "/stats/overview", "/review", "/activity", "/notifications", "/gmail/status")}
            db.run(STEP_2)
            until(lambda: alex.http.get("/applications").status_code == 200, "PostgREST did not read the schema again")
            assert {p: alex.get(p) for p in pages} == pages
            assert alex.post("/people", {"email": ANA.email}, status=201)["status"] == "invited"
        finally:
            world.close()
            place.rest.stop()
    finally:
        db.close()


def test_a_backend_without_the_tables_says_it_is_not_ready(w):
    """The new backend on the database as it is today: the wake-up screen must not say it works."""
    from app import db as dbmod

    class Old:
        def table(self, name):
            assert name in ("applications", "emails", "activity_log", "review_items", "ai_usage", "sync_state"), f"relation {name} does not exist"
            return w.place.client.table(name)

    w.mp.setattr(dbmod, "_real_client", lambda: Old())
    r = w.stranger().http.get("/health/ready")
    assert r.status_code == 503 and r.json() == {"ok": False, "db": False}
