"""Demo mode: never reaches the network or Supabase, refuses real credentials, isolates visitors, resets, rate-limits,
and its seed is invented (reserved .example domains, fake numbers) yet full enough for every screen."""
import json
import re
import socket
from collections import Counter
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest
import requests
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import config, db as dbmod
from app.actions import follow_ups_due, upcoming_interviews
from app.demo import guard, seed, sessions
from app.demo.store import DemoDB
from app.logic import with_computed
from app.main import create_app  # imported here, under the normal environment, so the module-level app stays the real one
from app.sync_job import JOBS

ORIGIN = "http://localhost:3000"


_REAL_CONNECT = socket.socket.connect
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _no_network(*a, **k):
    raise AssertionError("demo mode tried to open a network connection")


def _loopback_only(sock, address):
    """The Windows event loop connects a socket pair to itself over loopback; anything else is a real connection."""
    host = address[0] if isinstance(address, tuple) else address
    if host not in _LOOPBACK:
        raise AssertionError(f"demo mode tried to connect to {host}")
    return _REAL_CONNECT(sock, address)


@pytest.fixture
def demo(monkeypatch):
    """A demo app with every real credential absent and every way out of the process blocked."""
    for name in config.FORBIDDEN_IN_DEMO + ("auth_disabled",):
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("FRONTEND_URL", ORIGIN)
    config.get_settings.cache_clear()
    dbmod._real_client.cache_clear()
    monkeypatch.setattr(socket.socket, "connect", _loopback_only)
    monkeypatch.setattr(socket, "create_connection", _no_network)
    monkeypatch.setattr(requests.Session, "request", _no_network)
    import supabase

    from app.demo import router as demo_router

    monkeypatch.setattr(supabase, "create_client", _no_network)
    monkeypatch.setattr(demo_router, "PAUSE", 0)  # the scripted sync without its cosmetic pauses
    JOBS.jobs.clear()  # every test's visitor has the same id: no sync of an earlier one
    app = create_app()
    yield app
    config.get_settings.cache_clear()
    dbmod._real_client.cache_clear()


def visitor(app, sid="visitor-aaaaaaaaaaaaaaaa", ip="203.0.113.7"):
    return TestClient(app, headers={"X-Demo-Session": sid, "Origin": ORIGIN, "X-Forwarded-For": ip})


def finished_sync(c, timeout=10.0):
    """Start a sync and poll /sync/status (as the page does) until its job has finished."""
    import time

    r = c.post("/sync")
    assert r.status_code == 202, r.text
    job_id, deadline = r.json()["job"]["id"], time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = c.get("/sync/status").json()["job"]
        if job and job["id"] == job_id and not job["running"]:
            return job
        time.sleep(0.02)
    raise AssertionError("the demo sync did not finish")


# ---- isolation from real services ----------------------------------------------------------------------------------


def test_every_screen_works_without_network_or_supabase(demo):
    c = visitor(demo)
    for path in ["/health", "/auth/me", "/gmail/status", "/applications", "/applications?due=followup", "/applications/meta",
                 "/applications/APP-001", "/applications/APP-001/timeline", "/applications/check-duplicates?company=Sandline%20AI&role=AI",
                 "/stats/overview", "/stats/charts", "/stats/actions", "/stats/insight", "/review", "/review/count",
                 "/notifications", "/activity", "/sync/status", "/ai/usage", "/demo/info"]:
        r = c.get(path)
        assert r.status_code == 200, (path, r.status_code, r.text[:200])
    assert c.get("/auth/me").json()["email"].endswith(".example")
    assert c.get("/stats/insight").json()["source"] == "template"  # no Gemini, ever

    created = c.post("/applications", json={"company": "Test Co", "role": "AI Engineer"})
    assert created.status_code == 201 and created.json()["app_code"] == "APP-065"
    row = c.get("/applications/APP-002").json()
    assert c.patch("/applications/APP-002", json={"notes": "hi", "expected_updated_at": row["updated_at"]}).status_code == 200
    assert c.post("/notifications/read", json={"ids": ["followups"]}).status_code == 200
    item = c.get("/review").json()["items"][0]
    assert c.post(f"/review/{item['id']}/resolve", json={"action": "dismiss"}).status_code == 200
    job = finished_sync(c)
    assert job["error"] is None and job["summary"]["new_messages"] == 2 and job["progress"] == {"done": 2, "total": 2}
    assert finished_sync(c)["summary"]["new_messages"] == 0  # the scripted mail arrives once
    assert c.post("/auth/logout").status_code == 200


def test_the_real_routes_are_not_mounted_in_demo(demo):
    paths = set(demo.openapi()["paths"])  # `routes` no longer lists what an included router holds
    assert "/sync" in paths and "/auth/callback" not in paths and "/sync/away/dismiss" not in paths


def test_every_way_out_is_blocked_in_demo(demo):
    from app import extract, gemini, gmail, oauth

    s = config.get_settings()
    with pytest.raises(guard.DemoModeError):
        gmail.get_credentials(None, s)
    with pytest.raises(guard.DemoModeError):
        gmail.gmail_service(None)
    with pytest.raises(guard.DemoModeError):
        oauth.start(s)
    with pytest.raises(guard.DemoModeError):
        oauth.start_connect(s)
    with pytest.raises(guard.DemoModeError):
        oauth.revoke("a-token")
    with pytest.raises(guard.DemoModeError):
        oauth.exchange_code(s, "c", "s", "v")
    with pytest.raises(guard.DemoModeError):
        gemini.GeminiClient("k", "m")
    with pytest.raises(guard.DemoModeError):
        extract.fetch_page("https://example.com/")
    with pytest.raises(guard.DemoModeError):
        dbmod._real_client()
    with pytest.raises(guard.DemoModeError):
        dbmod.system_client()
    from app.ai import AiService

    owner = SimpleNamespace(id="demo", is_owner=True)  # even if the demo's visitor were the owner
    assert AiService.from_settings(None, s, [], owner).available is False


def test_demo_refuses_to_start_with_any_real_credential(monkeypatch):
    for name in config.FORBIDDEN_IN_DEMO:
        for n in config.FORBIDDEN_IN_DEMO:
            monkeypatch.delenv(n.upper(), raising=False)
        monkeypatch.setenv("DEMO_MODE", "true")
        monkeypatch.setenv(name.upper(), "something-real")
        config.get_settings.cache_clear()
        with pytest.raises(ValidationError, match=name.upper()):
            config.get_settings()
    config.get_settings.cache_clear()


def test_demo_never_reads_the_env_file(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("SUPABASE_URL=https://real.example\nSUPABASE_SECRET_KEY=secret\n")
    monkeypatch.chdir(tmp_path)
    for n in config.FORBIDDEN_IN_DEMO:
        monkeypatch.delenv(n.upper(), raising=False)
    monkeypatch.setenv("DEMO_MODE", "true")
    config.get_settings.cache_clear()
    s = config.get_settings()
    assert s.demo_mode and not s.supabase_url and not s.supabase_secret_key
    config.get_settings.cache_clear()


def test_env_file_saying_demo_while_holding_credentials_is_refused(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("DEMO_MODE=true\nSUPABASE_URL=https://real.example\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DEMO_MODE", raising=False)
    config.get_settings.cache_clear()
    with pytest.raises(ValidationError, match="SUPABASE_URL"):
        config.get_settings()
    config.get_settings.cache_clear()


def test_a_real_backend_with_missing_settings_fails_instead_of_falling_back_to_demo(monkeypatch):
    monkeypatch.setattr(dbmod, "get_settings", lambda: config.Settings(_env_file=None, supabase_url="", supabase_secret_key=""))
    dbmod._real_client.cache_clear()
    with pytest.raises(RuntimeError, match="Missing required env vars"):
        dbmod.system_client()
    with pytest.raises(RuntimeError, match="Missing required env vars"):
        dbmod.user_db(SimpleNamespace(id="somebody"))
    dbmod._real_client.cache_clear()


# ---- link extraction -----------------------------------------------------------------------------------------------


def test_only_the_sample_links_are_extracted(demo):
    c = visitor(demo)
    for url, fields in seed.SAMPLE_LINKS.items():
        r = c.post("/extract-job", json={"url": url})
        assert r.status_code == 200 and r.json()["fields"] == fields
    for body in ({"url": "https://jobs.example.org/real-posting"}, {"url": "http://169.254.169.254/"}, {"text": "We are hiring"}):
        r = c.post("/extract-job", json=body)
        assert r.status_code == 422 and "disabled in the demo" in r.json()["detail"]


# ---- visitors, reset, limits ---------------------------------------------------------------------------------------


def test_visitors_have_private_copies_and_reset_restores_the_seed(demo):
    a, b = visitor(demo, "visitor-aaaaaaaaaaaaaaaa"), visitor(demo, "visitor-bbbbbbbbbbbbbbbb")
    row = a.get("/applications/APP-003").json()
    a.patch("/applications/APP-003", json={"notes": "only mine", "expected_updated_at": row["updated_at"]})
    assert a.get("/applications/APP-003").json()["notes"] == "only mine"
    assert b.get("/applications/APP-003").json()["notes"] != "only mine"
    assert a.post("/demo/reset").json() == {"ok": True}
    assert a.get("/applications/APP-003").json()["notes"] == row["notes"]


def test_idle_copies_expire_and_the_pool_is_capped():
    t = [0.0]
    pool = sessions.Pool(idle=600, cap=2, clock=lambda: t[0], active=60)
    first = pool.get("a" * 16)
    first.tables["applications"][0]["notes"] = "edited"
    t[0] = 30
    assert pool.get("a" * 16) is first  # still within the idle window
    t[0] = 1000
    assert pool.get("a" * 16).tables["applications"][0]["notes"] != "edited"  # idle too long: fresh copy
    t[0] = 1100
    pool.get("b" * 16)
    t[0] = 1200
    pool.get("c" * 16)
    assert len(pool.sessions) == 2 and "a" * 16 not in pool.sessions  # least recently used (and not active) dropped


def test_a_copy_in_active_use_is_never_evicted_to_make_room(demo):
    """Someone rotating visitor ids cannot push active visitors out: when every copy is in use, the newcomer waits."""
    t = [0.0]
    demo.state.demo_pool = sessions.Pool(cap=2, clock=lambda: t[0], active=300)
    a, b = visitor(demo, "visitor-aaaaaaaaaaaaaaaa"), visitor(demo, "visitor-bbbbbbbbbbbbbbbb", ip="203.0.113.9")
    row = a.get("/applications/APP-003").json()
    a.patch("/applications/APP-003", json={"notes": "mine", "expected_updated_at": row["updated_at"]})
    b.get("/applications")
    t[0] = 100
    late = visitor(demo, "visitor-cccccccccccccccc", ip="203.0.113.10").get("/applications")
    assert late.status_code == 503 and late.headers["Retry-After"] == "300"
    assert a.get("/applications/APP-003").json()["notes"] == "mine"
    t[0] = 1000  # both copies now idle for over five minutes: the least recently used one makes room
    assert visitor(demo, "visitor-cccccccccccccccc", ip="203.0.113.10").get("/applications").status_code == 200


def test_a_request_without_a_visitor_id_is_refused_not_given_a_shared_copy(demo):
    anon = TestClient(demo, headers={"Origin": ORIGIN, "X-Forwarded-For": "203.0.113.7"})
    assert anon.get("/applications").status_code == 400
    assert TestClient(demo, headers={"X-Demo-Session": "ip-0123456789abcdef01234567!", "Origin": ORIGIN}).get("/applications").status_code == 400
    assert anon.get("/health").status_code == 200
    assert anon.get("/auth/login", follow_redirects=False).status_code == 302  # a plain link from the page still works


def test_adding_applications_is_rate_limited_per_visitor(demo):
    c = visitor(demo)
    codes = [c.post("/applications", json={"company": f"Co {i}", "role": "AI Engineer"}).status_code for i in range(16)]
    assert codes[:15] == [201] * 15 and codes[15] == 429
    other = visitor(demo, "visitor-cccccccccccccccc", ip="203.0.113.8")
    assert other.post("/applications", json={"company": "Co", "role": "AI Engineer"}).status_code == 201


def test_sync_and_reset_are_rate_limited(demo):
    c = visitor(demo)
    assert [c.post("/sync").status_code for _ in range(7)][-1] == 429
    r = [c.post("/demo/reset").status_code for _ in range(7)]
    assert r[:6] == [200] * 6 and r[6] == 429
    assert "Retry-After" in c.post("/demo/reset").headers


def test_new_visitors_per_address_are_limited_and_the_limit_lifts_by_itself(demo):
    """A shared office connection gets 30 new visitors an hour; past that, new visitors wait, and once the hour
    has passed they get in again without a restart (an address used to stay blocked until the server restarted)."""
    t = [0.0]
    demo.state.demo_limits = sessions.Limiter(clock=lambda: t[0])
    ip = "198.51.100.9"
    assert visitor(demo, "health-only-visitor-01", ip=ip).get("/health").status_code == 200  # health is exempt
    codes = [visitor(demo, f"office-visitor-{i:08d}", ip=ip).get("/applications").status_code for i in range(31)]
    assert codes[:30] == [200] * 30 and codes[30] == 429
    blocked = visitor(demo, "office-visitor-late-0001", ip=ip).get("/applications")
    assert blocked.status_code == 429 and 0 < int(blocked.headers["Retry-After"]) <= 3601
    assert visitor(demo, "office-visitor-00000003", ip=ip).get("/applications").status_code == 200  # existing visitors carry on
    t[0] += 3601
    assert visitor(demo, "office-visitor-late-0001", ip=ip).get("/applications").status_code == 200


def test_per_visitor_limits_also_lift_after_their_window(demo):
    t = [0.0]
    demo.state.demo_limits = sessions.Limiter(clock=lambda: t[0])
    c = visitor(demo)
    assert [c.post("/demo/reset").status_code for _ in range(7)][-1] == 429
    t[0] += 3601
    assert c.post("/demo/reset").status_code == 200


def test_the_number_of_applications_in_one_copy_is_capped(demo, monkeypatch):
    monkeypatch.setattr(sessions, "MAX_APPLICATIONS", 65)
    c = visitor(demo)
    assert c.post("/applications", json={"company": "A", "role": "B"}).status_code == 201
    assert c.post("/applications", json={"company": "A", "role": "B"}).status_code == 422


# ---- the seed --------------------------------------------------------------------------------------------------------

TODAY = date(2026, 11, 26)
NOW = datetime(2026, 11, 26, 8, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def seeded() -> DemoDB:
    return seed.build(TODAY, NOW)


def test_the_seed_looks_like_a_seven_week_search(seeded):
    apps = [with_computed(a, TODAY, 21) for a in seeded.tables["applications"]]
    assert Counter(a["display_status"] for a in apps) == {
        "Waiting for Reply": 30, "Ghosted": 6, "Rejected": 13, "Under Review": 6, "Moved to Next Stage": 3,
        "Interview Scheduled": 3, "Offer": 1, "Withdrawn": 2}
    assert Counter(a["platform"] for a in apps) == {"LinkedIn": 24, "Direct Email": 14, "Indeed": 10, "Company Website": 8,
                                                     "Bayt": 5, "Naukrigulf": 3}
    assert min(a["date_applied"] for a in apps) >= "2026-10-09" and max(a["date_applied"] for a in apps) <= "2026-11-26"
    assert len(follow_ups_due(apps, TODAY, 7)) == 5
    iv = upcoming_interviews(apps, NOW)
    assert len(iv["timed"]) == 2 and len(iv["untimed"]) == 1
    assert sum(a["status_locked"] for a in apps) == 2
    waiting = [r for r in seeded.tables["review_items"] if r["status"] == "open"]
    assert len(waiting) == 6 and {r["payload"].get("group") for r in waiting} >= {"answer", "duplicate", "unconfirmed"}
    assert len(seeded.tables["emails"]) > 100 and len(seeded.tables["activity_log"]) > 100
    assert {"claude", "app", "user"} <= {l["actor"] for l in seeded.tables["activity_log"]}


def test_the_seed_is_the_same_for_every_visitor_on_a_day():
    assert json.dumps(seed.build(TODAY, NOW).tables, sort_keys=True) == json.dumps(seed.build(TODAY, NOW).tables, sort_keys=True)


def test_the_seed_uses_only_reserved_domains_and_fake_numbers(seeded):
    text = json.dumps(seeded.tables)
    addresses = set(re.findall(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})", text))
    assert addresses and all(d.endswith(".example") for d in addresses), sorted(d for d in addresses if not d.endswith(".example"))
    hosts = set(re.findall(r"https?://([^/\s\"]+)", text))
    assert all(h.endswith(".example") for h in hosts), sorted(hosts)
    for r in seed.RECRUITERS:
        assert r[2] in dict(seed.COMPANIES)
    assert all(re.fullmatch(r"\+971 50 000 0\d{3}", seed.phone(i)) for i in range(len(seed.RECRUITERS)))
    assert not re.search(r"\+\d[\d ]{8,}", text.replace("+971 50 000 0", "")), "a phone number outside the fake block"


def test_the_store_mirrors_the_database_triggers(seeded):
    db = seeded.clone()
    row = db.table("applications").insert({"company": "X", "role": "Y", "updated_by": "user"}).execute().data[0]
    assert row["app_code"] == "APP-065" and row["status"] == "Waiting for Reply"
    upd = db.table("applications").update({"notes": "n", "updated_by": "app"}).eq("app_code", "APP-065").eq(
        "updated_at", row["updated_at"]).execute().data[0]
    assert upd["updated_at"] > row["updated_at"]
    stale = db.table("applications").update({"notes": "m"}).eq("app_code", "APP-065").eq("updated_at", row["updated_at"]).execute()
    assert stale.data == []  # optimistic concurrency works like the real table
    log = [l for l in db.tables["activity_log"] if l["app_code"] == "APP-065"]
    assert [l["action"] for l in log] == ["created", "updated"] and log[1]["changes"] == {
        "notes": {"from": None, "to": "n"}, "updated_by": {"from": "user", "to": "app"}}
    assert seeded.tables["applications"][-1]["app_code"] == "APP-064"  # the clone did not touch the original


@pytest.mark.parametrize("offset", range(7))
def test_the_seed_stays_believable_whatever_day_it_is_built(offset):
    from datetime import timedelta

    today = date(2026, 11, 23) + timedelta(days=offset)
    db = seed.build(today, datetime.combine(today, datetime.min.time(), tzinfo=timezone.utc) + timedelta(hours=8))
    apps = db.tables["applications"]
    # interviews fall on UAE working days
    for a in apps:
        if a["interview_at"]:
            assert datetime.fromisoformat(a["interview_at"]).astimezone(seed.TZ).weekday() < 5
    # a locked status never changes after it was locked (the coexistence rules)
    log = db.tables["activity_log"]
    for a in [a for a in apps if a["status_locked"]]:
        locked = max(l["created_at"] for l in log if l["app_code"] == a["app_code"] and "status_locked" in (l["changes"] or {}))
        assert not [l for l in log if l["app_code"] == a["app_code"] and l["created_at"] > locked and "status" in (l["changes"] or {})]
    # the ambiguous agency e-mail points at applications that are still open
    status = {a["app_code"]: a["status"] for a in apps}
    item = next(r for r in db.tables["review_items"] if r["type"] == "unmatched_email" and r["status"] == "open")
    assert len(item["payload"]["candidates"]) == 2
    assert all(status[c] not in ("Rejected", "Withdrawn") for c in item["payload"]["candidates"])
    rows = [with_computed(a, today, 21) for a in apps]
    assert len(follow_ups_due(rows, today, 7)) == 5


def test_an_email_waiting_in_needs_review_is_one_bell_item_through_the_real_endpoint(demo):
    """The fold needs the review item's gmail_message_id from the query, not just in a unit-test fixture."""
    c = visitor(demo)
    items = c.get("/notifications").json()["items"]
    review_mails = {r["gmail_message_id"] for r in c.get("/review").json()["items"] if r.get("gmail_message_id")}
    assert review_mails
    assert not [i for i in items if i["id"].startswith("email:") and i["id"][6:] in review_mails]
    assert any(i["title"].startswith("E-mail needs matching · ") for i in items)
