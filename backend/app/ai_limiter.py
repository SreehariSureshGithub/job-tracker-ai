"""Gemini rate limiter (spec section 8): per-minute calls in memory, per-day calls from ai_usage, the day resetting at
midnight America/Los_Angeles. Pure and clock-injectable. The process-wide instance lives in ai.py."""
import threading
import time
from collections import deque
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

LA = ZoneInfo("America/Los_Angeles")
DUBAI = ZoneInfo("Asia/Dubai")
WINDOW_SECONDS = 60.0


def day_start_utc(now_utc: datetime) -> datetime:
    """Start (UTC) of the current Los Angeles day."""
    la = now_utc.astimezone(LA)
    return datetime.combine(la.date(), dtime.min, tzinfo=LA).astimezone(timezone.utc)


def next_reset_utc(now_utc: datetime) -> datetime:
    """The next Los Angeles midnight (UTC)."""
    la_day: date = now_utc.astimezone(LA).date()
    return datetime.combine(la_day + timedelta(days=1), dtime.min, tzinfo=LA).astimezone(timezone.utc)


def la_date(ts: datetime) -> date:
    return ts.astimezone(LA).date()


class Limiter:
    def __init__(self, rpm: int, rpd: int, clock=time.time):
        self.rpm, self.rpd, self.clock = rpm, rpd, clock
        self._calls: deque[float] = deque()
        self._day: date | None = None
        self._used_today = 0
        self._lock = threading.Lock()

    # -- time helpers
    def _now(self) -> datetime:
        return datetime.fromtimestamp(self.clock(), tz=timezone.utc)

    def day_started_at(self) -> datetime:
        return day_start_utc(self._now())

    def resets_at(self) -> datetime:
        return next_reset_utc(self._now())

    # -- daily budget (loaded from ai_usage; the day rolls over by itself)
    def load_today(self, used: int) -> None:
        with self._lock:
            self._day, self._used_today = la_date(self._now()), used

    def _rollover(self) -> None:
        today = la_date(self._now())
        if self._day != today:
            self._day, self._used_today = today, 0

    def used_today(self) -> int:
        with self._lock:
            self._rollover()
            return self._used_today

    def daily_exhausted(self) -> bool:
        return self.rpd <= 0 or self.used_today() >= self.rpd

    def remaining_today(self) -> int:
        return max(0, self.rpd - self.used_today())

    # -- per-minute window
    def minute_wait(self) -> float:
        """Seconds to wait before another call fits in the per-minute limit (0 when free)."""
        with self._lock:
            now = self.clock()
            while self._calls and now - self._calls[0] >= WINDOW_SECONDS:
                self._calls.popleft()
            if self.rpm <= 0 or len(self._calls) < self.rpm:
                return 0.0
            return max(0.0, self._calls[0] + WINDOW_SECONDS - now) + 0.05

    def record_call(self) -> None:
        """Every HTTP request counts, successful or not."""
        with self._lock:
            self._rollover()
            self._calls.append(self.clock())
            self._used_today += 1
