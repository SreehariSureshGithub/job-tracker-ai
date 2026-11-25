"""ai_usage (app-owned): one row per Gemini HTTP request, successful or not."""
from datetime import datetime
from typing import Any

TABLE = "ai_usage"
_PAGE = 1000


class SupabaseUsage:
    def __init__(self, client):
        self.c = client

    def log(
        self,
        *,
        model: str,
        purpose: str,
        gmail_message_id: str | None,
        tokens_in: int | None,
        tokens_out: int | None,
        latency_ms: int | None,
        success: bool,
        error: str | None,
    ) -> None:
        self.c.table(TABLE).insert(
            {
                "model": model,
                "purpose": purpose,
                "gmail_message_id": gmail_message_id,
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "latency_ms": latency_ms,
                "success": success,
                "error": (error or None) and error[:300],
            }
        ).execute()

    def count_since(self, since: datetime) -> int:
        res = self.c.table(TABLE).select("id", count="exact").gte("called_at", since.isoformat()).limit(1).execute()
        return int(res.count or 0)

    def calls_since(self, since: datetime) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        start = 0
        while True:
            res = (
                self.c.table(TABLE)
                .select("called_at,success,tokens_in,tokens_out,error")
                .gte("called_at", since.isoformat())
                .order("called_at")
                .range(start, start + _PAGE - 1)
                .execute()
            )
            rows.extend(res.data)
            if len(res.data) < _PAGE:
                return rows
            start += _PAGE
