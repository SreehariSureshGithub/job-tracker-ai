"""Read-only JSON export of every table, for a backup without the PostgreSQL client tools.

    cd backend && python -m scripts.export_backup ["E:\\Job Tracker Backups"]

Writes <folder>/<UTC timestamp>-api/<table>.json plus manifest.json (row counts). It only reads. The folder must be
outside the repository: the export holds real data, everybody's. The tokens in sync_state (reading Gmail, sending the
invitations) stay encrypted.
Works on the schema before the accounts migration too, since a release starts with a backup.

`sessions` and `sign_ins` are left out on purpose: they are sign-ins that are live or under way (PKCE verifiers
included), they are worth nothing after a restore, and putting old ones back would revive devices that were signed out.
After a restore everybody signs in again.
People's own Gemini keys are left out as well: a key is its owner's to give, and a copy of it would outlive "Remove key".

To restore: python -m scripts.restore_backup (into an empty database made from supabase/migrations/).
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from postgrest.exceptions import APIError

from app.db import system_client

# table -> the columns that make a row unique, for stable paging. In the order a restore can insert them.
TABLES = {
    "users": ("id",),
    "app_code_counters": ("user_id",),
    "applications": ("user_id", "app_code"),
    "emails": ("user_id", "gmail_message_id"),
    "review_items": ("id",),
    "activity_log": ("id",),
    "sync_state": ("user_id", "key"),
    "ai_usage": ("id",),
}
# The same before accounts step 1: no people, and every key without one.
TABLES_BEFORE_ACCOUNTS = {
    "applications": ("app_code",),
    "emails": ("gmail_message_id",),
    "review_items": ("id",),
    "activity_log": ("id",),
    "sync_state": ("key",),
    "ai_usage": ("id",),
}
GEMINI_KEY = "gemini_key"  # the sync_state rows that are never in a backup
PAGE = 1000
DEFAULT_DIR = Path(r"E:\Job Tracker Backups")


def tables_for(client) -> dict[str, tuple[str, ...]]:
    """What this database holds. Only "there is no users table" means the old schema: any other failure stops the export,
    so that a backup never leaves people out without saying so."""
    if ask := getattr(client, "has_table", None):
        return TABLES if ask("users") else TABLES_BEFORE_ACCOUNTS
    try:
        client.table("users").select("id").range(0, 0).execute()
    except APIError as e:
        if e.code not in ("PGRST205", "42P01"):
            raise
        return TABLES_BEFORE_ACCOUNTS
    return TABLES


def kept(table: str, row: dict) -> bool:
    return not (table == "sync_state" and row["key"] == GEMINI_KEY)


def rows_of(client, table: str, order: tuple[str, ...]) -> list[dict]:
    rows: list[dict] = []
    read = 0
    while True:
        query = client.table(table).select("*")
        for column in order:
            query = query.order(column)
        page = query.range(read, read + PAGE - 1).execute().data
        read += len(page)
        rows.extend(r for r in page if kept(table, r))
        if len(page) < PAGE:
            return rows


def export(client, folder: Path) -> dict[str, int]:
    repo = Path(__file__).resolve().parents[2]
    if repo == folder.resolve() or repo in folder.resolve().parents:
        raise SystemExit("Refusing to write a backup inside the repository.")
    tables = tables_for(client)
    out = folder / (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ") + "-api")
    out.mkdir(parents=True, exist_ok=False)
    counts = {}
    for table, order in tables.items():
        rows = rows_of(client, table, order)
        (out / f"{table}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        counts[table] = len(rows)
    (out / "manifest.json").write_text(json.dumps({"exported_at": datetime.now(timezone.utc).isoformat(), "rows": counts}, indent=1),
                                       encoding="utf-8")
    print(f"Backup written to {out}")
    return counts


if __name__ == "__main__":
    counts = export(system_client(), Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DIR)
    print(counts)
