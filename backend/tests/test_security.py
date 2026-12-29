"""Pre-deployment security fixes: strong secrets in production, a separate token key, server-side sessions that logout
really ends, sign-in rate limits, Origin on every write, security headers, request and field size limits, JSON errors
that log no personal data, the insight refresh as a POST, and the sync as a polled background job."""
import base64
import json
import logging
import time
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from test_auth import FRONT, OWNER, SECRET, client, do_login, env, result, store  # noqa: F401  (fixtures)
from test_review import Store as ReviewStore, app_row, email

from app import auth_sessions, config, crypto, gmail, review, state_repo, sync_job
from app.config import Settings

STRONG = "Zq8v-3kLp_9TrW2xYbN7cM4dHs6Gf1Ja0EuRiOoPtQwV"
STRONG2 = "Lm5Kd-8Rt_2WqZ9vXcB3nH7yGf4Js1Pa6EoUiTrYeQwP"


# ---- secrets ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("secret,why", [("", "not set"), ("short", "at least 32"), ("x" * 48, "placeholder"),
                                        ("change-me-change-me-change-me-change-me", "placeholder"),
                                        ("my-random-session-secret-for-production-1234", "placeholder")])
def test_production_refuses_a_missing_short_or_placeholder_session_secret(secret, why):
    with pytest.raises(ValueError, match=why):
        Settings(_env_file=None, frontend_url="https://tracker.example", session_secret=secret, token_encryption_key=STRONG2)


def test_production_requires_its_own_token_key_too(monkeypatch):
    monkeypatch.delenv("TOKEN_ENCRYPTION_KEY", raising=False)  # the developer's own shell must not decide this
    with pytest.raises(ValueError, match="TOKEN_ENCRYPTION_KEY is not set"):
        Settings(_env_file=None, frontend_url="https://tracker.example", session_secret=STRONG)
    with pytest.raises(ValueError, match="must be different"):
        Settings(_env_file=None, frontend_url="https://tracker.example", session_secret=STRONG, token_encryption_key=STRONG)
    assert Settings(_env_file=None, frontend_url="https://tracker.example", session_secret=STRONG, token_encryption_key=STRONG2)


def test_localhost_and_the_demo_need_no_secrets(monkeypatch):
    monkeypatch.delenv("TOKEN_ENCRYPTION_KEY", raising=False)  # the developer's own shell must not decide this
    assert Settings(_env_file=None, frontend_url="http://localhost:3000", session_secret="short")
    assert Settings(_env_file=None, frontend_url="https://demo.example", demo_mode=True)


def test_the_demo_refuses_a_token_key():
    with pytest.raises(ValueError, match="TOKEN_ENCRYPTION_KEY"):
        Settings(_env_file=None, frontend_url="https://demo.example", demo_mode=True, token_encryption_key=STRONG2)


def test_the_gmail_token_uses_its_own_key_and_old_records_still_open():
    s = Settings(_env_file=None, frontend_url="https://tracker.example", session_secret=STRONG, token_encryption_key=STRONG2)
    rec = crypto.seal_token("refresh-123", s)
    assert rec["v"] == 2 and "refresh-123" not in rec["ciphertext"] and crypto.open_token(rec, s) == "refresh-123"
    with pytest.raises(crypto.DecryptError):  # the session secret alone cannot open it
        crypto.decrypt(rec["ciphertext"], STRONG, 2)
    legacy = {"v": 1, "ciphertext": crypto.encrypt("old-token", STRONG)}  # written before this change
    assert crypto.open_token(legacy, s) == "old-token"
    no_key = Settings(_env_file=None, frontend_url="http://localhost:3000", session_secret=STRONG)
    with pytest.raises(crypto.DecryptError):
        crypto.open_token(rec, no_key)


def test_a_token_record_that_cannot_be_opened_means_reconnect(env, store):  # noqa: F811
    store[state_repo.TOKEN_KEY] = {"v": 2, "ciphertext": "not-a-token"}
    st = gmail.status(object(), config.get_settings())
    assert st["connected"] is False and st["reconnect_required"] is True


# ---- sessions --------------------------------------------------------------------------------------------------------


def cookie_payload(c):
    raw = c.cookies.get("jt_session")
    data = raw.split(".")[0]
    return json.loads(base64.b64decode(data + "=" * (-len(data) % 4)))


def test_the_cookie_carries_only_random_ids(client, store, monkeypatch):  # noqa: F811
    client.get("/auth/login")
    assert set(cookie_payload(client)) == {"oauth"}  # the state and PKCE verifier stay on the server
    assert "VERIFIER" not in json.dumps(cookie_payload(client))
    do_login(client, monkeypatch, result())
    payload = cookie_payload(client)
    assert set(payload) == {"sid"} and OWNER not in json.dumps(payload)
    raw_sid = payload["sid"]
    assert raw_sid not in json.dumps(store)  # the database keeps only a hash of it


def test_logout_ends_the_session_for_a_copied_cookie_too(client, store, monkeypatch):  # noqa: F811
    do_login(client, monkeypatch, result())
    stolen = client.cookies.get("jt_session")
    assert client.get("/auth/me").status_code == 200
    assert client.post("/auth/logout").status_code == 200
    client.cookies.set("jt_session", stolen)
    assert client.get("/auth/me").status_code == 401


def test_a_session_ends_after_30_days_however_often_it_is_used(client, store, monkeypatch):  # noqa: F811
    do_login(client, monkeypatch, result())
    start = auth_sessions._now()
    for day in range(1, 30):
        monkeypatch.setattr(auth_sessions, "_now", lambda d=day: start + timedelta(days=d))
        auth_sessions._cache.clear()
        assert client.get("/auth/me").status_code == 200, day
    monkeypatch.setattr(auth_sessions, "_now", lambda: start + timedelta(days=30, minutes=1))
    auth_sessions._cache.clear()
    assert client.get("/auth/me").status_code == 401


def test_a_session_unused_for_14_days_ends(client, store, monkeypatch):  # noqa: F811
    do_login(client, monkeypatch, result())
    start = auth_sessions._now()
    monkeypatch.setattr(auth_sessions, "_now", lambda: start + timedelta(days=14, minutes=1))
    auth_sessions._cache.clear()
    assert client.get("/auth/me").status_code == 401


def test_an_old_style_cookie_with_an_email_in_it_no_longer_signs_in(client, monkeypatch):  # noqa: F811
    from itsdangerous import TimestampSigner

    forged = TimestampSigner(SECRET).sign(base64.b64encode(json.dumps({"email": OWNER}).encode())).decode()
    client.cookies.set("jt_session", forged)
    assert client.get("/auth/me").status_code == 401


def test_a_login_attempt_can_only_be_completed_once(client, store, monkeypatch):  # noqa: F811
    client.get("/auth/login")
    pending = client.cookies.get("jt_session")
    monkeypatch.setattr("app.oauth.exchange_code", lambda s, code, st, v: result())
    assert client.get("/auth/callback?code=abc&state=STATE").headers["location"] == f"{FRONT}/"
    client.cookies.set("jt_session", pending)  # replaying the same attempt
    assert "error=state" in client.get("/auth/callback?code=abc&state=STATE").headers["location"]


def test_sign_in_is_rate_limited_per_address(client):  # noqa: F811
    codes = [client.get("/auth/login").status_code for _ in range(21)]
    assert codes[:20] == [302] * 20 and codes[20] == 429


# ---- the HTTP surface ------------------------------------------------------------------------------------------------


@pytest.fixture
def prod_app(monkeypatch):
    """The real app as deployed: https frontend, strong secrets (no database needed for these checks)."""
    for k, v in {"FRONTEND_URL": "https://tracker.example", "SESSION_SECRET": STRONG, "TOKEN_ENCRYPTION_KEY": STRONG2,
                 "AUTH_DISABLED": "false", "ALLOWED_EMAIL": OWNER}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DEMO_MODE", raising=False)
    config.get_settings.cache_clear()
    from app.main import create_app

    yield create_app()
    config.get_settings.cache_clear()


def test_production_hides_the_api_docs_and_sends_security_headers(prod_app):
    c = TestClient(prod_app, base_url="https://api.tracker.example")
    assert c.get("/docs").status_code == 404 and c.get("/openapi.json").status_code == 404
    h = c.get("/health").headers
    assert h["strict-transport-security"].startswith("max-age=31536000")
    assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY" and h["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in h["content-security-policy"]


def test_production_session_cookie_flags(prod_app, monkeypatch):
    import app.oauth as oauth

    monkeypatch.setattr(oauth, "start", lambda s: ("https://accounts.google.com/o/oauth2/auth?x=1", "S", "V"))
    monkeypatch.setattr(auth_sessions, "get_client", lambda: object())
    monkeypatch.setattr(state_repo, "get_state", lambda c, k: None)
    monkeypatch.setattr(state_repo, "set_state", lambda c, k, v: None)
    c = TestClient(prod_app, base_url="https://api.tracker.example", follow_redirects=False)
    cookie = c.get("/auth/login").headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie and f"max-age={30 * 86400}" in cookie


def test_local_development_keeps_the_docs_and_skips_hsts(client):  # noqa: F811
    assert client.get("/docs").status_code == 200
    assert "strict-transport-security" not in client.get("/health").headers


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "true")
    monkeypatch.setenv("FRONTEND_URL", "http://localhost:3000")
    monkeypatch.delenv("DEMO_MODE", raising=False)
    config.get_settings.cache_clear()
    from app.main import create_app

    app = create_app()
    yield app
    config.get_settings.cache_clear()


def test_request_bodies_over_the_limit_are_refused(local):
    c = TestClient(local, headers={"Origin": "http://localhost:3000"})
    big = {"notes": "x" * 70_000, "expected_updated_at": "t"}
    assert c.patch("/applications/APP-001", json=big).status_code == 413

    def chunks():  # no Content-Length: the limit still applies
        yield b'{"notes": "'
        for _ in range(100):
            yield b"x" * 1000
        yield b'", "expected_updated_at": "t"}'

    assert c.patch("/applications/APP-001", content=chunks(), headers={"Content-Type": "application/json"}).status_code == 413


def test_pasted_job_text_gets_a_larger_body_limit_and_its_own_length_check(local):
    c = TestClient(local, headers={"Origin": "http://localhost:3000"})
    assert c.post("/extract-job", json={"text": "x" * 300_000}).status_code == 413
    assert c.post("/extract-job", json={"text": "x" * 60_000}).status_code == 422  # under the body limit, over 50,000 characters


@pytest.mark.parametrize("field,size", [("company", 301), ("role", 301), ("location", 301), ("contact", 301), ("job_ref", 301),
                                        ("latest_reply_summary", 2001), ("notes", 5001)])
def test_text_fields_have_length_limits(local, field, size):
    c = TestClient(local, headers={"Origin": "http://localhost:3000"})
    body = {"company": "Acme", "role": "AI Engineer", field: "x" * size}
    assert c.post("/applications", json=body).status_code == 422


def test_an_unexpected_error_is_a_json_500_with_an_error_id_and_the_log_holds_no_personal_data(local, caplog):
    def boom():
        raise ValueError("Failing row contains (APP-001, Secret Company, dana@globex.example)")

    local.add_api_route("/boom", boom)
    c = TestClient(local, raise_server_exceptions=False, headers={"Origin": "http://localhost:3000"})
    with caplog.at_level(logging.ERROR, logger="jobtracker"):
        logging.getLogger("jobtracker").propagate = True
        try:
            r = c.get("/boom")
        finally:
            logging.getLogger("jobtracker").propagate = False
    assert r.status_code == 500 and r.headers["access-control-allow-origin"] == "http://localhost:3000"
    eid = r.json()["error_id"]
    assert eid in r.json()["detail"] and "Secret" not in r.text
    logged = "\n".join(rec.getMessage() for rec in caplog.records)
    assert eid in logged and "ValueError" in logged and "test_security.py" in logged
    assert "Secret Company" not in logged and "dana@" not in logged


def test_the_access_log_drops_query_strings():
    from app.logs import _NoQueryString

    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4:5", "GET", "/applications/check-duplicates?company=Secret+Co&role=AI", "1.1", 200), None)
    _NoQueryString().filter(rec)
    assert rec.getMessage() == '1.2.3.4:5 - "GET /applications/check-duplicates HTTP/1.1" 200'


def test_refreshing_the_insight_takes_a_post_from_the_page(local, monkeypatch):
    from app.routers import stats as stats_routes

    seen = []
    monkeypatch.setattr(stats_routes, "_insight", lambda *, refresh: seen.append(refresh) or {"insight": "x"})
    c = TestClient(local, headers={"Origin": "http://localhost:3000"})
    assert c.get("/stats/insight?refresh=true").status_code == 200  # a link cannot ask for a fresh (AI) insight
    assert c.post("/stats/insight/refresh").status_code == 200
    assert seen == [False, True]
    assert TestClient(local).post("/stats/insight/refresh").status_code == 403  # no Origin: not from our page


# ---- review: an AI suggestion carries the interview time the e-mail stated ------------------------------------------


def test_approving_an_ai_suggestion_also_sets_the_stated_interview_time():
    item = {"id": 1, "type": "blocked_status_change", "status": "open", "app_code": "APP-001", "gmail_message_id": "m1",
            "payload": {"suggested_status": "Interview Scheduled", "suggested_interview_at": "2026-11-27T09:00:00+04:00"}}
    s = ReviewStore([item], [app_row()], [email()])
    review.resolve(s, 1, "approve")
    assert s.updates == [("APP-001", {"status": "Interview Scheduled", "interview_at": "2026-11-27T09:00:00+04:00"})]


# ---- the sync as a background job ------------------------------------------------------------------------------------


def wait_for(jobs, key, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        j = jobs.get(key)
        if j and not j.running:
            return j
        time.sleep(0.01)
    raise AssertionError("job did not finish")


def test_a_job_keeps_the_progress_pause_and_result_for_the_page_to_poll():
    jobs, gate = sync_job.Jobs(), []

    def events():
        yield {"type": "start", "first_run": True}
        yield {"type": "listed", "total": 3, "relevant": 3}
        yield {"type": "ai_wait", "seconds": 42, "reason": "minute"}
        while not gate:
            time.sleep(0.005)
        yield {"type": "ai_resume"}
        yield {"type": "progress", "done": 3, "total": 3}
        yield {"type": "done", "summary": {"new_messages": 3}, "away": [{"app_code": "APP-001"}]}

    done = []
    job, started = jobs.start("owner", events, on_done=lambda: done.append(1))
    time.sleep(0.05)
    mid = job.public()
    assert started and mid["running"] and mid["first_run"] and mid["progress"] == {"done": 0, "total": 3}
    assert 40 <= mid["ai_wait"]["seconds"] <= 42 and mid["ai_wait"]["reason"] == "minute"
    again, started_again = jobs.start("owner", events)
    assert again is job and not started_again  # one sync at a time
    gate.append(1)
    end = wait_for(jobs, "owner").public()
    assert end["progress"] == {"done": 3, "total": 3} and end["ai_wait"] is None and end["error"] is None
    assert end["summary"] == {"new_messages": 3} and end["away"] == [{"app_code": "APP-001"}] and done == [1]


def test_a_crashing_job_reports_an_error_id_and_logs_no_message(caplog):
    jobs, errors = sync_job.Jobs(), []

    def events():
        yield {"type": "start", "first_run": False}
        raise KeyError("dana@globex.example")

    with caplog.at_level(logging.ERROR, logger="jobtracker"):
        logging.getLogger("jobtracker").propagate = True
        try:
            jobs.start("owner", events, on_error=lambda m, eid: errors.append((m, eid)))
            job = wait_for(jobs, "owner")
        finally:
            logging.getLogger("jobtracker").propagate = False
    msg, eid = errors[0]
    assert job.public()["error"]["message"] == msg and "KeyError" in msg and eid in msg
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert eid in logged and "dana@" not in logged


def test_the_sync_routes_start_a_job_and_record_a_failure_until_a_later_success(local, monkeypatch):
    from app.routers import sync as sync_routes

    data = {state_repo.TOKEN_KEY: {"v": 1, "ciphertext": "x"}}  # connected: without Gmail no sync starts
    monkeypatch.setattr(state_repo, "get_state", lambda c, k: data.get(k))
    monkeypatch.setattr(state_repo, "set_state", lambda c, k, v: data.__setitem__(k, v))
    monkeypatch.setattr(sync_routes, "get_client", lambda: object())
    monkeypatch.setattr(sync_routes, "JOBS", sync_job.Jobs())
    outcome = {"fail": True}

    def events():
        yield {"type": "listed", "total": 1}
        if outcome["fail"]:
            yield {"type": "error", "message": "Gmail unreachable: TransportError", "reconnect_required": False}
            return
        data["last_sync_at"] = {"at": "2099-01-01T00:00:00+00:00", "summary": {}}
        yield {"type": "done", "summary": {"new_messages": 1}, "away": []}

    monkeypatch.setattr(sync_routes, "_events", events)
    c = TestClient(local, headers={"Origin": "http://localhost:3000"})

    def finish():
        r = c.post("/sync")
        assert r.status_code == 202 and r.json()["started"]
        wait_for(sync_routes.JOBS, sync_job.OWNER)
        return c.get("/sync/status").json()

    st = finish()
    assert st["job"]["error"]["message"] == "Gmail unreachable: TransportError"
    assert st["last_error"]["message"] == "Gmail unreachable: TransportError"  # still shown after a reload
    outcome["fail"] = False
    st = finish()
    assert st["job"]["summary"] == {"new_messages": 1} and st["last_error"] is None


def test_a_client_without_origin_cannot_start_a_sync(local):
    assert TestClient(local).post("/sync").status_code == 403
