"""The demo offers the same buttons on its sample data (contract, section 5) and never reaches Google: the `demo` fixture blocks every connection
and the process holds no credentials."""
import copy
import threading
import time
from types import SimpleNamespace

import pytest
from disconnect_support import PATIENCE, Hold
from test_demo import demo, finished_sync, visitor  # noqa: F401

from app import oauth
from app.demo import guard, sessions
from app.demo import router as demo_router
from app.logic import today_local

STATUS_KEYS = {"state", "connected", "reconnect_required", "expected_email", "since", "withdrawn", "reminders_paused_on"}


def get(c, path, **params):
    r = c.get(path, params=params)
    assert r.status_code == 200, (path, r.status_code, r.text)
    return r.json()


def post(c, path, status=200):
    r = c.post(path)
    assert r.status_code == status, (path, r.status_code, r.text)
    return r.json()


def test_the_demo_starts_connected(demo):  # noqa: F811
    c = visitor(demo)
    st = get(c, "/gmail/status")
    assert set(st) >= STATUS_KEYS and (st["state"], st["connected"], st["reconnect_required"]) == ("connected", True, False)
    assert st["email"] == st["expected_email"] == "alex.morgan@mail.example"
    assert (st["since"], st["withdrawn"], st["reminders_paused_on"]) == (None, None, None)
    assert get(c, "/sync/status")["gmail"] == {"state": "connected", "since": None, "first_sync_pending": False}


def test_disconnecting_the_demo(demo):  # noqa: F811
    c = visitor(demo)
    before, today = get(c, "/applications", limit=500), today_local().isoformat()
    out = post(c, "/gmail/disconnect")
    assert out == get(c, "/gmail/status")
    assert set(out) >= STATUS_KEYS and (out["state"], out["connected"], out["reconnect_required"]) == ("disconnected", False, False)
    assert (out["since"], out["reminders_paused_on"]) == (today, today)
    assert out["withdrawn"] is not False, "a visitor has nothing to remove at Google"
    st = get(c, "/sync/status")
    assert (st["gmail"]["state"], st["gmail"]["since"], st["last_error"]) == ("disconnected", today, None)
    assert get(c, "/applications", limit=500) == before
    assert get(c, "/auth/me")["demo"] is True


def test_every_screen_works_while_the_demo_is_disconnected(demo):  # noqa: F811
    c = visitor(demo)
    post(c, "/gmail/disconnect")
    item = get(c, "/review")["items"][0]["id"]
    for path in ("/applications", "/applications?due=followup", "/applications/APP-001", "/applications/APP-001/timeline", "/stats/overview", "/stats/charts",
                 "/stats/actions", "/stats/insight", "/review", "/review/count", "/notifications", "/activity", "/ai/usage", "/demo/info"):
        assert c.get(path).status_code == 200, path
    assert get(c, f"/review/{item}/email")["gmail_connected"] is False
    assert c.post("/applications", json={"company": "Test Co", "role": "AI Engineer"}).status_code == 201


def test_a_sync_of_the_disconnected_demo_is_refused_calmly(demo):  # noqa: F811
    c = visitor(demo)
    post(c, "/gmail/disconnect")
    before = copy.deepcopy(demo.state.demo_pool.get("visitor-aaaaaaaaaaaaaaaa").tables)
    out = post(c, "/sync", status=202)
    assert (out["started"], out["message"], out["gmail"]["state"]) == (False, "Gmail is not connected.", "disconnected")
    assert (out["job"]["running"], out["job"]["error"], out["job"]["warning"], out["job"]["summary"]) == (False, None, None, None)
    assert get(c, "/sync/status")["job"] is None
    assert demo.state.demo_pool.get("visitor-aaaaaaaaaaaaaaaa").tables == before


def test_connecting_the_demo_again_and_syncing(demo):  # noqa: F811
    c = visitor(demo)
    post(c, "/gmail/disconnect")
    post(c, "/gmail/connect")
    st = get(c, "/gmail/status")
    assert (st["state"], st["since"]) == ("connected", None) and st["reminders_paused_on"] == today_local().isoformat()
    assert get(c, "/sync/status")["gmail"]["first_sync_pending"] is True
    job = finished_sync(c)
    assert job["error"] is None and job["summary"]["new_messages"] == 2
    assert get(c, "/sync/status")["gmail"] == {"state": "connected", "since": None, "first_sync_pending": False}
    assert get(c, "/gmail/status")["reminders_paused_on"] is None


def test_resetting_the_demo_connects_it_again(demo):  # noqa: F811
    c = visitor(demo)
    first = get(c, "/gmail/status")
    post(c, "/gmail/disconnect")
    post(c, "/demo/reset")
    assert get(c, "/gmail/status") == first
    assert finished_sync(c)["summary"]["new_messages"] == 2


def test_one_visitor_does_not_disconnect_another(demo):  # noqa: F811
    a, b = visitor(demo), visitor(demo, "visitor-bbbbbbbbbbbbbbbb")
    post(a, "/gmail/disconnect")
    assert get(b, "/gmail/status")["state"] == "connected" and finished_sync(b)["summary"]["new_messages"] == 2


def test_disconnecting_stops_the_scripted_sync(demo, monkeypatch):  # noqa: F811
    c, tab = visitor(demo), visitor(demo)
    point, steps = Hold(), []

    def sleep(_seconds):
        steps.append(1)
        if len(steps) == 2:  # listed, and about to write the first mail
            point.stop_here()

    monkeypatch.setattr(demo_router, "time", SimpleNamespace(sleep=sleep, monotonic=time.monotonic))
    post(c, "/sync", status=202)
    point.wait()
    out = {}

    def disconnect():
        out["st"] = post(tab, "/gmail/disconnect")
        out["tables"] = copy.deepcopy(demo.state.demo_pool.get("visitor-aaaaaaaaaaaaaaaa").tables)

    t = threading.Thread(target=disconnect)
    t.start()
    t.join(1.0)
    point.release()
    t.join(PATIENCE)
    for s in [s for s in threading.enumerate() if s.name.startswith("sync-")]:
        s.join(PATIENCE)
    assert out["st"]["state"] == "disconnected"
    tables = demo.state.demo_pool.get("visitor-aaaaaaaaaaaaaaaa").tables
    assert tables == out["tables"] and not [e for e in tables["emails"] if e["gmail_message_id"].startswith("demosync")]
    st = get(c, "/sync/status")
    assert st["syncing"] is False and not (st["job"] and (st["job"]["error"] or st["job"]["summary"]))


@pytest.mark.parametrize("path", ["/gmail/disconnect", "/gmail/connect"])
def test_the_buttons_have_a_limit_like_every_other_action(demo, path):  # noqa: F811
    c = visitor(demo)
    codes = []
    while len(codes) < sessions.ALL_REQUESTS[1] - 1 and 429 not in codes:  # its own limit, not the one on all requests together
        codes.append(c.post(path).status_code)
    assert codes[-1] == 429 and set(codes[:-1]) == {200} and len(codes) > 3
    assert c.post(path).json()["detail"].startswith("Demo limit reached (") and "too many requests" not in c.post(path).text


def test_the_demo_cannot_withdraw_anything_at_google(demo):  # noqa: F811
    with pytest.raises(guard.DemoModeError):
        oauth.revoke("any-token")


def test_connecting_with_one_post_exists_only_in_the_demo(demo):  # noqa: F811
    from app.main import app as real_app

    assert "post" in demo.openapi()["paths"]["/gmail/connect"] and "/gmail/connect" not in real_app.openapi()["paths"]
