"""scripts/repair_apply.py, on invented applications and mails.

The planning tests run everywhere. Those marked `postgres` are SKIPPED unless REPAIR_TEST_DATABASE_URL names a LOCAL
server (e.g. postgresql://postgres@127.0.0.1:54329/postgres): each creates its own database from the repo's migrations
and drops it again, so nothing that is already there is touched. The tracker that is repaired is the owner's.
"""
import copy
import json
import os
import shutil
from pathlib import Path

import pytest

from app import config
from app import db as app_db
from app import feed
from phase1_support import OWNER, MemDB
from scripts import repair_apply as repair

URL = os.environ.get("REPAIR_TEST_DATABASE_URL")
postgres = pytest.mark.skipif(not URL, reason="set REPAIR_TEST_DATABASE_URL to a local Postgres")
ENV = "REPAIR_UNDER_TEST"
REPO = Path(__file__).resolve().parents[2]


def application(code, company, role, **more):
    return {"app_code": code, "company": company, "role": role, "status": "Waiting for Reply", "platform": "LinkedIn",
            "job_ref": None, "date_applied": "2026-11-02", "last_update_date": "2026-11-02", "gmail_thread_ids": [],
            "status_locked": False, "notes": None, "updated_by": "app", **more}


def mail(thread, subject, **more):
    return {"gmail_thread_id": thread, "from_address": "jobs@example.test", "subject": subject,
            "received_at": "2026-11-20T08:30:00.125+00:00", "classification": "Rejection", "confidence": 0.9,
            "summary": "An invented summary.", "summary_source": "rules", "needs_review": False, "direction": "in", **more}


APPS = [
    application("APP-001", "Globex", "Data Analyst", gmail_thread_ids=["thread-1"]),
    application("APP-002", "Initech", "Engineer", status_locked=True),
    application("APP-003", "Umbrella", "Product Designer", gmail_thread_ids=["thread-9"]),
    application("APP-004", "Hooli", "Account Manager"),
]
STORED = {
    "m-old": mail("thread-9", "About the chemist opening", app_code="APP-003"),
    "m-open": mail("thread-7", "A word about your profile", app_code=None, classification="Recruiter Reply",
                   needs_review=True, summary_source="pending"),
}
OPEN_QUESTION = {"type": "unmatched_email", "app_code": None, "gmail_message_id": "m-open",
                 "payload": {"subject": "A word about your profile", "group": "answer"}, "reason": "Which job is it?",
                 "status": "open"}
ITEMS = {
    "mails": {
        "m-rej": mail("thread-2", "Your application to Globex"),
        "m-new": mail("thread-5", "Soylent got your application", classification="Application Confirmation"),
        "m-ask": mail("thread-4", "Next steps", classification="Interview"),
        "m-bounce": mail("thread-6", "Delivery failed", classification="Unknown", confidence=None),
    },
    "items": [
        {"key": "globex-rejected", "kind": "status", "reason": "The mail says no", "app": "APP-001",
         "expect": {"status": "Waiting for Reply"}, "set": {"status": "Rejected", "last_update_date": "2026-11-20"},
         "mails": ["m-rej"]},
        {"key": "globex-note", "kind": "correct", "reason": "Note the reason", "app": "APP-001",
         "expect": {"status": "Waiting for Reply"}, "set": {"notes": "Position filled"}},
        {"key": "moved", "kind": "link", "reason": "This mail is about Soylent", "app": "soylent", "mails": ["m-old"],
         "unlink": "APP-003", "remove_threads": ["thread-9"], "add_threads": ["thread-9"]},
        {"key": "soylent", "kind": "create", "reason": "Applied, never listed",
         "application": {"company": "Soylent", "role": "Chemist", "date_applied": "2026-11-18", "platform": "Indeed"},
         "mails": ["m-new"],
         "ask": [{"type": "unmatched_email", "mail": "m-new", "payload": {"subject": "Soylent"}, "reason": "Check it"}]},
        {"key": "profile-done", "kind": "close", "reason": "Not about a job", "mail": "m-open",
         "type": "unmatched_email", "status": "dismissed"},
        {"key": "hooli-interview", "kind": "ask", "reason": "An interview?", "type": "blocked_status_change",
         "app": "APP-004", "mail": "m-ask",
         "payload": {"suggested_status": "Interview Scheduled", "company": "Hooli", "role": "Account Manager"}},
        {"key": "hooli-bounce", "kind": "link", "reason": "Never delivered", "app": "APP-004", "mails": ["m-bounce"],
         "set": {"notes": "Your mail bounced"}},
        {"key": "initech", "kind": "status", "reason": "Rejected too", "app": "APP-002", "set": {"status": "Rejected"}},
    ],
    "conflicts": [{"code": "APP-004", "company": "Hooli", "role": "Account Manager", "text": "Two dates given"}],
    "left_open": [{"code": "APP-003", "company": "Umbrella", "role": "Product Designer", "text": "Which city?"}],
}
APPLIED = {"globex-rejected", "globex-note", "moved", "soylent", "profile-done", "hooli-interview", "hooli-bounce"}


@pytest.fixture
def owner_is_known(monkeypatch):
    """ALLOWED_EMAIL says whose tracker it is, whatever the developer's own .env says."""
    monkeypatch.setenv("ALLOWED_EMAIL", OWNER)
    monkeypatch.delenv("DEMO_MODE", raising=False)
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


def rows(apps=APPS, emails=STORED, reviews=(OPEN_QUESTION,), log=()):
    """The four tables as they are read, without a database."""
    return copy.deepcopy({
        "applications": [{**a, "updated_at": "2026-11-02T10:00:00+00:00"} for a in apps],
        "emails": [{"gmail_message_id": k, "app_code": None, **v} for k, v in emails.items()],
        "review_items": [{"id": n, "resolved_at": None, **r} for n, r in enumerate(reviews, 1)],
        "activity_log": list(log),
    })


def one(item, **kw):
    return repair.make_plan({"mails": ITEMS["mails"], "items": [item]}, rows(**kw))


def ops(plan, item, table):
    return [c for c in plan["changes"] if c["item"] == item and c["table"] == table]


# ---- planning ---------------------------------------------------------------------------------------------------


def test_the_plan_combines_items_and_leaves_a_locked_row_alone():
    plan = repair.make_plan(ITEMS, rows())
    assert {c["item"] for c in plan["changes"]} == APPLIED
    assert [(c["key"], c["code"], c["text"]) for c in plan["conflicts"]] == [("initech", "APP-002", "APP-002 is locked")]
    first, = ops(plan, "globex-rejected", "applications")
    assert first["after"] == {"status": "Rejected", "last_update_date": "2026-11-20",
                              "gmail_thread_ids": ["thread-1", "thread-2"], "updated_by": "user"}
    second, = ops(plan, "globex-note", "applications")  # its `expect` is about the row the dry run read
    assert second["after"] == {"notes": "Position filled"} and second["before"]["status"] == "Rejected"
    for item in APPLIED:
        note, = ops(plan, item, "activity_log")
        assert note["after"]["changes"]["repair"]["to"].startswith(item + ": ") and note["after"]["actor"] == "user"


def test_a_new_application_is_planned_before_what_points_at_it():
    plan = repair.make_plan(ITEMS, rows())
    order = [c["item"] for c in plan["changes"]]
    assert order.index("soylent") < order.index("moved")
    created, = [c for c in ops(plan, "soylent", "applications") if c["op"] == "insert"]
    assert created["key"] == "new:soylent" and created["after"]["gmail_thread_ids"] == ["thread-5"]
    moved, = ops(plan, "moved", "emails")
    assert moved["before"]["app_code"] == "APP-003" and moved["after"] == {"app_code": "new:soylent"}
    old, new = ops(plan, "moved", "applications")
    assert (old["key"], old["after"]["gmail_thread_ids"]) == ("APP-003", [])
    assert (new["key"], new["after"]["gmail_thread_ids"]) == ("new:soylent", ["thread-5", "thread-9"])


def test_questions_are_closed_and_opened_as_the_review_page_would():
    plan = repair.make_plan(ITEMS, rows())
    closed, = ops(plan, "profile-done", "review_items")
    assert closed["after"] == {"status": "dismissed", "resolved_at": repair.NOW}
    assert ops(plan, "profile-done", "emails")[0]["after"] == {"needs_review": False, "summary_source": "rules"}
    stored, marked = ops(plan, "hooli-interview", "emails")
    assert stored["op"] == "insert" and stored["after"]["app_code"] is None and marked["after"] == {"needs_review": True}
    asked, = ops(plan, "hooli-interview", "review_items")
    assert asked["after"]["app_code"] == "APP-004" and asked["after"]["status"] == "open"
    again = repair.make_plan(ITEMS, rows(reviews=[OPEN_QUESTION, {**OPEN_QUESTION, "gmail_message_id": "m-ask",
                                                                  "type": "blocked_status_change"}]))
    assert not ops(again, "hooli-interview", "review_items")  # one open question per mail and type


@pytest.mark.parametrize("item, why", [
    ({"app": "APP-001", "expect": {"status": "Offer"}, "set": {"status": "Rejected"}}, "was expected to be Offer"),
    ({"app": "APP-099", "set": {"status": "Rejected"}}, "no such application"),
    ({"app": "APP-002", "set": {"notes": "x"}}, "locked"),
    ({"app": "APP-001", "mails": ["m-old"]}, "already on APP-003"),
    ({"app": "APP-001", "mails": ["m-unknown"]}, "not stored"),
])
def test_what_does_not_fit_is_listed_and_not_planned(item, why):
    plan = one({"key": "k", "kind": "correct", "reason": "r", **item})
    assert not plan["changes"] and why in plan["conflicts"][0]["text"]


def test_a_look_alike_needs_approval_and_takes_its_links_with_it():
    twin = application("APP-005", "Soylent LLC", "Chemist", platform="Company Website")
    plan = repair.make_plan(ITEMS, rows(apps=[*APPS, twin]))
    reasons = {c["key"]: c["text"] for c in plan["conflicts"]}
    assert "APP-005" in reasons["soylent"] and "not planned" in reasons["moved"]
    assert not [c for c in plan["changes"] if c["item"] in ("soylent", "moved")]
    allowed = copy.deepcopy(ITEMS)
    next(i for i in allowed["items"] if i["key"] == "soylent")["alike"] = ["APP-005"]
    assert {c["item"] for c in repair.make_plan(allowed, rows(apps=[*APPS, twin]))["changes"]} == APPLIED


def test_two_new_applications_are_compared_with_each_other():
    item = ITEMS["items"][3]
    spec = {"mails": ITEMS["mails"], "items": [item, {**item, "key": "again", "mails": [], "ask": []}]}
    plan = repair.make_plan(spec, rows())
    assert [c["key"] for c in plan["conflicts"]] == ["again"] and "soylent" in plan["conflicts"][0]["text"]
    spec["items"][1] = {**spec["items"][1], "alike": ["soylent"]}
    assert not repair.make_plan(spec, rows())["conflicts"]


@pytest.mark.parametrize("thread", ["thread-9", "thread-1"])  # linked by a stored mail, and on a row
def test_a_thread_of_another_application_is_not_taken(thread):
    spec = {"mails": {"m": mail(thread, "Hello")},
            "items": [{"key": "n", "kind": "create", "reason": "r", "mails": ["m"],
                       "application": {"company": "Soylent", "role": "Chemist"}}]}
    plan = repair.make_plan(spec, rows())
    assert not plan["changes"] and "thread is already on" in plan["conflicts"][0]["text"]


def create(key="soylent", thread_ids=(), **more):
    data = {"company": "Soylent", "role": "Chemist", "gmail_thread_ids": list(thread_ids)}
    return {"key": key, "kind": "create", "reason": "r", "application": data, **more}


def move(**more):
    return {"key": "moved", "kind": "link", "reason": "r", "app": "soylent", "unlink": "APP-003", "mails": ["m-old"], **more}


def test_a_new_application_needs_no_mail():
    plan = repair.make_plan({"items": [create()]}, rows())
    assert not plan["conflicts"] and [c["table"] for c in plan["changes"]] == ["applications", "activity_log"]
    assert plan["changes"][0]["after"]["gmail_thread_ids"] == []


def test_a_thread_may_be_shared_with_an_application_listed_as_alike():
    spec = {"mails": {"m": mail("thread-1", "Two confirmations in one thread")},
            "items": [create(mails=["m"], alike=["APP-001"])]}
    plan = repair.make_plan(spec, rows())
    assert not plan["conflicts"] and ops(plan, "soylent", "applications")[0]["after"]["gmail_thread_ids"] == ["thread-1"]
    assert not ops(plan, "soylent", "applications")[1:]  # APP-001 keeps it too


@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("named_twice", [False, True])
def test_a_mail_and_its_thread_move_to_a_new_application_in_either_order(flip, named_twice):
    items = [create(thread_ids=["thread-9"], mails=["m-old"] if named_twice else []),
             move(remove_threads=["thread-9"])]
    plan = repair.make_plan({"items": items[::-1] if flip else items}, rows())
    assert not plan["conflicts"]
    moved, = ops(plan, "moved", "emails")
    assert moved["after"] == {"app_code": "new:soylent"} and not ops(plan, "soylent", "emails")
    assert ops(plan, "moved", "applications")[0]["after"]["gmail_thread_ids"] == []


@pytest.mark.parametrize("flip", [False, True])
def test_another_item_may_free_the_thread_and_if_it_cannot_the_new_one_waits(flip):
    mails = {"m": mail("thread-1", "The other confirmation")}
    stays = {"key": "off", "kind": "link", "reason": "r", "app": None, "unlink": "APP-001", "mails": [],
             "remove_threads": ["thread-1"]}
    items = [create(mails=["m"]), stays]
    plan = repair.make_plan({"mails": mails, "items": items[::-1] if flip else items}, rows())
    assert not plan["conflicts"] and {c["item"] for c in plan["changes"]} == {"soylent", "off"}
    # the item that would free the thread does not fit: the new application waits with it, and each says its reason
    items = [create(thread_ids=["thread-9"]), move(remove_threads=["thread-9"], expect={"notes": "other"})]
    plan = repair.make_plan({"items": items[::-1] if flip else items}, rows())
    said = {c["key"]: c["text"] for c in plan["conflicts"]}
    assert "thread is already on APP-003" in said["soylent"] and "expected to be other" in said["moved"]
    assert not plan["changes"]


def test_a_thread_given_and_taken_back_within_one_file_clashes_with_nobody():
    spec = {"mails": {"m": mail("thread-2", "Hello")},
            "items": [{"key": "a", "kind": "correct", "reason": "r", "app": "APP-001", "mails": ["m"]},
                      {"key": "b", "kind": "link", "reason": "r", "app": "APP-004", "unlink": "APP-001", "mails": ["m"],
                       "remove_threads": ["thread-2"], "add_threads": ["thread-2"]}]}
    plan = repair.make_plan(spec, rows())
    assert not plan["conflicts"] and ops(plan, "b", "applications")[-1]["after"]["gmail_thread_ids"] == ["thread-2"]


def test_two_items_may_not_want_one_column_both_ways():
    item = {"kind": "correct", "reason": "r", "app": "APP-001"}
    plan = repair.make_plan({"items": [{**item, "key": "a", "set": {"notes": "x"}},
                                       {**item, "key": "b", "set": {"notes": "y"}}]}, rows())
    assert [c["key"] for c in plan["conflicts"]] == ["b"]
    assert ops(plan, "a", "applications")[0]["after"]["notes"] == "x"


def test_an_applied_item_is_not_planned_again_and_one_with_nothing_left_is_no_conflict():
    note = {"app_code": "APP-777", "changes": {"repair": {"from": None, "to": "soylent: Applied"}}}
    spec = {"mails": ITEMS["mails"], "items": [
        ITEMS["items"][3],
        {"key": "as-wanted", "kind": "status", "reason": "r", "app": "APP-004",
         "expect": {"status": "Offer"}, "set": {"status": "Waiting for Reply"}}]}
    plan = repair.make_plan(spec, rows(log=[{"id": 1, **note}]))
    assert plan == {"changes": [], "conflicts": [], "nothing": ["as-wanted"], "done": ["soylent"]}


@pytest.mark.parametrize("broken", [
    {"items": [{"key": "a", "kind": "status", "reason": "r", "app": "APP-001", "sett": {}}]},
    {"items": [{"key": "a:b", "kind": "status", "reason": "r", "app": "APP-001"}]},
    {"items": [{"key": "a", "kind": "status", "reason": "r", "app": "APP-001", "set": {"status": "Binned"}}]},
    {"items": [{"key": "a", "kind": "status", "reason": "r", "app": "APP-001", "set": {"app_code": "APP-002"}}]},
    {"items": [{"key": "a", "kind": "delete", "reason": "r"}]},
    {"mails": {"m": {"app_code": "APP-001"}}},
])
def test_a_file_that_could_be_misread_is_refused(broken):
    with pytest.raises(repair.Stop):
        repair.check_items(broken)


def test_the_report_names_company_and_role_and_shows_no_ids_or_json():
    text = repair.render(repair.make_plan(ITEMS, rows()), ITEMS, rows())
    for title in ("Status changes (1)", "Corrections (1)", "New applications (1)", "E-mails moved or linked (2)",
                  "Questions closed (1)", "Questions opened (1)", "Conflicts: not applied (2)", "Left open (1)"):
        assert title in text
    assert "probably APP-005 (soylent)" in text and "status: Waiting for Reply" in text and "status: Rejected" in text
    assert not any(secret in text for secret in ("thread-", "m-rej", "m-old", "{", "new:"))
    for line in text.split("## Conflicts")[0].splitlines():
        if line.startswith("| APP-") or line.startswith("| probably"):
            assert all(cell.strip() for cell in line.split("|")[2:6]), line  # company, role, before, after


def test_the_report_keeps_summaries_and_notes_whole_and_only_cuts_subjects():
    note, summary, subject = "n" * 250 + " end-of-note", "s" * 250 + " end-of-summary", "j" * 90 + " end-of-subject"
    spec = {"mails": {"m": mail("thread-8", subject, summary=summary)},
            "items": [{"key": "a", "kind": "correct", "reason": "r", "app": "APP-001", "mails": ["m"],
                       "set": {"notes": note, "latest_reply_summary": "r" * 250 + " end-of-reply", "job_ref": "k" * 90,
                               "contact": "c" * 90}}]}
    text = repair.render(repair.make_plan(spec, rows()), spec, rows())
    assert all(whole in text for whole in (note, summary, "r" * 250 + " end-of-reply", "k" * 90, "c" * 90))
    assert "end-of-subject" not in text


def test_timestamps_compare_as_moments():
    assert repair.same("interview_at", "2026-12-01T10:00:00+04:00", "2026-12-01T06:00:00+00:00")
    assert not repair.same("notes", "a", "b")


def test_dry_run_reads_over_the_api_and_writes_only_its_two_files(owner_is_known, tmp_path, monkeypatch):
    database = MemDB(rows()["applications"])
    monkeypatch.setattr(app_db, "_real_client", lambda: database)
    items = tmp_path / "items.json"
    items.write_text(json.dumps({"items": [ITEMS["items"][1]]}), encoding="utf-8")
    assert repair.main(["--items", str(items), "--out", str(tmp_path / "out")]) == 0
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["dry-run.md", "plan.json"]
    assert database.tables["applications"] == rows()["applications"] and database.writes == 0


def test_real_data_stays_out_of_the_repository(tmp_path, capsys):
    assert repair.main(["--items", str(REPO / "items.json"), "--out", str(tmp_path)]) == 1
    items = tmp_path / "items.json"
    items.write_text("{}", encoding="utf-8")
    assert repair.main(["--items", str(items), "--out", str(REPO / "out")]) == 1
    assert capsys.readouterr().err.count("inside the repository") == 2 and not (REPO / "out").exists()


@pytest.mark.parametrize("host, address, confirm, allowed", [
    ("127.0.0.1", "127.0.0.1", None, True), ("localhost", "::1", None, True),
    ("db.example.test", "203.0.113.5", None, False), ("db.example.test", "203.0.113.5", "other.example.test", False),
    ("db.example.test", "203.0.113.5", "db.example.test", True), ("localhost", "203.0.113.5", None, False),
])
def test_a_database_that_is_not_local_has_to_be_named(host, address, confirm, allowed, capsys):
    info = type("Info", (), {"host": host, "hostaddr": address})
    if allowed:
        repair.check_host(info, confirm)
    else:
        with pytest.raises(repair.Stop):
            repair.check_host(info, confirm)
    assert host in capsys.readouterr().out


def test_the_feed_says_repair_and_why():
    event, = feed.build_activity(
        log=[{"id": 1, "app_code": "APP-001", "actor": "user", "action": "updated", "created_at": "2026-12-29T10:00:00+00:00",
              "changes": {"repair": {"from": None, "to": "globex-note: Note the reason"}}}],
        emails=[], reviews=[], apps={"APP-001": APPS[0]}, limit=10)
    assert event["title"] == "Repair: Note the reason" and event["company"] == "Globex"


# ---- against a real database --------------------------------------------------------------------------------------


@pytest.fixture
def database(owner_is_known, monkeypatch):
    """A throwaway database built from the migrations, holding the invented rows, with its URL in ENV."""
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    server = conninfo_to_dict(URL)
    assert server.get("host") in ("127.0.0.1", "localhost"), "these tests create and drop databases: local only"
    name = f"told_repair_{os.getpid()}"
    admin = psycopg.connect(make_conninfo(URL, dbname="postgres"), autocommit=True)
    admin.execute(f"drop database if exists {name} with (force)")
    admin.execute(f"create database {name}")
    url = make_conninfo(URL, dbname=name)
    try:
        for role in ("anon", "authenticated", "service_role"):
            try:
                admin.execute(f"create role {role}")
            except (psycopg.errors.DuplicateObject, psycopg.errors.UniqueViolation):
                pass
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute("select set_config('appltrack.owner_email', %s, false)", [OWNER])  # as the migration script does
            conn.execute("create function public.rls_auto_enable() returns void language sql as 'select'")
            for migration in sorted((REPO / "supabase" / "migrations").glob("*.sql")):
                conn.execute(migration.read_text(encoding="utf-8"))
            owner = repair.owner_id(conn)
            for app in APPS:
                repair._put(conn, "applications", app, owner)
            for mid, row in STORED.items():
                repair._put(conn, "emails", {**row, "gmail_message_id": mid}, owner)
            repair._put(conn, "review_items", OPEN_QUESTION, owner)
            for key in ("last_sync_at", "gmail_refresh_token"):
                conn.execute("insert into sync_state (user_id, key, value) values (%s, %s, '{\"v\": 1}')", [owner, key])
        monkeypatch.setenv(ENV, url)
        yield url
    finally:
        admin.execute(f"drop database if exists {name} with (force)")
        admin.close()


def sql_do(url, statement, *params):
    import psycopg

    with psycopg.connect(url) as conn:
        cursor = conn.execute(statement, params or None)
        return cursor.fetchall() if cursor.description else None


def snapshot(url):
    """Every row of every table that holds a person's data, and where the code counters stand."""
    with repair.connect(ENV, write=False) as conn:
        state = repair.read_rows(repair.PgTables(conn), {**repair.RESTORE_TABLES, "ai_usage": "id"})
    state["counters"] = sql_do(url, "select user_id::text, last_number from app_code_counters order by 1")
    return state


class Run:
    """The command line, over one folder of the test."""

    def __init__(self, tmp_path, spec=ITEMS):
        self.items, self.out, self.backups = tmp_path / "items.json", tmp_path / "out", tmp_path / "backups"
        self.items.write_text(json.dumps(spec), encoding="utf-8")

    def dry(self):
        assert repair.main(["--items", str(self.items), "--out", str(self.out), "--database-url-env", ENV]) == 0
        return json.loads((self.out / "plan.json").read_text(encoding="utf-8"))

    def apply(self, *more):
        return repair.main(["--items", str(self.items), "--apply", "--plan", str(self.out / "plan.json"),
                            "--database-url-env", ENV, "--backup-dir", str(self.backups), *more])

    def backup(self):
        return sorted(self.backups.iterdir())[0]

    def restore(self, folder, *more):
        return repair.main(["--restore", str(folder), "--database-url-env", ENV, *more])


@postgres
def test_rows_read_from_postgres_are_shaped_like_rows_read_over_the_api(database):
    """PostgREST answers with json_agg of the rows: the same values as to_jsonb, one by one."""
    sql_do(database, "update emails set received_at = '2026-11-20 08:30:00.100000+04', confidence = 0.9")
    sql_do(database, "update review_items set payload = '{\"a\": [1, 2.50, null], \"b\": {\"c\": true}}'")
    import psycopg

    with repair.connect(ENV, write=False) as conn:
        ours = repair.read_rows(repair.PgTables(conn), repair.RESTORE_TABLES)
    with psycopg.connect(database) as conn:
        conn.execute("set time zone 'UTC'")
        for table, pk in repair.RESTORE_TABLES.items():
            text = conn.execute(f"select coalesce(json_agg(x), '[]')::text from "
                                f"(select * from {table} order by {pk}) x").fetchone()[0]
            assert json.loads(text) == ours[table]
    email, = [e for e in ours["emails"] if e["gmail_message_id"] == "m-old"]
    assert (email["received_at"], email["confidence"]) == ("2026-11-20T04:30:00.1+00:00", 0.9)
    assert ours["applications"][0]["gmail_thread_ids"] == ["thread-1"]


@postgres
def test_dry_run_apply_again_and_restore(database, tmp_path, capsys):
    run, before = Run(tmp_path), snapshot(database)
    plan = run.dry()
    assert snapshot(database) == before and {c["item"] for c in plan["changes"]} == APPLIED

    assert run.apply() == 0
    apps = {r["app_code"]: r for r in snapshot(database)["applications"]}
    assert apps["APP-001"]["status"] == "Rejected" and apps["APP-001"]["notes"] == "Position filled"
    assert apps["APP-001"]["updated_by"] == "user" and apps["APP-002"]["status"] == "Waiting for Reply"
    assert apps["APP-003"]["gmail_thread_ids"] == [] and apps["APP-005"]["gmail_thread_ids"] == ["thread-5", "thread-9"]
    assert sql_do(database, "select app_code from emails where gmail_message_id in ('m-old', 'm-new')") == [("APP-005",)] * 2
    assert sql_do(database, "select count(*) from activity_log where changes ? 'repair'") == [(len(APPLIED),)]
    assert sql_do(database, "select actor from activity_log where changes ? 'status' "
                  "and action = 'updated' and app_code = 'APP-001'") == [("user",)]
    assert sql_do(database, "select status, resolved_at is not null from review_items where gmail_message_id = 'm-open'") \
        == [("dismissed", True)]
    applied = snapshot(database)

    assert run.apply() == 0 and snapshot(database) == applied  # the same plan once more
    again = run.dry()
    assert again["changes"] == [] and set(again["done"]) == APPLIED
    assert run.apply() == 0 and snapshot(database) == applied and len(list(run.backups.iterdir())) == 1

    folder = run.backup()
    capsys.readouterr()
    assert run.restore(folder) == 0 and snapshot(database) == applied  # only shows
    assert "Add --apply" in capsys.readouterr().out
    assert run.restore(folder, "--apply") == 0
    assert snapshot(database) == before  # all rows, the token and the code counter too
    assert run.restore(folder, "--apply") == 0 and snapshot(database) == before
    for table in repair.TABLES:
        assert json.loads((folder / f"{table}.json").read_text(encoding="utf-8")) == before[table]


@postgres
@pytest.mark.parametrize("change", [
    "update applications set notes = 'mine' where app_code = 'APP-001'",
    "update emails set needs_review = false where gmail_message_id = 'm-open'",
    "update review_items set status = 'approved', resolved_at = now()",
    "insert into applications (user_id, app_code, company, role) select id, 'APP-090', 'Soylent', 'Chemist' from users",
])
def test_apply_stops_when_something_changed_after_the_dry_run(database, tmp_path, capsys, change):
    run = Run(tmp_path)
    run.dry()
    sql_do(database, change)
    before = snapshot(database)
    assert run.apply() == 1 and snapshot(database) == before and not run.backups.exists()
    assert "not what the dry run saw" in capsys.readouterr().err


@postgres
def test_apply_stops_when_there_is_no_backup(database, tmp_path, capsys, monkeypatch):
    run, before = Run(tmp_path), snapshot(database)
    run.dry()
    run.backups.write_text("a file, not a folder", encoding="utf-8")
    assert run.apply() == 1 and snapshot(database) == before
    run.backups.unlink()
    export = repair.export_backup.export

    def short(client, folder):  # a backup that lost a row
        counts = export(client, folder)
        (next(folder.iterdir()) / "emails.json").write_text("[]", encoding="utf-8")
        return counts

    monkeypatch.setattr(repair.export_backup, "export", short)
    assert run.apply() == 1 and snapshot(database) == before
    assert capsys.readouterr().err.count("the backup failed") == 2


@postgres
def test_an_error_halfway_changes_nothing(database, tmp_path, capsys):
    spec = copy.deepcopy(ITEMS)
    spec["mails"]["m-bounce"]["confidence"] = 100  # does not fit numeric(3,2): fails after other rows were written
    run, before = Run(tmp_path, spec), snapshot(database)
    run.dry()
    assert run.apply() == 1 and snapshot(database) == before  # the code counter too
    assert "rolled back" in capsys.readouterr().err


@postgres
def test_apply_needs_the_dry_run_and_the_host(database, tmp_path, capsys, monkeypatch):
    run, before = Run(tmp_path), snapshot(database)
    assert run.apply() == 1 and "run the dry run first" in capsys.readouterr().err
    run.dry()
    other = database.replace("host=127.0.0.1", "host=localhost.")  # the same server under a name that is not on the list
    assert other != database
    monkeypatch.setenv(ENV, other)
    assert run.apply() == 1 and run.apply("--host-confirm", "db.example.test") == 1
    said = capsys.readouterr()
    assert "host: localhost." in said.out and "--host-confirm localhost." in said.err and "password" not in said.out + said.err
    assert not run.backups.exists()
    assert run.apply("--host-confirm", "localhost.") == 0
    monkeypatch.setenv(ENV, database)
    assert snapshot(database) != before


@postgres
def test_restore_does_not_give_up_later_changes_unasked(database, tmp_path, capsys):
    run, before = Run(tmp_path), snapshot(database)
    run.dry()
    assert run.apply() == 0
    sql_do(database, "update applications set notes = 'after', updated_by = 'user' where app_code = 'APP-004'")
    sql_do(database, "insert into applications (user_id, company, role) select id, 'Vandelay', 'Importer' from users")
    changed = snapshot(database)
    capsys.readouterr()
    assert run.restore(run.backup(), "--apply") == 1 and snapshot(database) == changed
    said = capsys.readouterr()
    assert "added or changed after the repair" in said.out and "Vandelay, Importer" in said.out
    assert "--discard-later-changes" in said.err
    assert run.restore(run.backup(), "--apply", "--discard-later-changes") == 0
    after = snapshot(database)
    assert after == before and len(list(run.backups.iterdir())) == 2  # the state given up is kept too


@postgres
def test_somebody_elses_rows_are_neither_changed_nor_backed_up(database, tmp_path):
    """A second person with the same codes, message ids and companies."""
    with repair.psycopg.connect(database) as conn:
        other, = conn.execute("insert into users (email, status) values ('ana.finch@mail.example', 'active') returning id::text").fetchone()
        for app in APPS:
            repair._put(conn, "applications", {**app, "notes": "Walrusmint"}, other)
        for mid, row in {**STORED, "m-rej": ITEMS["mails"]["m-rej"]}.items():
            repair._put(conn, "emails", {**row, "gmail_message_id": mid, "summary": "Walrusmint"}, other)
        repair._put(conn, "review_items", {**OPEN_QUESTION, "reason": "Walrusmint"}, other)

    def of(person):
        with repair.connect(ENV, write=False) as conn:
            return repair.read_rows(repair.PgTables(conn, person or repair.owner_id(conn)), {**repair.RESTORE_TABLES, "app_code_counters": "user_id"})

    run, before, hers = Run(tmp_path), of(None), of(other)
    assert len(hers["applications"]) == 4 and len(hers["emails"]) == 3 and len(hers["activity_log"]) == 4
    run.dry()
    assert "Walrusmint" not in (run.out / "dry-run.md").read_text(encoding="utf-8")
    assert run.apply() == 0 and of(other) == hers and of(None) != before
    assert run.restore(run.backup(), "--apply") == 0 and of(other) == hers and of(None) == before
    for folder in run.backups.iterdir():
        for file in folder.iterdir():
            text = file.read_text(encoding="utf-8")
            assert "Walrusmint" not in text and other not in text and "ana.finch" not in text, file.name


# ---- a backup never lands in the repository -----------------------------------------------------------------------


@postgres
def test_no_backup_is_written_inside_the_repository(database, tmp_path, capsys, monkeypatch):
    repo = tmp_path / "repo"  # an invented one: whatever the code does, nothing real gets files
    repo.mkdir()
    monkeypatch.setattr(repair, "REPO", repo.resolve())
    run, before = Run(tmp_path), snapshot(database)
    run.dry()
    monkeypatch.chdir(repo)
    for inside in (str(repo / "backups"), "backups", "."):
        run.backups = Path(inside)
        assert run.apply() == 1 and snapshot(database) == before and not list(repo.iterdir()), inside
    assert capsys.readouterr().err.count("inside the repository") == 3
    run.backups = tmp_path / "backups"
    assert run.apply() == 0
    applied, folder = snapshot(database), run.backup()
    for more in (["--backup-dir", str(repo / "b")], ["--backup-dir", "b"]):
        assert run.restore(folder, "--apply", *more) == 1 and snapshot(database) == applied and not list(repo.iterdir())
    copied = shutil.copytree(folder, repo / "kept" / folder.name)  # the default is the backup folder's parent
    for given in (str(copied), f"kept/{folder.name}"):
        assert run.restore(given, "--apply") == 1 and snapshot(database) == applied
        assert [p.name for p in (repo / "kept").iterdir()] == [folder.name]
    assert capsys.readouterr().err.count("inside the repository") == 4


# ---- when the end of an apply goes wrong ----------------------------------------------------------------------------


def at_commit(url, table, body):
    """Something that happens while the transaction commits."""
    sql_do(url, f"create function public.at_commit() returns trigger language plpgsql as $$ begin {body} return null; end $$")
    sql_do(url, f"create constraint trigger at_commit after insert on {table} deferrable initially deferred "
                "for each row execute function public.at_commit()")


@postgres
def test_a_failed_commit_leaves_the_code_counter_where_it_was(database, tmp_path, capsys):
    at_commit(database, "activity_log", "raise exception 'refused';")
    run = Run(tmp_path)
    before = snapshot(database)
    run.dry()
    assert run.apply() == 1 and snapshot(database) == before
    said = capsys.readouterr().err
    assert "nothing changed" in said and "skip" not in said


@postgres
def test_a_code_somebody_else_took_is_not_handed_out_again(database, tmp_path, capsys):
    """The code the failed repair had taken is free again; whoever adds the next application gets it, and a repair after
    that gets the one behind it."""
    at_commit(database, "activity_log", "raise exception 'refused';")
    run, before = Run(tmp_path), snapshot(database)
    run.dry()
    assert run.apply() == 1 and snapshot(database) == before and "nothing changed" in capsys.readouterr().err
    sql_do(database, "drop trigger at_commit on activity_log")
    taken = sql_do(database, "insert into applications (user_id, company, role) select id, 'Vandelay', 'Importer' from users returning app_code")
    assert taken == [("APP-005",)]
    run.dry()
    assert run.apply() == 0
    assert sql_do(database, "select app_code, company from applications where app_code > 'APP-004' order by 1") == \
        [("APP-005", "Vandelay"), ("APP-006", "Soylent")]


@postgres
def test_a_connection_lost_while_writing_changes_nothing(database, tmp_path, capsys, monkeypatch):
    check = repair.check

    def cut(*args):  # the server drops the connection after the rows were written
        sql_do(database, "select pg_terminate_backend(pid) from pg_stat_activity "
                         "where datname = current_database() and pid <> pg_backend_pid()")
        return check(*args)

    run, before = Run(tmp_path), snapshot(database)
    run.dry()
    monkeypatch.setattr(repair, "check", cut)
    assert run.apply() == 1
    monkeypatch.setattr(repair, "check", check)
    assert snapshot(database) == before  # the code it had taken is given back too: the counter is a row like any other
    said = capsys.readouterr().err
    assert "nothing changed" in said and "not known" not in said


@postgres
def test_a_connection_lost_at_the_commit_says_that_the_outcome_is_not_known(database, tmp_path, capsys):
    at_commit(database, "activity_log", "perform pg_terminate_backend(pg_backend_pid());")
    run = Run(tmp_path)
    run.dry()
    assert run.apply() == 1
    said = capsys.readouterr().err
    assert "not known" in said and "dry run" in said and "nothing changed" not in said


@postgres
def test_a_failed_restore_does_not_wind_the_code_counter_back(database, tmp_path, capsys):
    run = Run(tmp_path)
    run.dry()
    assert run.apply() == 0
    at_commit(database, "emails", "raise exception 'refused';")
    applied = snapshot(database)
    assert run.restore(run.backup(), "--apply") == 1 and snapshot(database) == applied  # APP-005 is in use
    assert "nothing changed" in capsys.readouterr().err


@postgres
def test_restore_needs_the_host_as_apply_does(database, tmp_path, capsys, monkeypatch):
    run = Run(tmp_path)
    run.dry()
    assert run.apply() == 0
    applied = snapshot(database)
    monkeypatch.setenv(ENV, database.replace("host=127.0.0.1", "host=localhost."))
    assert run.restore(run.backup(), "--apply") == 1
    assert run.restore(run.backup(), "--apply", "--host-confirm", "db.example.test") == 1
    assert "--host-confirm localhost." in capsys.readouterr().err and len(list(run.backups.iterdir())) == 1
    monkeypatch.setenv(ENV, database)
    assert snapshot(database) == applied
    monkeypatch.setenv(ENV, database.replace("host=127.0.0.1", "host=localhost."))
    assert run.restore(run.backup(), "--apply", "--host-confirm", "localhost.") == 0
