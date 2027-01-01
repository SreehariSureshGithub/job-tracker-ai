"""Move the database to separate accounts, or back, one step at a time and checked.

    cd backend
    python -m scripts.migrate_accounts status --db-env NAME
    python -m scripts.migrate_accounts step1 --db-env NAME [--host-confirm HOST]                  # dry run
    python -m scripts.migrate_accounts step1 --db-env NAME --apply --backup-dir DIR [--host-confirm HOST]
    (step2, step3, back3, back2 and back1 the same way)

step1 and step2 are supabase/migrations/20261230*, step3 (joining and leaving) is 20261231*, back3, back2 and back1 are
supabase/rollbacks/. A dry run does everything, the checks included, and rolls back; it holds the same locks for that moment, so it asks for the host as an apply does.
Each run is one transaction: every table is read before and after, and a difference other than the one the step is for
means nothing is committed. --apply first writes a full backup and reads it back.

The connection string is read from the environment variable NAME and is never printed. The owner's address is read from
ALLOWED_EMAIL and is never printed either.
"""
import argparse
import sys
from pathlib import Path

import psycopg
from psycopg import sql

from app.config import get_settings
from scripts import repair_apply
from scripts.repair_apply import Stop

REPO = Path(__file__).resolve().parents[2]
PERSONAL = ("applications", "activity_log", "emails", "review_items", "sync_state", "ai_usage")  # in locking order
ADDED = ("users", "app_code_counters", "sessions", "sign_ins")
OLD_SESSIONS, OLD_SIGN_INS = "auth_sessions", "oauth_pending"  # keys in sync_state until step 2
# keys in sync_state that only step 3's backend knows
STEP_3_KEYS = ("gemini_key", "key_offer", "first_import", "welcome", "invite_sender", "invite_mail")

# The state of a database: 0 before the accounts, 1 after step 1, 2 after step 2, 3 after step 3.
NEEDS = {"step1": 0, "step2": 1, "step3": 2, "back3": 3, "back2": 2, "back1": 1}
ALREADY = {"step1": (1, 2, 3), "step2": (2, 3), "step3": (3,), "back3": (0, 1, 2), "back2": (0, 1), "back1": (0,)}
DESCRIBED = {0: "before the accounts (no users table)", 1: "after step 1", 2: "after step 2", 3: "after step 3"}
FILES = {
    "step1": REPO / "supabase" / "migrations" / "20261230010000_accounts_step_1.sql",
    "step2": REPO / "supabase" / "migrations" / "20261230020000_accounts_step_2.sql",
    "step3": REPO / "supabase" / "migrations" / "20261231010000_joining.sql",
    "back3": REPO / "supabase" / "rollbacks" / "joining_back.sql",
    "back2": REPO / "supabase" / "rollbacks" / "accounts_step_2_back.sql",
    "back1": REPO / "supabase" / "rollbacks" / "accounts_step_1_back.sql",
}
VERSIONS = {1: ("20261230010000", "accounts_step_1"), 2: ("20261230020000", "accounts_step_2"),
            3: ("20261231010000", "joining")}
# Rows of sync_state a step removes or rebuilds on purpose; everything else must come out as it went in.
REWRITTEN = {"step1": (), "step2": (OLD_SESSIONS, OLD_SIGN_INS), "step3": (), "back3": STEP_3_KEYS,
             "back2": (OLD_SESSIONS,), "back1": (OLD_SESSIONS,)}
OWNERS_COLUMN_CHANGES = ("step1", "back1")  # these add or drop user_id, so rows are compared without it


def _changed_columns(step: str, table: str) -> list[str]:
    """The columns a step adds, drops or rewrites on purpose: rows are compared without them."""
    if step in OWNERS_COLUMN_CHANGES:
        return ["user_id"]
    if table == "users" and step in ("step3", "back3"):
        return ["welcomed_at"]
    if table == "review_items" and step == "back3":  # mail that could not be read becomes an ordinary question
        return ["type", "status", "resolved_at"]
    return []


def state_of(conn) -> int:
    if conn.execute("select to_regclass('public.users') is null").fetchone()[0]:
        return 0
    held = conn.execute("select 1 from pg_constraint where conname = 'users_only_owner_until_step_2' "
                        "and conrelid = 'public.users'::regclass").fetchone()
    if held:
        return 1
    joining = conn.execute("select 1 from pg_attribute where attrelid = 'public.users'::regclass "
                           "and attname = 'welcomed_at' and not attisdropped").fetchone()
    return 3 if joining else 2


def tables(conn) -> list[str]:
    return [r[0] for r in conn.execute("select tablename from pg_tables where schemaname = 'public' order by 1")]


def contents(conn, step: str) -> dict[str, list[str]]:
    """Every row of every table as text, without what `step` changes on purpose."""
    out = {}
    for table in tables(conn):
        drop = _changed_columns(step, table)
        where, values = sql.SQL(""), [drop]
        if table == "sync_state" and REWRITTEN[step]:
            where, values = sql.SQL("where x.key <> all(%s)"), [drop, list(REWRITTEN[step])]
        query = sql.SQL("select (to_jsonb(x) - %s::text[])::text from public.{} x {} order by 1").format(
            sql.Identifier(table), where)
        out[table] = [r[0] for r in conn.execute(query, values)]
    return out


def sequence_position(conn) -> int:
    """The number of the last code the sequence handed out."""
    return conn.execute("select case when is_called then last_value else last_value - 1 end from app_code_seq").fetchone()[0]


def _require(true: bool, problem: str) -> None:
    if not true:
        raise Stop(f"the check after the step failed, nothing was written: {problem}")


def check(conn, step: str, before: dict, after: dict, numbers: int | None) -> None:
    """`numbers`: where the code sequence (step1) or the owner's counter (back1) stood before."""
    added = set(ADDED)
    if step == "step1":
        _require(set(after) == set(before) | added, "the set of tables is not the old one and the four new ones")
    elif step == "back1":
        _require(set(after) == set(before) - added, "the four new tables are not the only ones gone")
    else:
        _require(set(after) == set(before), "the set of tables changed")
    for table in set(before) & set(after):
        _require(before[table] == after[table], f"the rows of {table} are not what they were")
    if step == "step1":
        owners = conn.execute("select id from users").fetchall()
        _require(len(owners) <= 1 and all(
            r == ("owner", "active") for r in conn.execute("select role, status from users")), "users is not the owner alone")
        for table in PERSONAL:
            left = conn.execute(sql.SQL("select count(*) from {} where user_id is distinct from %s").format(
                sql.Identifier(table)), [owners[0][0] if owners else None]).fetchone()[0]
            _require(left == 0, f"{left} rows of {table} are not the owner's")
        if owners:
            counter = conn.execute("select last_number from app_code_counters").fetchall()
            _require(counter == [(numbers,)], "the owner's code counter does not stand where the sequence stood")
    if step == "step2":
        left = conn.execute("select count(*) from sync_state where key = any(%s)", [list(REWRITTEN[step])]).fetchone()[0]
        _require(left == 0, "the old sign-in rows are still there")
    if step == "step3":
        left = conn.execute("select count(*) from users u where welcomed_at is null and (role = 'owner' or exists "
                            "(select 1 from applications a where a.user_id = u.id))").fetchone()[0]
        _require(left == 0, "somebody who is set up already would see the welcome steps")
    if step == "back3":
        left = conn.execute("select count(*) from sync_state where key = any(%s)", [list(STEP_3_KEYS)]).fetchone()[0]
        _require(left == 0, "a Gemini key, a row of the welcome steps or one about the invitation e-mails is still there")
    if step == "back1":
        _require(sequence_position(conn) == numbers, "the code sequence does not stand where the owner's counter stood")


def _check_address(conn) -> None:
    """The live backend lets in only its own ALLOWED_EMAIL, so whoever is signed in there now is that address. If the one
    here is another, every row would be given to an owner who cannot sign in."""
    rows = conn.execute("select value from sync_state where key = %s", [OLD_SESSIONS]).fetchone()
    signed_in = {str(s.get("email") or "").lower() for s in ((rows[0] if rows else {}).get("sessions") or {}).values()}
    address = get_settings().allowed_email.strip().lower()
    if signed_in and address and address not in signed_in:
        raise Stop("ALLOWED_EMAIL here is not the address of anybody signed in to the live app: it would give every row "
                   "to the wrong owner. Set it to the value the backend has, then run this again.")


def _record(conn, step: str) -> None:
    """Keep Supabase's own list of applied migrations in step, where there is one."""
    if conn.execute("select to_regclass('supabase_migrations.schema_migrations') is null").fetchone()[0]:
        return
    version, name = VERSIONS[int(step[-1])]
    if step.startswith("back"):
        conn.execute("delete from supabase_migrations.schema_migrations where version = %s", [version])
    else:
        conn.execute("insert into supabase_migrations.schema_migrations (version, name) values (%s, %s) "
                     "on conflict (version) do nothing", [version, name])


def status(variable: str) -> None:
    with repair_apply.connect(variable, write=False) as conn:
        state = state_of(conn)
        print(f"Database at {conn.info.host}: {DESCRIBED[state]}.")
        if state:
            print(f"People on the list: {conn.execute('select count(*) from users').fetchone()[0]}.")
        for table in PERSONAL:
            rows = conn.execute(sql.SQL("select count(*) from {}").format(sql.Identifier(table))).fetchone()[0]
            print(f"  {table}: {rows} rows")


def run(step: str, variable: str, *, apply: bool, backup_dir: Path | None, host_confirm: str | None) -> None:
    if apply:
        repair_apply.outside_repo(backup_dir)
    with repair_apply.connect(variable, write=True) as conn:
        conn.rollback()  # each statement sees what was committed before the locks were taken
        conn.isolation_level = psycopg.IsolationLevel.READ_COMMITTED
        conn.execute("set local time zone 'UTC'")
        repair_apply.check_host(conn.info, host_confirm)
        if conn.info.server_version < 150000:
            raise Stop("this needs PostgreSQL 15 or later")
        state = state_of(conn)
        if state in ALREADY[step]:
            print(f"Nothing to do for {step}: the database is {DESCRIBED[state]}. Nothing was changed.")
            return
        if state != NEEDS[step]:
            raise Stop(f"{step} does not fit: the database is {DESCRIBED[state]}. Nothing was changed.")

        conn.execute("set local lock_timeout = '5s'")
        present = tables(conn)
        conn.execute(sql.SQL("lock table {} in access exclusive mode").format(sql.SQL(", ").join(
            sql.Identifier("public", t) for t in (*PERSONAL, *ADDED) if t in present)))
        state = state_of(conn)  # again under the lock: somebody else may have run it meanwhile
        if state != NEEDS[step]:
            raise Stop(f"the database changed while waiting for it: it is now {DESCRIBED[state]}. Nothing was changed.")
        if step == "step1":
            _check_address(conn)
        before = contents(conn, step)
        numbers = (sequence_position(conn) if step == "step1" else
                   conn.execute("select coalesce(max(last_number), 0) from app_code_counters").fetchone()[0]
                   if step == "back1" else None)
        if apply:
            print(f"Backup: {repair_apply.backup(conn, backup_dir)}")
        committing = False
        try:
            conn.execute("select set_config('appltrack.owner_email', %s, true)", [get_settings().allowed_email.strip()])
            conn.execute(FILES[step].read_text(encoding="utf-8"))
            _record(conn, step)
            check(conn, step, before, contents(conn, step), numbers)
            print("Checked: " + ", ".join(f"{t} {len(rows)}" for t, rows in sorted(before.items())) + " rows unchanged.")
            if not apply:
                conn.rollback()
                print(f"Dry run of {step}: it ran and passed its checks, and was rolled back. Nothing changed. "
                      "Add --apply and --backup-dir to do it.")
                return
            committing = True
            conn.commit()
        except psycopg.Error as error:
            if committing and repair_apply._lost(conn):
                raise Stop(f"the connection was lost while committing ({type(error).__name__}): whether {step} was applied "
                           "is not known. Run status.") from error
            raise
        print(f"{step} is applied: the database is now {DESCRIBED[state_of(conn)]}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Separate accounts: database steps. A dry run unless --apply.")
    parser.add_argument("command", choices=["status", "step1", "step2", "step3", "back3", "back2", "back1"])
    parser.add_argument("--db-env", metavar="NAME", required=True, help="environment variable with the connection string")
    parser.add_argument("--apply", action="store_true", help="commit (without it everything is rolled back)")
    parser.add_argument("--host-confirm", metavar="HOST", help="needed for a database that is not local")
    parser.add_argument("--backup-dir", type=Path, help="with --apply: where the backup goes, outside the repository")
    args = parser.parse_args(argv)
    if args.apply and not args.backup_dir:
        parser.error("--apply needs --backup-dir")
    try:
        if args.command == "status":
            status(args.db_env)
        else:
            run(args.command, args.db_env, apply=args.apply, backup_dir=args.backup_dir, host_confirm=args.host_confirm)
    except Stop as e:
        print(f"STOPPED: {e}", file=sys.stderr)
        return 1
    except psycopg.Error as e:  # the first line only: the detail can hold a row, and a row can hold an address
        said = e.diag.message_primary or type(e).__name__
        print(f"STOPPED, rolled back, nothing changed: {type(e).__name__}: {said}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
