"""Put a full export (scripts/export_backup.py) back into an EMPTY database. A dry run unless --apply is given.

    1. make the empty database from supabase/migrations/: all files for a backup that has users.json; only the files
       before 20261230 for one that has none (a backup from before the accounts)
    2. cd backend
       python -m scripts.restore_backup BACKUP_FOLDER --db-env NAME [--apply] [--host-confirm HOST]

It refuses a database that holds any row, so it cannot overwrite or mix anything. One transaction: the rows are written
with the triggers off (so that no time stamp moves and no history is invented), compared with the files, and only then
committed. Sign-ins are not in a backup: everybody signs in again. To take back one repair instead, use
scripts/repair_apply.py --restore. The connection string is read from the environment variable NAME and never printed.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from scripts import export_backup, repair_apply
from scripts.migrate_accounts import ADDED, OLD_SESSIONS, OLD_SIGN_INS, PERSONAL, state_of, tables
from scripts.repair_apply import Stop


def load(folder: Path) -> dict[str, list[dict]]:
    """{table: rows}, in the order they can be inserted."""
    try:
        counts = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["rows"]
        wanted = export_backup.TABLES if "users" in counts else export_backup.TABLES_BEFORE_ACCOUNTS
        rows = {t: json.loads((folder / f"{t}.json").read_text(encoding="utf-8")) for t in wanted}
    except (OSError, ValueError, KeyError) as e:
        raise Stop(f"{folder} is not a complete backup: {e}") from e
    if set(counts) != set(rows) or any(len(rows[t]) != counts[t] for t in rows):
        raise Stop(f"{folder}: the files do not hold the rows its manifest counts")
    return rows


def _columns(conn, table: str, rows: list[dict]) -> sql.Composed:
    """The backup's columns, without those the database computes itself."""
    computed = {r[0] for r in conn.execute(
        "select attname from pg_attribute where attrelid = %s::regclass and attgenerated <> ''", ["public." + table])}
    return sql.SQL(", ").join(map(sql.Identifier, [c for c in rows[0] if c not in computed]))


def _insert(conn, table: str, rows: list[dict]) -> None:
    names = {"t": sql.Identifier(table), "cols": _columns(conn, table, rows)}
    source = sql.SQL("select {cols} from jsonb_populate_recordset(null::{t}, %s)").format(**names)
    conn.execute(sql.SQL("insert into {t} ({cols}) overriding system value {source}").format(source=source, **names),
                 [Jsonb(rows)])
    missing = conn.execute(sql.SQL("select count(*) from ({source} except all select {cols} from {t}) x").format(
        source=source, **names), [Jsonb(rows)]).fetchone()[0]
    held = conn.execute(sql.SQL("select count(*) from {}").format(sql.Identifier(table))).fetchone()[0]
    if missing or held != len(rows):
        raise Stop(f"the rows of {table} are not the backup's after writing them, nothing was written")


def _welcome(rows: dict[str, list[dict]]) -> None:
    """A backup from before step 3: whoever was set up then does not see the welcome steps, as in the migration."""
    set_up = ({a["user_id"] for a in rows["applications"]}
              | {s["user_id"] for s in rows["sync_state"] if s["key"] == "gmail_connection"})
    now = datetime.now(timezone.utc).isoformat()
    for user in rows["users"]:
        user["welcomed_at"] = now if user["role"] == "owner" or user["id"] in set_up else None


def _move_counters(conn, rows: dict[str, list[dict]]) -> None:
    """Sequences do not roll back, so only once everything else is checked."""
    for table in ("review_items", "activity_log", "ai_usage"):
        if rows[table]:
            conn.execute("select setval(pg_get_serial_sequence(%s, 'id'), %s)", [table, max(r["id"] for r in rows[table])])
    if "users" not in rows:  # before the accounts the codes came from a sequence, and the export does not hold it
        highest = max((int(a["app_code"].split("-")[1]) for a in rows["applications"]), default=0)
        conn.execute("select setval('app_code_seq', %s, %s)", [highest or 1, bool(highest)])


def restore(folder: Path, variable: str, *, apply: bool, host_confirm: str | None) -> None:
    rows = load(folder)
    with repair_apply.connect(variable, write=True) as conn:
        repair_apply.check_host(conn.info, host_confirm)
        present = tables(conn)
        conn.execute(sql.SQL("lock table {} in access exclusive mode").format(sql.SQL(", ").join(
            sql.Identifier("public", t) for t in (*PERSONAL, *ADDED) if t in present)))
        state = state_of(conn)
        if ("users" in rows) != bool(state):
            raise Stop("the backup and the database do not fit: a backup with users.json goes into a database with all "
                       "migrations, one without it into a database with the migrations before 20261230 only")
        for table in present:
            if conn.execute(sql.SQL("select exists (select 1 from {})").format(sql.Identifier(table))).fetchone()[0]:
                raise Stop(f"the database is not empty ({table} holds rows): nothing was written")
        if state >= 2:  # step 2 removed these, so they do not come back
            rows["sync_state"] = [r for r in rows["sync_state"] if r["key"] not in (OLD_SESSIONS, OLD_SIGN_INS)]
        if state == 3 and rows["users"] and "welcomed_at" not in rows["users"][0]:
            _welcome(rows)
        for table, held in rows.items():
            if held:
                conn.execute(sql.SQL("alter table {} disable trigger user").format(sql.Identifier(table)))
                _insert(conn, table, held)
                conn.execute(sql.SQL("alter table {} enable trigger user").format(sql.Identifier(table)))
        counted = ", ".join(f"{t} {len(held)}" for t, held in rows.items())
        if not apply:
            conn.rollback()
            print(f"Dry run: these rows fit and were rolled back ({counted}). Add --apply to restore.")
            return
        _move_counters(conn, rows)
        conn.commit()
    print(f"Restored: {counted}.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Restore a full export into an empty database. A dry run unless --apply.")
    parser.add_argument("folder", type=Path, metavar="BACKUP_FOLDER")
    parser.add_argument("--db-env", metavar="NAME", required=True, help="environment variable with the connection string")
    parser.add_argument("--apply", action="store_true", help="commit (without it everything is rolled back)")
    parser.add_argument("--host-confirm", metavar="HOST", help="needed for a database that is not local")
    args = parser.parse_args(argv)
    try:
        restore(args.folder, args.db_env, apply=args.apply, host_confirm=args.host_confirm)
    except Stop as e:
        print(f"STOPPED: {e}", file=sys.stderr)
        return 1
    except psycopg.Error as e:  # the first line only: the detail can hold a row
        said = e.diag.message_primary or type(e).__name__
        print(f"STOPPED, rolled back, nothing changed: {type(e).__name__}: {said}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
