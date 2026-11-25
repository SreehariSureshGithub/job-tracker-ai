"""The ONLY place that writes to the `applications` table.

Every write sets `updated_by` explicitly. The `applications_log_change` trigger attributes the change to
`new.updated_by`; if an UPDATE omitted it, the previous value (e.g. 'claude') would be carried over and the
change would be logged against the wrong actor.

Updates are optimistic-concurrency checked in a single statement
(`UPDATE ... WHERE app_code = $1 AND updated_at = $2`), never read-then-write.
"""
from typing import Any

from .constants import APP_ACTORS

TABLE = "applications"

# Columns a writer may set. app_code (sequence default), created_at, updated_at (trigger) and
# updated_by (set by this module) are deliberately absent.
WRITABLE_COLUMNS = frozenset(
    {
        "date_applied",
        "company",
        "role",
        "location",
        "platform",
        "job_ref",
        "contact",
        "status",
        "last_update_date",
        "latest_reply_summary",
        "notes",
        "gmail_thread_ids",
        "follow_up_count",
        "last_follow_up_date",
        "status_locked",
        "interview_at",
    }
)


def _check_actor(actor: str) -> None:
    if actor not in APP_ACTORS:
        raise ValueError(f"actor must be one of {APP_ACTORS}, got {actor!r}")


def _check_columns(data: dict[str, Any]) -> None:
    unknown = set(data) - WRITABLE_COLUMNS
    if unknown:
        raise ValueError(f"Columns not writable via the app: {sorted(unknown)}")


def insert_application(client, data: dict[str, Any], *, actor: str) -> dict[str, Any]:
    """Insert a new application. app_code comes from the DB sequence; never pass it."""
    _check_actor(actor)
    _check_columns(data)
    payload = {**data, "updated_by": actor}
    res = client.table(TABLE).insert(payload).execute()
    return res.data[0]


def update_application(
    client,
    app_code: str,
    changes: dict[str, Any],
    *,
    expected_updated_at: str,
    actor: str,
) -> dict[str, Any] | None:
    """Update only the given columns, atomically, if the row is unchanged since it was read.

    Returns the updated row, or None when 0 rows matched (row changed in between, or does not exist).
    """
    _check_actor(actor)
    _check_columns(changes)
    if not changes:
        raise ValueError("No changes to write")
    if not expected_updated_at:
        raise ValueError("expected_updated_at is required for optimistic concurrency")
    payload = {**changes, "updated_by": actor}
    res = (
        client.table(TABLE)
        .update(payload)
        .eq("app_code", app_code)
        .eq("updated_at", expected_updated_at)
        .execute()
    )
    return res.data[0] if res.data else None


# ---- reads -------------------------------------------------------------------------------------------------

_PAGE = 1000


def fetch_all_applications(client) -> list[dict[str, Any]]:
    """Read every application (tens to low thousands of rows for a single-user tracker)."""
    rows: list[dict[str, Any]] = []
    start = 0
    while True:
        res = client.table(TABLE).select("*").order("app_code").range(start, start + _PAGE - 1).execute()
        rows.extend(res.data)
        if len(res.data) < _PAGE:
            return rows
        start += _PAGE


def get_application(client, app_code: str) -> dict[str, Any] | None:
    res = client.table(TABLE).select("*").eq("app_code", app_code).limit(1).execute()
    return res.data[0] if res.data else None
