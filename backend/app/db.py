"""Database access (Supabase, secret key, backend only), in two kinds.

- `user_db(person)` is what request and sync code use: tied to one person, so that every read, change and delete
  carries their user_id and every row written gets it (see user_db.py).
- `system_client()` is unscoped. Only for where there is no person yet or the work is about people: sign-in, sessions,
  the invite list, the readiness check and the scripts. A test fails if it appears anywhere else.

In demo mode `user_db` returns the visitor's in-memory demo copy and there is no unscoped client at all.
"""
from functools import lru_cache

from .config import get_settings
from .demo.guard import forbid_in_demo
from .user_db import UserDB


def system_client():
    forbid_in_demo("The Supabase client")
    return _real_client()


def user_db(person) -> UserDB:
    if get_settings().demo_mode:
        from .demo.sessions import current_store

        return current_store()  # the visitor's own copy: nobody else's rows are in it
    return UserDB(system_client(), person.id)


def owner_db() -> UserDB:
    """For scripts: the owner's data."""
    from . import people

    person = people.owner()
    if person is None:
        raise RuntimeError("No owner: users has no row with role 'owner' whose address is ALLOWED_EMAIL")
    return user_db(person)


@lru_cache
def _real_client():
    """One client for every request and sync of the process, speaking HTTP/1.1 because many threads share it.

    Over HTTP/2, the library's default, two threads can take the same stream number of the one connection: their
    requests fail, and nothing then guarantees that each gets its own answer. Over HTTP/1.1 a connection serves one
    request at a time. The time limit is the library's own.
    """
    import httpx
    from supabase import ClientOptions, create_client

    forbid_in_demo("The Supabase client")
    s = get_settings()
    s.require_supabase()
    http = httpx.Client(http2=False, timeout=120, follow_redirects=True)
    return create_client(s.supabase_url, s.supabase_secret_key, ClientOptions(httpx_client=http))
