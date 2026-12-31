"""No key and no token is ever in an answer, a log line, an error, a download or a table where it does not belong (brief, tests: "Search answers, logs,
exports and errors for keys and tokens"). They are looked for whole, in parts of eight characters, and in capitals, base64 and hex.

What may be shown of a Gemini key is its last four characters, to its owner."""
import json
import logging
import traceback
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

import accounts_support as support
import recorded
from accounts_support import ALEX, ANA, BEN, EVERYBODY, FRONT, seen_by, three, w  # noqa: F401
from disconnect_support import TOKEN_KEY, logged  # noqa: F401
from joining_support import (KEY_ROW, SERVER_KEY, ai_world, answer, assert_no_secret, gemini_key, key_body, newcomer, owner_has_a_key, pieces, save_key, shapes, sync, try_key,  # noqa: F401
                             unclear, unsure)
from scripts import export_backup, repair_apply, restore_backup
from test_accounts_routes import CASES, send

KEYS = {p.key: gemini_key(p.key) for p in EVERYBODY}


@pytest.fixture
def tracebacks(monkeypatch):
    """What a log line with an exception prints below it: in production that is the whole traceback with its message."""
    lines = []
    real = logging.Logger.handle

    def keep(self, record):
        if record.exc_info and record.exc_info[1]:
            lines.append("".join(traceback.format_exception(*record.exc_info)))
        lines.append(repr(record.__dict__.get("args")) if record.name.startswith(("jobtracker", "uvicorn", "app")) else "")
        return real(self, record)
    monkeypatch.setattr(logging.Logger, "handle", keep)
    return lines


def tokens(world):
    return [t for live in world.google.accounts.values() for t in live]


def sealed(world):
    """What is stored of the secrets: worth nothing without the server's own key, and still nobody's business.
    Without its beginning, which only says when it was sealed: two made in the same second share it."""
    return [r["value"]["ciphertext"][20:] for r in world.place.rows("sync_state") if isinstance(r["value"], dict) and r["value"].get("ciphertext")]


def secrets(world):
    return [*KEYS.values(), SERVER_KEY, TOKEN_KEY, *tokens(world)]


def quiet(world, tab):
    """The same browser, where an error of the server is an answer and not an error of the test."""
    c = TestClient(world.app, follow_redirects=False, raise_server_exceptions=False, headers={"Origin": FRONT})
    for k, v in tab.http.cookies.items():
        c.cookies.set(k, v)
    return c


def clean(world, text, where):
    assert_no_secret(text, *secrets(world), where=where)
    for s in sealed(world):
        assert not [p for p in pieces(s, 12) if p in text], f"{where} holds a part of a sealed secret"


def test_the_search_finds_a_secret_in_every_form():
    """Otherwise the tests below prove nothing."""
    import base64
    k = KEYS["ana"]
    for text in (k, k[5:14], k.lower(), k.upper(), base64.b64encode(k.encode()).decode(), base64.b64encode(b"x" + k.encode()).decode(), k.encode().hex(), k[::-1]):
        with pytest.raises(AssertionError):
            assert_no_secret(f"before {text} after", k)
    assert_no_secret(f"ends in {k[-4:]}", k)
    assert len(shapes(k)) > 100


def with_keys(world):
    owner_has_a_key(world)
    tabs = {p: world.enter(p) for p in EVERYBODY}
    for p in (ANA, BEN):
        save_key(world, tabs[p], KEYS[p.key])
    return tabs


@pytest.mark.parametrize("person", [BEN, ALEX], ids=["a member", "the owner"])
def test_no_answer_of_any_route(three, logged, tracebacks, person):  # noqa: F811
    """Every route, with a key saved, and at the end the two that take people away."""
    tab = with_keys(three)[person]
    three.deliver(person, unclear(person, 31, at=three.clock.now - timedelta(hours=1), thread="t-1"))
    for route, make in CASES.items():
        case = make(three)
        for call in [*case.own, *(c for pair in case.pairs for c in pair)]:
            if not tab.signed_in:
                tab = three.enter(person)
            r = send(tab, route.split()[0], call)
            clean(three, seen_by(r), f"{route} ({r.status_code})")
    three.finish_all()
    clean(three, "\n".join(logged + tracebacks), "the log")


def test_the_page_of_the_key_shows_four_characters(ai_world, logged):  # noqa: F811
    """And nobody else is shown those."""
    tab, ben = newcomer(ai_world, ANA), newcomer(ai_world, BEN)
    out = save_key(ai_world, tab, KEYS["ana"])
    text = json.dumps(tab.get("/ai/key"))
    assert KEYS["ana"][-4:] in text and KEYS["ana"][-5:] not in text and KEYS["ana"][:6] not in text
    assert out["last4"] == KEYS["ana"][-4:]
    for path in ("/ai/key", "/auth/me", "/ai/usage", "/welcome"):
        assert KEYS["ana"][-4:] not in ben.http.get(path).text
    assert KEYS["ana"][-4:] not in "\n".join(logged)


BAD_BODIES = {
    "a list": lambda k: {"key": [k], "agreed": True, "billing": True, "version": "2"},
    "an object": lambda k: {"key": {"value": k}, "agreed": True, "billing": True, "version": "2"},
    "far too long": lambda k: {"key": k * 40, "agreed": True, "billing": True, "version": "2"},
    "in another field": lambda k: {"key": "", "agreed": True, "billing": True, "version": k},
    "agreed is the key": lambda k: {"key": k, "agreed": k, "billing": True, "version": "2"},
    "a field nobody knows": lambda k: {"key": k, "agreed": True, "billing": True, "version": "2", "api_key": k, k: k},
    "no version": lambda k: {"key": k, "agreed": True, "billing": True},
    "billing is the key": lambda k: {"key": k, "agreed": True, "billing": k, "version": "2"},
    "not agreed": lambda k: {"key": k, "agreed": False, "billing": True, "version": "2"},
    "only the key": lambda k: {"key": k},
    "a text alone": lambda k: k,
    "with a line break": lambda k: {"key": k[:20] + "\n" + k[20:], "agreed": True, "billing": True, "version": "2"},
    "with a letter of another alphabet": lambda k: {"key": k + "é", "agreed": True, "billing": True, "version": "2"},
}


@pytest.mark.parametrize("body", BAD_BODIES)
def test_what_is_refused_is_not_repeated(ai_world, logged, tracebacks, body):  # noqa: F811
    """The usual answer to a wrong form repeats what was typed (FastAPI's 422 has "input"): here that would be the key."""
    tab, k = newcomer(ai_world, ANA), KEYS["ana"]
    r = quiet(ai_world, tab).post("/ai/key", json=BAD_BODIES[body](k))
    assert 400 <= r.status_code < 500, (r.status_code, r.text)
    clean(ai_world, seen_by(r) + "\n".join(logged + tracebacks), body)


def test_a_form_that_is_no_json_is_not_repeated(ai_world, logged, tracebacks):  # noqa: F811
    tab, k = newcomer(ai_world, ANA), KEYS["ana"]
    for body in (f'{{"key": "{k}"', f"key={k}", k):
        for kind in ("application/json", "text/plain", "application/x-www-form-urlencoded"):
            r = quiet(ai_world, tab).post("/ai/key", content=body, headers={"content-type": kind})
            assert 400 <= r.status_code < 500
            clean(ai_world, seen_by(r) + "\n".join(logged + tracebacks), kind)


@pytest.mark.parametrize("path", ["/import", "/welcome", "/account/delete", "/review/1/answer", "/applications", "/extract-job", "/people"])
def test_a_key_typed_into_the_wrong_box_is_not_repeated_in_an_error(three, logged, tracebacks, path):  # noqa: F811
    k = KEYS["ana"]
    tab = three.enter(ALEX if path == "/people" else ANA)
    for body in ({"days": k, "step": k, "confirm": k, "kind": k, "company": [k], "text": [k], "email": k, "role": {k: k}}, k, [k]):
        r = quiet(three, tab).post(path, json=body)
        assert 400 <= r.status_code < 500, r.text
        clean(three, seen_by(r) + "\n".join(logged + tracebacks), path)


@pytest.mark.parametrize("trouble", ["wrong", "expired", "suspended", "unknown", "used_up", "down", "slow", "overloaded"])
def test_google_quotes_the_key_and_we_do_not(ai_world, logged, tracebacks, trouble):  # noqa: F811
    """Google's own messages, and those of the library that calls it, carry the key. First at the test call, then during a sync."""
    tab, k = newcomer(ai_world, ANA), KEYS["ana"]
    ai_world.google.ai_keys[k] = trouble
    r = try_key(ai_world, tab, k)
    clean(ai_world, seen_by(r), "the answer to a test call")
    ai_world.google.ai_keys[k] = "good"
    save_key(ai_world, tab, k)
    ai_world.google.ai_keys[k] = trouble
    ai_world.deliver(ANA, *(unclear(ANA, n, at=ai_world.clock.now - timedelta(days=n)) for n in (1, 2, 3)))
    sync(ai_world, tab, calm=False)
    for path in ("/ai/key", "/ai/usage", "/sync/status", "/review", "/notifications", "/activity", "/stats/insight", "/welcome", "/account/export"):
        clean(ai_world, seen_by(tab.http.get(path)), path)
    clean(ai_world, seen_by(tab.call("POST", "/extract-job", json={"text": "Data Analyst at Umber Works in Dubai. We look for an analyst who likes data."})), "/extract-job")
    clean(ai_world, seen_by(tab.call("POST", "/stats/insight/refresh")), "/stats/insight/refresh")
    clean(ai_world, "\n".join(logged + tracebacks), "the log")
    assert ai_world.google.ai_calls, "Google was never asked"
    for table in ai_world.place.tables():
        assert_no_secret(json.dumps(ai_world.place.rows(table), ensure_ascii=False), k, where=table)


def test_the_database_quotes_the_row_and_we_do_not(three, logged, tracebacks, monkeypatch):  # noqa: F811
    """A refused row stands in the database's message with all it holds. The key is then not saved, and nothing of it is told."""
    if isinstance(three.place, support.Postgres):
        pytest.skip("the failure is made in the store of this process")
    owner_has_a_key(three)
    tab, k = three.enter(ANA), KEYS["ana"]
    body = key_body(tab, k)

    def fail(table):
        if table == "sync_state":
            held = [r["value"] for r in three.place.db.tables["sync_state"]]
            raise APIError({"message": f"new row violates a constraint {k}", "code": "23514", "hint": k, "details": f"Failing row contains ({k}, {held})"})
    with monkeypatch.context() as mp:
        mp.setattr(three.place.db, "before_write", fail)
        for path, given in (("/ai/key", body), ("/ai/key/remove", None), ("/import", {"days": 30}), ("/gmail/disconnect", None)):
            r = quiet(three, tab).post(path, json=given)
            assert r.status_code >= 500 or r.status_code == 202, (path, r.status_code, r.text)
            three.finish_all()
            clean(three, seen_by(r), path)
    clean(three, "\n".join(logged + tracebacks), "the log")
    assert not [r for r in three.place.rows("sync_state", user_id=ANA.id) if r["key"] == KEY_ROW]


def test_a_token_google_quotes_at_the_end_is_not_told(three, logged, tracebacks):  # noqa: F811
    """Deleting an account withdraws the Gmail token: neither a success nor a failure says which."""
    held = tokens(three)
    tab = three.enter(BEN)
    r = tab.call("POST", "/account/delete", json={"confirm": BEN.email})
    assert r.status_code == 200, r.text
    assert_no_secret(seen_by(r) + "\n".join(logged + tracebacks), *held, where="deleting")


# ---- where a key may lie ---------------------------------------------------------------------------------------------


def test_a_key_lies_sealed_in_one_row_and_nowhere_else(three):
    """After all that a person can do with it: no table holds a part of it as it is, and `ai_usage` and the log of changes name nobody's."""
    tabs = with_keys(three)
    three.deliver(BEN, *(unclear(BEN, 30 + n, at=three.clock.now - timedelta(hours=n), thread="t-1") for n in range(1, 4)))
    sync(three, tabs[BEN], calm=False)
    for table in three.place.tables():
        rows = three.place.rows(table)
        assert_no_secret(json.dumps(rows, ensure_ascii=False), *KEYS.values(), SERVER_KEY, TOKEN_KEY, *tokens(three), where=table)
        assert not [r for r in rows if table != "sync_state" and (KEYS["ben"][-4:] in json.dumps(r) or KEY_ROW in json.dumps(r))], table
    assert three.place.rows("ai_usage", user_id=BEN.id), "nothing was counted"
    assert {r["user_id"] for r in three.place.rows("sync_state", key=KEY_ROW)} == {ANA.id, BEN.id}


# ---- the backup of the whole database --------------------------------------------------------------------------------


def saved(folder):
    made = [f for f in folder.iterdir() if f.is_dir()]
    assert len(made) == 1
    return made[0], {f.name: f.read_text(encoding="utf-8") for f in made[0].iterdir()}


def test_a_backup_has_everybodys_rows_and_nobodys_key(three, tmp_path, capsys):
    """The Gmail tokens in it stay sealed. The Gemini keys are not in it at all, sealed or not."""
    with_keys(three)
    boxes = [r["value"]["ciphertext"][20:] for r in three.place.rows("sync_state", key=KEY_ROW)]
    assert len(boxes) == 2
    with recorded.unscoped("a backup is of everybody"):
        counts = export_backup.export(three.place.client, tmp_path)
    _, files = saved(tmp_path)
    text = "\n".join(files.values()) + capsys.readouterr().out
    assert_no_secret(text, *secrets(three), where="the backup")
    for c in boxes:
        assert not [p for p in pieces(c, 12) if p in text]
    state = json.loads(files["sync_state.json"])
    kept = [r for r in three.place.rows("sync_state") if r["key"] != KEY_ROW]
    assert sorted((r["user_id"], r["key"]) for r in state) == sorted((r["user_id"], r["key"]) for r in kept) and counts["sync_state"] == len(kept)
    for table in ("users", "applications", "emails", "review_items", "activity_log", "ai_usage"):
        assert len(json.loads(files[f"{table}.json"])) == len(three.place.rows(table)) == counts[table]
    assert "sessions.json" not in files and "sign_ins.json" not in files
    assert all("welcomed_at" in u for u in json.loads(files["users.json"]))


def only_postgres(world):
    if not isinstance(world.place, support.Postgres):
        pytest.skip("this script speaks to Postgres itself")


@pytest.mark.parametrize("whose", [None, ANA.id], ids=["everybody", "one person"])
def test_the_backup_before_a_repair_works_while_people_have_keys(three, tmp_path, whose):
    """It compares what it wrote with what the database holds: a key left out on purpose is not a difference."""
    only_postgres(three)
    with_keys(three)
    with recorded.unscoped("a backup is of everybody"):
        made = repair_apply.backup(three.place.c, tmp_path, whose)
    text = "\n".join(f.read_text(encoding="utf-8") for f in made.iterdir())
    assert_no_secret(text, *secrets(three), where="the backup")
    assert KEY_ROW not in {r["key"] for r in json.loads((made / "sync_state.json").read_text(encoding="utf-8"))}


def test_a_restored_backup_asks_for_the_keys_again(three, tmp_path, monkeypatch):
    """Everything comes back but the sign-ins and the keys, and nobody who was through the welcome steps sees them again."""
    only_postgres(three)
    tabs = with_keys(three)
    three.deliver(BEN, unclear(BEN, 31, at=three.clock.now - timedelta(hours=1), thread="t-1"))
    three.google.ai_keys[KEYS["ben"]] = "wrong"
    sync(three, tabs[BEN], calm=False)
    with recorded.unscoped("a backup is of everybody"):
        export_backup.export(three.place.client, tmp_path)
    folder, _ = saved(tmp_path)
    before = {t: three.place.rows(t) for t in three.place.tables()}
    name = support.database("after", "restored")
    monkeypatch.setenv("APPLTRACK_TEST_RESTORE", support._connect(name).info.dsn + " password=x")
    try:
        restore_backup.restore(folder, "APPLTRACK_TEST_RESTORE", apply=True, host_confirm=None)
        c = support._connect(name)
        for table in ("users", "applications", "emails", "review_items", "activity_log", "ai_usage", "sync_state"):
            got = [r[0] for r in c.execute(f"select to_jsonb(t) from public.{table} t")]
            want = [r for r in before[table] if not (table == "sync_state" and r["key"] == KEY_ROW)]
            assert sorted(json.dumps(r, sort_keys=True) for r in got) == sorted(json.dumps(r, sort_keys=True) for r in want), table
        c.close()
    finally:
        support.drop(name)


def test_an_answer_about_unread_mail_says_nothing_of_a_key(ai_world, logged):  # noqa: F811
    tab, k = newcomer(ai_world, ANA), KEYS["ana"]
    ai_world.deliver(ANA, unclear(ANA, 1, at=ai_world.clock.now - timedelta(days=2)))
    sync(ai_world, tab)
    save_key(ai_world, tab, k)
    out = answer(tab, unsure(tab)["m-1"], "reply")
    assert_no_secret(json.dumps(out) + "\n".join(logged), k)
