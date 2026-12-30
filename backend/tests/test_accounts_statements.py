"""Test 4 of the brief, and the store it relies on: no statement on a personal table without its person.

The rule itself is applied to every test of the suite by conftest.py. Here: that the recorder would notice, that the store of one person
cannot be used for another, and that nothing else reaches the database.
"""
import ast
import threading
from pathlib import Path

import pytest

import recorded
from accounts_support import ALEX, ANA, BEN, EVERYBODY, code, mail_id, three, w  # noqa: F401
from people_db import PeopleDB
from postgrest.exceptions import APIError

APP = Path(__file__).resolve().parents[1] / "app"
SCRIPTS = APP.parent / "scripts"

# ---- the recorder notices --------------------------------------------------------------------------------------------

ME = {"user_id": BEN.id}
UNSCOPED = {
    "read": ("select", "applications", {}), "read by code": ("select", "applications", {"filters": ["app_code"]}),
    "read for nobody": ("select", "emails", {"people_filtered": [""]}), "read of two people": ("select", "emails", {"people_filtered": [BEN.id, ANA.id]}),
    "read through a link": ("select", "review_items", {"people_filtered": [BEN.id], "columns": "id,emails(subject)"}),
    "change": ("update", "applications", {"rows": [{"notes": "x"}]}),
    "handing a row over": ("update", "applications", {"people_filtered": [BEN.id], "rows": [{"user_id": ANA.id}]}),
    "delete": ("delete", "sync_state", {}), "insert": ("insert", "emails", {"rows": [{"gmail_message_id": "m"}]}),
    "insert of null": ("insert", "emails", {"rows": [{"user_id": None}]}), "insert for two": ("insert", "emails", {"rows": [ME, {"user_id": ANA.id}]}),
    "one row without": ("insert", "emails", {"rows": [ME, {}]}), "nothing": ("insert", "emails", {"rows": []}),
    "meeting another's mail": ("upsert", "emails", {"rows": [ME], "on_conflict": "gmail_message_id"}),
    "a function": ("call", "anything", {"people_filtered": [BEN.id]}), "deleting nobody in particular": ("call", "delete_person", {}),
    "an unknown table": ("select", "profiles", {"people_filtered": [BEN.id]}),
}
SCOPED = {
    "read": ("select", "applications", {"people_filtered": [BEN.id]}), "twice the same": ("select", "applications", {"people_filtered": [BEN.id, BEN.id]}),
    "insert": ("insert", "emails", {"rows": [ME, ME]}), "state": ("upsert", "sync_state", {"rows": [ME]}),
    "mail": ("upsert", "emails", {"rows": [ME], "on_conflict": "user_id,gmail_message_id"}), "delete": ("delete", "emails", {"people_filtered": [BEN.id]}),
    "a table of no person": ("select", "users", {}), "deleting one person": ("call", "delete_person", {"people_filtered": [BEN.id]}),
}


@pytest.mark.parametrize("what", UNSCOPED)
def test_the_rule_refuses(what):
    op, table, kw = UNSCOPED[what]
    kw.pop("filters", None)
    assert recorded.problem_of(op, table, **kw)


@pytest.mark.parametrize("what", SCOPED)
def test_the_rule_accepts(what):
    op, table, kw = SCOPED[what]
    assert recorded.problem_of(op, table, **kw) is None


def test_the_recorder_sees_every_way_into_the_database(three):
    """Made on the bare client, as code that goes round the store would: each of these must show up as broken. Taken out again afterwards."""
    c = three.place.client
    ways = [lambda: c.table("applications").select("*").execute(), lambda: c.table("applications").select("*").eq("app_code", code(1)).execute(),
            lambda: c.table("sync_state").select("value").eq("key", "last_sync_at").limit(1).execute(),
            lambda: c.table("applications").update({"notes": "x"}).eq("app_code", "APP-999").execute(),
            lambda: c.table("review_items").delete().eq("id", 1).execute(),
            lambda: c.table("emails").insert({"gmail_message_id": "m-900", "gmail_thread_id": "t"}).execute(),
            lambda: c.table("sync_state").upsert({"key": "k", "value": {}}).execute(),
            lambda: c.table("emails").select("*", count="exact").limit(1).execute()]
    recorded.clear()
    for n, way in enumerate(ways, 1):
        try:
            way()
        except APIError:
            pass  # the database refuses some of them as well
        assert len(recorded.broken()) == n, f"way {n} was not noticed"
    recorded.on_purpose()


# ---- the store of one person -----------------------------------------------------------------------------------------


def store(world, person):
    from app.user_db import UserDB

    return UserDB(world.place.client, person.id)


def test_the_store_reads_changes_and_deletes_only_its_own(three):
    ben = store(three, BEN)
    assert ben.user_id == BEN.id
    with three.untouched(ALEX, ANA):
        for t in recorded.PERSONAL:
            got = ben.table(t).select("*").execute().data
            assert got and {r["user_id"] for r in got} == {BEN.id}, t
            assert ben.table(t).select("user_id", count="exact").limit(1).execute().count == len(got)
            # Asking for somebody else's as well narrows it to nothing, never widens it.
            assert ben.table(t).select("*").eq("user_id", ANA.id).execute().data == []
        assert ben.table("applications").update({"notes": "mine", "updated_by": "user"}).eq("app_code", code(1)).execute().data[0]["user_id"] == BEN.id
        assert ben.table("applications").update({"notes": "mine", "updated_by": "user"}).eq("app_code", code(6)).execute().data == []
        assert ben.table("emails").update({"summary": "mine"}).in_("gmail_message_id", [mail_id(n) for n in range(1, 10)]).execute()
        assert ben.table("review_items").delete().eq("id", ANA.base + 1).execute().data == []
        assert len(ben.table("review_items").delete().eq("id", BEN.base + 1).execute().data) == 1
        assert ben.table("sync_state").delete().eq("key", "away_digest").execute().data
        ben.table("applications").update({"notes": "all of mine", "updated_by": "user"}).neq("app_code", "x").execute()
    recorded.on_purpose()  # "somebody else's as well" is a statement that names two people


def test_what_the_store_writes_is_always_its_own(three):
    ben = store(three, BEN)
    with three.untouched(ALEX, ANA):
        made = ben.table("applications").insert({"company": "Wonka", "role": "Taster", "updated_by": "user"}).execute().data[0]
        assert (made["app_code"], made["user_id"]) == (code(4), BEN.id)
        ben.table("emails").insert([{"gmail_message_id": f"new-{n}", "gmail_thread_id": "t-1"} for n in range(2)]).execute()
        ben.table("sync_state").upsert({"key": "last_sync_at", "value": {"at": "now"}}).execute()
        ben.table("sync_state").upsert([{"key": "last_sync_at", "value": {"at": "later"}}, {"key": "new", "value": {}}]).execute()
        ben.table("emails").upsert({"gmail_message_id": mail_id(1), "gmail_thread_id": "t-1", "subject": "again"}, on_conflict="gmail_message_id").execute()
        ben.table("emails").upsert({"gmail_message_id": mail_id(2), "gmail_thread_id": "t-1", "subject": "again"}, on_conflict="gmail_message_id",
                                   ignore_duplicates=True).execute()
        ben.table("ai_usage").insert({"model": "m", "success": True}).execute()
        ben.table("review_items").insert({"type": "conflict"}).execute()
    assert three.state(BEN, "last_sync_at") == {"at": "later"} and three.state(BEN, "new") == {}
    subjects = {r["gmail_message_id"]: r["subject"] for r in three.place.rows("emails", user_id=BEN.id)}
    assert subjects[mail_id(1)] == "again" and subjects[mail_id(2)] != "again" and "new-1" in subjects


def test_the_store_does_not_change_the_rows_it_is_given(three):
    row, rows = {"key": "k", "value": {}}, [{"model": "m", "success": True}]
    store(three, BEN).table("sync_state").upsert(row).execute()
    store(three, BEN).table("ai_usage").insert(rows).execute()
    assert row == {"key": "k", "value": {}} and rows == [{"model": "m", "success": True}]


MISUSES = {
    "a row that names its person": lambda t: t("emails").insert({"gmail_message_id": "a", "gmail_thread_id": "b", "user_id": ANA.id}).execute(),
    "even his own": lambda t: t("emails").insert({"gmail_message_id": "a", "gmail_thread_id": "b", "user_id": BEN.id}).execute(),
    "one row of several": lambda t: t("emails").insert([{"gmail_message_id": "a", "gmail_thread_id": "b"},
                                                         {"gmail_message_id": "c", "gmail_thread_id": "b", "user_id": ANA.id}]).execute(),
    "an upsert that names one": lambda t: t("sync_state").upsert({"key": "k", "value": {}, "user_id": ANA.id}).execute(),
    "a change that hands over": lambda t: t("applications").update({"user_id": ANA.id}).eq("app_code", code(1)).execute(),
    "a select that reads another table": lambda t: t("review_items").select("id,emails(subject)").execute(),
    "with a name for it": lambda t: t("review_items").select("*, mail:emails!inner(*)").execute(),
    **{f"the table {name}": (lambda name: lambda t: t(name).select("*").execute())(name)
       for name in ("users", "sessions", "sign_ins", "app_code_counters", "pg_class", "nothing", "public.emails", "emails?select=*", "../users", "rpc/email_key", "")},
}


@pytest.mark.parametrize("what", MISUSES)
def test_the_store_refuses(three, what):
    before = three.everything()
    recorded.clear()
    with pytest.raises(Exception) as e:
        MISUSES[what](store(three, BEN).table)
    assert not isinstance(e.value, (APIError, AssertionError)), "the store itself must refuse, before anything is sent"
    assert not recorded.statements and three.everything() == before


def test_the_store_cannot_be_made_for_nobody_or_moved_to_another(three):
    from app.user_db import UserDB

    for nobody in (None, ""):
        with pytest.raises(Exception):
            UserDB(three.place.client, nobody).table("applications").select("*").execute()
    assert not recorded.statements
    ben = store(three, BEN)
    with pytest.raises(Exception):
        ben.user_id = ANA.id
    assert ben.user_id == BEN.id
    open_doors = [n for n in dir(ben) if not n.startswith("_") and getattr(ben, n) is three.place.client]
    assert not open_doors, f"the bare client can be had from the store: {open_doors}"


def test_an_or_filter_stays_inside_the_store(three):
    """`or` is one filter beside the others, so it cannot open what the person's own filter closes."""
    if isinstance(three.place.client, PeopleDB):
        pytest.skip("the in-memory builder has no `or`")
    got = store(three, BEN).table("applications").select("*").or_(f"app_code.eq.{code(1)},user_id.eq.{ANA.id}").execute().data
    assert {r["user_id"] for r in got} == {BEN.id}


def test_many_threads_with_many_stores_never_mix(three):
    """One client underneath, shared by all requests and syncs: nothing of one statement may leak into the next."""
    wrong, start = [], threading.Barrier(12)

    def work(p):
        mine = store(three, p)
        start.wait()
        for n in range(25):
            got = mine.table("applications").select("user_id,notes").execute().data
            mine.table("sync_state").upsert({"key": f"k{n % 3}", "value": {"of": p.key}}).execute()
            if not got or {r["user_id"] for r in got} != {p.id}:
                wrong.append((p.key, got))

    threads = [threading.Thread(target=work, args=(p,)) for p in EVERYBODY * 4]
    [t.start() for t in threads], [t.join(60) for t in threads]
    assert not wrong
    for p in EVERYBODY:
        assert all(three.state(p, f"k{n}") == {"of": p.key} for n in range(3))


# ---- nothing else reaches the database -------------------------------------------------------------------------------

BARE = {"system_client", "_real_client"}
MAY_USE = {"app/db.py", "app/auth_sessions.py", "app/people.py", "app/main.py"}  # and scripts/
MAKERS = {"create_client", "SyncPostgrestClient", "AsyncPostgrestClient", "acreate_client", "UserDB"}


def sources(folder):
    return {p.relative_to(APP.parent).as_posix(): ast.parse(p.read_text(encoding="utf-8")) for p in sorted(folder.rglob("*.py"))}


def names_in(tree):
    """(name, function it stands in) of every name, attribute, import and whole-string mention."""
    def walk(node, inside):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inside = [*inside, node.name]
        if isinstance(node, ast.Name):
            yield node.id, inside
        elif isinstance(node, ast.Attribute):
            yield node.attr, inside
        elif isinstance(node, ast.alias):
            yield from ((part, inside) for part in (node.name.split(".")[-1], node.asname) if part)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value, inside
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, inside
        for child in ast.iter_child_nodes(node):
            yield from walk(child, inside)
    return list(walk(tree, []))


def test_the_client_without_a_person_is_used_only_where_the_contract_says():
    app = sources(APP)
    assert len(app) > 40
    used = {f for f, tree in app.items() if BARE & {n for n, _ in names_in(tree)}}
    assert used <= MAY_USE, f"system_client in {sorted(used - MAY_USE)}"
    ready = {tuple(inside) for n, inside in names_in(app["app/main.py"]) if n in BARE}
    assert all("_database_answers" in inside for inside in ready), f"main.py may use it for the readiness check only: {ready}"
    old = {f for f, tree in {**app, **sources(SCRIPTS)}.items() if "get_client" in {n for n, _ in names_in(tree)}}
    assert not old, f"get_client() is gone: {sorted(old)}"


def test_only_db_py_makes_clients_and_stores():
    makers = {f: found for f, tree in sources(APP).items() if (found := MAKERS & {n for n, _ in names_in(tree)})}
    assert set(makers) <= {"app/db.py", "app/user_db.py"}, makers


def test_the_app_names_no_bare_table_and_no_other_way_in():
    """No psycopg, no hand-made request to the database's address, and only people.py and auth_sessions.py name the system tables. The one function
    of the database that is called, by people.py, deletes one person."""
    for f, tree in sources(APP).items():
        names = {n for n, _ in names_in(tree)}
        assert not names & {"psycopg", "supabase_url"} or f in ("app/db.py", "app/config.py"), f
        assert "rpc" not in names or f in ("app/people.py", "app/db.py"), f
        if f not in ("app/people.py", "app/auth_sessions.py", "app/main.py", "app/user_db.py", "app/db.py") and not f.startswith("app/demo/"):
            assert not names & {"users", "sessions", "sign_ins", "app_code_counters"} - _HARMLESS.get(f, set()), (f, names & set(recorded.SYSTEM))


_HARMLESS = {"app/gmail.py": {"users"}, "app/routers/sync.py": {"users"}}  # Gmail's own `service.users()`


def test_no_module_keeps_anything_of_a_person_outside_a_dictionary_by_person():
    """A module-level cache is shared by everybody. Every `lru_cache` of the app is listed here with why it holds nobody's data."""
    harmless = {"app/config.py", "app/db.py", "app/prompting.py", "app/people.py", "app/zone.py"}
    # made anew inside each call and gone with it, so no other request ever sees it; anywhere else in the file is refused
    in_one_call = {"app/followups.py": "mail_facts"}
    app = sources(APP)
    cached = {f for f, tree in app.items() if {"lru_cache", "cache"} & {n for n, _ in names_in(tree)}}
    assert cached <= harmless | set(in_one_call), f"new caches in {sorted(cached - harmless - set(in_one_call))}: whose data do they hold?"
    for f, function in in_one_call.items():
        body = next(n for n in app[f].body if isinstance(n, ast.FunctionDef) and n.name == function)
        uses = {id(n) for n in ast.walk(app[f]) if isinstance(n, (ast.Name, ast.Attribute)) and getattr(n, "id", getattr(n, "attr", "")) in ("cache", "lru_cache")}
        inside = {id(n) for statement in body.body for n in ast.walk(statement)}  # its body: a decorator would live as long as the app
        assert uses and uses <= inside, f"{f}: a cache outside {function}()"
        assert not any(isinstance(n, (ast.Global, ast.Nonlocal)) for n in ast.walk(body)), f"{f}: {function}() keeps something"
