"""Test 2 of the brief: every route of the API, called by one person with another one's codes and ids, and by people who may not use the app.

The routes come from the app itself: one without a case here fails `test_every_route_has_a_case`, so a new route cannot be forgotten.
"""
from dataclasses import dataclass, field
from datetime import timedelta

import pytest
from fastapi.routing import iter_route_contexts

import recorded
from accounts_support import ALEX, ANA, BEN, EVERYBODY, FRONT, NOBODY, UNINVITED, Accounts, Memory, assert_nothing_of, code, letter, mail_id, seen_by, three, w  # noqa: F401
from disconnect_support import forged_cookie
from people_db import shown
from joining_support import gemini_key
from test_demo import demo, visitor  # noqa: F401

OTHERS = (ALEX, ANA)
HERS, NEVER = code(6), code(777)  # one of Ana's codes that Ben does not have; one that nobody ever had
HER_ITEM, NO_ITEM = ANA.base + 4, 7777
SHARED = code(2)  # everybody has this one
BENS_ITEM = BEN.base + 1
NEW = {"company": "Vandelay", "role": "Importer"}


@dataclass
class Case:
    """`own`: calls Ben may well make, on codes and ids Ana has too. `pairs`: (a call with something of Ana's, the same call with something
    that never existed); both must be answered alike. A call is (path, body, query)."""

    own: list = field(default_factory=list)
    pairs: list = field(default_factory=list)
    door: str = "person"  # who gets in: "person" (signed in), "owner", or "anybody"
    ids: tuple = ()  # numbers the answer may repeat


def version(world, person, app_code):
    return world.place.rows("applications", user_id=person.id, app_code=app_code)[0]["updated_at"]


def patch(world, person, app_code, path_code=None, **changes):
    return (f"/applications/{path_code or app_code}", {**changes, "expected_updated_at": version(world, person, app_code)}, None)


def his(w, item):
    """The number Ben's page would show for the review item with this id. Not worked out while only the `door` is asked for."""
    return item if w is _Any else shown(item, BEN.id)


def hers(w, item):
    """The number Ana's page shows for it: what she could send him, and what he could copy from her screen."""
    return item if w is _Any else shown(item, ANA.id)


_consent = []


def key_of(w, person):
    """A key of this person's own, saved with the text as it reads now. The text's version is asked for once, in a world of its own."""
    if w is _Any:
        return None
    if not _consent:
        with pytest.MonkeyPatch.context() as mp:
            other = Accounts(mp, Memory())
            other.add_account(BEN)
            _consent.append(other.enter(BEN).get("/ai/key")["consent"]["version"])
            other.close()
    return {"key": gemini_key(person.key), "agreed": True, "billing": True, "version": _consent[0]}


def unsure_items(w):
    """Ben's question and Ana's become questions about mail that could not be read."""
    if w is not _Any:
        for n in (BENS_ITEM, HER_ITEM):
            w.place.change("review_items", {"id": n}, type="unsure_email")


def say(item, kind):
    return (f"/review/{item}/answer", {"kind": kind}, None)


def answer_cases(w):
    unsure_items(w)
    return Case([say(his(w, BENS_ITEM), "interview")],
                [(say(n, k), say(his(w, NO_ITEM), k)) for n in names_of_her_item(w) for k in ("received", "rejection", "interview", "test", "reply", "not_job")])


def names_of_her_item(w):
    """Ana's item in every way Ben could name it: as his page would, as hers does, and by its id in the database."""
    return his(w, HER_ITEM), hers(w, HER_ITEM), HER_ITEM


def resolve(item, action="dismiss", **more):
    return (f"/review/{item}/resolve", {"action": action, **more}, None)


CASES = {
    "GET /health": lambda _w: Case([("/health", None, None)], door="anybody"),
    "GET /health/ready": lambda _w: Case([("/health/ready", None, None)], door="anybody"),
    "GET /auth/login": lambda _w: Case(door="anybody"),  # signing in has its own file: test_accounts_signin.py
    "GET /auth/callback": lambda _w: Case(door="anybody"),
    "GET /auth/connect-gmail": lambda _w: Case(door="anybody"),
    "POST /auth/logout": lambda _w: Case(door="anybody"),
    "GET /auth/me": lambda _w: Case([("/auth/me", None, None)]),
    "PATCH /auth/me": lambda _w: Case([("/auth/me", {"time_zone": "Europe/Lisbon"}, None)]),
    "GET /people": lambda _w: Case([("/people", None, None)], door="owner"),
    "POST /people": lambda _w: Case([("/people", {"email": ANA.email}, None), ("/people", {"email": "new.one@mail.example"}, None)], door="owner"),
    "POST /people/{}/block": lambda _w: Case([(f"/people/{ANA.id}/block", None, None)], [((f"/people/{ANA.id}/block", None, None), (f"/people/{NOBODY}/block", None, None))],
                                             door="owner"),
    "POST /people/{}/unblock": lambda _w: Case([(f"/people/{ANA.id}/unblock", None, None)],
                                               [((f"/people/{ANA.id}/unblock", None, None), (f"/people/{NOBODY}/unblock", None, None))], door="owner"),
    "GET /gmail/status": lambda _w: Case([("/gmail/status", None, None)]),
    "POST /gmail/disconnect": lambda _w: Case([("/gmail/disconnect", None, None)]),
    "POST /sync": lambda _w: Case([("/sync", None, None)]),
    "GET /sync/status": lambda _w: Case([("/sync/status", None, None)]),
    "POST /sync/away/dismiss": lambda _w: Case([("/sync/away/dismiss", None, None)]),
    "GET /ai/usage": lambda _w: Case([("/ai/usage", None, None)]),
    "POST /extract-job": lambda _w: Case([("/extract-job", {"text": "Data Analyst at Globex in Dubai. We look for an analyst who likes data."}, None)]),
    "GET /applications/meta": lambda _w: Case([("/applications/meta", None, None)]),
    "GET /applications": lambda _w: Case(
        [("/applications", None, None), ("/applications", None, {"q": "Globex"}), ("/applications", None, {"due": "followup"}),
         ("/applications", None, {"status": "Offer"}), ("/applications", None, {"limit": 500, "sort": "company", "order": "asc"})],
        [(("/applications", None, {"q": ANA.word}), ("/applications", None, {"q": "Nosuchword"})),
         (("/applications", None, {"q": HERS}), ("/applications", None, {"q": NEVER}))]),
    "GET /applications/check-duplicates": lambda _w: Case(
        [("/applications/check-duplicates", None, {"company": "Globex", "role": "Analyst"})],
        [(("/applications/check-duplicates", None, {"company": "Hooli", "role": f"Analyst {ANA.word}"}),
          ("/applications/check-duplicates", None, {"company": "Nosuchfirm", "role": "Analyst Nosuchword"}))]),
    "POST /applications": lambda _w: Case([("/applications", NEW, None), ("/applications", {"company": "Globex", "role": f"Analyst {BEN.word}"}, None)]),
    "GET /applications/{}": lambda _w: Case([(f"/applications/{SHARED}", None, None)], [((f"/applications/{HERS}", None, None), (f"/applications/{NEVER}", None, None))]),
    "PATCH /applications/{}": lambda w: Case(
        [patch(w, BEN, SHARED, notes="changed", status="Rejected")],
        [(patch(w, ANA, HERS, notes="stolen"), patch(w, ANA, HERS, NEVER, notes="stolen")),
         (patch(w, ANA, HERS, status="Rejected"), patch(w, ANA, HERS, NEVER, status="Rejected"))]),
    "GET /applications/{}/timeline": lambda _w: Case([(f"/applications/{SHARED}/timeline", None, None)],
                                                     [((f"/applications/{HERS}/timeline", None, None), (f"/applications/{NEVER}/timeline", None, None))]),
    "GET /stats/overview": lambda _w: Case([("/stats/overview", None, None)]),
    "GET /stats/charts": lambda _w: Case([("/stats/charts", None, None)]),
    "GET /stats/actions": lambda _w: Case([("/stats/actions", None, None)]),
    "GET /stats/insight": lambda _w: Case([("/stats/insight", None, None)]),
    "POST /stats/insight/refresh": lambda _w: Case([("/stats/insight/refresh", None, None)]),
    "GET /review": lambda _w: Case([("/review", None, None)]),
    "GET /review/count": lambda _w: Case([("/review/count", None, None)]),
    "POST /review/bulk": lambda w: Case(
        [("/review/bulk", {"ids": [his(w, BENS_ITEM)], "action": "dismiss"}, None)],
        [(("/review/bulk", {"ids": [n], "action": a}, None), ("/review/bulk", {"ids": [his(w, NO_ITEM)], "action": a}, None))
         for a in ("dismiss", "create") for n in names_of_her_item(w)],
        ids=(*names_of_her_item(w), his(w, NO_ITEM))),
    "GET /review/{}/email": lambda w: Case([(f"/review/{his(w, BENS_ITEM)}/email", None, None)],
                                           [((f"/review/{n}/email", None, None), (f"/review/{his(w, NO_ITEM)}/email", None, None)) for n in names_of_her_item(w)]),
    "POST /review/{}/resolve": lambda w: Case(
        [resolve(his(w, BENS_ITEM), "reassign", app_code=code(3))],
        [(resolve(n, a, **more), resolve(his(w, NO_ITEM), a, **more)) for n in names_of_her_item(w) for a, more in
         (("dismiss", {}), ("approve", {}), ("approve", {"application": NEW}), ("reassign", {"app_code": SHARED}), ("reassign", {"app_code": HERS}))]
        + [(resolve(his(w, BENS_ITEM), "reassign", app_code=HERS), resolve(his(w, BENS_ITEM), "reassign", app_code=NEVER))]),
    "GET /notifications": lambda _w: Case([("/notifications", None, None)]),
    "POST /notifications/read": lambda w: Case([("/notifications/read", {"ids": [f"review:{his(w, HER_ITEM)}", f"review:{hers(w, HER_ITEM)}", f"email:{mail_id(2)}"]}, None)]),
    "GET /activity": lambda _w: Case([("/activity", None, None), ("/activity", None, {"limit": 300})]),
    "GET /welcome": lambda _w: Case([("/welcome", None, None)]),
    "POST /welcome": lambda _w: Case([("/welcome", {"step": "import"}, None), ("/welcome", {"step": "finished"}, None)]),
    "POST /import": lambda _w: Case([("/import", {"days": 30}, None)]),
    "GET /ai/key": lambda _w: Case([("/ai/key", None, None)]),
    "POST /ai/key/later": lambda _w: Case([("/ai/key/later", None, None)]),
    "POST /ai/key": lambda w: Case([("/ai/key", key_of(w, BEN), None)]),
    "POST /ai/key/remove": lambda _w: Case([("/ai/key/remove", None, None)]),
    "POST /review/{}/answer": answer_cases,
    "GET /account/export": lambda _w: Case([("/account/export", None, None)]),
    # Connecting a sending address has its own file too: test_invite_sender.py. Here none is connected, and Ana has joined.
    "GET /auth/connect-sending": lambda _w: Case(door="anybody"),
    "POST /people/{}/invitation": lambda _w: Case([(f"/people/{ANA.id}/invitation", None, None)],
                                                  [((f"/people/{ANA.id}/invitation", None, None), (f"/people/{NOBODY}/invitation", None, None))], door="owner"),
    "POST /people/sending/test": lambda _w: Case([("/people/sending/test", None, None)], door="owner"),
    "POST /people/sending/disconnect": lambda _w: Case([("/people/sending/disconnect", None, None)], door="owner"),
    # The last two take people away, so they stay the last ones.
    "POST /people/{}/remove": lambda _w: Case([(f"/people/{ANA.id}/remove", {"confirm": ANA.email}, None)],
                                              [((f"/people/{ANA.id}/remove", {"confirm": c}, None), (f"/people/{NOBODY}/remove", {"confirm": c}, None)) for c in ("", "x")],
                                              door="owner"),
    "POST /account/delete": lambda _w: Case([("/account/delete", {"confirm": BEN.email}, None)]),
}


def shape(path):
    """The path with every parameter as {}."""
    return "/".join("{}" if part.startswith("{") else part for part in path.split("/"))


def routes_of(app):
    """"GET /applications/{}" for everything the app answers, the included routers with their prefixes."""
    out = set()
    for r in iter_route_contexts(app.routes):
        path, methods = getattr(r, "path", None), getattr(r, "methods", None)
        assert path, f"a route without a path: {r!r}"
        out |= {f"{m} {shape(path)}" for m in (methods or {"ANY"}) if m not in ("HEAD", "OPTIONS")}
    return out


DOCS = {"GET /openapi.json", "GET /docs", "GET /docs/oauth2-redirect"}  # on a developer's machine only: test_deploy.py


def send(tab, method, call, **headers):
    path, body, query = call
    kw = {"json": body} if body is not None else {}
    return tab.call(method, path, params=query, headers=headers or None, **kw)


def each_route(*doors):
    return pytest.mark.parametrize("route", [k for k in CASES if DOORS[k] in doors])


class _Any:
    """Stands in for the world while only the `door` of a case is asked for."""
    class place:
        @staticmethod
        def rows(*_a, **_kw):
            return [{"updated_at": "x"}]


DOORS = {k: make(_Any).door for k, make in CASES.items()}


def test_every_route_has_a_case(w):
    there = routes_of(w.app) - DOCS
    assert there - set(CASES) == set(), "routes nobody has written a separation test for"
    assert set(CASES) - there == set(), "cases for routes that do not exist"


# ---- a member with another person's codes and ids --------------------------------------------------------------------


def furnish(world):
    """Everybody can read mail 1 to 5 in Gmail too: the same ids, their own words."""
    for p in EVERYBODY:
        world.deliver(p, *(letter(p, n, at=world.clock.now - timedelta(days=n)) for n in range(1, 6)))


@each_route("person")
def test_with_her_codes_and_ids_he_gets_what_a_wrong_one_gets(three, route):
    """Status, body and headers, and the same statements on the way: nothing tells him that hers exists. Nothing is written, for anybody."""
    furnish(three)
    method, case, ben = route.split()[0], CASES[route](three), three.enter(BEN)
    ben.get("/auth/me")
    for hers, never in case.pairs:
        before = three.everything()
        with recorded.since() as first:
            a = send(ben, method, hers)
        with recorded.since() as second:
            b = send(ben, method, never)
        assert three.everything() == before, (hers, "something was written")
        texts = [r.text for r in (a, b)]
        for n in case.ids:
            texts = [t.replace(str(n), "<id>") for t in texts]
        assert (a.status_code, texts[0]) == (b.status_code, texts[1]), hers
        assert {k: v for k, v in a.headers.items() if k != "content-length"} == {k: v for k, v in b.headers.items() if k != "content-length"}
        assert_nothing_of(OTHERS, a)
        assert [(s.op, s.table, s.filters) for s in first] == [(s.op, s.table, s.filters) for s in second], hers
        if "{}" in route and hers[0] != never[0]:
            assert a.status_code == 404, a.text


@each_route("person")
def test_what_he_does_to_his_own_leaves_hers_alone(three, route):
    """The same code, mail id and company belong to all three. Only his change, only his are read, only his are shown."""
    furnish(three)
    three.google.gemini = '{"insight": "You are doing well."}'
    method, ben, case = route.split()[0], three.enter(BEN), CASES[route](three)
    with three.untouched(*OTHERS):
        for call in case.own:
            with recorded.since() as made:
                r = send(ben, method, call)
                three.finish(ben) if route in ("POST /sync", "POST /import") else None
            assert r.status_code < 300, (call, r.status_code, r.text)
            assert_nothing_of(OTHERS, r)
            # Whoever leaves is also taken out of the owner's notes about invitation e-mails: one row of his state, and nothing else of his.
            leaving = route == "POST /account/delete"
            whose = {p for s in made if s.table in recorded.PERSONAL for p in s.people if not (leaving and p == ALEX.id and s.table == "sync_state" and "key" in s.filters)}
            assert whose <= {BEN.id}, f"{call} touches rows of {whose - {BEN.id}}"
            assert all(s.filters for s in made if s.table == "users" and s.op == "select" and "/health" not in call[0]), "it reads the list of people"


@pytest.mark.parametrize("kind", ["unmatched_email", "blocked_status_change", "new_application", "conflict"])
@pytest.mark.parametrize("action", ["approve", "reassign", "dismiss"])
def test_no_answer_to_a_question_leads_to_a_code_he_does_not_have(three, kind, action):
    """The code may also stand in his own item, as a sync of his could have written it: then it means nothing."""
    row = three.place.rows("review_items", id=BENS_ITEM)[0]
    three.place.change("review_items", {"id": BENS_ITEM}, type=kind, payload={**row["payload"], "suggested_app_code": HERS, "similar_app_code": HERS, "candidates": [HERS]})
    ben = three.enter(BEN)
    with three.untouched(*OTHERS):
        assert_nothing_of(OTHERS, ben.http.get("/review"))
        r = ben.call("POST", f"/review/{shown(BENS_ITEM, BEN.id)}/resolve", json={"action": action, "app_code": HERS})
        assert r.status_code < 500, r.text
        assert_nothing_of(OTHERS, r)
    for t in ("applications", "emails", "review_items", "activity_log"):
        assert HERS not in [x["app_code"] for x in three.place.rows(t, user_id=BEN.id)], t


def test_each_case_with_hers_really_names_something_of_hers(three):
    """The pairs above prove nothing if Ana does not have what they name."""
    assert version(three, ANA, HERS) and three.place.rows("review_items", id=HER_ITEM)[0]["user_id"] == ANA.id
    for p in EVERYBODY:
        assert three.place.rows("applications", user_id=p.id, app_code=NEVER) == [] and three.place.rows("review_items", id=NO_ITEM) == []
    assert not three.place.rows("applications", user_id=BEN.id, app_code=HERS)
    ana = three.enter(ANA)
    assert ana.get(f"/applications/{HERS}")["notes"] == f"note of {ANA.word}"
    assert ana.get("/applications", q=ANA.word)["total"] == 6
    assert ana.post(f"/review/{shown(HER_ITEM, ANA.id)}/resolve", {"action": "dismiss"})
    assert ANA.word in seen_by(ana.http.get("/applications"))


# ---- what he sees is what he would see alone -------------------------------------------------------------------------

PAGES = [("/applications", {}), ("/applications", {"q": "globex"}), ("/applications", {"q": "a", "sort": "status"}), ("/applications", {"due": "followup"}),
         ("/applications", {"status": "Offer"}), ("/applications", {"platform": "LinkedIn"}), ("/applications/meta", {}),
         ("/applications/check-duplicates", {"company": "Globex", "role": f"Analyst {BEN.word}"}), (f"/applications/{code(1)}", {}),
         (f"/applications/{code(1)}/timeline", {}), (f"/applications/{code(2)}/timeline", {}), ("/stats/overview", {}), ("/stats/charts", {}), ("/stats/actions", {}),
         ("/stats/insight", {}), ("/review", {}), ("/review/count", {}), (f"/review/{BENS_ITEM}/email", {}), ("/notifications", {}), ("/activity", {}),
         ("/activity", {"limit": 5}), ("/ai/usage", {}), ("/gmail/status", {}), ("/sync/status", {}), ("/auth/me", {}),
         ("/welcome", {}), ("/ai/key", {})]


def all_pages(tab):
    own = str(shown(tab.person.base + 1, tab.person.id))
    return {f"{path} {params}": tab.get(path.replace(str(BENS_ITEM), own), **params) for path, params in PAGES}


def test_he_sees_exactly_what_he_would_see_if_he_were_alone(w):
    """Lists, search, counts, charts, notifications, insight, review and AI usage: compared with a database that holds nobody but him,
    before and after the others have been busy."""
    furnish(w)
    w.move_in(BEN)
    alone = all_pages(w.enter(BEN))
    assert alone["/applications {}"]["total"] == 3 and alone["/review {}"]["total"] == 2 and alone["/notifications {}"]["items"]

    w.place.wipe()
    w.reset_memory()
    w.move_in(*EVERYBODY)
    ben = w.enter(BEN)
    assert all_pages(ben) == alone

    for busy in (w.enter(ALEX), w.enter(ANA)):
        all_pages(busy)
        busy.post("/applications", NEW, status=201)
        busy.http.patch(f"/applications/{code(1)}", json={"status": "Withdrawn", "notes": "gone", "expected_updated_at": version(w, busy.person, code(1))})
        busy.post(f"/review/{shown(busy.person.base + 1, busy.person.id)}/resolve", {"action": "dismiss"})
        busy.post("/notifications/read", {"ids": [f"email:{mail_id(3)}"]})
        busy.post("/stats/insight/refresh")
        busy.post("/sync/away/dismiss")
        busy.post("/sync", status=202)
        w.finish(busy)
        busy.post("/gmail/disconnect")
    assert all_pages(ben) == alone


def test_no_page_of_anybody_names_anybody_else(three):
    furnish(three)
    for p in EVERYBODY:
        tab, others = three.enter(p), [q for q in EVERYBODY if q is not p]
        for path, params in PAGES:
            path = path.replace(str(BENS_ITEM), str(shown(p.base + 1, p.id)))
            r = tab.http.get(path, params=params)
            assert r.status_code == 200, (path, r.text)
            assert_nothing_of(others, r)


def test_new_codes_count_for_each_person_alone(three):
    for p, n in ((BEN, 4), (ANA, 7), (ALEX, 9), (BEN, 5), (ANA, 8)):
        made = three.enter(p).post("/applications", NEW, status=201)
        assert made["app_code"] == code(n), p.key


# ---- people who may not use the app ----------------------------------------------------------------------------------


def signed_out(world):
    return world.stranger()


def never_invited(world):
    tab = world.stranger()
    assert "error=not_allowed" in world.sign_in_at(tab, UNINVITED)
    return tab


def blocked(world):
    """Blocked in another process: this one only learns it from the database."""
    tab = world.enter(ANA)
    assert tab.signed_in
    world.place.change("users", {"id": ANA.id}, status="blocked")
    world.reset_memory()
    return tab


def not_joined(world):
    """The row says invited again although a session is there."""
    tab = world.enter(ANA)
    world.place.change("users", {"id": ANA.id}, status="invited")
    world.reset_memory()
    return tab


def session_too_old(world):
    tab = world.enter(ANA)
    old = (world.clock.now - timedelta(days=31)).isoformat()
    assert world.place.change("sessions", {"user_id": ANA.id}, created_at=old)
    world.reset_memory()
    return tab


def made_up_session(world):
    return world.stranger({"jt_session": forged_cookie({"sid": "a-session-nobody-ever-had-0123456789"})})


OUTSIDERS = [signed_out, never_invited, blocked, not_joined, session_too_old, made_up_session]


@pytest.mark.parametrize("who", OUTSIDERS, ids=lambda f: f.__name__)
def test_outsiders_get_the_same_refusal_everywhere_and_change_nothing(three, who):
    furnish(three)
    plain, tab, cases = three.stranger(), who(three), {route: make(three) for route, make in CASES.items()}
    before = three.everything()
    asked = len(three.google.calls)
    for route in CASES:
        case = cases[route]
        if case.door == "anybody":
            continue
        calls = [*case.own, *(c for pair in case.pairs for c in pair)]
        for call in calls:
            r, same = (send(t, route.split()[0], call) for t in (tab, plain))
            assert r.status_code == 401 and r.json() == {"detail": "Not authenticated"}, (route, r.status_code, r.text)
            assert (r.status_code, r.text) == (same.status_code, same.text)
            assert_nothing_of(EVERYBODY, r)
    assert three.everything() == before and len(three.google.calls) == asked


@pytest.mark.parametrize("who", OUTSIDERS, ids=lambda f: f.__name__)
def test_the_doors_that_stand_open_say_nothing(three, who):
    """Signing in, coming back from Google and signing out answer anybody. They name nobody and let nobody in."""
    tab = who(three)
    mine = {t: three.whose(ALEX.id)[t] for t in recorded.PERSONAL}
    answers = [("GET", "/auth/connect-gmail", f"{FRONT}/login"), ("GET", "/auth/connect-sending", f"{FRONT}/login"), ("GET", "/auth/callback", f"{FRONT}/login?error=state"),
               ("GET", "/auth/callback?code=x&state=y", f"{FRONT}/login?error=state"), ("GET", "/auth/login", None), ("POST", "/auth/logout", None),
               ("GET", "/health", None), ("GET", "/health/ready", None)]
    for method, path, where in answers:
        r = tab.call(method, path)
        assert r.status_code < 400, (path, r.status_code, r.text)
        if where:
            assert r.headers["location"] == where
        assert_nothing_of(EVERYBODY, r)
        assert not tab.signed_in
    assert {t: three.whose(ALEX.id)[t] for t in recorded.PERSONAL} == mine


# ---- the owner's page ------------------------------------------------------------------------------------------------


@each_route("owner")
def test_a_member_is_told_only_that_the_page_is_the_owners(three, route):
    ben, case = three.enter(BEN), CASES[route](three)
    before = three.everything()
    bodies = [None, {"email": 7}, {}] if route == "POST /people" else [None]
    calls = [*case.own, *(c for pair in case.pairs for c in pair), *((case.own[0][0], b, None) for b in bodies)]
    calls += [(path.replace(ANA.id, odd), body, query) for path, body, query in case.own for odd in (BEN.id, ALEX.id, "not-an-id")]
    answers = {(r.status_code, r.text) for r in (send(ben, route.split()[0], c) for c in calls)}
    assert len(answers) == 1, answers
    status, text = answers.pop()
    assert status == 403 and "Only the owner can do this." in text
    assert three.everything() == before


# ---- an old tab ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("route", [k for k in CASES if DOORS[k] != "anybody" and "/auth/" not in k])  # its page never sends it to /auth/*
def test_a_page_of_somebody_else_in_the_same_browser_does_nothing(three, route):
    """Ana's tab is still open and Ben has signed in: her page says whose it is, and the server does not act for the wrong person."""
    furnish(three)
    who = ALEX if DOORS[route] == "owner" else BEN
    tab, case, method = three.enter(who), CASES[route](three), route.split()[0]
    before = three.everything()
    for named in (ANA.id, NOBODY, "nonsense"):
        for call in case.own:
            r = send(tab, method, call, **{"X-ApplTrack-User": named})
            assert r.status_code == 409, (named, call, r.status_code, r.text)
            assert r.json() == {"detail": {"code": "other_person", "message": "Somebody else is signed in on this browser now."}}
    three.finish_all()
    assert three.everything() == before


def test_a_page_that_names_the_right_person_works(three):
    for p in EVERYBODY:
        tab = three.enter(p)
        assert tab.http.get("/applications", headers={"X-ApplTrack-User": p.id}).status_code == 200
        assert tab.http.get("/applications").status_code == 200  # the old frontend does not send it


def test_the_browser_may_send_that_header(w):
    """A preflight from the frontend's own address must allow it, or no request of the page gets through."""
    r = w.stranger().call("OPTIONS", "/applications", headers={"Origin": FRONT, "Access-Control-Request-Method": "GET",
                                                               "Access-Control-Request-Headers": "x-appltrack-user"})
    assert r.status_code == 200 and "x-appltrack-user" in r.headers["access-control-allow-headers"].lower()


# ---- kept nowhere on the way -----------------------------------------------------------------------------------------


def test_every_answer_says_it_must_not_be_stored(three):
    furnish(three)
    ben, alex, nobody = three.enter(BEN), three.enter(ALEX), three.stranger()
    for route in CASES:
        method, case = route.split()[0], CASES[route](three)
        calls = [*case.own, *(c for pair in case.pairs for c in pair)] or [(route.split()[1], None, None)]
        for tab in (nobody, alex if case.door == "owner" else ben):
            for call in calls:
                if route in ("POST /auth/logout", "GET /auth/login", "GET /auth/callback", "POST /people/{}/remove", "POST /account/delete") and tab is not nobody:
                    continue
                r = send(tab, method, call)
                assert r.headers.get("cache-control") == "no-store", (route, r.status_code, r.headers.get("cache-control"))
        three.finish_all()
    assert alex.call("POST", f"/people/{ANA.id}/remove", json={"confirm": ANA.email}).headers.get("cache-control") == "no-store"
    odd = [ben.call("GET", "/nothing/here"), ben.call("DELETE", "/applications"), ben.call("POST", "/applications", json={}),
           ben.call("POST", "/applications", content=b"x" * 70_000), ben.call("GET", "/applications", params={"limit": 0}),
           ben.call("POST", "/applications", json=NEW, headers={"Origin": "https://evil.example"})]
    assert [r.status_code for r in odd] == [404, 405, 422, 413, 422, 403]
    assert {r.headers.get("cache-control") for r in odd} == {"no-store"}


# ---- the demo --------------------------------------------------------------------------------------------------------


def test_the_demo_has_no_people_and_reaches_no_account(demo):  # noqa: F811
    """No list of people, no sign-in, no time zone to change, and no way to the unscoped database; a header or cookie of the real app means nothing."""
    from app import db

    there = routes_of(demo)
    assert not [r for r in there if any(word in r for word in ("/people", "/welcome", "/import", "/ai/key", "/account", "/answer")) or r in ("PATCH /auth/me", "GET /auth/callback", "GET /auth/connect-gmail", "GET /auth/connect-sending")]
    c = visitor(demo)
    for method, path in (("GET", "/people"), ("POST", "/people"), ("POST", f"/people/{ANA.id}/block"), ("POST", f"/people/{ANA.id}/unblock")):
        assert c.request(method, path).status_code == 404
    me = c.get("/auth/me").json()
    assert me["demo"] is True and me.get("role") != "owner"
    plain = c.get("/applications").json()
    assert c.get("/applications", headers={"X-ApplTrack-User": ANA.id}).json() == plain and plain["total"] > 0
    with pytest.raises(RuntimeError):
        db.system_client()
