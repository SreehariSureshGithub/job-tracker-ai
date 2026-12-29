"""OAuth login restricted to ALLOWED_EMAIL, token encryption, and CSRF origin check. Google is mocked.

Signing in says who you are and nothing else; connecting Gmail is a step of its own (test_disconnect_signin.py)."""
import pytest
from fastapi.testclient import TestClient
from google.auth.exceptions import RefreshError

from app import auth_sessions, config, crypto, gmail, oauth, state_repo
from app.oauth import GMAIL_SCOPE, OAuthResult
from app.routers import auth as auth_routes

OWNER = "owner@example.com"
SECRET = "x" * 48
FRONT = "http://localhost:3000"


@pytest.fixture
def env(monkeypatch):
    for k, v in {
        "AUTH_DISABLED": "false",
        "ALLOWED_EMAIL": OWNER,
        "SESSION_SECRET": SECRET,
        "TOKEN_ENCRYPTION_KEY": "",  # not set here, whatever the developer's own .env says (test_security covers it set)
        "GOOGLE_CLIENT_ID": "cid",
        "GOOGLE_CLIENT_SECRET": "csecret",
        "FRONTEND_URL": FRONT,
    }.items():
        monkeypatch.setenv(k, v)
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


@pytest.fixture
def store(monkeypatch):
    data: dict = {}
    monkeypatch.setattr(state_repo, "get_state", lambda c, k: data.get(k))
    monkeypatch.setattr(state_repo, "set_state", lambda c, k, v: data.__setitem__(k, v))
    monkeypatch.setattr(state_repo, "set_states", lambda c, values: data.update(values), raising=False)
    monkeypatch.setattr(auth_routes, "get_client", lambda: object())
    monkeypatch.setattr(auth_sessions, "get_client", lambda: object())
    auth_sessions._cache.clear()
    return data


def stored_secrets(data):
    """What a refused login must not leave behind: a Gmail token or a signed-in session."""
    return {k: v for k, v in data.items() if k == state_repo.TOKEN_KEY or (k == auth_sessions.KEY and v.get("sessions"))}


@pytest.fixture
def client(env, store, monkeypatch):
    from app.main import app

    from app.ratelimit import Limiter

    app.state.auth_limits = Limiter()  # the sign-in limit counts per process: start every test with a clean slate
    monkeypatch.setattr(oauth, "start", lambda s: ("https://accounts.google.com/o/oauth2/auth?x=1", "STATE", "VERIFIER"))
    return TestClient(app, follow_redirects=False, headers={"Origin": FRONT})


def result(**kw):
    base = dict(email=OWNER, email_verified=True, name="Owner", refresh_token="refresh-123", granted_scopes={GMAIL_SCOPE, "openid"})
    return OAuthResult(**{**base, **kw})


def do_login(client, monkeypatch, res, state="STATE"):
    client.get("/auth/login")
    monkeypatch.setattr(oauth, "exchange_code", lambda s, code, st, v: res)
    return client.get(f"/auth/callback?code=abc&state={state}")


# ---- crypto --------------------------------------------------------------------------------------------------


def test_token_encryption_roundtrip_and_wrong_secret():
    ct = crypto.encrypt("refresh-123", SECRET)
    assert "refresh-123" not in ct
    assert crypto.decrypt(ct, SECRET) == "refresh-123"
    with pytest.raises(crypto.DecryptError):
        crypto.decrypt(ct, "y" * 48)


# ---- login flow ----------------------------------------------------------------------------------------------


def test_login_redirects_to_google_and_cookie_is_httponly(client):
    r = client.get("/auth/login")
    assert r.status_code == 302 and r.headers["location"].startswith("https://accounts.google.com/")
    cookie = r.headers["set-cookie"].lower()
    assert "jt_session=" in cookie and "httponly" in cookie and "samesite=lax" in cookie


def test_owner_login_creates_a_session_and_stores_no_token(client, store, monkeypatch):
    r = do_login(client, monkeypatch, result())  # Google sent a refresh token along
    assert r.status_code == 302 and r.headers["location"] == f"{FRONT}/"
    assert state_repo.TOKEN_KEY not in store and "refresh-123" not in str(store)
    me = client.get("/auth/me")
    assert me.status_code == 200 and me.json()["email"] == OWNER


def test_other_google_account_is_refused_and_nothing_stored(client, store, monkeypatch):
    r = do_login(client, monkeypatch, result(email="stranger@example.com"))
    assert r.headers["location"] == f"{FRONT}/login?error=not_allowed"
    assert stored_secrets(store) == {}
    assert client.get("/auth/me").status_code == 401


def test_unverified_email_is_refused(client, store, monkeypatch):
    r = do_login(client, monkeypatch, result(email_verified=False))
    assert "error=not_allowed" in r.headers["location"] and stored_secrets(store) == {}


def test_email_match_is_case_insensitive(client, monkeypatch):
    do_login(client, monkeypatch, result(email=OWNER.upper()))
    assert client.get("/auth/me").status_code == 200


def test_login_needs_no_gmail_permission(client, store, monkeypatch):
    r = do_login(client, monkeypatch, result(granted_scopes={"openid"}, refresh_token=None))
    assert r.headers["location"] == f"{FRONT}/" and client.get("/auth/me").status_code == 200
    assert state_repo.TOKEN_KEY not in store


def test_state_mismatch_and_user_denied(client, monkeypatch):
    r = do_login(client, monkeypatch, result(), state="WRONG")
    assert "error=state" in r.headers["location"] and client.get("/auth/me").status_code == 401
    client.get("/auth/login")
    assert "error=denied" in client.get("/auth/callback?error=access_denied").headers["location"]


def test_callback_without_prior_login_is_rejected(client):
    assert "error=state" in client.get("/auth/callback?code=abc&state=STATE").headers["location"]


@pytest.mark.parametrize("sent", [None, "refresh-123"])
def test_login_leaves_a_stored_token_alone(client, store, monkeypatch, sent):
    row = {"v": 1, "ciphertext": crypto.encrypt("old", SECRET)}
    store[state_repo.TOKEN_KEY] = dict(row)
    r = do_login(client, monkeypatch, result(refresh_token=sent))
    assert r.headers["location"] == f"{FRONT}/"
    assert store[state_repo.TOKEN_KEY] == row


def test_logout_clears_session(client, monkeypatch):
    do_login(client, monkeypatch, result())
    assert client.get("/auth/me").status_code == 200
    assert client.post("/auth/logout").status_code == 200
    assert client.get("/auth/me").status_code == 401


def test_unauthenticated_api_calls_are_401(client):
    for path in ("/applications", "/stats/overview", "/stats/charts", "/gmail/status", "/applications/APP-001"):
        assert client.get(path).status_code == 401, path


def test_tampered_session_cookie_is_rejected(client, monkeypatch):
    do_login(client, monkeypatch, result())
    client.cookies.set("jt_session", "forged.value.here")
    assert client.get("/auth/me").status_code == 401


# ---- CSRF origin check ---------------------------------------------------------------------------------------


def test_state_changing_request_from_foreign_origin_is_blocked(client):
    assert client.post("/auth/logout", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/auth/logout", headers={"Origin": FRONT}).status_code == 200


def test_state_changing_request_without_an_origin_is_blocked(client):
    r = client.post("/auth/logout", headers={"Origin": ""})
    assert r.status_code == 403 and r.json()["detail"] == "Missing Origin header"


# ---- gmail connection ----------------------------------------------------------------------------------------


def test_gmail_status_not_connected(env, store):
    s = config.get_settings()
    st = gmail.status(object(), s)
    assert st["state"] == "not_connected" and st["connected"] is False and st["reconnect_required"] is False


def test_gmail_invalid_grant_means_reconnect(env, store, monkeypatch):
    store[state_repo.TOKEN_KEY] = {"v": 1, "ciphertext": crypto.encrypt("expired", SECRET)}

    def boom(self, request):
        raise RefreshError("invalid_grant: Token has been expired or revoked.")

    monkeypatch.setattr(gmail.Credentials, "refresh", boom)
    st = gmail.status(object(), config.get_settings())
    assert st["connected"] is False and st["reconnect_required"] is True
    assert "invalid_grant" in st["reason"]


def test_gmail_token_undecryptable_after_secret_change_means_reconnect(env, store):
    store[state_repo.TOKEN_KEY] = {"v": 1, "ciphertext": crypto.encrypt("tok", "some-other-secret")}
    assert gmail.status(object(), config.get_settings())["reconnect_required"] is True
