"""Supabase client (secret key, backend only)."""
from functools import lru_cache

from supabase import Client, create_client

from .config import get_settings


@lru_cache
def get_client() -> Client:
    s = get_settings()
    s.require_supabase()
    return create_client(s.supabase_url, s.supabase_secret_key)
