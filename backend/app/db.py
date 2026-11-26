"""Supabase client (secret key, backend only).

In demo mode `get_client()` returns the visitor's in-memory demo store instead; the real client is never created.
"""
from functools import lru_cache

from .config import get_settings


def get_client():
    if get_settings().demo_mode:
        from .demo.sessions import current_store

        return current_store()
    return _real_client()


@lru_cache
def _real_client():
    from supabase import create_client

    from .demo.guard import forbid_in_demo

    forbid_in_demo("The Supabase client")
    s = get_settings()
    s.require_supabase()
    return create_client(s.supabase_url, s.supabase_secret_key)
