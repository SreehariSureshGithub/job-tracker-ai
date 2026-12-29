"""Stops a running sync without leaving anything half done.

A sync writes in units: one mail (its e-mail row, application, review items, away line, dirty list) or one single write
(cursor, digest, ai_usage row). `stop` lets the unit in progress finish and lets no other one start, so that nothing is
written after a disconnect. Only this process's syncs can be reached; one elsewhere finds out from the connection record
(see sync.run_sync).
"""
import threading
import time
import weakref
from contextlib import contextmanager
from typing import Any, Iterator

STOP_SECONDS = 10.0  # how long a disconnect waits for a sync to end


class SyncStopped(BaseException):
    """Not an Exception, so that no `except Exception` around one mail or one log line can swallow it."""


def stopped_event() -> dict[str, Any]:
    return {"type": "stopped"}


class Gate:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.stopped = False
        self.ended = threading.Event()  # set when a registered sync has ended
        self._depth = 0  # units entered inside one another; only the thread holding the lock changes it

    @contextmanager
    def unit(self) -> Iterator[None]:
        """Writes that belong together. Never yield to a caller inside one: it would hold up `stop`."""
        with self.lock:
            if self.stopped and not self._depth:  # a unit that has started is finished, its inner writes included
                raise SyncStopped
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1

    def stop(self, timeout: float = STOP_SECONDS) -> None:
        """No unit starts from now on; returns when the one in progress is over."""
        self.stopped = True
        if self.lock.acquire(timeout=timeout):
            self.lock.release()

    def guard(self, events: Iterator[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        """`events` up to the stop, then one "stopped". The generator is closed, which releases the sync's lock. An error
        after the stop is the stop itself: Google refuses a token that has been withdrawn."""
        try:
            for event in events:
                if self.stopped:
                    break
                yield event
        except SyncStopped:
            pass
        except Exception:
            if not self.stopped:
                raise
        finally:
            events.close()
        if self.stopped:
            yield stopped_event()


class Gated:
    """`target` with each of the methods named in `writes` run as a unit of `gate`."""

    def __init__(self, target: Any, gate: Gate, writes: tuple[str, ...]):
        self._target, self._gate, self._writes = target, gate, writes

    def __getattr__(self, name: str) -> Any:
        found = getattr(self._target, name)
        if name not in self._writes:
            return found

        def gated(*args: Any, **kwargs: Any) -> Any:
            with self._gate.unit():
                return found(*args, **kwargs)

        return gated


class KeyedLocks:
    """One lock per key (a user id), so that one person's work never waits for another's. A lock is kept only while
    somebody holds a reference to it."""

    def __init__(self) -> None:
        self._locks: "weakref.WeakValueDictionary[str | None, Any]" = weakref.WeakValueDictionary()
        self._guard = threading.Lock()

    def get(self, key: str | None):
        with self._guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = self._locks[key] = threading.Lock()
            return lock


# ---- the syncs running now, by job key (the user id) ---------------------------------------------------------------

_lock = threading.Lock()
_running: dict[str, list[Gate]] = {}


@contextmanager
def registered(key: str) -> Iterator[Gate]:
    """A gate that `stop(key)` reaches for as long as the block runs. A sync registers BEFORE it reads the connection, so
    that a disconnect either is read or finds the gate."""
    gate = Gate()
    with _lock:
        _running.setdefault(key, []).append(gate)
    try:
        yield gate
    finally:
        with _lock:
            _running[key].remove(gate)
            if not _running[key]:
                del _running[key]
        gate.ended.set()


def stop(key: str, timeout: float = STOP_SECONDS) -> None:
    """Stop the syncs registered under `key` and give them `timeout` seconds to end."""
    with _lock:
        gates = list(_running.get(key, ()))
    deadline = time.monotonic() + timeout
    for gate in gates:
        gate.stop(max(0.0, deadline - time.monotonic()))
    for gate in gates:
        gate.ended.wait(max(0.0, deadline - time.monotonic()))
