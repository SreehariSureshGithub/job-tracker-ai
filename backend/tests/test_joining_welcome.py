"""The welcome steps of the brief (part 1): who sees them, that each can be skipped and finished later, and the way back from Google."""
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest

from accounts_support import ALEX, ANA, BEN, EVERYBODY, FRONT, assert_nothing_of, letter, three, w  # noqa: F401
from disconnect_support import GMAIL
from joining_support import OLD_STEP, STEPS, newcomer, sync, unclear, use_ai


def shown(tab):
    """Whether this browser is shown the steps, as both places say it."""
    me, page = tab.get("/auth/me")["welcome"], tab.get("/welcome")["show"]
    assert me is page, "the two places disagree"
    return me


# ---- who sees them ---------------------------------------------------------------------------------------------------


def test_a_newly_invited_person_is_welcomed(three):
    """The whole way: the owner puts the address on the list, the person signs in for the first time."""
    alex = three.enter(ALEX)
    alex.post("/people", {"email": "new.one@mail.example"}, status=201)
    tab = three.stranger()
    assert three.sign_in_at(tab, "new.one@mail.example") == f"{FRONT}/"
    page = tab.get("/welcome")
    assert page["show"] is True and page["step"] == "about" and page["import"] is None and page["gmail"] == {"state": "not_connected", "expected_email": "new.one@mail.example"}
    assert page["found"] == {"applications": 0, "mails": 0, "questions": 0}
    assert shown(tab)
    assert not shown(alex)


@pytest.mark.parametrize("person", EVERYBODY, ids=lambda p: p.key)
def test_the_owner_and_people_already_set_up_never_see_them(three, person):
    """And nothing they send changes that, or anything else of theirs."""
    tab = three.enter(person)
    before = three.everything()
    assert not shown(tab)
    for step in (*STEPS, OLD_STEP, "finished"):
        r = tab.call("POST", "/welcome", json={"step": step})
        assert r.status_code == 200 and r.json()["show"] is False, r.text
        assert not shown(tab)
    assert three.everything() == before


def test_the_owner_never_sees_them_even_with_an_empty_date(w):
    """An owner row made by the first sign-in of a fresh database."""
    tab = w.stranger()
    assert w.sign_in_at(tab, ALEX.email) == f"{FRONT}/"
    assert not shown(tab)
    before = w.everything()
    tab.post("/welcome", {"step": "import"})
    assert w.everything() == before


# ---- the steps -------------------------------------------------------------------------------------------------------


def test_every_step_can_be_skipped(w):
    """Going on without doing anything: no connection, no import, no key, and the app works."""
    tab = newcomer(w, ANA, gmail=False)
    for step in STEPS:
        page = tab.post("/welcome", {"step": step})
        assert (page["show"], page["step"]) == (True, step)
        assert page == tab.get("/welcome")
        for path in ("/applications", "/review", "/stats/overview", "/sync/status", "/gmail/status", "/ai/key"):
            tab.get(path)
    page = tab.post("/welcome", {"step": "finished"})
    assert page["show"] is False and page["import"] is None and not shown(tab)
    assert tab.get("/gmail/status")["state"] == "not_connected" and tab.get("/ai/key")["saved"] is False
    tab.post("/applications", {"company": "Wonka", "role": "Taster"}, status=201)


@pytest.mark.parametrize("step", STEPS)
def test_a_step_is_still_there_on_another_device_and_after_a_restart(w, step):
    tab = newcomer(w, ANA)
    tab.post("/welcome", {"step": step})
    w.reset_memory()
    for other in (tab, w.enter(ANA)):
        page = other.get("/welcome")
        assert (page["show"], page["step"]) == (True, step)


def test_going_back_a_step_is_allowed(w):
    tab = newcomer(w, ANA)
    for step in ("import", "gmail", "done", "about"):
        assert tab.post("/welcome", {"step": step})["step"] == step


def test_finished_is_for_good(w):
    tab, other = newcomer(w, ANA), None
    other = w.enter(ANA)
    assert shown(tab) and shown(other)
    tab.post("/welcome", {"step": "finished"})
    assert not shown(tab) and not shown(other), "another browser still shows them"
    for step in (*STEPS, OLD_STEP, "finished"):
        assert tab.post("/welcome", {"step": step})["show"] is False
    w.reset_memory()
    w.clock.now += timedelta(days=3)
    assert not shown(w.enter(ANA))
    assert w.user(ANA)["welcomed_at"]


def test_what_was_skipped_can_be_done_later(w):
    """After "finished": connect Gmail, import, save a key. The steps do not come back for it."""
    from joining_support import gemini_key, save_key

    use_ai(w)
    tab = newcomer(w, ANA, gmail=False)
    tab.post("/welcome", {"step": "finished"})
    w.deliver(ANA, unclear(ANA, 1, at=w.clock.now - timedelta(days=50)))
    assert w.connect_at(tab) == "connected"
    r = tab.call("POST", "/import", json={"days": 60})
    assert r.status_code == 202, r.text
    assert w.finish(tab)["import"]["finished_at"]
    save_key(w, tab, gemini_key("ana"))
    assert not shown(tab)


@pytest.mark.parametrize("body", [{"step": "somewhere"}, {"step": ""}, {"step": None}, {}, {"step": ["about"]}, {"step": "FINISHED"}, {"step": "KEY"}, {"step": "key "}, {"step": ["key"]}, None, {"step": "about", "user_id": BEN.id}], ids=str)
def test_another_word_is_refused(w, body):
    tab = newcomer(w, ANA)
    before = w.everything()
    assert tab.call("POST", "/welcome", json=body).status_code == 422
    assert w.everything() == before and tab.get("/welcome")["step"] == "about"


def test_the_last_step_says_what_was_found_of_his_own(w):
    """Applications, mails and questions of this person, not of the others."""
    w.move_in(ALEX, BEN)
    tab = newcomer(w, ANA)
    w.deliver(ANA, *(unclear(ANA, n, at=w.clock.now - timedelta(days=n)) for n in (1, 2, 3)))
    assert tab.call("POST", "/import", json={"days": 30}).status_code == 202
    w.finish(tab)
    r = tab.http.get("/welcome")
    found = r.json()["found"]
    assert found == {"applications": 0, "mails": len(w.place.rows("emails", user_id=ANA.id)), "questions": len(w.place.rows("review_items", user_id=ANA.id, status="open"))}
    assert found["mails"] == 3 and found["questions"] == 3
    assert_nothing_of([ALEX, BEN], r)


def test_the_steps_know_whether_gmail_is_there(w):
    tab = newcomer(w, ANA)
    assert tab.get("/welcome")["gmail"] == {"state": "connected", "expected_email": ANA.email}
    tab.post("/gmail/disconnect")
    assert tab.get("/welcome")["gmail"]["state"] == "disconnected"


def test_two_new_people_do_not_move_each_others_steps(w):
    ana, ben = newcomer(w, ANA), newcomer(w, BEN)
    with w.untouched(BEN):
        ana.post("/welcome", {"step": "import"})
        ana.post("/welcome", {"step": "finished"})
    assert shown(ben) and ben.get("/welcome")["step"] == "about"


def test_nothing_is_synced_or_sent_by_looking_at_the_steps(w):
    use_ai(w)
    tab = newcomer(w, ANA)
    w.google.calls.clear()
    for step in STEPS:
        tab.get("/welcome"), tab.post("/welcome", {"step": step})
    assert not [c for c, _ in w.google.calls if c in ("list", "fetch", "headers", "gemini")]


# ---- the way back from Google ----------------------------------------------------------------------------------------


def connect_from(world, tab, query="?from=welcome", email=None, **consent):
    """The whole round trip. Returns where the browser ends up."""
    r = tab.http.get(f"/auth/connect-gmail{query}")
    assert r.status_code == 302, r.text
    return world.come_back(world.google.consent(r.headers["location"], email or tab.person.email, **consent), http=tab.http)


def test_from_the_steps_back_to_the_steps(w):
    tab = newcomer(w, ANA, gmail=False)
    assert connect_from(w, tab) == f"{FRONT}/welcome?gmail=connected"
    assert tab.get("/welcome")["gmail"]["state"] == "connected"
    tab.post("/gmail/disconnect")
    assert w.connect_at(tab) == "connected", "the next one, begun in Settings, goes back to Settings"


@pytest.mark.parametrize("trouble,words", [
    (lambda w, tab: connect_from(w, tab, email="somebody@mail.example"), {"wrong_account"}),
    (lambda w, tab: connect_from(w, tab, untick=[GMAIL]), {"not_ticked"}),
    (lambda w, tab: w.come_back({**_params(tab), "error": "access_denied", "code": ""}, http=tab.http), {"cancelled"}),
    (lambda w, tab: w.come_back({**_params(tab), "state": "another"}, http=tab.http), {"expired"}),
    (lambda w, tab: _exchange_fails(w, tab), {"failed"}),
], ids=["wrong account", "not ticked", "cancelled", "expired", "failed"])
def test_every_other_result_goes_back_to_the_steps_too(w, trouble, words):
    tab = newcomer(w, ANA, gmail=False)
    where = urlparse(trouble(w, tab))
    assert f"{where.scheme}://{where.netloc}{where.path}" == f"{FRONT}/welcome", where
    assert set(parse_qs(where.query)) == {"gmail"} and parse_qs(where.query)["gmail"][0] in words
    assert tab.get("/welcome")["gmail"]["state"] == "not_connected"


def _params(tab):
    from disconnect_support import query

    return {"state": query(tab.http.get("/auth/connect-gmail?from=welcome").headers["location"])["state"], "code": "x"}


def _exchange_fails(world, tab):
    world.google.exchange_answer = (500, {"error": "internal"})
    return connect_from(world, tab)


ELSEWHERE = ["https://evil.example", "//evil.example", "/\\evil.example", "welcome/../../evil", "WELCOME", "welcome ", " welcome", "welcome?next=//evil.example", "welcome#x",
             "welcome@evil.example", "http://localhost:3000.evil.example", "javascript:alert(1)", "welcome\r\nSet-Cookie: x=1", "", "settings", "%2F%2Fevil.example", "welcome\x00"]


@pytest.mark.parametrize("word", ELSEWHERE)
def test_from_leads_nowhere_else(w, word):
    tab = newcomer(w, ANA, gmail=False)
    r = tab.http.get("/auth/connect-gmail", params={"from": word})
    assert r.status_code == 302 and urlparse(r.headers["location"]).netloc == "accounts.google.com"
    assert "evil" not in r.headers["location"]
    where = w.come_back(w.google.consent(r.headers["location"], ANA.email), http=tab.http)
    assert where == f"{FRONT}/settings?gmail=connected", where


def test_two_words_at_once_and_other_names_lead_nowhere_else(w):
    tab = newcomer(w, ANA, gmail=False)
    for query in ("?from=welcome&from=//evil.example", "?from=//evil.example&from=welcome", "?from[]=//evil.example", "?next=//evil.example&from=welcome",
                  "?redirect_uri=//evil.example"):
        where = connect_from(w, tab, query)
        assert where in (f"{FRONT}/welcome?gmail=connected", f"{FRONT}/settings?gmail=connected"), (query, where)
        tab.post("/gmail/disconnect")


def test_the_answer_from_google_cannot_choose_the_page(w):
    """`from` beside the code and state, where anybody can write it, means nothing: the page was chosen when the attempt began."""
    tab = newcomer(w, ANA, gmail=False)
    params = w.google.consent(w.start_connect(http=tab.http), ANA.email)
    assert w.come_back({**params, "from": "welcome"}, http=tab.http) == f"{FRONT}/settings?gmail=connected"


def test_without_a_session_it_only_leads_to_the_sign_in(w):
    for word in ("welcome", "//evil.example"):
        r = w.stranger().http.get("/auth/connect-gmail", params={"from": word})
        assert r.status_code == 302 and r.headers["location"] == f"{FRONT}/login"


def test_the_old_frontend_and_the_first_screen_are_as_they_were(three):
    """Everything `/auth/me` said before, it still says; the one new field is a plain yes or no."""
    for p in EVERYBODY:
        me = three.enter(p).get("/auth/me")
        assert me.pop("welcome") is False
        assert set(me) == {"id", "email", "name", "picture", "role", "time_zone"} and me["id"] == p.id
    r = three.enter(BEN).http.patch("/auth/me", json={"time_zone": "Europe/Lisbon"})
    assert r.status_code == 200 and r.json()["time_zone"] == "Europe/Lisbon"


def test_the_steps_do_not_start_a_sync_that_loses_the_choice(w):
    """A first sync before the choice of days (another tab, the app itself) does not take the import away."""
    tab = newcomer(w, ANA)
    w.deliver(ANA, letter(ANA, 1, at=w.clock.now - timedelta(days=80), subject="Your application", text="Unfortunately we will not be moving forward with your application."),
              unclear(ANA, 2, at=w.clock.now - timedelta(days=2)))
    sync(w, tab)
    assert tab.call("POST", "/import", json={"days": 90}).status_code == 202
    st = w.finish(tab)
    assert st["import"]["finished_at"] and {r["gmail_message_id"] for r in w.place.rows("emails", user_id=ANA.id)} == {"m-1", "m-2"}
