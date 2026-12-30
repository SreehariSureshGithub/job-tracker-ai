"""The two database steps of the accounts and their ways back, on a real Postgres (step 3: test_joining_migrations.py). Written from the contract (section 1), not from the SQL.

Each test copies the database as it is live today (or with one or both steps run) and drops the copy again. Skipped without
APPLTRACK_TEST_PG and APPLTRACK_TEST_POSTGREST, see accounts_support.py.
"""
import copy
import re
import threading
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from postgrest.exceptions import APIError
from psycopg import sql
from psycopg.types.json import Jsonb

import accounts_support as support
import recorded
from accounts_support import ALEX, ANA, BEN, account, belongings, code, database, drop, mail_id, needs_postgres, put, script
from people_db import email_key

pytestmark = needs_postgres

NOW = datetime(2026, 12, 29, 8, 0, tzinfo=timezone.utc)
OLD = ("applications", "activity_log", "emails", "sync_state", "ai_usage", "review_items")
KEYS = {"applications": "app_code", "emails": "gmail_message_id", "sync_state": "key", "activity_log": "id", "ai_usage": "id", "review_items": "id"}
STEP_1, STEP_2, BACK_2, BACK_1 = "accounts_step_1.sql", "accounts_step_2.sql", "accounts_step_2_back.sql", "accounts_step_1_back.sql"
STEP_3, BACK_3 = "_joining.sql", "joining_back.sql"
OWNER_ONLY_KEYS = {"auth_sessions", "oauth_pending"}  # sync_state rows that belong to no user: step 2 takes them away


# ---- databases -------------------------------------------------------------------------------------------------------


def sessions(*ages):
    """The live row `auth_sessions`: {hash: record}, one per age in days."""
    return {f"{n:064x}": {"email": ALEX.email, "name": f"Alex Morgan {n}", "picture": f"https://pictures.example/{n}.png",
                          "created": (NOW - timedelta(days=age)).isoformat(), "seen": (NOW - timedelta(days=age, hours=-1)).isoformat()} for n, age in enumerate(ages, 1)}


class Db:
    """One throwaway database, and what is asked about it."""

    def __init__(self, stage="before"):
        self.name = database(stage, "m")
        self.c = support._connect(self.name)

    def close(self):
        self.c.close()
        drop(self.name)

    def fill(self):
        """One person's data as the live database holds it today, with two devices signed in."""
        rows = belongings(ALEX, NOW, rooted=False)
        for t in rows.values():
            for r in t:
                del r["user_id"]
        rows["sync_state"] += [{"key": "auth_sessions", "value": {"v": 1, "sessions": sessions(1, 5)}, "updated_at": NOW.isoformat()},
                               {"key": "oauth_pending", "value": {"items": {}}, "updated_at": NOW.isoformat()},
                               {"key": "gmail_refresh_token", "value": {"v": 2, "ciphertext": "sealed"}, "updated_at": NOW.isoformat()}]
        put(self.c, rows)
        self.c.execute("select setval('public.app_code_seq', 12)")  # codes 9 to 12 were handed out and deleted
        return self

    def run(self, name, owner=ALEX.email):
        """One step, as it is run for real: over its own connection, the owner's address given at run time."""
        with support._connect(self.name) as c:
            if owner is not None:
                c.execute("select set_config('appltrack.owner_email', %s, false)", (owner,))
            c.execute(script(name))
        return self

    def refuses(self, name, owner=ALEX.email):
        """The step raises and leaves everything as it was. Returns the message."""
        before = self.everything(), self.schema()
        with pytest.raises(psycopg.Error) as e:
            self.run(name, owner)
        assert (self.everything(), self.schema()) == before, "a refused step changed something"
        return str(e.value)

    def one(self, query, *params):
        return self.c.execute(query, params or None).fetchone()[0]

    def all(self, query, *params):
        return self.c.execute(query, params or None).fetchall()

    def tables(self):
        return [r[0] for r in self.all("select relname::text from pg_class where relnamespace = 'public'::regnamespace and relkind in ('r', 'p') order by 1")]

    def rows(self, table):
        return [r[0] for r in self.all(sql.SQL("select to_jsonb(t) from public.{} t order by to_jsonb(t)::text").format(sql.Identifier(table)))]

    def everything(self):
        return {t: self.rows(t) for t in self.tables()}

    def contents(self):
        """The six tables as they were before there were users: without the column, and without what holds no user's data."""
        out = {}
        for t in OLD:
            rows = [{k: v for k, v in r.items() if k != "user_id"} for r in self.rows(t)]
            out[t] = sorted((r for r in rows if t != "sync_state" or r["key"] not in OWNER_ONLY_KEYS), key=lambda r: str(r[KEYS[t]]))
        return out

    def next_code(self, **more):
        return self.insert("applications", company="Wonka", role="Taster", **more)["app_code"]

    def insert(self, table, **row):
        cols = sql.SQL(", ").join(map(sql.Identifier, row))
        values = [Jsonb(v) if isinstance(v, dict) else v for v in row.values()]
        q = sql.SQL("insert into public.{0} ({1}) values ({2}) returning to_jsonb({0}.*)").format(sql.Identifier(table), cols, sql.SQL(", ").join(sql.Placeholder() * len(row)))
        return self.c.execute(q, values).fetchone()[0]

    def join(self, *people, data=True):
        for p in people:
            there = {r[0] for r in self.all("select attname::text from pg_attribute where attrelid = 'public.users'::regclass and attnum > 0")}
            row = {k: v for k, v in account(p, NOW).items() if k in there}  # step 3 adds a column
            put(self.c, {"users": [row], **(belongings(p, NOW) if data else {})})
        return self

    def schema(self):
        """Everything about the schema that a person could tell apart, as text, from the catalogue."""
        def lines(q):
            return sorted(" ".join(str(r[0]).split()) for r in self.all(q))
        ns = "'public'::regnamespace"
        return {
            "columns": lines(f"""select c.relname || ' ' || a.attname || ' ' || format_type(a.atttypid, a.atttypmod) || ' ' || a.attnotnull || ' ' || a.attidentity::text || a.attgenerated::text
                || ' ' || coalesce(pg_get_expr(d.adbin, d.adrelid), '-') from pg_attribute a join pg_class c on c.oid = a.attrelid
                left join pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum where c.relnamespace = {ns} and c.relkind = 'r' and a.attnum > 0 and not a.attisdropped"""),
            "constraints": lines(f"select conrelid::regclass || ' ' || conname || ' ' || pg_get_constraintdef(oid) from pg_constraint where connamespace = {ns}"),
            "indexes": lines("select indexdef from pg_indexes where schemaname = 'public'"),
            "triggers": lines("select pg_get_triggerdef(oid) || tgenabled::text from pg_trigger where not tgisinternal"),
            "functions": lines(f"select pg_get_functiondef(oid) || coalesce(proacl::text, '') from pg_proc where pronamespace = {ns}"),
            "sequences": lines("select sequencename || start_value || increment_by || max_value from pg_sequences where schemaname = 'public'"),
            "tables": lines(f"select relname || relrowsecurity || relforcerowsecurity || coalesce((select string_agg(x::text, ',' order by x::text) from unnest(relacl) x), '') "
                            f"from pg_class where relnamespace = {ns} and relkind in ('r', 'S', 'v')"),
            "policies": lines("select policyname || tablename from pg_policies"),
        }


@pytest.fixture
def make():
    made = []

    def new(*steps, filled=True, stage="before"):
        db = Db(stage)
        made.append(db)
        if filled and stage == "before":
            db.fill()
        for s in steps:
            db.run(s)
        return db
    yield new
    for db in made:
        db.close()


@pytest.fixture
def after(make):
    """Every step run on the owner's data, with Ana and Ben in it too."""
    return make(STEP_1, STEP_2, STEP_3).join(ANA, BEN)


# ---- step 1 ----------------------------------------------------------------------------------------------------------


def test_step_1_gives_every_row_to_the_owner_and_changes_nothing_else(make):
    db = make()
    before = db.contents()
    db.run(STEP_1)
    assert db.contents() == before
    owner, = db.rows("users")
    assert {k: owner[k] for k in ("email", "role", "status", "time_zone", "google_id")} == {
        "email": ALEX.email, "role": "owner", "status": "active", "time_zone": "Asia/Dubai", "google_id": None}
    assert (owner["name"], owner["picture"]) == ("Alex Morgan 1", "https://pictures.example/1.png"), "from the newest session"
    for t in OLD:
        rows = db.rows(t)
        assert rows and {r["user_id"] for r in rows} == {owner["id"]}, t


def test_step_1_keeps_the_owner_signed_in(make):
    db = make(STEP_1)
    owner = db.one("select id::text from users")
    want = {h: (datetime.fromisoformat(r["created"]), datetime.fromisoformat(r["seen"])) for h, r in sessions(1, 5).items()}

    def there():
        return {h: (c, s) for h, u, c, s in db.all("select id_hash, user_id::text, created_at, seen_at from sessions") if u == owner}
    assert there() == want
    # Until the new backend is out, today's one goes on writing its own row: signing in, using, signing out.
    for ages in ((0, 1, 5), (0, 5), ()):
        now = sessions(*ages)
        db.c.execute("update sync_state set value = %s where key = 'auth_sessions'", (Jsonb({"v": 1, "sessions": now}),))
        assert set(there()) == set(now), ages


def test_step_1_continues_the_codes_where_the_sequence_stands(make):
    """Not at the highest code there is: 9 to 12 were given out once and must not come back."""
    db = make(STEP_1)
    assert [db.next_code(), db.next_code()] == [code(13), code(14)]


def test_step_1_on_a_sequence_that_was_never_used_or_set_by_hand(make):
    unused = make(filled=False)
    unused.c.execute("insert into sync_state (key, value) values ('k', '{}')")
    unused.run(STEP_1)
    assert unused.next_code() == code(1)
    by_hand = make(filled=False)
    by_hand.c.execute("insert into sync_state (key, value) values ('k', '{}'); select setval('public.app_code_seq', 40, false)")
    by_hand.run(STEP_1)
    assert by_hand.next_code() == code(40)


def test_step_1_needs_to_know_the_owner_when_there_is_data(make):
    for owner in (None, "", "   ", "not an address", "\u00e4lex@mail.example"):
        db = make()
        assert "owner" in db.refuses(STEP_1, owner).lower() or owner in ("not an address", "\u00e4lex@mail.example")


def test_step_1_on_an_empty_database_makes_no_owner_and_no_default(make):
    db = make(filled=False)
    db.run(STEP_1, owner=None)
    assert db.rows("users") == []
    with pytest.raises(psycopg.errors.NotNullViolation):
        db.next_code()
    db.run(STEP_2, owner=None)
    db.join(ALEX, data=False)
    assert db.next_code(user_id=ALEX.id) == code(1)


def test_todays_backend_keeps_working_after_step_1(make):
    """The statements it makes, through a real PostgREST, unchanged: none of them names a user."""
    db = make(STEP_1)
    rest = support.Rest(db.name)
    try:
        with recorded.unscoped("the backend before there were users"):
            c = rest.client()
            made = c.table("applications").insert({"company": "Wonka", "role": "Taster", "updated_by": "user"}).execute().data[0]
            assert made["app_code"] == code(13)
            got = c.table("applications").update({"notes": "x", "updated_by": "user"}).eq("app_code", code(13)).eq("updated_at", made["updated_at"]).execute().data
            assert got[0]["notes"] == "x"
            row = {"gmail_message_id": "m-new", "gmail_thread_id": "t", "app_code": code(13), "subject": "one"}
            for subject in ("one", "two"):
                c.table("emails").upsert({**row, "subject": subject}, on_conflict="gmail_message_id", ignore_duplicates=True).execute()
            assert c.table("emails").select("subject").eq("gmail_message_id", "m-new").execute().data == [{"subject": "one"}]
            c.table("emails").upsert({**row, "subject": "three"}, on_conflict="gmail_message_id").execute()
            assert c.table("emails").select("subject", count="exact").eq("gmail_message_id", "m-new").execute().data == [{"subject": "three"}]
            c.table("sync_state").upsert({"key": "last_sync_at", "value": {"at": "a"}, "updated_at": NOW.isoformat()}).execute()
            c.table("sync_state").upsert([{"key": k, "value": {"at": "b"}, "updated_at": NOW.isoformat()} for k in ("last_sync_at", "brand_new")]).execute()
            assert len(c.table("sync_state").select("key").in_("key", ["last_sync_at", "brand_new"]).execute().data) == 2
            item = {"type": "conflict", "app_code": code(13), "gmail_message_id": "m-new", "payload": {}, "reason": "r"}
            made_item = c.table("review_items").insert(item).execute().data[0]
            with pytest.raises(APIError) as e:
                c.table("review_items").insert(item).execute()
            assert e.value.code == "23505"
            c.table("review_items").update({"status": "dismissed", "resolved_at": NOW.isoformat()}).eq("id", made_item["id"]).execute()
            c.table("ai_usage").insert({"model": "m", "success": True}).execute()
            assert [r["action"] for r in c.table("activity_log").select("action").eq("app_code", code(13)).order("id").execute().data] == ["created", "updated"]
    finally:
        rest.stop()
    owner = db.one("select id from users")
    for t in OLD:
        assert db.one(f"select count(*) from {t} where user_id is distinct from %s", owner) == 0, t


def test_nobody_else_can_be_added_between_the_steps(make):
    """Until step 2 a write without a user falls to the owner, so there must be nobody else."""
    db = make(STEP_1)
    with pytest.raises(psycopg.errors.CheckViolation):
        db.join(ANA, data=False)
    db.run(STEP_2)
    db.join(ANA, data=False)


# ---- step 2 ----------------------------------------------------------------------------------------------------------


def test_step_2_changes_no_row_and_a_write_without_a_user_fails(make):
    db = make(STEP_1)
    before = db.contents()
    db.run(STEP_2)
    assert db.contents() == before
    assert not {r["key"] for r in db.rows("sync_state")} & OWNER_ONLY_KEYS
    assert len(db.rows("sessions")) == 2, "the owner stays signed in"
    for table, row in {"applications": {"company": "a", "role": "b"}, "emails": {"gmail_message_id": "x", "gmail_thread_id": "y"}, "sync_state": {"key": "k", "value": {}},
                       "activity_log": {"actor": "app", "action": "created"}, "ai_usage": {"model": "m", "success": True}, "review_items": {"type": "conflict"}}.items():
        with pytest.raises(psycopg.errors.NotNullViolation) as e:
            db.insert(table, **row)
        assert "user_id" in str(e.value), table


def test_step_2_does_not_run_before_step_1(make):
    make().refuses(STEP_2)


@pytest.mark.parametrize("steps", [(STEP_1,), (STEP_1, STEP_2), (STEP_1, STEP_2, STEP_3)], ids=["step 1", "step 2", "step 3"])
def test_a_step_run_twice_changes_nothing_more(make, steps):
    db = make(*steps)
    before = db.everything(), db.schema()
    try:
        db.run(steps[-1])
    except psycopg.Error:
        pass
    assert (db.everything(), db.schema()) == before


# ---- the ways back ---------------------------------------------------------------------------------------------------


def test_there_and_back_again(make):
    """The old schema exactly, the contents exactly, and the devices still signed in."""
    db = make()
    contents, schema = db.contents(), db.schema()
    db.run(STEP_1)
    contents_1, schema_1, users = db.contents(), db.schema(), db.rows("users")
    db.run(STEP_2).run(BACK_2)
    assert db.contents() == contents_1 == contents and db.rows("users") == users
    assert db.schema() == schema_1
    db.run(BACK_1)
    assert db.contents() == contents
    now = db.schema()
    for part in schema:
        assert now[part] == schema[part], part
    assert db.tables() == sorted(OLD)
    assert db.next_code() == code(13)
    held = db.one("select value from sync_state where key = 'auth_sessions'")["sessions"]
    want = sessions(1, 5)
    assert set(held) == set(want)
    for h, r in held.items():
        assert r["email"] == ALEX.email and {datetime.fromisoformat(r[k]) == datetime.fromisoformat(want[h][k]) for k in ("created", "seen")} == {True}


def test_what_was_added_in_between_survives_the_way_back(make):
    db = make(STEP_1, STEP_2)
    owner = db.one("select id from users")
    assert db.next_code(user_id=owner) == code(13)
    db.insert("emails", user_id=owner, gmail_message_id="m-later", gmail_thread_id="t", app_code=code(13))
    db.insert("sessions", user_id=owner, id_hash="f" * 64, created_at=NOW, seen_at=NOW)
    added = db.contents()
    db.run(BACK_2)
    assert db.next_code() == code(14), "the default owner is back"
    db.run(BACK_1)
    assert db.next_code() == code(15), "the old sequence goes on where the counter stood"
    now = db.contents()
    assert {r["app_code"] for r in now["applications"]} == {r["app_code"] for r in added["applications"]} | {code(14), code(15)}
    assert now["emails"] == added["emails"]
    assert "f" * 64 in db.one("select value from sync_state where key = 'auth_sessions'")["sessions"]


def test_forward_again_after_going_back(make):
    db = make(STEP_1, STEP_2, BACK_2, BACK_1)
    before = db.contents()
    db.run(STEP_1).run(STEP_2)
    assert db.contents() == before and len(db.rows("sessions")) == 2


def test_the_ways_back_refuse_as_soon_as_somebody_else_is_there(make):
    db = make(STEP_1, STEP_2).join(BEN, data=False)
    db.refuses(BACK_2)
    db.refuses(BACK_1)
    db.c.execute("update users set status = 'blocked' where id = %s", (BEN.id,))
    db.refuses(BACK_2)
    db.c.execute("delete from users where id = %s", (BEN.id,))
    db.run(BACK_2).run(BACK_1)


def test_the_first_step_is_not_taken_back_before_the_second(make):
    db = make(STEP_1, STEP_2)
    db.refuses(BACK_1)


def test_every_step_is_careful_with_a_database_in_use():
    for name in (STEP_1, STEP_2, STEP_3, BACK_3, BACK_2, BACK_1):
        text = script(name).lower()
        assert "lock_timeout" in text, name
        assert re.search(r"notify\s+pgrst\s*,\s*'reload schema'", text), name


def test_a_locked_table_is_given_up_on_and_nothing_is_half_done(make):
    """A step waits for a table only a moment: behind a waiting step every request of the live app would wait too."""
    db = make()
    with support._connect(db.name) as holder, holder.transaction():
        holder.execute("select * from review_items for update")
        out = []
        t = threading.Thread(target=lambda: out.append(db.refuses(STEP_1)))
        t.start()
        t.join(60)
        assert not t.is_alive(), "it waits for ever"
        assert "lock timeout" in out[0]


def test_the_steps_need_no_more_rights_than_the_project_has(make):
    """On the live project `postgres` is not a superuser: it owns the tables and passes row security, no more."""
    db = make()
    role = "tst_project_admin"
    with support._connect() as c:
        if not c.execute("select 1 from pg_roles where rolname = %s", (role,)).fetchone():
            c.execute(f"create role {role} nosuperuser createrole bypassrls")
    db.c.execute(f"alter database {db.name} owner to {role}")
    for kind, name in db.all("select case relkind when 'S' then 'sequence' else 'table' end, relname from pg_class where relnamespace = 'public'::regnamespace "
                             "and (relkind = 'r' or relname = 'app_code_seq')"):
        db.c.execute(f"alter {kind} public.{name} owner to {role}")
    for name, in db.all("select oid::regprocedure::text from pg_proc where pronamespace = 'public'::regnamespace"):
        db.c.execute(f"alter function {name} owner to {role}")
    db.c.execute(f"grant all on schema public to {role}")
    before = db.contents()
    for step in (STEP_1, STEP_2, STEP_3, BACK_3, BACK_2, BACK_1):
        with support._connect(db.name) as c:
            c.execute(f"set role {role}")
            c.execute("select set_config('appltrack.owner_email', %s, false)", (ALEX.email,))
            c.execute(script(step))
        assert db.contents() == before, step


# ---- the people table ------------------------------------------------------------------------------------------------

LONG = "an.invented.person.nobody.could.ever.register"  # longer than Google allows: nobody's address
ADDRESSES = ["Someone.Else@Mail.Example", "some.one+jobs@mail.example", f"{LONG}@gmail.com", f"{LONG.upper()}@GMAIL.COM", f"{LONG.replace('.', '')}+a+b@googlemail.com",
             f"{LONG}+x@Gmail.com", "a.b+c@gmail.com.example", "x@sub.gmail.com", '"odd+name"@mail.example']


def test_the_key_of_an_address(make):
    db = make(STEP_1, STEP_2)
    for a in ADDRESSES:
        assert db.one("select public.email_key(%s)", a) == email_key(a), a
    assert len({email_key(a) for a in ADDRESSES[2:6]}) == 1
    volatility, config = db.all("select provolatile::text, proconfig from pg_proc where oid = 'public.email_key(text)'::regprocedure")[0]
    assert volatility == "i" and any(c.startswith("search_path=") for c in config or [])


def test_one_row_per_person_however_the_address_is_written(make):
    db = make(STEP_1, STEP_2)
    db.insert("users", email=f"{LONG}@gmail.com")
    for again in (f"{LONG.replace('.', '')}@gmail.com", f"{LONG.title()}+work@googlemail.com"):
        with pytest.raises(psycopg.errors.UniqueViolation):
            db.insert("users", email=again)
    with pytest.raises(psycopg.errors.UniqueViolation):
        db.insert("users", email=ALEX.email.upper())
    made = db.insert("users", email="Dots.Matter@mail.example")
    assert (made["role"], made["status"], made["time_zone"], made["google_id"]) == ("member", "invited", "Asia/Dubai", None)
    db.insert("users", email="dotsmatter@mail.example")


@pytest.mark.parametrize("row", [
    {"role": "owner"}, {"role": "admin"}, {"status": "deleted"}, {"email": "gr\u00fcn@mail.example"}, {"email": "\u0430lex@mail.example"}, {"email": None}, {"email": ""},
    {"time_zone": None}, {"email_key": "x@y.example"}, {"google_id": "taken"}], ids=str)
def test_rows_the_people_table_refuses(make, row):
    db = make(STEP_1, STEP_2)
    db.insert("users", email="first@mail.example", google_id="taken")
    with pytest.raises(psycopg.Error):
        db.insert("users", **{"email": "new@mail.example", "status": "active", **row})


def test_the_owner_is_always_active(make):
    db = make(STEP_1, STEP_2)
    for status in ("blocked", "invited"):
        with pytest.raises(psycopg.errors.CheckViolation):
            db.c.execute("update users set status = %s where role = 'owner'", (status,))


# ---- numbers ---------------------------------------------------------------------------------------------------------


def test_everybody_counts_from_one(make):
    db = make(STEP_1, STEP_2).join(ANA, BEN, data=False)
    owner = db.one("select id from users where role = 'owner'")
    assert [db.next_code(user_id=u) for u in (ANA.id, BEN.id, ANA.id, owner, BEN.id, ANA.id)] == [code(1), code(1), code(2), code(13), code(2), code(3)]


def test_a_code_given_by_hand_moves_the_count_up_and_never_down(make):
    db = make(STEP_1, STEP_2).join(ANA, data=False)
    assert db.next_code(user_id=ANA.id, app_code=code(20)) == code(20)
    assert db.next_code(user_id=ANA.id, app_code=code(7)) == code(7)
    assert db.next_code(user_id=ANA.id) == code(21)
    assert db.next_code(user_id=ANA.id, app_code="APP-999") == "APP-999"
    assert db.next_code(user_id=ANA.id) == "APP-1000"
    db.c.execute("delete from applications where user_id = %s", (ANA.id,))
    assert db.next_code(user_id=ANA.id) == "APP-1001", "a deleted code is not given out again"


def test_a_write_that_fails_takes_no_number(make):
    db = make(STEP_1, STEP_2).join(ANA, data=False)
    db.next_code(user_id=ANA.id)
    with pytest.raises(psycopg.errors.CheckViolation):
        db.next_code(user_id=ANA.id, platform="Nowhere")
    assert db.next_code(user_id=ANA.id) == code(2)


def test_many_at_once_get_different_numbers_without_a_gap(make):
    """Ten connections, three people, everybody's first code included: no error, no number twice, none left out."""
    db = make(STEP_1, STEP_2).join(ANA, BEN, data=False)
    owner, wrong, got, start = str(db.one("select id from users where role = 'owner'")), [], [], threading.Barrier(12)

    def work(user):
        with support._connect(db.name) as c:
            start.wait()
            for _ in range(10):
                try:
                    got.append((user, c.execute("insert into applications (user_id, company, role) values (%s, 'a', 'b') returning app_code", (user,)).fetchone()[0]))
                except psycopg.Error as e:
                    wrong.append(repr(e))

    threads = [threading.Thread(target=work, args=(u,)) for u in (owner, ANA.id, BEN.id) * 4]
    [t.start() for t in threads], [t.join(60) for t in threads]
    assert not wrong
    for user, first in ((owner, 13), (ANA.id, 1), (BEN.id, 1)):
        assert sorted(c for u, c in got if u == user) == [code(n) for n in range(first, first + 40)]


# ---- rows of two people never meet -----------------------------------------------------------------------------------

HERS = code(6)  # Ana has it, Ben does not
HER_MAIL = mail_id(7)

CROSSINGS = {
    "his mail on her application": ("emails", {"gmail_message_id": "x", "gmail_thread_id": "t", "app_code": HERS}),
    "his question about her application": ("review_items", {"type": "conflict", "app_code": HERS}),
    "his question about her mail": ("review_items", {"type": "conflict", "gmail_message_id": HER_MAIL}),
    "his log on her application": ("activity_log", {"app_code": HERS, "actor": "app", "action": "created"}),
}


@pytest.mark.parametrize("what", CROSSINGS)
def test_the_database_refuses_a_link_to_another_persons_row(after, what):
    table, row = CROSSINGS[what]
    after.insert(table, user_id=ANA.id, **row)  # it is a good row for her
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        after.insert(table, user_id=BEN.id, **row)
    column = "gmail_message_id" if row.get("gmail_message_id") == HER_MAIL else "app_code"
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        after.c.execute(sql.SQL("update {} set {} = %s where user_id = %s").format(sql.Identifier(table), sql.Identifier(column)), (row[column], BEN.id))


@pytest.mark.parametrize("table", recorded.PERSONAL)
def test_a_row_never_changes_hands(after, table):
    with pytest.raises(psycopg.Error):
        after.c.execute(f"update {table} set user_id = %s where user_id = %s", (ANA.id, BEN.id))
    assert after.one(f"select count(*) from {table} where user_id = %s", BEN.id) > 0


def test_the_same_ids_live_side_by_side(after):
    owner = after.one("select id::text from users where role = 'owner'")
    for t, key in (("applications", "app_code"), ("emails", "gmail_message_id"), ("sync_state", "key")):
        got = after.all(f"select {key}, count(distinct user_id) from {t} group by 1")
        assert max(n for _, n in got) == 3, t
    for p in (owner, ANA.id, BEN.id):  # an open question of the same kind about the same mail: once each
        after.insert("emails", user_id=p, gmail_message_id="m-same", gmail_thread_id="t")
        after.insert("review_items", user_id=p, type="conflict", gmail_message_id="m-same")
        with pytest.raises(psycopg.errors.UniqueViolation):
            after.insert("review_items", user_id=p, type="conflict", gmail_message_id="m-same")


def test_deleting_an_application_clears_the_code_of_that_person_only(after):
    def of(p, t):
        return [r for r in after.rows(t) if r["user_id"] == p.id]
    hers = {t: of(ANA, t) for t in recorded.PERSONAL}
    mails, items = of(BEN, "emails"), of(BEN, "review_items")
    after.c.execute("delete from applications where user_id = %s and app_code = %s", (BEN.id, code(1)))
    assert {t: of(ANA, t) for t in recorded.PERSONAL} == hers

    def cleared(rows):
        return sorted(({**r, "app_code": None} if r["app_code"] == code(1) else r for r in rows), key=str)
    assert sorted(of(BEN, "emails"), key=str) == cleared(mails) and sorted(of(BEN, "review_items"), key=str) == cleared(items)
    assert not [r for r in of(BEN, "activity_log") if r["app_code"] == code(1)]
    after.c.execute("delete from emails where user_id = %s and gmail_message_id = %s", (BEN.id, mail_id(2)))
    assert {t: of(ANA, t) for t in recorded.PERSONAL} == hers
    left = {r["id"]: r for r in of(BEN, "review_items")}
    assert left[BEN.base + 2]["gmail_message_id"] is None and left[BEN.base + 2]["app_code"] == code(2)


def test_a_person_with_data_is_not_deleted_by_accident(after):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        after.c.execute("delete from users where id = %s", (BEN.id,))


def test_a_person_without_data_goes_with_their_sessions(make):
    db = make(STEP_1, STEP_2).join(BEN, data=False)
    db.insert("sessions", user_id=BEN.id, id_hash="a" * 64, created_at=NOW, seen_at=NOW)
    db.c.execute("delete from users where id = %s", (BEN.id,))
    assert not [s for s in db.rows("sessions") if s["user_id"] == BEN.id]


def test_the_log_says_whose_application_changed(after):
    made = after.insert("applications", user_id=BEN.id, company="Wonka", role="Taster", updated_by="user")
    after.c.execute("update applications set notes = 'x' where user_id = %s and app_code = %s", (BEN.id, made["app_code"]))
    log = [r for r in after.rows("activity_log") if r["app_code"] == made["app_code"] and r["user_id"] == BEN.id]
    assert sorted(r["action"] for r in log) == ["created", "updated"]
    assert not [r for r in log if "user_id" in r["changes"]]
    assert next(r["changes"] for r in log if r["action"] == "updated") == {"notes": {"from": None, "to": "x"}}
    created = next(r["changes"] for r in log if r["action"] == "created")
    assert created["app_code"] == made["app_code"] and created["company"] == "Wonka"


def test_every_index_on_a_personal_table_begins_with_the_person(after):
    """Otherwise one person's page reads through everybody's rows."""
    for table, name, first, primary in after.all(
            """select c.relname, i.relname, a.attname, x.indisprimary from pg_index x join pg_class c on c.oid = x.indrelid join pg_class i on i.oid = x.indexrelid
               left join pg_attribute a on a.attrelid = c.oid and a.attnum = x.indkey[0] where c.relname = any(%s) and c.relnamespace = 'public'::regnamespace""", list(recorded.PERSONAL)):
        gin = after.one("select indexdef from pg_indexes where schemaname = 'public' and indexname = %s", name)
        assert first == "user_id" or (primary and first == "id") or "USING gin" in gin, (table, gin)


# ---- who may touch the tables ----------------------------------------------------------------------------------------

API_ROLES = ("anon", "authenticated")


def test_every_table_there_is_has_row_security_and_no_policy(after):
    assert set(after.tables()) == {*recorded.PERSONAL, *recorded.SYSTEM}
    off = after.all("select relname from pg_class where relnamespace = 'public'::regnamespace and relkind in ('r', 'p') and not relrowsecurity")
    assert not off and not after.all("select * from pg_policies")
    assert not after.all("select relname from pg_class where relnamespace = 'public'::regnamespace and relkind in ('v', 'm', 'f')"), "a view passes row security by"


@pytest.mark.parametrize("role", API_ROLES)
def test_the_api_roles_get_nothing_out_of_any_table_and_nothing_into_it(after, role):
    before = after.everything()
    with support._connect(after.name) as c:
        c.execute(f"set role {role}")
        for table in after.tables():
            for statement in ("select count(*) from {}", "delete from {}", "update {} set created_at = now()", "insert into {} default values"):
                try:
                    done = c.execute(sql.SQL(statement).format(sql.Identifier(table)))
                    assert (done.fetchone()[0] if done.description else done.rowcount) == 0, (role, statement, table)
                except (psycopg.errors.InsufficientPrivilege, psycopg.errors.UndefinedColumn, psycopg.errors.NotNullViolation, psycopg.errors.GeneratedAlways):
                    pass
    assert after.everything() == before


def test_the_new_tables_and_functions_give_the_api_roles_no_right_at_all(make):
    db = make()
    known = {r[0] for r in db.all("select prosrc from pg_proc where pronamespace = 'public'::regnamespace")}  # step 1 keeps the old ones for the way back
    db.run(STEP_1).run(STEP_2).run(STEP_3)
    for role in (*API_ROLES, "public"):
        for table in recorded.SYSTEM:
            for right in ("select", "insert", "update", "delete", "truncate", "references", "trigger"):
                assert not db.one("select has_table_privilege(%s, %s, %s)", role, f"public.{table}", right), (role, table, right)
        for f, source in db.all("select oid::regprocedure::text, prosrc from pg_proc where pronamespace = 'public'::regnamespace"):
            if source not in known:
                assert not db.one("select has_function_privilege(%s, %s, 'execute')", role, f), (role, f)
    for table in recorded.SYSTEM:
        assert all(db.one("select has_table_privilege('service_role', %s, %s)", f"public.{table}", right) for right in ("select", "insert", "update", "delete")), table
    assert db.one("select has_function_privilege('service_role', 'public.email_key(text)', 'execute')")


def test_no_function_can_be_led_to_another_schema(after):
    loose = after.all("""select proname from pg_proc where pronamespace = 'public'::regnamespace and proname <> 'rls_auto_enable'
                         and not coalesce(array_to_string(proconfig, ',') ~ 'search_path=(""|$|,)', false)""")
    assert not loose
    assert not after.all("select proname from pg_proc where pronamespace = 'public'::regnamespace and prosecdef and proname <> 'rls_auto_enable'"), \
        "a function that runs with its owner's rights passes row security by"


def test_the_repository_names_nobody():
    """The owner's address is given at run time. The files are public."""
    for name in (STEP_1, STEP_2, STEP_3, BACK_3, BACK_2, BACK_1):
        text = script(name)
        assert not re.findall(r"[\w.+-]+@[\w-]+\.\w+", text), name
        assert "appltrack.owner_email" in text or name != STEP_1


def test_the_memory_database_keeps_the_same_rules(after):
    """The tests that run without a Postgres rely on people_db.py: the refusals above, asked of it too."""
    from people_db import PeopleDB

    db = PeopleDB()
    for p in (ANA, BEN):
        for t, rows in {"users": [account(p, NOW)], **belongings(p, NOW)}.items():
            db.tables[t] += [copy.deepcopy(r) | ({"email_key": email_key(r["email"])} if t == "users" else {}) for r in rows]
    recorded.clear()
    for table, row in CROSSINGS.values():
        db.table(table).insert({"user_id": ANA.id, **row}).execute()
        with pytest.raises(APIError) as e:
            db.table(table).insert({"user_id": BEN.id, **row}).execute()
        assert e.value.code == "23503"
    with pytest.raises(APIError) as e:
        db.table("emails").update({"user_id": ANA.id}).eq("user_id", BEN.id).execute()
    recorded.on_purpose()
    db.table("review_items").insert({"user_id": BEN.id, "type": "conflict", "gmail_message_id": mail_id(3)}).execute()
    with pytest.raises(APIError) as e:
        db.table("review_items").insert({"user_id": BEN.id, "type": "conflict", "gmail_message_id": mail_id(3)}).execute()
    assert e.value.code == "23505"
    assert db.table("applications").insert({"user_id": BEN.id, "company": "a", "role": "b"}).execute().data[0]["app_code"] == code(4)
    db.table("applications").delete().eq("user_id", BEN.id).eq("app_code", code(1)).execute()
    assert {r["app_code"] for r in db.tables["emails"] if r["gmail_message_id"] == mail_id(1)} == {None, code(1)}
