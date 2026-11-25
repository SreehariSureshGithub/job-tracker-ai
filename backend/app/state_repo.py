"""sync_state key/value store (app-owned table)."""
from datetime import datetime, timezone
from typing import Any

TABLE = "sync_state"

TOKEN_KEY = "gmail_refresh_token"


def get_state(client, key: str) -> Any | None:
    res = client.table(TABLE).select("value").eq("key", key).limit(1).execute()
    return res.data[0]["value"] if res.data else None


def set_state(client, key: str, value: Any) -> None:
    # sync_state has no updated_at trigger, so set it explicitly.
    client.table(TABLE).upsert(
        {"key": key, "value": value, "updated_at": datetime.now(timezone.utc).isoformat()}
    ).execute()
