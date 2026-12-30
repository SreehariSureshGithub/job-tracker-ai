"""The ids of review items and history rows as a browser sees them.

Both tables number their rows with one counter for everybody, so the gap between two of one's own ids would tell how
much the others do. What leaves the server is the id enciphered for one person and one table: a Feistel network on
ID_BITS bits with HMAC-SHA256 round functions. It is reversible without storing anything, stays a number that
JavaScript holds exactly, and says nothing about order or distance. The database and the stored read marks keep the
raw ids; only the routers translate.
"""
import hashlib
import hmac
import re

from .config import get_settings

REVIEW, LOG = "review", "log"
ID_BITS = 52
LIMIT = 1 << ID_BITS
_HALF = ID_BITS // 2
_MASK = (1 << _HALF) - 1
_ROUNDS = 8
_LABEL = b"appltrack/public-ids/v1"  # this use of SESSION_SECRET, apart from every other
_KEY = re.compile(rf"({REVIEW}|{LOG}):([0-9]+)")  # "review:12", as notifications and the activity feed name rows


def _key(kind: str, user_id: str) -> bytes:
    """One key per person and table. Without a SESSION_SECRET (the demo, localhost) there is nobody to hide from."""
    return hmac.digest(get_settings().session_secret.encode(), b"\0".join([_LABEL, kind.encode(), user_id.encode()]),
                       hashlib.sha256)


def _round(key: bytes, number: int, half: int) -> int:
    return int.from_bytes(hmac.digest(key, bytes([number]) + half.to_bytes(4, "big"), hashlib.sha256)[:4], "big") & _MASK


def public(kind: str, user_id: str, raw_id: int) -> int:
    """The number to send for a row's id."""
    key, left, right = _key(kind, user_id), raw_id >> _HALF, raw_id & _MASK
    for n in range(_ROUNDS):
        left, right = right, left ^ _round(key, n, right)
    return left << _HALF | right


def raw(kind: str, user_id: str, public_id: int) -> int:
    """The row's id behind a number a browser sent. Any number is taken: one that was never sent gives an id that no
    row has, so it is looked up and not found like any other."""
    if not 0 <= public_id < LIMIT:
        return -1 - public_id % (2**63 - 1)  # no row has a negative id, and the database can still hold this one
    key, left, right = _key(kind, user_id), public_id >> _HALF, public_id & _MASK
    for n in reversed(range(_ROUNDS)):
        left, right = right ^ _round(key, n, left), left
    return left << _HALF | right


def _translated(translate, text: str, user_id: str) -> str:
    found = _KEY.fullmatch(text)
    return f"{found[1]}:{translate(found[1], user_id, int(found[2]))}" if found else text


def public_key(text: str, user_id: str) -> str:
    """"review:<id>" or "log:<id>" as sent; any other key is left as it is."""
    return _translated(public, text, user_id)


def raw_key(text: str, user_id: str) -> str:
    """The same key back, as it is stored."""
    return _translated(raw, text, user_id)
