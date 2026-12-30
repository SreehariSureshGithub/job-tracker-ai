"""Signing in and connecting Gmail are two steps (brief 04, part 1). Signing in asks who you are and never touches the Gmail connection.
Connecting is started by somebody who is signed in, stores a token only when everything is right, and never ends the session."""
import json
from datetime import timedelta

import pytest
import requests
from disconnect_support import (
    CONNECTION, FRONT, GMAIL, IDENTITY, OWNER, STRANGER, TOKEN, cookie_of, forged_cookie, logged, query, world,  # noqa: F401
)

from app import config

ANOTHER_BOX = "applications@post.example"  # a mailbox that is not the address used to sign in

STARTS = {
    "never connected": lambda w: w.sign_in(),
    "live, version 1": lambda w: w.live(1),
    "live, version 2": lambda w: w.live(2),
    "connected": lambda w: w.connected(),
    "disconnected": lambda w: w.disconnected(),
}
STATE_OF = {"never connected": "not_connected", "disconnected": "disconnected"}
every_start = pytest.mark.parametrize("start", STARTS)


def stored(w):
    """Everything in the database except the sign-in's own two tables."""
    return {t: rows for t, rows in w.db.tables.items() if t not in ("sessions", "sign_ins")}


# ---- signing in ------------------------------------------------------------------------------------------------------


def test_signing_in_asks_google_who_you_are_and_nothing_else(world):  # noqa: F811
    q = query(world.http.get("/auth/login").headers["location"])
    assert sorted(q["scope"].split()) == sorted(IDENTITY)
    assert q.get("access_type", "online") == "online", "offline access is for reading mail in the background"
    assert q["prompt"] == "select_account" and "login_hint" not in q  # it would show the owner's address to anybody
    assert "include_granted_scopes" not in q  # it would bring the Gmail permission back in
    assert q["redirect_uri"] == "http://localhost:8000/auth/callback" and q["state"] and q["code_challenge"]


def test_signing_in_works_without_any_gmail(world):  # noqa: F811
    assert world.sign_in() == f"{FRONT}/"
    assert world.get("/auth/me")["email"] == OWNER
    assert world.db.state_row(TOKEN) is None and world.db.state_row(CONNECTION) is None
    assert world.gmail()["state"] == "not_connected"


@pytest.mark.parametrize("google_sends_a_token", [None, True], ids=["as asked", "with a refresh token"])
@every_start
def test_signing_in_leaves_the_gmail_connection_as_it_was(world, start, google_sends_a_token):  # noqa: F811
    STARTS[start](world)
    before, token = world.db.gmail_rows(), world.token()
    world.post("/auth/logout")
    world.google.refresh_tokens = google_sends_a_token
    world.clock.now += timedelta(minutes=5)
    assert world.sign_in() == f"{FRONT}/" and world.signed_in()
    assert world.db.gmail_rows() == before and world.token() == token
    assert world.google.asked("revoke") == []
    assert world.gmail()["state"] == STATE_OF.get(start, "connected")


@pytest.mark.parametrize("problem", ["denied", "state", "exchange", "not_allowed", "not verified"])
def test_a_failed_sign_in_leaves_the_gmail_connection_too(world, problem):  # noqa: F811
    world.live()
    before = world.db.gmail_rows()
    params = world.google.consent(world.http.get("/auth/login").headers["location"], STRANGER if problem == "not_allowed" else OWNER,
                                  verified=problem != "not verified")
    if problem == "denied":
        params = {"error": "access_denied", "state": params["state"]}
    if problem == "state":
        params["state"] = "somebody-elses"
    if problem == "exchange":
        world.google.exchange_answer = (400, {"error": "invalid_grant"})
    assert world.come_back(params) == f"{FRONT}/login?error={'not_allowed' if problem == 'not verified' else problem}"
    assert not world.signed_in() and world.db.gmail_rows() == before


def test_a_sign_in_started_before_the_release_is_finished_after_it(world):  # noqa: F811
    """The version before accounts kept a sign-in in progress in sync_state, where nobody looks for it now. It ends calmly on the login page
    with "try again", whatever Google sends along, and signing in again works."""
    token = world.live()
    before = world.db.gmail_rows()
    params = world.google.consent(world.http.get("/auth/login").headers["location"], also=[GMAIL])
    world.google.refresh_tokens = True
    (row,) = world.db.tables["sign_ins"]
    world.db.tables["sign_ins"] = []
    world.db.put_state("oauth_pending", {"items": {row["id_hash"]: {"state": row["state"], "verifier": row["verifier"], "created": row["created_at"]}}})
    assert world.come_back(params) == f"{FRONT}/login?error=state" and not world.signed_in()
    assert world.db.gmail_rows() == before and world.token() == token and world.google.asked("exchange") == []
    assert world.sign_in() == f"{FRONT}/" and world.signed_in()
    assert world.db.gmail_rows() == before and world.token() == token


# ---- connecting: what Google is asked --------------------------------------------------------------------------------


def test_connecting_asks_for_gmail_with_an_account_chooser(world):  # noqa: F811
    world.sign_in()
    sid = world.cookie()["sid"]
    q = query(world.start_connect())
    assert sorted(q["scope"].split()) == sorted([*IDENTITY, GMAIL])
    assert q["access_type"] == "offline" and q["prompt"].split() == ["select_account", "consent"]
    assert "login_hint" not in q and "include_granted_scopes" not in q
    assert q["redirect_uri"] == "http://localhost:8000/auth/callback" and q["state"] and q["code_challenge"]
    assert world.cookie()["sid"] == sid and world.signed_in()  # you stay signed in, also when you never come back
    assert q["state"] not in json.dumps(world.cookie())


@pytest.mark.parametrize("who", ["nobody", "signed out", "session ended"])
def test_connecting_needs_a_live_session(world, who):  # noqa: F811
    if who != "nobody":
        world.sign_in()
        old = dict(world.http.cookies)
        if who == "signed out":
            world.post("/auth/logout")
            world.http = world.browser(old)
        else:
            world.clock.now += timedelta(days=31)
            world.reset_memory()
    before, world.google.calls = stored(world), []
    assert world.start_connect() == f"{FRONT}/login"
    assert stored(world) == before and world.google.calls == []


def test_connecting_with_the_local_bypass_never_reaches_google(world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("AUTH_DISABLED", "true")
    config.get_settings.cache_clear()
    assert world.start_connect() == f"{FRONT}/settings"
    assert world.db.tables["sign_ins"] == [] and world.google.calls == []


def test_connecting_counts_as_a_sign_in_attempt_for_the_rate_limit(world):  # noqa: F811
    world.sign_in()  # two of the twenty a minute
    codes = [world.http.get("/auth/connect-gmail" if i % 2 else "/auth/login").status_code for i in range(19)]
    assert codes == [302] * 18 + [429]
    assert world.http.get("/auth/connect-gmail").status_code == 429


# ---- connecting: it works --------------------------------------------------------------------------------------------


@every_start
def test_connecting_stores_the_token_and_the_record_together(world, start):  # noqa: F811
    STARTS[start](world)
    old, sid, n = world.db.state(CONNECTION) or {}, world.cookie()["sid"], len(world.db.statements)
    assert world.connect() == "connected"
    rec = world.db.state(CONNECTION)
    assert world.token() in world.google.accounts[OWNER] and world.db.state(TOKEN)["v"] == 2
    assert rec["id"] and rec["id"] != old.get("id") and rec["email"] == OWNER and rec["connected_at"]
    assert "disconnected_at" not in rec
    touching = [s for s in world.db.statements[n:] if s.table == "sync_state" and
                {TOKEN, CONNECTION} & {r["key"] for r in (s.payload if isinstance(s.payload, list) else [s.payload])}]
    assert len(touching) == 1, "one statement, so there is never a token without its record"
    assert world.cookie() == {"sid": sid} and world.signed_in()
    assert world.gmail()["state"] == "connected" and world.google.asked("revoke") == []


@pytest.mark.parametrize("form", ["string", "list", None], ids=["a string", "a list", "not named: what was asked for"])
def test_the_granted_scopes_are_read_however_google_writes_them(world, form):  # noqa: F811
    world.sign_in()
    world.google.scope_form = form
    assert world.connect() == "connected"


@pytest.mark.parametrize("address", ["Alex.Morgan@Mail.Example", OWNER.upper()])
def test_the_address_is_compared_without_case(world, address):  # noqa: F811
    world.sign_in()
    assert world.connect(address) == "connected"
    world.disconnect()
    assert world.connect(OWNER) == "connected"


def test_connecting_again_replaces_the_token_of_a_connection_that_works(world):  # noqa: F811
    world.connected()
    first = world.token()
    assert world.connect() == "connected" and world.token() != first
    assert world.gmail()["state"] == "connected" and world.gmail()["reminders_paused_on"] is None


# ---- connecting: it does not work ------------------------------------------------------------------------------------


def fail(w, how):
    """Start connecting and fail in this way. Returns the result code."""
    url = w.start_connect()
    if how == "cancelled":
        return w.code(w.come_back({"error": "access_denied", "state": query(url)["state"]}))
    if how == "failed":
        w.google.exchange_answer = (400, {"error": "invalid_grant"})
    if how == "no answer":
        w.google.exchange_answer = requests.ConnectionError("no route to Google")
    if how == "no_refresh_token":
        w.google.refresh_tokens = False
    params = w.google.consent(url, STRANGER if how.startswith("wrong_account") else OWNER, untick=[GMAIL] if how == "not_ticked" else ())
    if how == "wrong_account_not_withdrawn":
        w.google.revoke_answer = (500, {"error": "internal_failure"})
    if how == "expired":
        params["state"] = "somebody-elses"
    if how == "too late":
        w.clock.now += timedelta(minutes=11)
    return w.code(w.come_back(params))


RESULT = {"no answer": "failed", "too late": "expired"}
FAILURES = ["cancelled", "not_ticked", "wrong_account", "wrong_account_not_withdrawn", "no_refresh_token", "expired", "too late", "failed", "no answer"]


@pytest.mark.parametrize("how", FAILURES)
@every_start
def test_a_failed_connect_changes_nothing_and_keeps_you_signed_in(world, logged, start, how):  # noqa: F811
    STARTS[start](world)
    before, sid = json.dumps(stored(world), sort_keys=True), world.cookie()["sid"]
    assert fail(world, how) == RESULT.get(how, how)
    assert json.dumps(stored(world), sort_keys=True) == before
    assert world.cookie() == {"sid": sid} and world.signed_in()
    world.google.exchange_answer = world.google.revoke_answer = None
    assert world.gmail()["state"] == STATE_OF.get(start, "connected")  # a connection that worked still does, at Google too
    text = "\n".join(logged)
    assert "S3cret" not in text and OWNER not in text and STRANGER not in text and "@" not in text, text


@pytest.mark.parametrize("form", ["string", "list", "a string inside the library"])
def test_an_unticked_permission_is_seen_in_what_google_granted(world, monkeypatch, form):  # noqa: F811
    """`creds.scopes` holds what was asked for: with it, an unticked Gmail would look granted."""
    from oauthlib.oauth2.rfc6749 import parameters

    world.sign_in()
    if form in ("string", "list"):
        world.google.scope_form = form
    else:
        monkeypatch.setattr(parameters, "scope_to_list", lambda scope: scope)
    assert world.connect(untick=[GMAIL]) == "not_ticked"
    assert world.db.state(TOKEN) is None and world.google.asked("revoke") == []
    assert world.connect() == "connected"  # and a ticked one is not missed


@pytest.mark.parametrize("sent", ["refresh", "access"])
def test_a_wrong_account_gets_its_permission_withdrawn(world, sent):  # noqa: F811
    world.live()
    world.google.refresh_tokens = sent == "refresh"
    assert world.connect(STRANGER) == "wrong_account"
    (withdrawn,) = world.google.asked("revoke")
    assert withdrawn.startswith(sent + "-") and world.google.accounts[STRANGER] == set()
    assert world.gmail()["expected_email"] == OWNER and world.gmail()["state"] == "connected"
    assert STRANGER not in json.dumps(world.db.tables)


def test_a_wrong_account_without_gmail_ticked_is_still_the_wrong_account(world):  # noqa: F811
    world.sign_in()
    assert world.connect(STRANGER, untick=[GMAIL]) == "wrong_account"
    assert world.google.accounts[STRANGER] == set() and world.db.state(TOKEN) is None


@pytest.mark.parametrize("answer", [(503, b"<html>try later</html>"), requests.Timeout("too slow"), requests.ConnectionError("no route")], ids=repr)
def test_when_a_wrong_accounts_permission_cannot_be_withdrawn_the_result_says_so(world, answer):  # noqa: F811
    world.sign_in()
    world.google.revoke_answer = answer
    assert world.connect(STRANGER) == "wrong_account_not_withdrawn"
    assert world.db.state(TOKEN) is None and world.db.state(CONNECTION) is None


def test_an_address_google_has_not_verified_is_not_yours(world):  # noqa: F811
    world.sign_in()
    assert world.connect(OWNER, verified=False) != "connected"
    assert world.db.state(TOKEN) is None and world.db.state(CONNECTION) is None and world.signed_in()


def test_only_the_mailbox_that_was_connected_before_can_be_connected_again(world):  # noqa: F811
    world.sign_in()
    world.db.put_state(TOKEN, {})
    world.db.put_state(CONNECTION, {"id": "c1", "email": ANOTHER_BOX, "connected_at": "2026-12-01T08:00:00+00:00",
                                    "disconnected_at": "2026-12-20T08:00:00+00:00", "paused_on": "2026-12-20", "withdrawn": True})
    before = world.db.gmail_rows()
    assert world.gmail()["expected_email"] == ANOTHER_BOX
    assert world.connect(OWNER) == "wrong_account" and world.db.gmail_rows() == before
    assert world.connect(ANOTHER_BOX.title()) == "connected"
    assert world.gmail()["state"] == "connected" and world.get("/auth/me")["email"] == OWNER


# ---- which of the two it is, is decided on the server ----------------------------------------------------------------


def test_the_browser_cannot_turn_a_sign_in_into_a_connect(world):  # noqa: F811
    world.live()
    before = world.db.gmail_rows()
    params = world.google.consent(world.http.get("/auth/login").headers["location"], also=[GMAIL])
    world.google.refresh_tokens = True
    assert world.come_back({**params, "purpose": "connect", "scope": GMAIL, "gmail": "connected"}) == f"{FRONT}/"
    assert world.db.gmail_rows() == before


def test_the_browser_cannot_turn_a_connect_into_a_sign_in(world):  # noqa: F811
    world.sign_in()
    sid = world.cookie()["sid"]
    params = world.google.consent(world.start_connect(), STRANGER)
    assert world.code(world.come_back({**params, "purpose": "login"})) == "wrong_account"
    params = world.google.consent(world.start_connect())
    assert world.code(world.come_back({**params, "purpose": "login"})) == "connected"
    assert world.cookie() == {"sid": sid}


def test_a_connect_started_before_another_sign_in_is_void(world):  # noqa: F811
    world.sign_in()
    params = world.google.consent(world.start_connect())
    world.sign_in()
    assert world.code(world.come_back(params)) == "expired"
    assert world.db.state(TOKEN) is None


def test_a_connect_belongs_to_the_session_that_started_it(world):  # noqa: F811
    world.sign_in()
    params = world.google.consent(world.start_connect())
    pending = world.cookie()["oauth"]
    phone = world.browser()
    world.sign_in(http=phone)
    mixed = world.browser({"jt_session": forged_cookie({"sid": cookie_of(phone)["sid"], "oauth": pending})})
    assert world.code(world.come_back(params, http=mixed)) == "expired"
    assert world.db.state(TOKEN) is None and world.db.state(CONNECTION) is None and world.signed_in(mixed)


@pytest.mark.parametrize("ended", ["signed out elsewhere", "no session in the cookie"])
def test_a_connect_whose_session_has_ended_stores_nothing_and_signs_nobody_in(world, ended):  # noqa: F811
    world.sign_in()
    params = world.google.consent(world.start_connect())
    exchanged = len(world.google.asked("exchange"))
    browser = world.same_browser()
    if ended == "signed out elsewhere":
        world.post("/auth/logout")
    else:
        browser = world.browser({"jt_session": forged_cookie({"oauth": world.cookie()["oauth"]})})
    assert world.come_back(params, http=browser).startswith(f"{FRONT}/login")
    assert world.db.state(TOKEN) is None and world.db.state(CONNECTION) is None
    assert not world.signed_in(browser)
    assert len(world.google.asked("exchange")) == exchanged  # nothing is fetched that nobody will keep


def test_a_connect_can_be_finished_only_once(world):  # noqa: F811
    world.sign_in()
    params = world.google.consent(world.start_connect())
    replay = world.same_browser()
    assert world.code(world.come_back(params)) == "connected"
    before = world.db.gmail_rows()
    assert world.code(world.come_back(params, http=replay)) == "expired"
    assert world.code(world.come_back(params)) == "expired"
    assert world.db.gmail_rows() == before and world.gmail()["state"] == "connected"


def test_a_callback_nobody_started_is_refused(world):  # noqa: F811
    assert world.come_back({"code": "made-up", "state": "made-up"}) == f"{FRONT}/login?error=state"
    world.sign_in()
    assert world.code(world.come_back({"code": "made-up", "state": "made-up"})) == "expired"
    assert world.signed_in()


def test_the_pending_connect_holds_no_session_id(world):  # noqa: F811
    world.sign_in()
    world.start_connect()
    assert world.cookie()["sid"] not in json.dumps(world.db.tables)
