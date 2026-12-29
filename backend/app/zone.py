"""Whose clock it is: the time zone of the person the current request or sync is working for.

"Today", weeks, reminders and the day an e-mail arrived are that person's dates, not the server's. The zone is held in
a context variable, so every request task and every sync thread has its own and one person's setting cannot reach
another's work. Ask `current()` when the date is needed, never at import time. Nothing set means DISPLAY_TZ.

A new thread starts with nothing set: whoever starts one for a person calls `use` in it first.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from zoneinfo import ZoneInfo

from .constants import DISPLAY_TZ

_DEFAULT = ZoneInfo(DISPLAY_TZ)
_current: ContextVar[ZoneInfo] = ContextVar("zone", default=_DEFAULT)


def _named(name: str | None) -> ZoneInfo:
    """A stored name that this machine does not know gives the default: a wrong day is better than a page that fails."""
    try:
        return ZoneInfo(name) if name else _DEFAULT
    except (KeyError, ValueError, OSError):  # unknown, malformed, or a folder such as "Asia"
        return _DEFAULT


def current() -> ZoneInfo:
    return _current.get()


def use(name: str | None) -> None:
    """Set the zone for the rest of the current context (one request task, one sync thread)."""
    _current.set(_named(name))


@contextmanager
def using(name: str | None):
    token = _current.set(_named(name))
    try:
        yield
    finally:
        _current.reset(token)
