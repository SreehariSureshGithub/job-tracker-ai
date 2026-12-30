"""A sync runs as a background job; the browser polls GET /sync/status for its progress.

Why not a stream: the production frontend reaches the API through a Vercel rewrite, and a long-lived stream through
that proxy is not guaranteed. A job also finishes when the tab is closed. The job consumes the same progress events the
sync always produced (start, listed, progress, ai_wait / ai_resume, warning, busy, error, stopped, done) and keeps the latest
state, so the page still shows progress, the rate-limit pause ("resuming in 0:42") and errors.

Jobs live in this process's memory, one per key (the user id in the real app, the visitor id in the demo). A restart
loses the job; the next sync picks up where the last one stopped (the sync itself is resumable and idempotent).
"""
from __future__ import annotations

import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator

from . import logs
from .sync_gate import SyncStopped

KEEP_FINISHED = timedelta(hours=1)


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Job:
    def __init__(self) -> None:
        self.id = secrets.token_hex(8)
        self.running = True
        self.started_at = _now()
        self.finished_at: datetime | None = None
        self.first_run = False
        self.queued = False  # waiting for its turn (see sync_turns)
        self.progress: dict[str, int] | None = None
        self.ai_wait: tuple[float, str] | None = None  # (monotonic deadline, reason)
        self.warning: str | None = None
        self.error: dict[str, Any] | None = None
        self.summary: dict[str, Any] | None = None
        self.away: list[dict[str, Any]] = []

    def apply(self, ev: dict[str, Any]) -> None:
        t = ev.get("type")
        self.queued = t == "queued"
        if t == "start":
            self.first_run = bool(ev.get("first_run"))
        elif t == "listed":
            self.progress = {"done": 0, "total": int(ev.get("total") or ev.get("relevant") or 0)}
        elif t == "progress":
            self.progress = {"done": int(ev["done"]), "total": int(ev["total"])}
        elif t == "ai_wait":
            self.ai_wait = (time.monotonic() + float(ev["seconds"]), ev.get("reason") or "minute")
        elif t == "ai_resume":
            self.ai_wait = None
        elif t in ("warning", "busy"):
            self.warning = ev.get("message")
        elif t == "stopped":  # Gmail was disconnected: nothing to report
            self.warning = None
        elif t == "error":
            self.error = {"message": ev.get("message") or "Sync failed", "reconnect_required": bool(ev.get("reconnect_required"))}
        elif t == "done":
            self.summary, self.away = ev.get("summary"), list(ev.get("away") or [])

    def public(self) -> dict[str, Any]:
        wait = None
        if self.ai_wait and self.running:
            left = max(0, round(self.ai_wait[0] - time.monotonic()))
            wait = {"seconds": left, "reason": self.ai_wait[1]} if left > 0 else None
        return {
            "id": self.id, "running": self.running, "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None, "first_run": self.first_run,
            "queued": self.queued and self.running, "progress": self.progress, "ai_wait": wait, "warning": self.warning, "error": self.error,
            "summary": self.summary, "away": self.away,
        }


class Jobs:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()

    def get(self, key: str) -> Job | None:
        with self.lock:
            return self.jobs.get(key)

    def forget(self, key: str) -> None:
        with self.lock:
            self.jobs.pop(key, None)

    def start(
        self, key: str, events: Callable[[], Iterator[dict[str, Any]]], *,
        on_error: Callable[[str, str | None], None] | None = None, on_done: Callable[[], None] | None = None,
        background: bool = True,
    ) -> tuple[Job, bool]:
        """(job, started). A job already running for this key is returned instead of starting a second one."""
        with self.lock:
            cutoff = _now() - KEEP_FINISHED
            for k in [k for k, j in self.jobs.items() if not j.running and j.finished_at and j.finished_at < cutoff]:
                del self.jobs[k]
            current = self.jobs.get(key)
            if current and current.running:
                return current, False
            job = self.jobs[key] = Job()

        def safely(fn, *args) -> None:
            try:
                fn(*args)
            except Exception as e:  # noqa: BLE001 - recording the outcome must not break the job
                logs.failure("recording the sync outcome", e)

        def run() -> None:
            try:
                for ev in events():
                    job.apply(ev)
                    if ev.get("type") == "error" and on_error:
                        safely(on_error, job.error["message"], None)
            except SyncStopped:  # nothing to record
                pass
            except Exception as e:  # noqa: BLE001 - reported to the page and the log, never raised into a thread
                eid = logs.failure("sync", e)
                job.error = {"message": f"Sync failed ({type(e).__name__}, error {eid}).", "reconnect_required": False}
                if on_error:
                    safely(on_error, job.error["message"], eid)
            else:
                if job.error is None and job.summary is not None and on_done:
                    safely(on_done)
            finally:
                job.ai_wait = None
                job.finished_at = _now()
                job.running = False

        if background:
            threading.Thread(target=run, name="sync", daemon=True).start()  # a thread name can reach a log
        else:
            run()
        return job, True


JOBS = Jobs()
