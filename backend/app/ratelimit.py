"""Sliding-window rate limits kept in process memory (the demo's per-visitor limits and the real sign-in routes)."""
import threading
import time
from collections import deque


class Limiter:
    """Sliding-window counters: (key, rule) -> recent hit times."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.hits: dict[tuple[str, str], deque] = {}
        self.lock = threading.Lock()

    def allow(self, key: str, rule: str, limit: int, window: float) -> float | None:
        """None when allowed (and counted); otherwise seconds until the next hit would be allowed."""
        now = self.clock()
        with self.lock:
            q = self.hits.setdefault((key, rule), deque())
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                return max(1.0, window - (now - q[0]))
            q.append(now)
            if len(self.hits) > 50_000:  # keep memory bounded on a long-lived process
                for k in [k for k, v in self.hits.items() if not v or now - v[-1] > 3600][:25_000]:
                    del self.hits[k]
            return None

    def forget(self, key: str) -> None:
        with self.lock:
            for k in [k for k in self.hits if k[0] == key]:
                del self.hits[k]


def client_ip(headers, peer: str | None) -> str:
    """The address the host's proxy saw. Render appends the client address as the LAST X-Forwarded-For entry."""
    xff = headers.get("x-forwarded-for")
    if xff:
        return xff.split(",")[-1].strip()
    return peer or "unknown"
