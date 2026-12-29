"""At most MAX_RUNNING syncs at once in this process: first come, first served, never two of one person.

The others wait, each with its gate already registered, so that a disconnect or a block reaches a waiting sync too: it
leaves the queue without having read anything. Nothing here says how many are waiting, or whose.
"""
import threading
from typing import Any, Iterator

from .sync_gate import Gate, SyncStopped

MAX_RUNNING = 2
POLL_SECONDS = 0.1  # how soon a waiting sync notices that it was stopped

_changed = threading.Condition()
_waiting: list["Turn"] = []  # oldest first
_running: set[str] = set()  # user ids


class Turn:
    """One sync's place in the line, given up when the block ends, whether it was reached or not."""

    def __init__(self, user_id: str):
        self.user_id = user_id
        self.held = False

    def __enter__(self) -> "Turn":
        with _changed:
            _waiting.append(self)
        return self

    def __exit__(self, *exc: object) -> None:
        with _changed:
            if self.held:
                _running.discard(self.user_id)
            else:
                _waiting.remove(self)
            _changed.notify_all()

    def _take(self) -> bool:
        """Is it this one's turn? Call with _changed held."""
        if len(_running) >= MAX_RUNNING or next((t for t in _waiting if t.user_id not in _running), None) is not self:
            return False
        _waiting.remove(self)
        _running.add(self.user_id)
        self.held = True
        _changed.notify_all()
        return True

    def wait(self, gate: Gate) -> Iterator[dict[str, Any]]:
        """Returns when the sync may start. While it waits: one "queued" event, then "turn" when the wait is over.
        Raises SyncStopped if `gate` is stopped first."""
        queued = False
        while True:
            with _changed:
                if gate.stopped:
                    raise SyncStopped
                if self._take():
                    break
                if queued:
                    _changed.wait(POLL_SECONDS)
            if not queued:
                queued = True
                yield {"type": "queued"}  # outside the lock: the caller may take its time
        if queued:
            yield {"type": "turn"}
