"""sync_state key/value store (app-owned table)."""
from datetime import datetime, timezone
from typing import Any

TABLE = "sync_state"

TOKEN_KEY = "gmail_refresh_token"
KEY_LAST_ERROR = "last_sync_error"


def get_state(client, key: str) -> Any | None:
    res = client.table(TABLE).select("value").eq("key", key).limit(1).execute()
    return res.data[0]["value"] if res.data else None


def set_state(client, key: str, value: Any) -> None:
    # sync_state has no updated_at trigger, so set it explicitly.
    client.table(TABLE).upsert(
        {"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()}
    ).execute()


def change_state(client, key: str, value: Any) -> None:
    """Only if there is such a row: what was deleted meanwhile stays deleted."""
    client.table(TABLE).update({"value": value, "updated_at": datetime.now(timezone.utc).isoformat()}).eq("key", key).execute()


def delete_state(client, key: str) -> None:
    client.table(TABLE).delete().eq("key", key).execute()


def set_states(client, values: dict[str, Any]) -> None:
    """Several keys in one statement: all are written or none."""
    now = datetime.now(timezone.utc).isoformat()
    client.table(TABLE).upsert([{"key": k, "value": v, "updated_at": now} for k, v in values.items()]).execute()
