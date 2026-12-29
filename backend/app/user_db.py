"""One person's view of the database: the only way request and sync code reaches anybody's data.

A UserDB is tied to one user when it is made. Every read, change and delete it builds carries that user_id and every
row it writes gets it, so code further out cannot leave the owner of a row out by accident. It reaches the tables that
hold a person's data and nothing else, never another table through an embedded select, and it refuses a row or a
change that names a user_id itself.

The database repeats the rule where it can: keys and the links between tables are (user_id, ...), so a link between two
people is refused there too.
"""
from typing import Any

OWNER_COLUMN = "user_id"
# The tables that hold a person's data, each with the column that (after user_id) makes a row unique.
KEYS = {
    "applications": "app_code",
    "emails": "gmail_message_id",
    "sync_state": "key",
    "review_items": "id",
    "activity_log": "id",
    "ai_usage": "id",
}


class UserDB:
    def __init__(self, client, user_id: str):
        if not user_id:
            raise ValueError("A user id is required")
        self._client = client
        self._user_id = str(user_id)

    @property
    def user_id(self) -> str:
        return self._user_id

    def table(self, name: str) -> "UserTable":
        if name not in KEYS:
            raise ValueError(f"{name!r} does not hold one person's data: it is not reached through a UserDB")
        return UserTable(self._client, name, self._user_id)


class UserTable:
    """The operations of the PostgREST builder, with the user already on them."""

    def __init__(self, client, name: str, user_id: str):
        self._client, self._name, self._user_id = client, name, user_id

    def _query(self):
        return self._client.table(self._name)

    def _mine(self, builder):
        return builder.eq(OWNER_COLUMN, self._user_id)

    def select(self, cols: str = "*", **kw: Any):
        if "(" in cols:  # an embedded table would be read without the user filter
            raise ValueError("A select may not name another table")
        return self._mine(self._query().select(cols, **kw))

    def update(self, values: dict[str, Any], **kw: Any):
        _not_named(values)
        return self._mine(self._query().update(values, **kw))

    def delete(self, **kw: Any):
        return self._mine(self._query().delete(**kw))

    def insert(self, rows: Any, **kw: Any):
        return self._query().insert(self._owned(rows), **kw)

    def upsert(self, rows: Any, on_conflict: str | None = None, ignore_duplicates: bool = False, **kw: Any):
        """A conflict is looked for among this user's rows only: user_id is part of every key."""
        columns = [c.strip() for c in (on_conflict or KEYS[self._name]).split(",")]
        if OWNER_COLUMN not in columns:
            columns.insert(0, OWNER_COLUMN)
        return self._query().upsert(
            self._owned(rows), on_conflict=",".join(columns), ignore_duplicates=ignore_duplicates, **kw
        )

    def _owned(self, rows: Any) -> Any:
        if isinstance(rows, dict):
            _not_named(rows)
            return {**rows, OWNER_COLUMN: self._user_id}
        return [self._owned(r) for r in rows]


def _not_named(row: dict[str, Any]) -> None:
    if OWNER_COLUMN in row:
        raise ValueError("user_id is set by the UserDB, never by the caller")
