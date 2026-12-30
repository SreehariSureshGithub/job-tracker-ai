"""Database step 3 of the brief (joining) and its way back, on a real Postgres. Written from the contract of phase 3, section 1, not from the SQL.

The rules that hold for every table and function (row security, no right for the API roles, no search path) are in test_accounts_migrations.py,
which runs this step too.
"""
import threading

import psycopg
import pytest
from postgrest.exceptions import APIError
from psycopg.types.json import Jsonb

import accounts_support as support
import recorded
from accounts_support import ALEX, ANA, BEN, NOBODY, Someone, account, code, mail_id, needs_postgres, put
from joining_support import KEY_ROW, gemini_key, new_state_rows
from test_accounts_migrations import BACK_1, BACK_2, BACK_3, NOW, STEP_1, STEP_2, STEP_3, Db, make  # noqa: F401

pytestmark = needs_postgres

EVE = Someone("eve", "0e0e0e0e-5555-4555-8555-000000000005", "eve.larch@mail.example", "Eve Larch", "Otterplum", "555500000000000000005", 5000)
FAY = Someone("fay", "0f0f0f0f-6666-4666-8666-000000000006", "fay.reed@mail.example", "Fay Reed", "Badgerfig", "666600000000000000006", 6000)
GUS = Someone("gus", "0a1a1a1a-7777-4777-8777-000000000007", "gus.pell@mail.example", "Gus Pell", "Mothvale", "777700000000000000007", 7000)
DEVICE, BENS_DEVICE = "a" * 64, "b" * 64


def owner_id(db):
    return db.one("select id::text from users where role = 'owner'")


def users(db):
    return {r["id"]: r for r in db.rows("users")}


def of(db, person_id):
    """Every row of one person, in every table that has a person."""
    return {t: [r for r in db.rows(t) if str(r.get("id" if t == "users" else "user_id")) == person_id] for t in db.tables() if t != "sign_ins"}


def delete(db, person_id, role="service_role"):
    """As the backend's key does it."""
    with support._connect(db.name) as c:
        c.execute(f"set role {role}")
        return c.execute("select public.delete_person(%s)", (person_id,)).fetchone()[0]


@pytest.fixture
def three(make):  # noqa: F811
    """All steps, the owner's data and two members with everything there is: devices, sign-ins under way, a question of the new type."""
    db = make(STEP_1, STEP_2, STEP_3).join(ANA, BEN)
    for p, device in ((ANA, DEVICE), (BEN, BENS_DEVICE)):
        db.insert("sessions", user_id=p.id, id_hash=device, created_at=NOW, seen_at=NOW)
        db.insert("sign_ins", id_hash=device[::-1].replace(device[0], "c", 1), state="s", verifier="v", purpose="connect", session_hash=device)
        db.insert("review_items", user_id=p.id, type="unsure_email", gmail_message_id=mail_id(3), app_code=code(3))
        db.insert("sync_state", user_id=p.id, key=KEY_ROW, value={"v": 1, "ciphertext": "sealed"})
    db.insert("sign_ins", id_hash="d" * 64, state="s", verifier="v", purpose="login")
    return db


# ---- step 3 ----------------------------------------------------------------------------------------------------------


def test_step_3_changes_no_row_but_who_has_been_welcomed(make):  # noqa: F811
    db = make(STEP_1, STEP_2).join(ANA, BEN)
    before = db.everything()
    db.run(STEP_3)
    after = db.everything()
    assert set(after) == set(before), "a new table nobody has said anything about"
    for t in before:
        assert [{k: v for k, v in r.items() if k != "welcomed_at"} for r in after[t]] == before[t] or t == "users", t
    assert {i: {k: v for k, v in r.items() if k != "welcomed_at"} for i, r in users(db).items()} == {r["id"]: r for r in before["users"]}


def test_only_people_who_have_set_nothing_up_are_welcomed(make):  # noqa: F811
    """The owner never, whoever has applications or a Gmail connection never; somebody who was only invited, or only signed in, yes."""
    db = make(STEP_1, STEP_2).join(ANA).join(BEN, EVE, FAY, GUS, data=False)
    db.insert("applications", user_id=BEN.id, company="Wonka", role="Taster")
    db.insert("sync_state", user_id=EVE.id, key="gmail_connection", value={"id": "c", "email": EVE.email})
    db.insert("sync_state", user_id=EVE.id, key="gmail_refresh_token", value={"v": 2, "ciphertext": "sealed"})
    db.insert("sync_state", user_id=FAY.id, key="last_sync_error", value={})
    db.c.execute("update users set status = 'invited', joined_at = null, google_id = null where id = %s", (GUS.id,))
    db.run(STEP_3)
    welcomed = {i: r["welcomed_at"] for i, r in users(db).items()}
    assert welcomed[owner_id(db)] and welcomed[ANA.id] and welcomed[BEN.id] and welcomed[EVE.id]
    assert welcomed[FAY.id] is None and welcomed[GUS.id] is None
    assert db.insert("users", email="new.one@mail.example")["welcomed_at"] is None


def test_an_owner_who_has_nothing_yet_is_not_welcomed_either(make):  # noqa: F811
    db = make(filled=False)
    db.run(STEP_1, owner=None)
    db.run(STEP_2, owner=None)
    db.join(ALEX, BEN, data=False)
    db.run(STEP_3)
    assert users(db)[ALEX.id]["welcomed_at"] and users(db)[BEN.id]["welcomed_at"] is None


def test_step_3_on_an_empty_database(make):  # noqa: F811
    db = make(filled=False)
    for step in (STEP_1, STEP_2, STEP_3):
        db.run(step, owner=None)
    db.join(ALEX, ANA, data=False)
    assert db.next_code(user_id=ANA.id) == code(1)
    db.run(BACK_3, owner=None)


def test_the_steps_run_only_in_their_order(make):  # noqa: F811
    """The files themselves. (That step 2 is not taken back while step 3 is there is the script's to refuse: see below.)"""
    def refused(db, step):
        try:
            db.refuses(step)
        except pytest.fail.Exception:
            return False
        return True

    ran = [(steps, step) for steps, wrong in (((), [STEP_3]), ((STEP_1,), [STEP_3, BACK_3]), ((STEP_1, STEP_2), [BACK_3]),
                                              ((STEP_1, STEP_2, STEP_3), [STEP_1, STEP_2, BACK_1]))
           for step in wrong if not refused(make(*steps), step)]
    assert not ran, f"(what had been run, what ran although it does not fit): {ran}"


def test_the_new_question_type_and_nothing_else_is_new(make):  # noqa: F811
    db = make(STEP_1, STEP_2).join(BEN)
    with pytest.raises(psycopg.errors.CheckViolation):
        db.insert("review_items", user_id=BEN.id, type="unsure_email")
    db.run(STEP_3)
    row = db.insert("review_items", user_id=BEN.id, type="unsure_email", gmail_message_id=mail_id(4))
    assert row["status"] == "open" and row["user_id"] == BEN.id
    with pytest.raises(psycopg.errors.UniqueViolation):  # one open question of a kind about one mail, as for the others
        db.insert("review_items", user_id=BEN.id, type="unsure_email", gmail_message_id=mail_id(4))
    for kind in ("unmatched_email", "blocked_status_change", "conflict", "new_application"):
        db.insert("review_items", user_id=BEN.id, type=kind)
    for kind in ("anything", "", "UNSURE_EMAIL"):
        with pytest.raises(psycopg.errors.CheckViolation):
            db.insert("review_items", user_id=BEN.id, type=kind)
    with pytest.raises(psycopg.errors.NotNullViolation):
        db.insert("review_items", type="unsure_email")


# ---- deleting a person -----------------------------------------------------------------------------------------------


def test_deleting_a_person_takes_every_row_of_theirs_and_no_other(three):
    owner = owner_id(three)
    before = {p: of(three, p) for p in (owner, BEN.id)}
    assert all(of(three, ANA.id)[t] for t in (*recorded.PERSONAL, "users", "sessions", "app_code_counters")), "she must have something in every table"
    assert delete(three, ANA.id) is True
    for t, rows in of(three, ANA.id).items():
        assert rows == [], t
    whole = str(three.everything()).lower()
    assert not [x for x in (*ANA.traces, DEVICE) if x in whole], "something of hers is left somewhere"
    assert {p: of(three, p) for p in (owner, BEN.id)} == before
    left = {r["session_hash"] for r in three.rows("sign_ins")}
    assert left == {BENS_DEVICE, None}, "a sign-in of somebody else went too, or hers stayed"
    assert delete(three, ANA.id) is False, "there is no such person any more"


def test_deleting_somebody_who_is_not_there_changes_nothing(three):
    before = three.everything()
    for who in (NOBODY, None):
        assert not delete(three, who)
    assert three.everything() == before
    with pytest.raises(psycopg.errors.InvalidTextRepresentation):
        delete(three, "x' or true --")


def test_the_owner_is_not_deleted_whoever_asks(three):
    before, owner = three.everything(), owner_id(three)
    for role in ("service_role", "postgres"):
        with pytest.raises(psycopg.Error) as e:
            delete(three, owner, role)
        assert not isinstance(e.value, psycopg.errors.InsufficientPrivilege), role
        assert ALEX.email not in str(e.value)
    assert three.everything() == before


def test_somebody_with_nothing_can_be_deleted_too(three):
    """Invited and never came; blocked; joined and did nothing."""
    for n, status in enumerate(("invited", "blocked", "active")):
        row = three.insert("users", email=f"person.{n}@mail.example", status=status)
        assert delete(three, row["id"]) is True
    assert set(users(three)) == {owner_id(three), ANA.id, BEN.id}


@pytest.mark.parametrize("role", ["anon", "authenticated"])
def test_nobody_but_the_backend_may_call_it(three, role):
    before = three.everything()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        delete(three, ANA.id, role)
    assert three.everything() == before
    who = {r[0] for r in three.all("""select coalesce(pg_get_userbyid(nullif(x.grantee, 0)), 'public') from pg_proc p, aclexplode(p.proacl) x
                                      where p.oid = 'public.delete_person(uuid)'::regprocedure and x.privilege_type = 'EXECUTE'""")}
    assert who - {"postgres"} == {"service_role"}, who


def test_a_row_that_arrives_at_the_same_moment_is_not_left_behind(three):
    """A sync of another process writes while the person is deleted. Either everything goes, or the deletion fails and everything stays: never half."""
    before = of(three, ANA.id)
    others = {p: of(three, p) for p in (owner_id(three), BEN.id)}
    out = []

    def go():
        try:
            out.append(delete(three, ANA.id))
        except psycopg.Error as e:
            out.append(e)

    with support._connect(three.name) as writer:
        writer.execute("begin")
        writer.execute("insert into emails (user_id, gmail_message_id, gmail_thread_id) values (%s, 'm-late', 't')", (ANA.id,))
        t = threading.Thread(target=go)
        t.start()
        t.join(1)
        writer.execute("commit")
        t.join(30)
    assert not t.is_alive() and out
    left = of(three, ANA.id)
    if out[0] is True:
        assert not any(left.values()), {t: len(r) for t, r in left.items() if r}
    else:
        assert {t: len(r) for t, r in left.items()} == {t: len(r) + (t == "emails") for t, r in before.items()}, out
        assert delete(three, ANA.id) is True
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        three.insert("emails", user_id=ANA.id, gmail_message_id="m-later", gmail_thread_id="t")
    assert {p: of(three, p) for p in others} == others


def test_deleting_many_at_the_same_time(three):
    """Everybody presses at once: each goes once, the owner's rows stay."""
    three.join(EVE, FAY, data=False)
    for p in (EVE, FAY):
        three.insert("applications", user_id=p.id, company="Wonka", role="Taster")
    mine, got = of(three, owner_id(three)), []
    threads = [threading.Thread(target=lambda p=p: got.append((p.key, delete(three, p.id)))) for p in (ANA, BEN, EVE, FAY, ANA, BEN)]
    [t.start() for t in threads], [t.join(30) for t in threads]
    assert sorted(got) == [("ana", False), ("ana", True), ("ben", False), ("ben", True), ("eve", True), ("fay", True)]
    assert of(three, owner_id(three)) == mine and set(users(three)) == {owner_id(three)}


def test_somebody_invited_again_starts_with_nothing(three):
    delete(three, ANA.id)
    row = three.insert("users", email=ANA.email)
    assert row["id"] != ANA.id and (row["status"], row["welcomed_at"], row["google_id"], row["name"]) == ("invited", None, None, None)
    assert three.next_code(user_id=row["id"]) == code(1)


# ---- the way back ----------------------------------------------------------------------------------------------------


def questions(db):
    return {r["id"]: r for r in db.rows("review_items")}


def test_back_to_step_2_with_rows_of_every_kind(make, monkeypatch):  # noqa: F811
    """What people did meanwhile survives, apart from what the old backend would not know: keys, imports and the welcome steps."""
    db = make(STEP_1, STEP_2)
    schema = db.schema()
    db.run(STEP_3).join(ANA, BEN)
    db.join(EVE, data=False)
    db.c.execute("update users set welcomed_at = null where id = %s", (EVE.id,))
    new = new_state_rows(monkeypatch, EVE)
    assert KEY_ROW in new and len(new) >= 2, new
    before = db.everything()
    for p in (ANA, BEN, EVE):
        for k, v in new.items():
            db.insert("sync_state", user_id=p.id, key=k, value=v)
    made = [db.insert("review_items", user_id=ANA.id, type="unsure_email", gmail_message_id=mail_id(6), app_code=code(6), payload={"subject": "s"}, reason="r"),
            db.insert("review_items", user_id=BEN.id, type="unsure_email", gmail_message_id=mail_id(4), payload={"subject": "s"}),
            db.insert("review_items", user_id=BEN.id, type="unsure_email", payload={"source_message_id": mail_id(3)})]
    closed = [db.insert("review_items", user_id=BEN.id, type="unsure_email", gmail_message_id=mail_id(n), status=s, resolved_at=NOW)
              for n, s in enumerate(("approved", "dismissed", "reassigned"), 1)]
    db.run(BACK_3)
    assert db.schema() == schema
    after = db.everything()
    for t in before:
        if t == "review_items":
            continue
        assert after[t] == [{k: v for k, v in r.items() if k != "welcomed_at"} for r in before[t]] or t == "users", t
    now = questions(db)
    assert {i: now[i] for i in now if i not in {r["id"] for r in (*made, *closed)}} == {r["id"]: r for r in before["review_items"]}
    for r in made:
        assert now[r["id"]] == {**r, "type": "unmatched_email"}
    for r in closed:
        assert now[r["id"]]["status"] == r["status"] and now[r["id"]]["type"] in ("unmatched_email", "blocked_status_change", "conflict", "new_application")


def test_back_when_the_mail_already_has_an_ordinary_question(make):  # noqa: F811
    """Only one open question of a kind may ask about one mail: turning one into the other must not make two, nor lose the mail."""
    db = make(STEP_1, STEP_2, STEP_3).join(BEN)
    db.insert("emails", user_id=BEN.id, gmail_message_id="m-both", gmail_thread_id="t")
    for kind in ("unmatched_email", "unsure_email"):
        db.insert("review_items", user_id=BEN.id, type=kind, gmail_message_id="m-both")
    db.run(BACK_3)
    left = [r for r in db.rows("review_items") if r["gmail_message_id"] == "m-both" and r["status"] == "open"]
    assert [r["type"] for r in left] == ["unmatched_email"]


def test_forward_back_and_forward_again(make):  # noqa: F811
    db = make(STEP_1, STEP_2).join(ANA)
    rows, schema = db.everything(), db.schema()
    db.run(STEP_3)
    schema_3 = db.schema()
    db.run(BACK_3)
    assert (db.everything(), db.schema()) == (rows, schema)
    db.run(STEP_3)
    assert db.schema() == schema_3
    assert all(r["welcomed_at"] for r in db.rows("users"))
    db.run(BACK_3)
    db.c.execute("select 1")
    delete_gone = db.one("select to_regprocedure('public.delete_person(uuid)') is null")
    assert delete_gone


def test_all_the_way_back_to_today(make):  # noqa: F811
    db = make()
    contents, schema = db.contents(), db.schema()
    for step in (STEP_1, STEP_2, STEP_3, BACK_3, BACK_2, BACK_1):
        db.run(step)
    assert db.contents() == contents and db.schema() == schema


def test_a_step_waits_only_a_moment_for_a_table_in_use(make):  # noqa: F811
    """With somebody's row held by a running request, a step gives up and leaves everything as it was."""
    for steps, step in (((STEP_1, STEP_2), STEP_3), ((STEP_1, STEP_2, STEP_3), BACK_3)):
        db = make(*steps)
        with support._connect(db.name) as holder, holder.transaction():
            holder.execute("select * from users for update")
            holder.execute("select * from review_items for update")
            out = []
            t = threading.Thread(target=lambda: out.append(db.refuses(step)))
            t.start()
            t.join(60)
            assert not t.is_alive() and "lock timeout" in out[0]


# ---- the backend of phase 2 on this database -------------------------------------------------------------------------


def test_the_backend_of_phase_2_keeps_working(three):
    """Its statements, through a real PostgREST, as they were at the end of phase 2: signing in, inviting, blocking, a sync, a review, the backup."""
    rest = support.Rest(three.name)
    try:
        with recorded.unscoped("the statements of the backend before this phase, some of them made here without its store"):
            c = rest.client()
            columns = "id,email,name,picture,role,status,time_zone,google_id,joined_at,last_sign_in_at,created_at"
            made = c.table("users").insert({"email": "New.One@mail.example", "role": "member", "status": "invited"}).execute().data[0]
            assert c.table("users").select(columns).eq("email_key", "new.one@mail.example").limit(1).execute().data[0]["id"] == made["id"]
            c.table("users").update({"google_id": "9"}).eq("id", made["id"]).is_("google_id", "null").neq("status", "blocked").execute()
            c.table("users").update({"email": "new.one@mail.example", "name": "N", "picture": None, "last_sign_in_at": NOW.isoformat(), "status": "active",
                                     "joined_at": NOW.isoformat(), "time_zone": "Asia/Dubai"}).eq("id", made["id"]).eq("google_id", "9").neq("status", "blocked").execute()
            c.table("sessions").insert({"id_hash": "e" * 64, "user_id": made["id"], "created_at": NOW.isoformat(), "seen_at": NOW.isoformat()}).execute()
            c.table("sign_ins").insert({"id_hash": "9" * 64, "state": "s", "verifier": "v", "purpose": "login", "session_hash": None, "time_zone": None,
                                        "created_at": NOW.isoformat()}).execute()
            assert len(c.table("sign_ins").delete().eq("id_hash", "9" * 64).execute().data) == 1
            me = {"user_id": made["id"]}
            app = c.table("applications").insert({**me, "company": "Wonka", "role": "Taster", "updated_by": "user"}).execute().data[0]
            assert app["app_code"] == code(1)
            c.table("emails").upsert({**me, "gmail_message_id": "m", "gmail_thread_id": "t", "app_code": code(1), "summary_source": "pending", "direction": "in"},
                                     on_conflict="user_id,gmail_message_id", ignore_duplicates=True).execute()
            for kind in ("unmatched_email", "blocked_status_change", "conflict", "new_application"):
                item = c.table("review_items").insert({**me, "type": kind, "gmail_message_id": "m", "payload": {}, "reason": "r"}).execute().data[0]
                with pytest.raises(APIError) as e:
                    c.table("review_items").insert({**me, "type": kind, "gmail_message_id": "m"}).execute()
                assert e.value.code == "23505"
                c.table("review_items").update({"status": "dismissed", "resolved_at": NOW.isoformat()}).eq("user_id", made["id"]).eq("id", item["id"]).eq("status", "open").execute()
            c.table("sync_state").upsert([{**me, "key": k, "value": {}, "updated_at": NOW.isoformat()} for k in ("last_sync_at", "last_history_id")],
                                         on_conflict="user_id,key").execute()
            c.table("ai_usage").insert({**me, "model": "m", "purpose": "p", "success": True}).execute()
            assert c.table("users").select("id").limit(1).execute().data
            c.table("users").update({"status": "blocked"}).eq("id", made["id"]).neq("role", "owner").execute()
            c.table("sessions").delete().eq("user_id", made["id"]).execute()
            assert [r["action"] for r in c.table("activity_log").select("action").eq("user_id", made["id"]).execute().data] == ["created"]
    finally:
        rest.stop()


# ---- the script that runs them ---------------------------------------------------------------------------------------


@pytest.fixture
def script(make, monkeypatch, tmp_path, capsys):  # noqa: F811
    """`python -m scripts.migrate_accounts <command>` on a database after step 2 with people in it. Returns (db, run)."""
    from psycopg.conninfo import make_conninfo

    from disconnect_support import set_environment
    from scripts import migrate_accounts

    set_environment(monkeypatch)
    db = make(STEP_1, STEP_2).join(ANA, BEN)
    monkeypatch.setenv("TST_JOINING_DB", make_conninfo(support.SERVER, dbname=db.name))

    def run(*args, apply=False):
        more = ["--apply", "--backup-dir", str(tmp_path / "backups")] if apply else []
        got = migrate_accounts.main([*args, "--db-env", "TST_JOINING_DB", *more])
        out = capsys.readouterr()
        return got, out.out + out.err
    db.folder = tmp_path / "backups"
    yield db, run
    from app import config

    config.get_settings.cache_clear()


def test_the_script_runs_step_3_and_its_way_back(script):
    db, run = script
    before = db.everything(), db.schema()
    said, text = run("step3")
    assert said == 0 and (db.everything(), db.schema()) == before, "a dry run changed something"
    assert run("status")[0] == 0
    assert run("back3")[0] == 0 and (db.everything(), db.schema()) == before, "there is nothing to go back from"
    said, text = run("step3", apply=True)
    assert said == 0, text
    assert all(r["welcomed_at"] for r in db.rows("users"))
    assert run("back2")[0] == 1, "step 2 is not taken back while step 3 is there"
    assert run("step3", apply=True)[0] == 0 and all(r["welcomed_at"] for r in db.rows("users"))
    # People have used it: a key, a question that waits, somebody new.
    key = gemini_key("ana")
    db.insert("sync_state", user_id=ANA.id, key=KEY_ROW, value={"v": 1, "ciphertext": key})
    db.insert("review_items", user_id=ANA.id, type="unsure_email", gmail_message_id=mail_id(6))
    db.insert("users", email="late@mail.example")
    said, text = run("back3", apply=True)
    assert said == 0, text
    assert db.schema() == before[1] and KEY_ROW not in {r["key"] for r in db.rows("sync_state")}
    for word in (key, ANA.email, ANA.word, ANA.id):
        assert word not in text
    kept = [f.read_text(encoding="utf-8") for f in db.folder.rglob("*.json")]
    assert kept and not [t for t in kept if key in t], "the backup holds a Gemini key"


def test_the_script_refuses_step_3_too_early(make, monkeypatch, capsys):  # noqa: F811
    from psycopg.conninfo import make_conninfo

    from app import config
    from disconnect_support import set_environment
    from scripts import migrate_accounts

    set_environment(monkeypatch)
    for steps in ((), (STEP_1,)):
        db = make(*steps)
        before = db.everything(), db.schema()
        monkeypatch.setenv("TST_JOINING_DB", make_conninfo(support.SERVER, dbname=db.name))
        assert migrate_accounts.main(["step3", "--db-env", "TST_JOINING_DB"]) == 1
        assert (db.everything(), db.schema()) == before
    config.get_settings.cache_clear()


def test_the_memory_database_deletes_like_the_real_one(three):
    """The tests that run without a Postgres rely on people_db.py."""
    from people_db import PeopleDB, email_key

    db = PeopleDB()
    rows = {t: three.rows(t) for t in three.tables()}
    owner = owner_id(three)
    for t, r in rows.items():
        db.tables[t] = [{**x, **({"email_key": email_key(x["email"])} if t == "users" else {})} for x in r]
    with pytest.raises(APIError):
        db.rpc("delete_person", {"p_user": owner}).execute()
    assert {t: db.tables[t] for t in rows} == rows
    assert db.rpc("delete_person", {"p_user": NOBODY}).execute().data is False
    assert db.rpc("delete_person", {"p_user": ANA.id}).execute().data is True and delete(three, ANA.id) is True
    for t in rows:
        assert sorted(map(str, db.tables[t])) == sorted(map(str, three.rows(t))), t


def test_a_backup_row_put_back_keeps_who_was_welcomed(make):  # noqa: F811
    """The new column travels with the row, or everybody would be welcomed again after a restore."""
    db = make(STEP_1, STEP_2, STEP_3)
    row = account(ANA, NOW)
    put(db.c, {"users": [row]})
    assert users(db)[ANA.id]["welcomed_at"] is not None
    assert Jsonb(users(db)[ANA.id]).obj["welcomed_at"].startswith(row["welcomed_at"][:19])
