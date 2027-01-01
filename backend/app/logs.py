"""Logging that never records personal data.

What may be logged: event names, exception TYPES, code locations (file:line in function), counts, error ids.
What is never logged: exception messages (database errors can quote row values), e-mail bodies, subjects, summaries,
addresses, tokens, keys, query strings (search text and company names travel in them).
"""
import logging
import os
import re
import secrets
import traceback

log = logging.getLogger("jobtracker")
_PERSON_PATH = re.compile(r"^(/people/)[^/]+")


def safe_path(path: str) -> str:
    """A request path as it may be logged: without the id of a person."""
    return _PERSON_PATH.sub(r"\1{id}", path)


class _NoQueryString(logging.Filter):
    """uvicorn's access log line is (client, method, path?query, http version, status): keep the path only."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            record.args = (args[0], args[1], safe_path(args[2].split("?", 1)[0]), args[3], args[4])
        return True


def setup() -> None:
    if not log.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
        log.propagate = False
    for library in ("requests_oauthlib", "oauthlib"):  # at DEBUG they write Google's whole answer, tokens included
        logging.getLogger(library).setLevel(logging.INFO)
    for library in ("httpx", "httpcore"):  # the database client: its request addresses can hold somebody's address
        logging.getLogger(library).setLevel(logging.WARNING)
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _NoQueryString) for f in access.filters):
        access.addFilter(_NoQueryString())


def where(exc: BaseException, limit: int = 6) -> str:
    """Where an exception happened, innermost last, as file:line in function (no messages, no values)."""
    frames = traceback.extract_tb(exc.__traceback__)[-limit:]
    return " < ".join(f"{os.path.basename(f.filename)}:{f.lineno} in {f.name}" for f in reversed(frames)) or "?"


def new_error_id() -> str:
    return secrets.token_hex(4)


def failure(what: str, exc: BaseException, error_id: str | None = None) -> str:
    """Log a failure safely and return its error id (shown to the user so the log line can be found)."""
    error_id = error_id or new_error_id()
    log.error("%s failed: %s at %s [error %s]", what, type(exc).__name__, where(exc), error_id)
    return error_id
