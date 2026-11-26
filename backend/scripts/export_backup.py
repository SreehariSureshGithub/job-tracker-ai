"""Read-only JSON export of every table, for a backup without the PostgreSQL client tools.

    cd backend && python -m scripts.export_backup ["E:\\Job Tracker Backups"]

Writes <folder>/<UTC timestamp>-api/<table>.json plus manifest.json (row counts). It only reads. The folder must be
outside the repository: the export holds real data. The Gmail token in sync_state stays encrypted.
The schema itself is in supabase/migrations/; restore by applying those, then inserting these rows (see README).
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from app.db import get_client

TABLES = {  # table -> primary key, for stable paging
    "applications": "app_code",
    "emails": "gmail_message_id",
    "review_items": "id",
    "activity_log": "id",
    "sync_state": "key",
    "ai_usage": "id",
}
PAGE = 1000
DEFAULT_DIR = Path(r"E:\Job Tracker Backups")


def export(client, folder: Path) -> dict[str, int]:
    repo = Path(__file__).resolve().parents[2]
    if repo == folder.resolve() or repo in folder.resolve().parents:
        raise SystemExit("Refusing to write a backup inside the repository.")
    out = folder / (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ") + "-api")
    out.mkdir(parents=True, exist_ok=False)
    counts = {}
    for table, pk in TABLES.items():
        rows, start = [], 0
        while True:
            page = client.table(table).select("*").order(pk).range(start, start + PAGE - 1).execute().data
            rows.extend(page)
            if len(page) < PAGE:
                break
            start += PAGE
        (out / f"{table}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        counts[table] = len(rows)
    (out / "manifest.json").write_text(json.dumps({"exported_at": datetime.now(timezone.utc).isoformat(), "rows": counts}, indent=1),
                                       encoding="utf-8")
    print(f"Backup written to {out}")
    return counts


if __name__ == "__main__":
    counts = export(get_client(), Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DIR)
    print(counts)
