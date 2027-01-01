"""Disconnecting Gmail (brief 04, parts 2 and 3): the token goes, whatever Google answers; the session, the data and every page stay.
While disconnected nothing calls Google, nothing is recorded as an error, and everything that needs no mail works."""
import json
import re
import threading
from datetime import datetime, timedelta, timezone

import pytest
import requests
from disconnect_support import (
    AWAY, CONNECTION, CURSOR, ERROR, FRONT, OWNER, TOKEN, four_mails, logged, rows_of, tracked_two, world, writes_state,  # noqa: F401
)
from people_db import shown
from fastapi.testclient import TestClient

from app import config, gmail

STATUS_KEYS = {"state", "connected", "reconnect_required", "expected_email", "since", "withdrawn", "reminders_paused_on"}


def full(w):
    """A tracker with some of everything, filled by a sync."""
    w.fill(*tracked_two())
    w.google.add(*four_mails())
    w.connected()
    w.clean_sync()
    w.google.calls.clear()
    return w


# ---- the action ------------------------------------------------------------------------------------------------------


def test_disconnecting_needs_a_session_and_our_own_page(world):  # noqa: F811
    world.connected()
    before = world.db.gmail_rows()
    assert world.browser().post("/gmail/disconnect").status_code == 401
    for origin in ("https://evil.example", ""):
        r = world.http.post("/gmail/disconnect", headers={"Origin": origin})
        assert r.status_code == 403, origin
    assert world.http.get("/gmail/disconnect").status_code == 405  # a link cannot do it
    assert world.db.gmail_rows() == before and world.google.calls == []


GOOGLE_SAYS = {
    "done": (None, True),
    "already revoked": ((400, {"error": "invalid_token", "error_description": "Token expired or revoked"}), True),
    "already revoked, other word": ((400, {"error": "invalid_grant"}), True),
    "another 400": ((400, {"error": "unsupported_token_type"}), False),
    "a 400 that is not JSON": ((400, b"<html>invalid_token</html>"), False),
    "a 400 whose JSON is a list": ((400, [1]), False),
    "401": ((401, {"error": "invalid_token"}), False),
    "500": ((500, {"error": "internal_failure"}), False),
    "503": ((503, b""), False),
    "a timeout": (requests.Timeout("too slow"), False),
    "no connection": (requests.ConnectionError("no route to Google"), False),
}


@pytest.mark.parametrize("start", ["live, version 1", "live, version 2", "connected"])
@pytest.mark.parametrize("google", GOOGLE_SAYS)
def test_the_token_goes_whatever_google_answers(world, logged, google, start):  # noqa: F811
    answer, withdrawn = GOOGLE_SAYS[google]
    world.connected() if start == "connected" else world.live(int(start[-1]))
    token, cipher, sid = world.token(), world.db.state(TOKEN)["ciphertext"], world.cookie()["sid"]
    world.google.revoke_answer = answer
    n = len(world.db.statements)
    out = world.disconnect()
    assert (out["state"], out["connected"], out["reconnect_required"]) == ("disconnected", False, False)
    assert (out["since"], out["reminders_paused_on"], out["withdrawn"], out["expected_email"]) == ("2026-12-29", "2026-12-29", withdrawn, OWNER)
    assert world.google.asked("revoke") == [token]
    # the database: the token is gone, in the same statement as the record was written
    rec = world.db.state(CONNECTION)
    assert not world.db.state(TOKEN) and rec["email"] == OWNER and rec["disconnected_at"] and rec["paused_on"] == "2026-12-29"
    assert bool(rec["withdrawn"]) is withdrawn
    (both,) = [s for s in world.db.statements[n:] if writes_state(TOKEN)(s)]
    assert {TOKEN, CONNECTION} <= {r["key"] for r in both.payload}
    # it is nowhere to be found
    everywhere = json.dumps(world.db.tables) + json.dumps(out) + "\n".join(logged)
    assert token not in everywhere and cipher not in everywhere
    # and you are still signed in, with the same session
    assert world.cookie()["sid"] == sid and world.signed_in()
    world.google.calls.clear()
    assert world.gmail() == out and world.google.calls == []


def test_the_token_is_gone_before_google_is_asked(world):  # noqa: F811
    """If the process dies while Google is slow, the token must not be left behind."""
    world.connected()
    slow = world.google.hold("revoke")
    tab, out = world.same_browser(), {}
    t = threading.Thread(target=lambda: out.update(r=tab.post("/gmail/disconnect")))
    t.start()
    slow.wait()
    assert not world.db.state(TOKEN)
    assert world.db.state(CONNECTION)["disconnected_at"] and not world.db.state(CONNECTION)["withdrawn"]
    assert world.gmail()["state"] == "disconnected"  # everybody else already sees it
    slow.release()
    t.join()
    assert out["r"].json()["withdrawn"] is True


@pytest.mark.parametrize("row", [{"v": 2, "ciphertext": "not-a-token"}, {"v": 9, "ciphertext": "from the future"}, {"v": 1, "ciphertext": "x"}], ids=str)
def test_a_token_that_cannot_be_read_is_deleted_too(world, row):  # noqa: F811
    world.sign_in()
    world.db.put_state(TOKEN, row)
    assert world.gmail()["state"] == "reconnect"
    out = world.disconnect()
    assert (out["state"], out["withdrawn"]) == ("disconnected", False)
    assert world.google.asked("revoke") == [] and not world.db.state(TOKEN)


def test_an_expired_connection_can_be_disconnected(world):  # noqa: F811
    world.connected()
    world.google.end_permission(OWNER)
    st = world.gmail()
    assert (st["state"], st["connected"], st["reconnect_required"]) == ("reconnect", False, True) and st["reason"]
    out = world.disconnect()
    assert (out["state"], out["withdrawn"], out["reconnect_required"]) == ("disconnected", True, False) and "reason" not in out


def test_disconnecting_what_was_never_connected_changes_nothing(world):  # noqa: F811
    world.sign_in()
    world.google.calls.clear()
    before = world.db.everything()
    out = world.disconnect()
    assert (out["state"], out["since"], out["reminders_paused_on"]) == ("not_connected", None, None)
    assert world.db.everything() == before and world.google.calls == []


@pytest.mark.parametrize("first", ["done", "no connection"])
def test_disconnecting_again_keeps_the_first_date(world, first):  # noqa: F811
    world.google.revoke_answer = GOOGLE_SAYS[first][0]
    world.connected()
    out = world.disconnect()
    world.google.revoke_answer = None
    before = world.db.gmail_rows()
    world.later(days=3)
    assert world.disconnect() == out and out["since"] == "2026-12-29"
    assert world.db.gmail_rows() == before and len(world.google.asked("revoke")) == 1


def test_two_disconnects_at_once_are_one(world):  # noqa: F811
    world.connected()
    slow = world.google.hold("revoke")
    answers, lock = [], threading.Lock()

    def click(tab):
        r = tab.post("/gmail/disconnect")
        with lock:
            answers.append((r.status_code, r.json()))

    first, second = (threading.Thread(target=click, args=(world.same_browser(),)) for _ in range(2))
    first.start()
    slow.wait()
    second.start()
    second.join(0.3)  # it waits for the first, or has its answer already
    slow.release()
    first.join()
    second.join()
    assert [code for code, _ in answers] == [200, 200] and answers[0] == answers[1]
    assert answers[0][1]["state"] == "disconnected" and answers[0][1]["withdrawn"] is True
    assert len(world.google.asked("revoke")) == 1


@pytest.mark.parametrize("round_", range(5))
def test_two_disconnects_from_a_standing_start(world, round_):  # noqa: F811
    world.live()
    line, answers = threading.Barrier(2), []

    def click(tab):
        line.wait()
        answers.append(tab.post("/gmail/disconnect").json())

    both = [threading.Thread(target=click, args=(world.same_browser(),)) for _ in range(2)]
    [t.start() for t in both]
    [t.join() for t in both]
    assert len(answers) == 2 and answers[0] == answers[1] == world.gmail()
    assert len(world.google.asked("revoke")) == 1


def test_a_connection_being_stored_while_you_disconnect_does_not_outlive_it(world):  # noqa: F811
    """One tab comes back from Google, another disconnects: whichever is answered last is how it stays."""
    world.connected()
    params, tabs, out = world.google.consent(world.start_connect()), [world.same_browser(), world.same_browser()], {}
    point = world.db.hold("before", lambda st: any(r.get("key") == TOKEN and r["value"] for r in rows_of(st)) and st.op != "select")
    connecting = threading.Thread(target=lambda: out.update(connect=world.come_back(params, http=tabs[0])))
    leaving = threading.Thread(target=lambda: out.update(disconnect=world.disconnect(tabs[1])))
    connecting.start()
    point.wait()
    leaving.start()
    leaving.join(0.5)
    assert leaving.is_alive(), "answered although a token was about to be written"
    point.release()
    connecting.join()
    leaving.join()
    assert world.code(out["connect"]) == "connected" and out["disconnect"]["state"] == "disconnected"
    assert world.gmail()["state"] == "disconnected" and not world.db.state(TOKEN)
    assert not world.google.accounts[OWNER]


def test_a_sync_that_failed_before_the_disconnect_shows_nowhere(world):  # noqa: F811
    world.connected()
    world.google.down = True
    assert world.sync()["job"]["error"] and world.get("/sync/status")["last_error"]
    world.google.down = False
    world.assert_calm(world.disconnect())


def test_only_the_note_that_google_confirmed_cannot_be_written(world):  # noqa: F811
    world.connected()
    world.db.refuse(lambda st: st.op != "select" and any(r.get("key") == CONNECTION and r["value"].get("withdrawn") for r in rows_of(st)))
    http = TestClient(world.app, headers={"Origin": FRONT}, cookies=dict(world.http.cookies), raise_server_exceptions=False)
    r = http.post("/gmail/disconnect")
    assert not world.token() and not world.google.accounts[OWNER]
    assert r.status_code == 200 and r.json()["state"] == "disconnected", r.text


def test_an_old_sync_error_goes_with_the_connection(world):  # noqa: F811
    world.live()
    world.google.end_permission(OWNER)
    st = world.sync()
    assert st["job"]["error"]["reconnect_required"] is True and st["last_error"]
    world.disconnect()
    assert not world.db.state(ERROR) and world.get("/sync/status")["last_error"] is None


# ---- signing in goes on ----------------------------------------------------------------------------------------------


def test_every_signed_in_device_stays_signed_in(world):  # noqa: F811
    world.connected()
    phone = world.browser()
    world.sign_in(http=phone)
    world.disconnect()
    assert world.signed_in() and world.signed_in(phone)
    assert world.get("/gmail/status", http=phone)["state"] == "disconnected"


def test_signing_out_and_in_while_disconnected(world):  # noqa: F811
    """Withdrawing also ended the sign-in permission at Google: the next sign-in simply asks again."""
    world.disconnected()
    before = world.db.gmail_rows()
    world.post("/auth/logout")
    assert not world.signed_in()
    world.clock.now += timedelta(days=2)
    assert world.sign_in() == f"{FRONT}/" and world.signed_in()
    assert world.db.gmail_rows() == before
    assert world.gmail()["state"] == "disconnected" and world.gmail()["since"] == "2026-12-29"


# ---- the state, as the pages see it ----------------------------------------------------------------------------------


def test_the_status_in_every_state(world):  # noqa: F811
    world.sign_in()
    st = world.gmail()
    assert set(st) >= STATUS_KEYS and (st["state"], st["connected"], st["reconnect_required"]) == ("not_connected", False, False)
    assert (st["since"], st["withdrawn"], st["reminders_paused_on"], st["expected_email"]) == (None, None, None, OWNER)

    assert world.connect() == "connected"
    st = world.gmail()
    assert set(st) >= STATUS_KEYS and (st["state"], st["connected"], st["reconnect_required"]) == ("connected", True, False)
    assert (st["email"], st["messages_total"], st["threads_total"]) == (OWNER, 0, 0)
    assert (st["since"], st["withdrawn"], st["reminders_paused_on"], st["expected_email"]) == (None, None, None, OWNER)

    world.google.down = True
    st = world.gmail()
    assert set(st) >= STATUS_KEYS and (st["state"], st["connected"], st["reconnect_required"]) == ("unreachable", False, False)
    world.google.down = False
    assert world.gmail()["state"] == "connected"

    world.disconnect()
    st = world.gmail()
    assert set(st) >= STATUS_KEYS and (st["state"], st["connected"], st["reconnect_required"]) == ("disconnected", False, False)
    assert (st["since"], st["withdrawn"], st["reminders_paused_on"], st["expected_email"]) == ("2026-12-29", True, "2026-12-29", OWNER)


@pytest.mark.parametrize("utc,day", [("2026-12-29T19:59:00", "2026-12-29"), ("2026-12-29T20:00:00", "2026-12-30"), ("2026-12-29T23:30:00", "2026-12-30")])
def test_the_day_is_the_day_in_dubai(world, utc, day):  # noqa: F811
    world.clock.now = datetime.fromisoformat(utc).replace(tzinfo=timezone.utc)
    world.connected()
    out = world.disconnect()
    assert (out["since"], out["reminders_paused_on"]) == (day, day)
    assert world.get("/sync/status")["gmail"]["since"] == day


def test_a_record_that_says_disconnected_wins_over_a_token(world):  # noqa: F811
    """A token that some other process wrote back, or that was restored with a backup, is not used."""
    world.connected()
    row = world.db.state(TOKEN)
    world.disconnect()
    world.google.accounts[OWNER].add(world.google.issue(OWNER))
    world.db.put_state(TOKEN, row)
    world.google.calls.clear()
    assert world.gmail()["state"] == "disconnected"
    assert world.post("/sync", status=202)["started"] is False
    with pytest.raises(gmail.NotConnected):
        gmail.get_credentials(world.db.mine, config.get_settings())
    assert issubclass(gmail.NotConnected, gmail.ReconnectRequired) and world.google.calls == []


def test_without_a_token_there_are_no_credentials(world):  # noqa: F811
    with pytest.raises(gmail.NotConnected):
        gmail.get_credentials(world.db.mine, config.get_settings())


# ---- every page works ------------------------------------------------------------------------------------------------

NOT_PAGES = {"/auth/login", "/auth/callback", "/auth/connect-gmail", "/auth/connect-sending"}
DATA_ROUTES = {"/applications", "/applications/{app_code}", "/applications/{app_code}/timeline", "/stats/overview", "/stats/charts", "/stats/actions",
               "/stats/insight", "/notifications", "/activity", "/review", "/review/count", "/review/{item_id}/email", "/sync/status", "/gmail/status"}


def every_get(w):
    paths = {p for p, ways in w.app.openapi()["paths"].items() if "get" in ways} - NOT_PAGES
    assert DATA_ROUTES <= paths, "the routes have moved: fix the test"
    item = shown(w.db.reviews[0]["id"])
    out = [p.replace("{app_code}", "APP-001").replace("{item_id}", str(item)) for p in sorted(paths)]
    assert not [p for p in out if "{" in p]
    return out + ["/applications?due=followup", "/applications?q=globex&status=Rejected&sort=company", "/activity?limit=5"]


@pytest.mark.parametrize("state", ["disconnected", "never connected"])
def test_every_page_works_without_calling_google(world, logged, state):  # noqa: F811
    full(world)
    if state == "disconnected":
        world.disconnect()
    else:
        world.db.drop_state(TOKEN)
        world.db.drop_state(CONNECTION)
    world.google.calls.clear()
    logged.clear()
    for path in every_get(world):
        params = {"company": "Globex", "role": "AI Engineer"} if path.endswith("check-duplicates") else {}
        r = world.http.get(path, params=params) if params else world.http.get(path)
        assert r.status_code == 200, (path, r.status_code, r.text)
    assert world.google.calls == []
    assert not [line for line in logged if "failed" in line], logged  # nothing went wrong, so nothing is logged as if it had


def test_the_pages_writes_work_while_disconnected(world):  # noqa: F811
    full(world).disconnect()
    world.google.calls.clear()
    added = world.post("/applications", {"company": "Umber Works", "role": "Data Engineer", "platform": "Indeed"}, status=201)
    assert added["app_code"] in world.db.apps
    assert world.patch("APP-002", status="Under Review", notes="They called.")["display_status"] == "Under Review"
    item, unread = world.db.open_reviews
    assert world.post(f"/review/{shown(item['id'])}/resolve", {"action": "reassign", "app_code": "APP-002"})["app_code"] == "APP-002"
    assert world.post(f"/review/{shown(unread['id'])}/answer", {"kind": "not_job"})["status"] == "dismissed"
    drafts = [{"type": "new_application", "status": "open", "app_code": None, "gmail_message_id": None, "reason": "Not on your list.", "resolved_at": None,
               "payload": {"draft": {"company": c, "role": "Analyst", "platform": "Indeed", "date_applied": "2026-12-20"}}} for c in ("Lark Field", "Moss End")]
    ids = [shown(world.db.mine.table("review_items").insert(d).execute().data[0]["id"]) for d in drafts]
    assert world.post("/review/bulk", {"ids": ids[:1], "action": "create"})["done"] == 1
    assert world.post("/review/bulk", {"ids": ids[1:], "action": "dismiss"})["done"] == 1
    assert "Lark Field" in {a["company"] for a in world.db.apps.values()} and world.db.open_reviews == []
    world.post("/notifications/read", {"ids": ["followups"]})
    world.post("/stats/insight/refresh")
    world.post("/sync/away/dismiss")
    assert world.db.state(AWAY)["items"] == [] and world.google.calls == []


@pytest.mark.parametrize("state", ["disconnected", "never connected"])
def test_asking_for_a_sync_is_answered_calmly(world, logged, state):  # noqa: F811
    full(world)
    if state == "disconnected":
        world.disconnect()
    else:
        world.db.drop_state(TOKEN)
        world.db.drop_state(CONNECTION)
        world.db.put_state(ERROR, {"at": "2027-01-01T00:00:00+00:00", "message": "Gmail unreachable: TransportError", "error_id": None})  # an old one
    world.reset_memory()
    world.google.calls.clear()
    logged.clear()
    before, name = world.db.everything(), "disconnected" if state == "disconnected" else "not_connected"
    out = world.post("/sync", status=202)
    assert out["started"] is False and out["message"] == "Gmail is not connected." and out["gmail"]["state"] == name
    job = out["job"]
    assert (job["running"], job["error"], job["warning"], job["summary"]) == (False, None, None, None)
    assert set(job) >= {"id", "running", "started_at", "finished_at", "first_run", "progress", "ai_wait", "warning", "error", "summary", "away"}
    st = world.get("/sync/status")
    assert (st["syncing"], st["last_error"], st["job"]) == (False, None, None)
    assert (st["gmail"]["state"], st["gmail"]["since"]) == (name, "2026-12-29" if state == "disconnected" else None)
    assert isinstance(st["gmail"]["first_sync_pending"], bool)
    assert st["last_sync_at"] and st["last_summary"]  # what was read before is still known
    assert world.db.everything() == before and world.google.calls == [] and world.sync_threads() == []
    assert not logged


def test_a_mails_full_text_falls_back_to_the_stored_summary(world, logged):  # noqa: F811
    full(world)
    item = next(r for r in world.db.open_reviews if r["gmail_message_id"] == "m3")
    out = world.get(f"/review/{shown(item['id'])}/email")
    assert (out["source"], out["gmail_connected"]) == ("gmail", True) and "last year" in out["text"]
    world.disconnect()
    world.google.calls.clear()
    logged.clear()
    out = world.get(f"/review/{shown(item['id'])}/email")
    assert (out["source"], out["gmail_connected"]) == ("summary", False)
    assert out["text"] == world.db.emails["m3"]["summary"] and out["subject"] == "Your application"
    assert world.google.calls == [] and not logged


# ---- today's live state ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("version", [1, 2])
def test_the_connection_stored_today_keeps_working_with_no_action(world, version):  # noqa: F811
    """A token and no connection record, as in the live database on the day of the release. The person was signed in before it."""
    world.fill(*tracked_two())
    world.google.add(*four_mails())
    world.live(version)
    before = world.db.gmail_rows()
    st = world.gmail()
    assert (st["state"], st["connected"], st["email"], st["reminders_paused_on"]) == ("connected", True, OWNER, None)
    assert world.get("/sync/status")["gmail"] == {"state": "connected", "since": None, "first_sync_pending": False}
    world.clean_sync()
    assert set(world.db.emails) == {"m1", "m2", "m3", "m4"} and world.db.state(CURSOR)["at"]
    assert world.db.gmail_rows() == before
    assert world.get("/sync/status")["gmail"]["first_sync_pending"] is False  # or every page would sync again


def test_the_statuses_name_no_token(world):  # noqa: F811
    world.live()
    for path in ("/gmail/status", "/sync/status"):
        assert not re.search("S3cret|ciphertext", world.http.get(path).text)
