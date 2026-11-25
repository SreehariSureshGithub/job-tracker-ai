import pytest

from app.config import Settings


def test_auth_bypass_allowed_on_localhost():
    s = Settings(_env_file=None, auth_disabled=True, frontend_url="http://localhost:3000")
    assert s.auth_disabled is True


def test_auth_bypass_refused_for_non_local_frontend():
    with pytest.raises(ValueError):
        Settings(_env_file=None, auth_disabled=True, frontend_url="https://my-app.vercel.app")


def test_missing_supabase_env_reported():
    s = Settings(_env_file=None)
    with pytest.raises(RuntimeError, match="SUPABASE_URL"):
        s.require_supabase()
