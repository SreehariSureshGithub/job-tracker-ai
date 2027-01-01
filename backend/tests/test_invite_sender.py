"""The sending address (brief, part 1; contract, "The sending address" and "Answers"): who may connect it, what Google is asked for, what comes back, what
is shown of it and to whom, and what happens when one Google account serves two purposes."""
import json
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import requests

import accounts_support as support
import recorded
from accounts_support import ALEX, ANA, BEN, FRONT, NOBODY, UNINVITED, needs_postgres
from app import config
from disconnect_support import GMAIL, IDENTITY, TOKEN, CONNECTION, cookie_of, forged_cookie, query
from invite_support import (MAIL_ROW, OFF, SEND, SEND_SCOPES, SENDER, SENDER_ROW, begin, brief_moment, m, no_route, on, ready,  # noqa: F401
                            result_of, together, v)
from test_accounts_routes import OUTSIDERS, routes_of
from test_demo import demo, visitor  # noqa: F401

PERSON = {"id", "email", "role", "status", "invited_at", "joined_at", "last_sign_in_at", "invitation", "sends_invitations"}
ROUTES = [("POST", f"/people/{ANA.id}/invitation"), ("POST", f"/people/{NOBODY}/invitation"), ("POST", "/people/sending/test"), ("POST", "/people/sending/disconnect")]


def sending_of(world):
    return world.alex.get("/people")["sending"]


def rows(world):
    """Everything but the sign-ins under way and the sessions."""
    return {t: r for t, r in world.everything().items() if t not in ("sign_ins", "sessions")}


def gmail_rows(world, p):
    return json.dumps([world.state(p, TOKEN), world.state(p, CONNECTION)], sort_keys=True)


# ---- what Google is asked for ----------------------------------------------------------------------------------------


def asked(world, tab, path):
    return query(world.way_to_google(tab, path))


@pytest.mark.parametrize("who", [None, ALEX, BEN], ids=["nobody", "the owner", "a member"])
def test_signing_in_asks_who_you_are_and_nothing_else(v, who):
    q = asked(v, v.enter(who) if who else v.stranger(), "/auth/login")
    assert set(q["scope"].split()) == IDENTITY and q["access_type"] == "online"
    assert "include_granted_scopes" not in q and "login_hint" not in q and not q["state"].startswith("send.")


@pytest.mark.parametrize("path", ["/auth/connect-gmail", "/auth/connect-gmail?from=welcome"])
@pytest.mark.parametrize("who", [ALEX, BEN], ids=["the owner", "a member"])
def test_connecting_gmail_never_asks_to_send(v, who, path):
    ready(v)  # also while a sending address is connected
    q = asked(v, v.enter(who), path)
    assert set(q["scope"].split()) == {*IDENTITY, GMAIL} and len(q["scope"].split()) == 4
    assert "include_granted_scopes" not in q and "login_hint" not in q and not q["state"].startswith("send.")


def test_the_sending_flow_asks_for_these_three_and_nothing_else(v):
    q = asked(v, v.alex, "/auth/connect-sending")
    assert set(q["scope"].split()) == SEND_SCOPES and len(q["scope"].split()) == 3
    assert q["access_type"] == "offline" and set(q["prompt"].split()) == {"select_account", "consent"}
    assert q["redirect_uri"] == "http://localhost:8000/auth/callback" and q["code_challenge_method"] == "S256"
    assert set(q) == {"response_type", "client_id", "redirect_uri", "scope", "state", "code_challenge", "code_challenge_method", "prompt", "access_type"}
    assert q["state"].startswith("send.") and len(q["state"]) > 30
    assert asked(v, v.alex, "/auth/connect-sending")["state"] != q["state"]


def test_the_attempt_is_stored_as_the_database_allows(v):
    """`sign_ins.purpose` has a check (login, connect), and no change to the database is allowed. With Postgres this is the real check."""
    state = asked(v, v.alex, "/auth/connect-sending")["state"]
    row, = v.place.rows("sign_ins")
    assert (row["purpose"], row["state"]) == ("connect", state) and row["session_hash"] and row["verifier"]
    assert "verifier" not in json.dumps(cookie_of(v.alex.http)) and state not in json.dumps(cookie_of(v.alex.http))


# ---- who may begin ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", OUTSIDERS, ids=lambda f: f.__name__)
def test_who_is_not_signed_in_is_sent_to_the_sign_in_page(v, who):
    tab = who(v)
    before = v.everything()
    r = tab.http.get("/auth/connect-sending")
    assert (r.status_code, r.headers["location"]) == (302, f"{FRONT}/login")
    assert v.everything() == before and "oauth" not in cookie_of(tab.http)


@pytest.mark.parametrize("who", [ANA, BEN], ids=["ana", "ben"])
def test_a_member_is_sent_home(v, who):
    tab = v.enter(who)
    before = v.everything()
    r = tab.http.get("/auth/connect-sending")
    assert (r.status_code, r.headers["location"]) == (302, f"{FRONT}/")
    assert v.everything() == before and "oauth" not in cookie_of(tab.http) and tab.signed_in


def test_the_role_in_the_row_is_not_enough(v):
    """ALLOWED_EMAIL has the last word, here too."""
    v.mp.setenv("ALLOWED_EMAIL", "somebody.new@mail.example")
    config.get_settings.cache_clear()
    v.reset_memory()
    r = v.alex.http.get("/auth/connect-sending")
    assert r.headers["location"] in (f"{FRONT}/", f"{FRONT}/login")
    for method, path in ROUTES:
        assert v.alex.call(method, path).status_code in (401, 403)


def test_without_sign_in_on_a_developers_machine(v):
    v.mp.setenv("AUTH_DISABLED", "true")
    config.get_settings.cache_clear()
    r = v.stranger().http.get("/auth/connect-sending")
    assert (r.status_code, r.headers["location"]) == (302, f"{FRONT}/settings")


def test_it_counts_as_a_sign_in_attempt(v):
    """Together with the other ways to Google: twenty a minute from one address."""
    paths = ["/auth/connect-sending", "/auth/connect-gmail", "/auth/connect-sending", "/auth/callback"]
    got = [v.alex.http.get(paths[n % 4]).status_code for n in range(20)]
    assert set(got) == {302}
    r = v.alex.http.get("/auth/connect-sending")
    assert r.status_code == 429 and r.headers["retry-after"]


def test_the_demo_has_none_of_it(demo):  # noqa: F811
    there = routes_of(demo)
    assert not [r for r in there if "sending" in r or "invitation" in r or "/people" in r]
    c = visitor(demo)
    for method, path in (("GET", "/auth/connect-sending"), *ROUTES):
        assert c.request(method, path).status_code == 404
    status = c.get("/gmail/status")
    assert "also_sends" not in status.text and "invite_" not in status.text


# ---- what the answers say to whom ------------------------------------------------------------------------------------


def test_members_and_strangers_are_refused_and_told_nothing(on):
    """Connected, and somebody invited with a letter: nobody but the owner sees or uses any of it."""
    made = on.invite(on.alex)
    ben, nobody = on.enter(BEN), on.stranger()
    before, tries = on.everything(), on.tried()
    routes = [("GET", "/people"), ("POST", f"/people/{made['id']}/invitation"), *ROUTES]
    for method, path in routes:
        r = ben.call(method, path)
        assert r.status_code == 403 and r.json() == {"detail": "Only the owner can do this."}, (path, r.text)
        r = nobody.call(method, path)
        assert r.status_code == 401 and r.json() == {"detail": "Not authenticated"}, (path, r.text)
    assert on.everything() == before and on.tried() == tries and not on.google.asked("revoke")
    assert sending_of(on)["state"] == "on"


def test_a_blocked_person_gets_no_further(on):
    ana = on.enter(ANA)
    on.alex.post(f"/people/{ANA.id}/block")
    for method, path in ROUTES:
        assert ana.call(method, path).status_code == 401
    assert ana.http.get("/auth/connect-sending").headers["location"] == f"{FRONT}/login"


def test_a_page_of_another_site_can_do_none_of_it(on):
    """The owner's browser, and a request that another site made."""
    before = on.everything()
    for method, path in ROUTES:
        assert on.alex.call(method, path, headers={"Origin": "https://evil.example"}).status_code == 403
    assert on.everything() == before and not on.tried() and not on.google.asked("revoke")


def test_an_old_tab_of_somebody_else_does_none_of_it(on):
    before = on.everything()
    for method, path in (("GET", "/people"), *ROUTES):
        assert on.alex.call(method, path, headers={"X-ApplTrack-User": ANA.id}).status_code == 409
    assert on.everything() == before and not on.tried()


def test_the_list_without_a_sending_address(v):
    page = v.alex.get("/people")
    assert set(page) == {"people", "sending", "invitation_text"} and page["sending"] == OFF
    for p in page["people"]:
        assert set(p) == PERSON and p["invitation"] is None and p["sends_invitations"] is False
    assert "{address}" in page["invitation_text"] and FRONT in page["invitation_text"]


def test_the_list_with_one(on):
    page = on.alex.get("/people")
    s = page["sending"]
    assert set(s) == set(OFF)
    assert (s["state"], s["email"], s["also_used_by"]) == ("on", SENDER, None) and s["connected_at"]
    assert [p["sends_invitations"] for p in page["people"]] == [False] * 3


# ---- what comes back from Google -------------------------------------------------------------------------------------


def test_connected(v):
    gmail = {p.key: gmail_rows(v, p) for p in (ALEX, ANA, BEN)}
    with v.untouched(ANA, BEN):
        assert v.sending(v.alex) == "connected"
    row = v.state(ALEX, SENDER_ROW)
    assert set(row) == {"id", "email", "google_id", "token", "connected_at"}
    assert row["email"] == SENDER and row["google_id"] == v.google.profile(SENDER)["sub"]
    token = v.token_of_sender()
    assert v.google.owner_of(token) == SENDER and v.google.good_for(token) == SEND_SCOPES and token not in json.dumps(row)
    assert {p.key: gmail_rows(v, p) for p in (ALEX, ANA, BEN)} == gmail, "the Gmail connection was touched"
    assert {r["user_id"] for r in v.place.rows("sync_state", key=SENDER_ROW)} == {ALEX.id}
    assert v.alex.signed_in and v.alex.get("/auth/me")["email"] == ALEX.email, "the owner is somebody else now"
    assert not v.place.rows("sign_ins") and not v.google.asked("revoke") and not v.tried()
    assert v.sign_in_at(v.stranger(), SENDER) == f"{FRONT}/login?error=not_allowed", "the sending address may sign in"


@pytest.mark.parametrize("form", ["list", None], ids=["scopes as a list", "no scopes named"])
def test_google_names_the_scopes_in_another_way(v, form):
    """RFC 6749: an answer that names no scopes granted the ones asked for. That is a different list in each flow."""
    v.google.scope_form = form
    assert v.sending(v.alex) == "connected"
    v.alex.post("/gmail/disconnect")
    assert v.connect_at(v.alex) == "connected"
    assert v.google.owner_of(v.token_of_sender()) == SENDER


def test_an_answer_without_scopes_of_the_gmail_flow_gives_no_right_to_send(v):
    v.google.scope_form = None
    v.alex.post("/gmail/disconnect")
    assert v.connect_at(v.alex) == "connected"
    assert v.state(ALEX, SENDER_ROW) is None and sending_of(v) == OFF


def _cancelled(world, params):
    return {"state": params["state"], "error": "access_denied"}


def _tampered(world, params):
    return {**params, "state": "send." + "x" * 43}


def _no_state(world, params):
    return {"code": params["code"]}


def _no_code(world, params):
    return {"state": params["state"]}


def _too_late(world, params):
    world.pass_time(minutes=10, seconds=1)
    return params


def _exchange_refused(world, params):
    world.google.exchange_answer = (400, {"error": "invalid_grant", "error_description": "Bad Request"})
    return params


def _exchange_down(world, params):
    world.google.exchange_answer = no_route()
    return params


OUTCOMES = {  # the callback's parameters as they arrive, what the person did at Google, and the code
    "cancelled": (_cancelled, {}, {"cancelled"}),
    "gmail.send not ticked": (lambda _w, p: p, {"untick": (SEND,)}, {"not_granted"}),
    "gmail.readonly given instead": (lambda _w, p: p, {"untick": (SEND,), "also": (GMAIL,)}, {"not_granted"}),
    "another state": (_tampered, {}, {"expired"}),
    "no state": (_no_state, {}, {"expired"}),
    "no code": (_no_code, {}, {"expired", "failed"}),
    "too late": (_too_late, {}, {"expired"}),
    "google refuses the code": (_exchange_refused, {}, {"failed"}),
    "google is down": (_exchange_down, {}, {"failed"}),
    "address not verified": (lambda _w, p: p, {"verified": False}, {"failed", "not_granted"}),
}


@pytest.mark.parametrize("before", ["nothing connected", "another one connected", "the same one connected"])
@pytest.mark.parametrize("what", OUTCOMES)
def test_anything_else_stores_nothing_and_withdraws_nothing(v, what, before):
    if before != "nothing connected":
        ready(v, SENDER if before.startswith("the same") else "earlier.box@mail.example")
    change, consent, codes = OUTCOMES[what]
    params = v.google.consent(v.way_to_google(v.alex), SENDER, **consent)
    was = rows(v)
    got = result_of(v.come_back(change(v, params), http=v.alex.http))
    assert got in codes
    assert rows(v) == was, "something was stored"
    assert not v.google.asked("revoke"), "a refusal withdraws nothing: it could end that account's Gmail connection"
    assert v.alex.signed_in
    v.google.exchange_answer = None
    assert sending_of(v)["state"] == ("off" if before == "nothing connected" else "on")
    if before != "nothing connected":
        assert v.invite(v.alex)["invitation"]["state"] == "sent", "the connection from before no longer works"


def test_no_refresh_token(v):
    v.google.refresh_tokens = False
    was = rows(v)
    assert v.sending(v.alex) == "no_refresh_token"
    assert rows(v) == was and not v.google.asked("revoke")


def test_the_database_fails_when_the_connection_is_stored(m):
    """Nothing is half connected, and the page still gets an answer of some kind."""
    params = m.google.consent(m.way_to_google(m.alex), SENDER)
    with m.database_refuses(lambda op, keys: op != "select" and SENDER_ROW in keys):
        try:
            r = m.alex.http.get("/auth/callback", params=params)
            assert r.status_code >= 500 or "connected" not in r.headers["location"]
        except Exception as e:  # noqa: BLE001 - TestClient raises what the app would answer with 500
            assert "connected" not in str(e)
    assert m.state(ALEX, SENDER_ROW) is None and sending_of(m) == OFF


# ---- one attempt, one browser, one person ----------------------------------------------------------------------------


def nothing_connected(world, params):
    assert not world.place.rows("sync_state", key=SENDER_ROW), "a sending address was stored"
    assert params["code"] not in world.google.used, "the code was used"


def test_a_second_time_does_nothing(v):
    params = v.google.consent(v.way_to_google(v.alex), SENDER)
    assert result_of(v.come_back(params, http=v.alex.http)) == "connected"
    was = rows(v)
    at = v.come_back(params, http=v.alex.http)
    assert at in (f"{FRONT}/settings?sending=expired", f"{FRONT}/settings?gmail=expired")
    assert rows(v) == was and v.google.used.count(params["code"]) == 1


def test_twice_at_the_same_moment_counts_once(v):
    params = v.google.consent(v.way_to_google(v.alex), SENDER)
    tabs = [v.alex.again(), v.alex.again()]
    got = together(*(lambda t=t: v.come_back(params, http=t.http) for t in tabs))
    assert sorted("sending=connected" in g for g in got) == [False, True] and v.google.used.count(params["code"]) == 1


def test_a_member_cannot_finish_what_the_owner_began(v):
    """Ben has the whole answer from Google, and even the owner's attempt in his own cookie."""
    params = v.google.consent(v.way_to_google(v.alex), SENDER)
    began = cookie_of(v.alex.http)["oauth"]
    ben = v.enter(BEN)
    with v.untouched(ALEX, ANA, BEN):
        assert "connected" not in v.come_back(params, http=ben.http)
    nothing_connected(v, params)
    forged = v.stranger({"jt_session": forged_cookie({"sid": cookie_of(ben.http)["sid"], "oauth": began})})
    with v.untouched(ALEX, ANA, BEN):
        assert "connected" not in v.come_back(params, http=forged.http)
    nothing_connected(v, params)


def test_a_member_who_makes_up_the_state_gets_nothing(v):
    """The Gmail flow is a member's own. Naming its answer "send." does not turn it into the other one."""
    ben = v.enter(BEN)
    ben.post("/gmail/disconnect")
    params = v.google.consent(v.way_to_google(ben, "/auth/connect-gmail"), BEN.email, also=(SEND,))
    at = v.come_back({**params, "state": "send." + params["state"]}, http=ben.http)
    assert at == f"{FRONT}/settings?gmail=expired"
    nothing_connected(v, params)
    assert v.state(BEN, TOKEN) in (None, {})


def test_a_member_whose_attempt_says_send_is_still_no_owner(v):
    """As if the row could come about in some other way: whoever comes back must be the owner."""
    ben = v.enter(BEN)
    params = v.google.consent(v.way_to_google(ben, "/auth/connect-gmail"), SENDER, untick=(GMAIL,), also=(SEND,))
    assert v.place.change("sign_ins", {"state": params["state"]}, state="send." + params["state"])
    assert "connected" not in v.come_back({**params, "state": "send." + params["state"]}, http=ben.http)
    assert not v.place.rows("sync_state", key=SENDER_ROW) and v.google.owner_of(json.dumps(v.state(BEN, TOKEN))) is None
    assert not v.google.asked("revoke")


def test_in_another_browser_it_is_no_answer(v):
    params = v.google.consent(v.way_to_google(v.alex), SENDER)
    began = cookie_of(v.alex.http)["oauth"]
    other, nobody = v.enter(ALEX), v.stranger()
    assert "connected" not in v.come_back(params, http=other.http)
    assert v.come_back(params, http=nobody.http) == f"{FRONT}/login?error=state"
    forged = v.stranger({"jt_session": forged_cookie({"sid": cookie_of(other.http)["sid"], "oauth": began})})
    assert v.come_back(params, http=forged.http) == f"{FRONT}/settings?sending=expired"
    nothing_connected(v, params)


@pytest.mark.parametrize("how", ["signed out", "session ended by another device", "no longer the owner", "block"])
def test_who_is_not_the_owner_any_more_finishes_nothing(v, how):
    params = v.google.consent(v.way_to_google(v.alex), SENDER)
    cookies = dict(v.alex.http.cookies)
    if how == "signed out":
        v.alex.post("/auth/logout")
    elif how == "no longer the owner":
        v.mp.setenv("ALLOWED_EMAIL", "somebody.new@mail.example")
        config.get_settings.cache_clear()
    elif how == "block":
        v.place.change("users", {"id": ALEX.id}, role="member")
        v.place.change("users", {"id": ALEX.id}, status="blocked")
    else:
        v.place.change("sessions", {"user_id": ALEX.id}, created_at=(v.clock.now - timedelta(days=31)).isoformat())
    v.reset_memory()
    at = v.come_back(params, http=v.stranger(cookies).http)
    assert at.startswith((f"{FRONT}/login", f"{FRONT}/settings?sending=", f"{FRONT}/")) and "connected" not in at
    nothing_connected(v, params)


@pytest.mark.parametrize("how", ["signed out", "no longer the owner"])
def test_signed_out_while_google_answers(v, how):
    """The last look is taken after Google's answer, as in the Gmail flow."""
    params = v.google.consent(v.way_to_google(v.alex), SENDER)
    hold, tab = v.google.hold("exchange"), v.alex.again()
    back = begin(lambda: v.come_back(params, http=tab.http))
    hold.wait()
    if how == "signed out":
        v.alex.post("/auth/logout")
    else:
        v.place.change("users", {"id": ALEX.id}, role="member")
        v.reset_memory()
    hold.release()
    assert "connected" not in back()
    assert not v.place.rows("sync_state", key=SENDER_ROW)


def test_the_two_flows_cannot_be_swapped(v):
    """Both begun in one browser; the cookie knows the later one. The answer to the other one counts for neither."""
    v.alex.post("/gmail/disconnect")
    v.google.calls.clear()
    was = rows(v)
    send = v.google.consent(v.way_to_google(v.alex), ALEX.email)
    read = v.google.consent(v.way_to_google(v.alex, "/auth/connect-gmail"), ALEX.email)
    assert v.come_back(send, http=v.alex.http) == f"{FRONT}/settings?gmail=expired"
    assert "connected" not in v.come_back(read, http=v.alex.http), "the attempt was used up"
    read = v.google.consent(v.way_to_google(v.alex, "/auth/connect-gmail"), ALEX.email)
    send = v.google.consent(v.way_to_google(v.alex), ALEX.email)
    assert v.come_back(read, http=v.alex.http) == f"{FRONT}/settings?sending=expired"
    assert rows(v) == was and not {send["code"], read["code"]} & set(v.google.used)


def test_a_code_of_the_other_flow_is_worth_nothing(v):
    """The right state with a code from the other permission screen: PKCE ties the code to the attempt."""
    v.alex.post("/gmail/disconnect")
    was = rows(v)
    read = v.google.consent(v.way_to_google(v.alex, "/auth/connect-gmail"), ALEX.email)
    send = v.google.consent(v.way_to_google(v.alex), ALEX.email)
    assert result_of(v.come_back({"state": send["state"], "code": read["code"]}, http=v.alex.http)) == "failed"
    assert rows(v) == was


def test_a_sign_in_under_way_is_not_the_sending_flow(v):
    """The attempt says "login", whatever the browser says."""
    tab = v.stranger()
    params = v.google.consent(v.way_to_google(tab, "/auth/login"), ALEX.email)
    assert v.come_back({**params, "state": "send." + params["state"]}, http=tab.http) == f"{FRONT}/login?error=state"
    assert not tab.signed_in
    nothing_connected(v, params)


def test_the_sending_permission_is_never_a_gmail_connection(v):
    """With the owner's own account: the same account, two permissions, two rows."""
    v.alex.post("/gmail/disconnect")
    was = gmail_rows(v, ALEX)
    assert v.sending(v.alex, ALEX.email) == "connected"
    assert gmail_rows(v, ALEX) == was and v.alex.get("/gmail/status")["state"] == "disconnected"
    assert v.alex.post("/sync", status=202)["started"] is False
    mine = v.state(ALEX, SENDER_ROW)
    assert v.connect_at(v.alex) == "connected"
    assert v.state(ALEX, SENDER_ROW) == mine and v.google.good_for(v.token_of_sender()) == SEND_SCOPES
    v.start(v.alex)
    assert v.finish(v.alex)["last_error"] is None


def test_a_gmail_answer_that_may_also_send_sends_nothing(v):
    """Even if Google gives more than was asked for, only the separate flow makes a sending address."""
    v.alex.post("/gmail/disconnect")
    assert v.code(v.come_back(v.google.consent(v.start_connect(http=v.alex.http), ALEX.email, also=(SEND,)), http=v.alex.http)) == "connected"
    assert sending_of(v) == OFF and v.invite(v.alex)["invitation"] is None and not v.tried()


# ---- one Google account, two purposes --------------------------------------------------------------------------------


def people_answer(world):
    return {p["email"]: p["sends_invitations"] for p in world.alex.get("/people")["people"]}


def test_the_owners_own_gmail(v):
    """What the page needs to warn before a click: disconnecting one can stop the other."""
    ready(v, ALEX.email)
    assert sending_of(v)["also_used_by"] == "you" and v.alex.get("/gmail/status")["also_sends"] is True
    assert people_answer(v)[ANA.email] is False
    v.alex.post("/gmail/disconnect")
    after = v.alex.get("/gmail/status")
    assert not after.get("also_sends"), "there is no connected Gmail any more"


def test_the_owners_other_mailbox(v):
    """The connected Gmail may be another account than the sign-in: what counts is the Gmail."""
    other = "alex.second@mail.example"
    v.alex.post("/gmail/disconnect")
    rec = v.state(ALEX, CONNECTION)
    v.place.change("sync_state", {"user_id": ALEX.id, "key": CONNECTION}, value={**rec, "email": other})
    assert v.connect_at(v.alex, other) == "connected"
    ready(v, other)
    assert sending_of(v)["also_used_by"] == "you" and v.alex.get("/gmail/status")["also_sends"] is True
    ready(v, SENDER)
    assert sending_of(v)["also_used_by"] is None and not v.alex.get("/gmail/status").get("also_sends")


@pytest.mark.parametrize("gmail", [True, False], ids=["with Gmail", "without Gmail"])
def test_the_account_of_somebody_on_the_list(v, gmail):
    """It is said that she signs in with it, and nothing about her Gmail: neither shown nor read."""
    if not gmail:
        v.enter(ANA).post("/gmail/disconnect")
    ready(v, ANA.email)
    with recorded.since() as made:
        page = v.alex.get("/people")
    assert page["sending"]["also_used_by"] == "person" and people_answer(v) == {ALEX.email: False, ANA.email: True, BEN.email: False}
    assert {p for s in made if s.table in recorded.PERSONAL for p in s.people} <= {ALEX.id}, "her own rows were read"
    ana = v.enter(ANA)
    assert "also_sends" not in ana.http.get("/gmail/status").text, "she is told what the owner does"


def test_the_same_account_under_another_address(v):
    """Google's number of the account counts where it is known: she changed her address there."""
    v.google.profiles["ana.renamed@mail.example"] = {"sub": ANA.google_id}
    ready(v, "ana.renamed@mail.example")
    assert sending_of(v)["also_used_by"] == "person" and people_answer(v)[ANA.email] is True


def test_the_same_gmail_address_written_differently(v):
    v.invite(v.alex, "long.name.nobody.has.at.all.ever@gmail.com")
    ready(v, "LongName.NobodyHasAtAllEver+x@googlemail.com")
    assert people_answer(v)["long.name.nobody.has.at.all.ever@gmail.com"] is True


@pytest.mark.parametrize("who", ["a member", "the owner"])
def test_the_wrong_account_in_connect_gmail_keeps_its_right_to_send(v, who):
    """A wrong account is withdrawn there as a rule. This one sends the invitations: withdrawing it would stop that."""
    ready(v)
    tab = v.enter(BEN) if who == "a member" else v.alex
    tab.post("/gmail/disconnect")
    v.google.calls.clear()
    assert v.connect_at(tab, SENDER) == "wrong_account_not_withdrawn"
    assert not v.google.asked("revoke")
    assert v.connect_at(tab, UNINVITED) == "wrong_account", "any other one is withdrawn as before"
    assert v.google.asked("revoke") and sending_of(v)["state"] == "on"
    assert v.invite(v.alex)["invitation"]["state"] == "sent"


@pytest.mark.parametrize("who", ["a member", "the owner"])
def test_also_when_it_has_another_address_by_now(v, who):
    ready(v)
    v.google.profiles["renamed.box@mail.example"] = {"sub": v.google.profile(SENDER)["sub"]}
    tab = v.enter(BEN) if who == "a member" else v.alex
    tab.post("/gmail/disconnect")
    v.google.calls.clear()
    assert v.connect_at(tab, "renamed.box@mail.example") == "wrong_account_not_withdrawn" and not v.google.asked("revoke")


def test_gmail_permission_not_ticked_with_the_sending_account(v):
    ready(v, ALEX.email)
    v.alex.post("/gmail/disconnect")
    assert v.sending(v.alex, ALEX.email) == "connected"
    v.google.calls.clear()
    assert v.connect_at(v.alex, untick=(GMAIL,)) == "not_ticked"
    assert not v.google.asked("revoke") and v.invite(v.alex)["invitation"]["state"] == "sent"


@pytest.mark.parametrize("how", ["her gmail", "the owner's gmail"])
def test_when_the_other_use_ends_sending_stops_cleanly(v, how):
    """Google ends every permission of the account. Nobody is told off for it: the person is invited, and the page says what to do."""
    ready(v, ALEX.email if how == "the owner's gmail" else ANA.email)
    (v.enter(ANA) if how == "her gmail" else v.alex).post("/gmail/disconnect")
    assert v.google.asked("revoke")
    made = v.invite(v.alex)
    assert made["status"] == "invited" and (made["invitation"]["state"], made["invitation"]["reason"]) == ("not_sent", "stopped")
    s = sending_of(v)
    assert s["state"] == "stopped" and s["email"] == (ALEX if how == "the owner's gmail" else ANA).email and not v.google.outbox
    assert not v.alex.get("/gmail/status").get("also_sends")
    # "Connect the address again."
    assert v.sending(v.alex) == "connected" and sending_of(v)["state"] == "on"
    assert v.again(v.alex, made["id"])["invitation"]["state"] == "sent"


# ---- the person whose account it is goes -----------------------------------------------------------------------------
# The sending address goes with them, and with nobody else. Whatever fails there, they stay deleted; then the answer says that a permission may be left.

LEAVING = ["her account", "removed by the owner"]
GONE = {"her account": {"deleted": True, "permission_withdrawn": True}, "removed by the owner": {"removed": True}}
MAY_REMAIN = {"her account": {"deleted": True, "permission_withdrawn": False}, "removed by the owner": {"removed": True, "permission_may_remain": True}}


def leaves(world, how, person=ANA):
    """The answer to a person deleting their account, or being removed."""
    if how == "her account":
        return world.enter(person).call("POST", "/account/delete", json={"confirm": person.email})
    return world.alex.call("POST", f"/people/{person.id}/remove", json={"confirm": person.email})


def nothing_of(world, *words):
    everything = json.dumps(world.everything())
    assert not [w for w in words if w in everything]


@pytest.mark.parametrize("how", LEAVING)
def test_when_she_goes_the_sending_address_goes_with_her(v, how):
    """The row with her address, her number at Google and the token is gone, the permission too, and the owner can connect another address."""
    ready(v, ANA.email)
    token = v.token_of_sender()
    with v.untouched(BEN):
        r = leaves(v, how)
    assert r.status_code == 200 and r.json() == GONE[how], r.text
    assert v.state(ALEX, SENDER_ROW) is None and sending_of(v) == OFF
    nothing_of(v, ANA.email, ANA.google_id)
    assert token in v.google.asked("revoke") and not v.google.accounts[ANA.email.lower()]
    made = v.invite(v.alex)
    assert made["status"] == "invited" and made["invitation"] is None and not v.google.tries
    assert v.sending(v.alex) == "connected" and v.again(v.alex, made["id"])["invitation"]["state"] == "sent"


@pytest.mark.parametrize("how", LEAVING)
def test_also_when_sending_had_stopped_before(v, how):
    ready(v, ANA.email)
    v.enter(ANA).post("/gmail/disconnect")  # ends both at Google
    assert v.invite(v.alex)["invitation"]["reason"] == "stopped" and sending_of(v)["state"] == "stopped"
    v.google.calls.clear()
    r = leaves(v, how)
    assert r.status_code == 200 and not r.json().get("permission_may_remain") and r.json().get("permission_withdrawn") is not False, r.text
    assert sending_of(v) == OFF
    nothing_of(v, ANA.email, ANA.google_id)


@pytest.mark.parametrize("how", LEAVING)
def test_her_account_is_known_by_its_number_when_its_address_has_changed(v, how):
    other = "ana.renamed@mail.example"
    v.google.profiles[other] = {"sub": ANA.google_id}
    ready(v, other)
    token = v.token_of_sender()
    r = leaves(v, how)
    assert r.status_code == 200 and r.json() == GONE[how], r.text
    assert sending_of(v) == OFF and token in v.google.asked("revoke") and not v.google.accounts[other]
    nothing_of(v, other, ANA.google_id)


def test_somebody_who_never_signed_in_is_known_by_the_address(v):
    ready(v, SENDER)
    made = v.alex.post("/people", {"email": SENDER}, status=201)
    assert v.alex.post(f"/people/{made['id']}/remove", {"confirm": SENDER}) == {"removed": True}
    assert sending_of(v) == OFF and not v.google.accounts[SENDER]
    nothing_of(v, SENDER)


@pytest.mark.parametrize("sender", [SENDER, ANA.email, ALEX.email], ids=["an account of its own", "a member's", "the owner's"])
@pytest.mark.parametrize("how", LEAVING)
def test_when_somebody_else_goes_the_sending_address_stays(v, how, sender):
    ready(v, sender)
    before, token = v.state(ALEX, SENDER_ROW), v.token_of_sender()
    with v.untouched(ANA):
        r = leaves(v, how, BEN)
    assert r.status_code == 200 and r.json() == GONE[how], r.text
    assert v.state(ALEX, SENDER_ROW) == before and token not in v.google.asked("revoke")
    assert sending_of(v)["state"] == "on" and v.invite(v.alex)["invitation"]["state"] == "sent"


@pytest.mark.parametrize("answer", [(503, {"error": "unavailable"}), requests.ReadTimeout("no answer"), no_route()], ids=["503", "no answer", "no connection"])
@pytest.mark.parametrize("gmail", [True, False], ids=["with her gmail", "without her gmail"])
@pytest.mark.parametrize("how", LEAVING)
def test_google_does_not_confirm_and_she_is_gone_all_the_same(v, how, gmail, answer):
    if not gmail:
        v.enter(ANA).post("/gmail/disconnect")
    ready(v, ANA.email)
    token = v.token_of_sender()
    v.google.revoke_answer = answer
    r = leaves(v, how)
    assert r.status_code == 200 and r.json() == MAY_REMAIN[how], r.text
    assert token in v.google.asked("revoke") and sending_of(v) == OFF and v.user(ANA) is None
    nothing_of(v, ANA.email, ANA.google_id)


@pytest.mark.parametrize("step", ["read", "delete"])
@pytest.mark.parametrize("how", LEAVING)
def test_the_database_fails_at_that_step_and_she_is_gone_all_the_same(m, how, step):
    """The address is still there then: the owner can disconnect it, and the answer says that a permission may be left."""
    ready(m, ANA.email)
    tab = m.enter(ANA)
    fails = (lambda op, keys: SENDER_ROW in keys and op == "select") if step == "read" else (lambda op, keys: SENDER_ROW in keys and op == "delete")
    with m.database_refuses(fails) as hit:
        r = leaves(m, how)
    assert hit and r.status_code == 200 and r.json() == MAY_REMAIN[how], r.text
    assert m.user(ANA) is None and not any(m.whose(ANA.id).values()) and not tab.signed_in
    assert m.state(ALEX, SENDER_ROW)["email"] == ANA.email
    assert m.alex.post("/people/sending/disconnect")["sending"] == OFF and m.state(ALEX, SENDER_ROW) is None


@pytest.mark.parametrize("how", LEAVING)
def test_the_deletion_fails_and_the_sending_address_stays_connected(v, how):
    """Nothing is deleted, so nothing is disconnected that was not hers alone: the row is as it was, and nobody asked Google to end that permission."""
    v.enter(ANA).post("/gmail/disconnect")  # without it, withdrawing her Gmail would already end both at Google
    ready(v, ANA.email)
    before, token = v.state(ALEX, SENDER_ROW), v.token_of_sender()

    class Down:
        def execute(self):
            raise httpx.ConnectError("the database cannot be reached: " + ANA.email)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(v.db, "rpc", lambda *a, **kw: Down(), raising=False)
        r = leaves(v, how)
    assert r.status_code == 503 and ANA.email not in r.text, r.text
    assert v.user(ANA)["status"] == "active" and v.state(ALEX, SENDER_ROW) == before and token not in v.google.asked("revoke")
    assert sending_of(v)["state"] == "on" and v.invite(v.alex)["invitation"]["state"] == "sent"
    r = leaves(v, how)  # and it can be tried again
    assert r.status_code == 200 and v.user(ANA) is None and sending_of(v) == OFF


def test_disconnecting_the_sending_address_can_end_her_gmail_and_she_is_told_as_usual(v):
    """The page warned. Her account, her data and her session stay."""
    ready(v, ANA.email)
    token = v.token_of_sender()
    kept = {t: r for t, r in v.whose(ANA.id).items() if t != "sessions"}
    out = v.alex.post("/people/sending/disconnect")
    assert out == {"sending": OFF, "withdrawn": True} and v.google.asked("revoke") == [token]
    assert {t: r for t, r in v.whose(ANA.id).items() if t != "sessions"} == kept
    ana = v.enter(ANA)
    assert ana.get("/gmail/status")["state"] == "reconnect"
    assert v.connect_at(ana) == "connected"


# ---- connecting again ------------------------------------------------------------------------------------------------


def test_the_same_account_again_replaces_the_token_and_ends_nothing(on):
    first = on.state(ALEX, SENDER_ROW)
    assert on.sending(on.alex) == "connected"
    second = on.state(ALEX, SENDER_ROW)
    assert second["id"] != first["id"] and second["token"] != first["token"] and not on.google.asked("revoke")
    assert on.invite(on.alex)["invitation"]["state"] == "sent"


def test_another_account_instead_takes_the_first_ones_permission_away(on):
    old = on.token_of_sender()
    assert on.sending(on.alex, "second.box@mail.example") == "connected"
    assert on.google.asked("revoke") == [old] and not on.google.accounts[SENDER]
    assert sending_of(on)["email"] == "second.box@mail.example"
    on.invite(on.alex)
    assert on.google.outbox[0].sender[1] == "second.box@mail.example"


@pytest.mark.parametrize("answer", [no_route(), (500, {"error": "internal"})], ids=["down", "500"])
def test_google_does_not_confirm_that(on, answer):
    on.google.revoke_answer = answer
    assert on.sending(on.alex, "second.box@mail.example") == "connected"
    assert sending_of(on)["email"] == "second.box@mail.example" and on.invite(on.alex)["invitation"]["state"] == "sent"


@pytest.mark.parametrize("first", [ALEX, ANA], ids=["the owner's Gmail", "a member's account"])
def test_but_not_from_an_account_that_somebody_uses(v, first):
    ready(v, first.email)
    assert v.sending(v.alex) == "connected"
    assert not v.google.asked("revoke")
    tab = v.alex if first is ALEX else v.enter(ANA)
    assert tab.get("/gmail/status")["state"] == "connected", "a Gmail connection was ended that nobody warned about"


def test_an_account_of_a_member_under_another_address_is_not_taken_away_either(v):
    v.google.profiles["ana.renamed@mail.example"] = {"sub": ANA.google_id}
    ready(v, "ana.renamed@mail.example")
    assert v.sending(v.alex) == "connected" and not v.google.asked("revoke")


def test_stopped_and_connected_again(on):
    on.google.end_permission(SENDER)
    on.invite(on.alex)
    assert sending_of(on)["state"] == "stopped" and on.state(ALEX, SENDER_ROW)["stopped_at"]
    assert on.sending(on.alex) == "connected"
    s = sending_of(on)
    assert s["state"] == "on" and not on.state(ALEX, SENDER_ROW).get("stopped_at")


def test_an_old_failure_does_not_stop_the_new_connection(on):
    """The owner connects again while a letter with the old token is on its way to being refused."""
    on.google.end_permission(SENDER)
    hold = on.google.hold("refresh")
    tab = on.alex.again()
    made = begin(lambda: on.invite(tab))
    hold.wait()
    again = begin(lambda: on.sending(on.alex))
    brief_moment(again.over)
    hold.release()
    assert again() == "connected"
    assert made()["status"] == "invited"
    assert sending_of(on)["state"] == "on", "the refusal of the old token stopped the new one"


# ---- disconnecting ---------------------------------------------------------------------------------------------------


def test_disconnect(on):
    token = on.token_of_sender()
    made = on.invite(on.alex)
    hold, tab = on.google.hold("revoke"), on.alex.again()
    answer = begin(lambda: tab.post("/people/sending/disconnect"))
    hold.wait()
    assert not on.state(ALEX, SENDER_ROW), "Google was asked before the app had forgotten the token"
    hold.release()
    assert answer() == {"sending": OFF, "withdrawn": True}
    assert on.google.asked("revoke") == [token] and not on.google.accounts[SENDER]
    assert sending_of(on) == OFF and on.entry(on.alex, made["id"])["invitation"]["state"] == "sent"
    assert on.alex.post("/people/sending/disconnect") == {"sending": OFF, "withdrawn": False}, "a second call is harmless"
    assert len(on.google.asked("revoke")) == 1
    tries = on.tried()
    assert on.invite(on.alex, "second.one@mail.example")["invitation"] is None
    for path in (f"/people/{made['id']}/invitation", "/people/sending/test"):
        on.pass_time(minutes=11)
        assert on.alex.call("POST", path).status_code == 409
    assert on.tried() == tries


@pytest.mark.parametrize("answer", [no_route(), (500, {"error": "internal"}), (503, b"<html>busy</html>")], ids=["down", "500", "not json"])
def test_disconnect_when_google_does_not_confirm(on, answer):
    on.google.revoke_answer = answer
    assert on.alex.post("/people/sending/disconnect") == {"sending": OFF, "withdrawn": False}
    assert not on.state(ALEX, SENDER_ROW) and sending_of(on) == OFF


def test_disconnect_what_has_stopped(on):
    on.google.end_permission(SENDER)
    on.invite(on.alex)
    out = on.alex.post("/people/sending/disconnect")
    assert out["sending"] == OFF and sending_of(on) == OFF


def test_disconnect_without_anything(v):
    assert v.alex.post("/people/sending/disconnect") == {"sending": OFF, "withdrawn": False}
    assert not v.google.asked("revoke")


def test_disconnect_when_the_token_cannot_be_opened(on):
    """The server's key was changed. The address can still be taken away, and adding people still works."""
    on.mp.setenv("TOKEN_ENCRYPTION_KEY", "Another-Key-Of-The-Server-0123456789abcdefghijk")
    config.get_settings.cache_clear()
    made = on.invite(on.alex)
    assert made["status"] == "invited" and made["invitation"]["state"] == "not_sent" and not on.tried()
    assert on.alex.post("/people/sending/disconnect") == {"sending": OFF, "withdrawn": False}


def test_only_the_owners_row_counts(v):
    """A row of that name among a member's state means nothing to anybody."""
    ready(v)
    row = v.state(ALEX, SENDER_ROW)
    v.alex.post("/people/sending/disconnect")
    v.place.put({"sync_state": [{"user_id": BEN.id, "key": SENDER_ROW, "value": row, "updated_at": v.clock.now.isoformat()}]})
    assert sending_of(v) == OFF and v.invite(v.alex)["invitation"] is None and not v.tried()
    assert "also_sends" not in v.enter(BEN).http.get("/gmail/status").text


# ---- the way back to step 2 ------------------------------------------------------------------------------------------


def test_the_script_knows_the_new_rows():
    from scripts import migrate_accounts

    assert {SENDER_ROW, MAIL_ROW} <= set(migrate_accounts.STEP_3_KEYS)
    text = (support.ROLLBACKS / "joining_back.sql").read_text(encoding="utf-8")
    assert f"'{SENDER_ROW}'" in text and f"'{MAIL_ROW}'" in text


@needs_postgres
def test_going_back_from_step_3_deletes_them_and_nothing_else():
    from test_accounts_migrations import STEP_1, STEP_2, STEP_3, BACK_3, Db

    db = Db()
    try:
        db.fill()
        for step in (STEP_1, STEP_2, STEP_3):
            db.run(step)
        before = {r["key"]: r["value"] for r in db.rows("sync_state")}
        assert TOKEN in before
        for key in (SENDER_ROW, MAIL_ROW):
            db.insert("sync_state", user_id=db.rows("users")[0]["id"], key=key, value={"x": 1})
        db.run(BACK_3)
        assert {r["key"]: r["value"] for r in db.rows("sync_state")} == before
    finally:
        db.close()


# ---- the name --------------------------------------------------------------------------------------------------------


def test_the_title_of_the_backend(m):
    assert m.app.title == "ApplTrack"


def test_the_title_of_the_demo(demo):  # noqa: F811
    assert demo.title == "ApplTrack (demo)"


def test_no_text_of_the_backend_says_the_old_name():
    import re

    old = re.compile(r"job[ _-]?tracker(?: ai)?", re.I)
    for f in sorted((support.REPO / "backend" / "app").rglob("*.py")):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            found = [x for x in old.findall(line) if x not in ("jobtracker", "job-tracker")]  # the logger and the keys' labels keep their names
            assert not found, f"{f.name}:{n}"
