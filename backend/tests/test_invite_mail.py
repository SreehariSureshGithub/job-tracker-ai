"""The invitation e-mail (brief, part 1; contract, "Sending"): what it says, that it reaches exactly the person who was added, that nobody gets it twice, and that
whatever goes wrong the person stays invited and the list says what happened."""
import html
import re
from datetime import datetime

import pytest

from accounts_support import ALEX, ANA, BEN, NOBODY
from app import config, people
from disconnect_support import FRONT
from invite_support import (FROM_NAME, MAIL_ROW, NEW, NO_PERMISSION, OFF, REASONS, SENDER, SENDER_ROW, SUBJECT, WITHDRAWN, begin, brief_moment,  # noqa: F401
                            connect_timeout, cut_off, google_error, half_an_answer, m, mon, no_name, no_route, on, read_timeout, ready, reset, together, v,
                            writes_notes)
from joining_support import rows_naming
from people_db import PeopleQuery

LINES = ["Hi,",
         "I've added you to ApplTrack, the job application tracker I built. It keeps your applications in one place, so you can see where each one stands.",
         "Use this address when you join: {address}",
         "If anything is unclear, just reply to this email.",
         "Sreehari"]
FOOTER = "ApplTrack, a job application tracker by Sreehari Suresh"  # under the HTML only
GONE = ["Google", "warning", "Not expecting", "ignore", "Gmail"]


def sending_of(world):
    return world.alex.get("/people")["sending"]


def note(world, who):
    return world.entry(world.alex, who)["invitation"]


def assert_shape(invitation):
    assert set(invitation) == {"state", "at", "reason"} and invitation["state"] in ("sent", "not_sent", "unclear"), invitation
    assert datetime.fromisoformat(invitation["at"]).tzinfo and invitation["reason"] in REASONS
    if invitation["state"] != "not_sent":
        assert invitation["reason"] is None, invitation
    return invitation["state"], invitation["reason"]


def many(world, n, start=0):
    """People with a letter each."""
    made = [world.invite(world.alex, f"guest.{k}@mail.example") for k in range(start, start + n)]
    assert all(p["invitation"]["state"] == "sent" for p in made), [p["invitation"] for p in made if p["invitation"]["state"] != "sent"][:1]
    return made


# ---- the letter ------------------------------------------------------------------------------------------------------


def test_adding_somebody_sends_one_letter(on):
    made = on.invite(on.alex, "New.One@Mail.Example")
    assert assert_shape(made["invitation"]) == ("sent", None) and made["status"] == "invited"
    assert datetime.fromisoformat(made["invitation"]["at"]) == on.clock.now
    assert on.sent() == ["New.One@Mail.Example"] and on.tried() == 1
    assert note(on, made["id"]) == made["invitation"]
    then, = on.google.seen
    assert then.person["id"] == made["id"] and then.person["status"] == "invited", "sent before the person was on the list"


def test_who_it_is_from_and_what_it_is_called(on):
    on.invite(on.alex)
    letter, = on.google.outbox
    assert letter.sender == (FROM_NAME, SENDER) and letter.subject == SUBJECT and letter.to == NEW and letter.account == SENDER
    assert set(letter.headers()) <= {"from", "subject", "mime-version", "content-type", "content-transfer-encoding"}
    assert re.search(rb'^From: "?Sreehari Suresh"? <', letter.blob, re.M)
    assert letter.msg.get_content_type() == "multipart/alternative"
    assert [p.get_content_type() for p in letter.parts()] == ["text/plain", "text/html"], "the last one is the one a mail program shows"
    assert not [p for p in letter.parts() if p.get_filename() or p.get("Content-Disposition")]


def test_the_words_of_the_brief_in_both_parts(on):
    on.invite(on.alex)
    letter, = on.google.outbox
    text, shown = " ".join(letter.text.split()), letter.shown()
    for line in LINES:
        line = line.replace("{address}", NEW)
        assert line in text, f"not in the plain text: {line}"
        assert line in shown, f"not in the HTML: {line}"
    for words, end in ((text, ""), (shown, f" {FOOTER}")):
        places = [words.index(line.replace("{address}", NEW)) for line in LINES]
        assert places == sorted(places), "in another order"
        assert words.count(NEW) == 1
        assert words.endswith(f"just reply to this email. Sreehari{end}") and words.count("Open ApplTrack") == 1
        assert places[1] < words.index("Open ApplTrack") < places[2]
        assert not [w for w in GONE if w.lower() in words.lower()]
    assert text.count(FRONT) == 1, "the link once"
    assert FRONT not in shown and letter.html.count(FRONT) == 1, "the button and no second link"


@pytest.mark.parametrize("address", ["https://appltrack.example", "https://appltrack.example/"])
def test_the_link_is_the_apps_address_from_the_settings(on, address):
    on.mp.setenv("FRONTEND_URL", address)
    config.get_settings.cache_clear()
    on.invite(on.alex)
    letter, = on.google.outbox
    links = re.findall(r'href="([^"]*)"', letter.html)
    assert links and {html.unescape(x).rstrip("/") for x in links} == {"https://appltrack.example"}
    for part in (letter.text, letter.html):
        assert {u.rstrip("/.") for u in re.findall(r"https?://[^\s\"'<>)]+", part)} == {"https://appltrack.example"}


def test_nothing_from_outside_and_no_tracking(on):
    on.invite(on.alex)
    letter, = on.google.outbox
    page = letter.html.lower()
    for word in ("<img", "<script", "<link", "<iframe", "<object", "<form", "<svg", "<video", "@import", "@font-face", "url(", "src=", "background=", "srcset", "data:", "cid:",
                 "utm_", "onclick", "onload", "track", "pixel"):
        assert word not in page.replace("appltrack", "").replace("job application tracker", ""), word
    assert not [u for u in re.findall(r"https?://[^\s\"'<>)]+", letter.html) if "?" in u or "#" in u]


def test_it_is_built_for_phone_and_dark_mode(on):
    on.invite(on.alex)
    page = on.google.outbox[0].html
    assert re.match(r"\s*<!doctype html", page, re.I)
    assert re.search(r'<meta[^>]+name="color-scheme"[^>]+content="[^"]*light[^"]*dark', page, re.I) and re.search(r'<meta[^>]+name="viewport"', page, re.I)
    assert "max-width:560px" in page and 'width="100%"' in page, "a card that shrinks with the screen"
    assert page.count("<a ") == 1, "one button"
    dark = re.search(r"@media \(prefers-color-scheme: dark\) \{(.*?)\n\}", page, re.S)[1]
    assert set(re.findall(r"\.(\w+) \{", dark)) == set(re.findall(r'class="(\w+)"', page)), "every part has its dark colours"
    assert "{{" not in page and "}}" not in page


def test_the_text_to_copy_is_the_text_of_the_letter(on):
    """Somebody without a sending address copies what the letter would have said."""
    template = on.alex.get("/people")["invitation_text"]
    assert template.count("{address}") == 1
    on.invite(on.alex)
    assert template.replace("{address}", NEW).split() == on.google.outbox[0].text.split()
    on.alex.post("/people/sending/disconnect")
    assert on.alex.get("/people")["invitation_text"] == template


def test_how_the_requests_are_made(on):
    """Never longer than a page waits, and as the contract says: 10 s to refresh, 5 s to connect and 20 s to answer."""
    on.invite(on.alex)
    refresh, send = on.google.timeouts["refresh"], on.google.timeouts["send"]
    assert len(send) == 1 and isinstance(send[0], tuple) and send[0][0] <= 10 and send[0][1] <= 30, send
    assert refresh and all(t is not None and (max(t) if isinstance(t, tuple) else t) <= 15 for t in refresh), refresh


def test_the_token_is_used_for_sending_and_nothing_else(on):
    """Also by the pages and the syncs that follow."""
    on.invite(on.alex)
    for path in ("/people", "/gmail/status", "/sync/status", "/notifications", "/account/export", "/auth/me"):
        assert on.alex.http.get(path).status_code == 200
    on.start(on.alex)
    on.finish(on.alex)
    assert {what for what, who in on.google.who if who == SENDER} == {"refresh", "send"}


# ---- with nothing connected ------------------------------------------------------------------------------------------


def test_without_a_sending_address_it_is_as_it_was(v):
    made = v.invite(v.alex)
    assert made["invitation"] is None and made["status"] == "invited" and note(v, made["id"]) is None
    assert not v.google.calls and not v.tried() and v.state(ALEX, MAIL_ROW) in (None, {})
    for path in (f"/people/{made['id']}/invitation", "/people/sending/test"):
        r = v.alex.call("POST", path)
        assert r.status_code == 409 and isinstance(r.json()["detail"], str) and len(r.json()["detail"]) > 15
    assert note(v, made["id"]) is None and not v.tried()


def test_somebody_added_before_gets_it_later(v):
    made = v.invite(v.alex)
    ready(v)
    assert note(v, made["id"]) is None and not v.tried(), "connecting an address sends nothing by itself"
    assert assert_shape(v.again(v.alex, made["id"])["invitation"]) == ("sent", None) and v.sent() == [NEW]


# ---- refused before anything is sent ---------------------------------------------------------------------------------


@pytest.mark.parametrize("address, status", [
    ("not an address", 422), ("", 422), ("a@b.example\nBcc: x@y.example", 422), ("a@b.example\r\nSubject: hi", 422), ("a@b.example,c@d.example", 422),
    ("A B <a@b.example>", 422), ("<a@b.example>", 422), ('"a b"@b.example', 422), ("gr\u00fcn@mail.example", 422), ("a@b.example\x00", 422), ("a@b.example\u2028c", 422),
    (ANA.email, 409), (ALEX.email, 409)])
def test_an_address_that_is_refused_gets_no_letter(on, address, status):
    before = on.everything()
    assert on.alex.call("POST", "/people", json={"email": address}).status_code == status
    assert on.everything() == before and not on.tried()


def test_adding_the_same_address_twice_sends_one(on):
    on.invite(on.alex)
    assert on.alex.call("POST", "/people", json={"email": NEW.upper()}).status_code == 409
    assert on.sent() == [NEW]


# ---- what goes wrong -------------------------------------------------------------------------------------------------


def refresh(answer):
    return lambda w: setattr(w.google, "refresh_answer", answer)


def send(answer, out=False):
    def prepare(w):
        w.google.send_answer, w.google.goes_out_anyway = answer, out
    return prepare


SERVER = {"unreachable", "refused", None}  # an error answer of a server in trouble: the contract leaves the word open
FAILURES = {  # how, the state, which reasons are right, and how the sending address stands afterwards
    "token withdrawn": (lambda w: w.google.end_permission(SENDER), "not_sent", {"stopped"}, "stopped"),
    "refresh: invalid_grant": (refresh(WITHDRAWN), "not_sent", {"stopped"}, "stopped"),
    "refresh: no connection": (refresh(no_route()), "not_sent", {"unreachable"}, "on"),
    "refresh: no name": (refresh(no_name()), "not_sent", {"unreachable"}, "on"),
    "refresh: no answer": (refresh(read_timeout()), "not_sent", {"unreachable"}, "on"),
    "refresh: 500": (refresh((500, {"error": "internal_failure"})), "not_sent", SERVER, "on"),
    "refresh: 503 in html": (refresh((503, b"<html>busy</html>")), "not_sent", SERVER, "on"),
    "refresh: 429": (refresh((429, {"error": "rate_limit_exceeded"})), "not_sent", SERVER, "on"),
    "refresh: our settings are wrong": (refresh((401, {"error": "invalid_client", "error_description": "The OAuth client was not found."})), "not_sent", SERVER, "on"),
    "refresh: 200 without a token": (refresh((200, {})), "not_sent", SERVER, "on"),
    "send: no connection": (send(no_route()), "not_sent", {"unreachable"}, "on"),
    "send: no name": (send(no_name()), "not_sent", {"unreachable"}, "on"),
    "send: no connection in time": (send(connect_timeout()), "not_sent", {"unreachable"}, "on"),
    "send: 400": (send(google_error(400, "Invalid To header", "invalidArgument")), "not_sent", {"refused"}, "on"),
    "send: 403, rate": (send(google_error(403, "User-rate limit exceeded.", "userRateLimitExceeded")), "not_sent", {"refused"}, "on"),
    "send: 403, api not switched on": (send(google_error(403, "Gmail API has not been used in project 1 before or it is disabled.", "accessNotConfigured",
                                                         "PERMISSION_DENIED")), "not_sent", {"refused"}, "on"),
    "send: 403, no permission": (send(NO_PERMISSION), "not_sent", {"stopped"}, "stopped"),
    "send: 429": (send(google_error(429, "User-rate limit exceeded.", "rateLimitExceeded")), "not_sent", {"refused"}, "on"),
    "send: 500": (send(google_error(500, "Internal error", "backendError")), "not_sent", SERVER, "on"),
    "send: 503 in html": (send((503, b"<html>busy</html>")), "not_sent", SERVER, "on"),
    "send: no answer": (send(read_timeout()), "unclear", {None}, "on"),
    "send: no answer, and it went out": (send(read_timeout(), True), "unclear", {None}, "on"),
    "send: cut off": (send(cut_off()), "unclear", {None}, "on"),
    "send: cut off, and it went out": (send(cut_off(), True), "unclear", {None}, "on"),
    "send: reset": (send(reset(), True), "unclear", {None}, "on"),
    "send: half an answer": (send(half_an_answer(), True), "unclear", {None}, "on"),
}


@pytest.mark.parametrize("why", FAILURES)
def test_the_person_is_invited_whatever_happens(on, why):
    break_it, state, reasons, then = FAILURES[why]
    break_it(on)
    made = on.invite(on.alex)
    got = assert_shape(made["invitation"])
    assert got[0] == state and got[1] in reasons, got
    assert made["status"] == "invited" and len(on.place.rows("users")) == 4
    assert note(on, made["id"]) == made["invitation"]
    assert on.tried() == (1 if why.startswith("send") else 0), "tried again by itself"
    assert sending_of(on)["state"] == then and sending_of(on)["email"] == SENDER
    assert bool(on.state(ALEX, SENDER_ROW).get("stopped_at")) == (then == "stopped")
    assert not on.google.asked("revoke")
    # The person can sign in, letter or not.
    on.google.refresh_answer = on.google.send_answer = None
    assert on.sign_in_at(on.stranger(), NEW) == f"{FRONT}/"


@pytest.mark.parametrize("why", FAILURES)
def test_send_again_after_that(on, why):
    """At once when nothing was sent. Not within ten minutes when it may have been: nobody gets two."""
    break_it, state, _, then = FAILURES[why]
    break_it(on)
    made, out = on.invite(on.alex), len(on.google.outbox)
    on.google.refresh_answer = on.google.send_answer = None
    if then == "stopped":
        again = on.again(on.alex, made["id"])
        assert assert_shape(again["invitation"]) == ("not_sent", "stopped") and not on.google.outbox
        assert on.sending(on.alex) == "connected"
    if state == "unclear":
        tries = on.tried()
        r = on.alex.call("POST", f"/people/{made['id']}/invitation")
        assert r.status_code == 429 and on.tried() == tries and len(on.google.outbox) == out
        assert note(on, made["id"])["state"] == "unclear", "a refused click changed what is known"
        on.pass_time(minutes=10, seconds=1)
    assert assert_shape(on.again(on.alex, made["id"])["invitation"]) == ("sent", None)
    assert on.sent() == [NEW] * (out + 1)


def test_a_stopped_address_is_not_tried_at_google_again_and_again(on):
    on.google.end_permission(SENDER)
    made = on.invite(on.alex)
    first = on.state(ALEX, SENDER_ROW)
    for address in ("second.one@mail.example", "third.one@mail.example"):
        assert assert_shape(on.invite(on.alex, address)["invitation"]) == ("not_sent", "stopped")
    assert sending_of(on)["state"] == "stopped" and on.state(ALEX, SENDER_ROW)["id"] == first["id"] and not on.tried()
    assert made["status"] == "invited"


def test_an_error_nobody_thought_of(on):
    for error in (ValueError("odd"), KeyError("x"), OSError("disk"), UnicodeError("u")):
        on.google.send_answer = error
        made = on.invite(on.alex, f"{type(error).__name__.lower()}@mail.example")
        assert made["status"] == "invited" and made["invitation"]["state"] in ("not_sent", "unclear")


def test_an_answer_that_is_no_json_is_still_an_answer(on):
    on.google.send_answer, on.google.goes_out_anyway = (200, b"ok"), True
    assert on.invite(on.alex)["invitation"]["state"] == "sent"


def test_the_try_is_written_down_before_google_gets_it(on):
    """If the server dies in the middle, it says "unclear" afterwards and not that nothing was tried."""
    hold, tab = on.google.hold("send"), on.alex.again()
    made = begin(lambda: on.invite(tab))
    hold.wait()
    who = next(u for u in on.place.rows("users") if u["email"] == NEW)["id"]
    assert note(on, who)["state"] == "unclear"
    hold.release()
    assert made()["invitation"]["state"] == "sent" and note(on, who)["state"] == "sent"


# ---- the database fails ----------------------------------------------------------------------------------------------


def test_nothing_is_sent_when_it_cannot_be_written_down_first(mon):
    with mon.database_refuses(writes_notes):
        made = mon.invite(mon.alex)
        assert not mon.tried(), "sent although nobody would know of it"
        assert made["status"] == "invited" and (made["invitation"] is None or made["invitation"]["state"] == "not_sent")
    assert mon.entry(mon.alex, made["id"])["status"] == "invited"
    assert mon.again(mon.alex, made["id"])["invitation"]["state"] == "sent" and mon.sent() == [NEW]


def test_sent_and_then_the_result_cannot_be_written_down(mon):
    with mon.database_refuses(writes_notes, after=1):
        made = mon.invite(mon.alex)
        assert made["status"] == "invited" and made["invitation"]["state"] in ("sent", "unclear")
    assert mon.sent() == [NEW] and note(mon, made["id"])["state"] == "unclear"
    assert mon.alex.call("POST", f"/people/{made['id']}/invitation").status_code == 429 and mon.sent() == [NEW]


@pytest.mark.parametrize("what", ["the sending address", "the notes", "both"])
def test_what_is_stored_cannot_be_read(mon, what):
    mon.invite(mon.alex, "second.one@mail.example")  # so that there are notes
    picks = {"the sending address": {SENDER_ROW}, "the notes": {MAIL_ROW}, "both": {SENDER_ROW, MAIL_ROW}}[what]
    with mon.database_refuses(lambda op, keys: op == "select" and keys & picks):
        made = mon.invite(mon.alex)
    assert made["status"] == "invited" and mon.sent() == ["second.one@mail.example"], "the limits cannot be known"
    assert mon.entry(mon.alex, made["id"])["status"] == "invited"


def test_that_it_has_stopped_cannot_be_written_down(mon):
    mon.google.end_permission(SENDER)
    with mon.database_refuses(lambda op, keys: op != "select" and SENDER_ROW in keys):
        made = mon.invite(mon.alex)
    assert made["status"] == "invited" and made["invitation"]["state"] == "not_sent"


@pytest.mark.parametrize("value", [{}, []], ids=str)
def test_notes_that_are_empty(v, value):
    v.place.put({"sync_state": [{"user_id": ALEX.id, "key": MAIL_ROW, "value": value, "updated_at": v.clock.now.isoformat()}]})
    ready(v)
    assert v.alex.get("/people")["sending"]["state"] == "on"
    assert v.invite(v.alex)["status"] == "invited"


# ---- send again ------------------------------------------------------------------------------------------------------


def test_send_again_is_for_people_who_have_not_joined(on):
    made = on.invite(on.alex)
    on.pass_time(minutes=11)
    for who, status in ((NOBODY, 404), ("not-an-id", 404), (ANA.id, 409), (ALEX.id, 409)):
        r = on.alex.call("POST", f"/people/{who}/invitation")
        assert r.status_code == status and isinstance(r.json()["detail"], str), (who, r.text)
    on.alex.post(f"/people/{made['id']}/block")
    assert on.alex.call("POST", f"/people/{made['id']}/invitation").status_code == 409
    on.alex.post(f"/people/{made['id']}/unblock")
    assert on.sent() == [NEW]
    assert on.again(on.alex, made["id"])["invitation"]["state"] == "sent"
    on.sign_in_at(on.stranger(), NEW)
    on.pass_time(minutes=11)
    assert on.alex.call("POST", f"/people/{made['id']}/invitation").status_code == 409
    assert on.sent() == [NEW] * 2


def test_send_again_answers_200_also_when_it_fails(on):
    made = on.invite(on.alex)
    on.pass_time(minutes=11)
    on.google.send_answer = google_error(500, "Internal error", "backendError")
    again = on.again(on.alex, made["id"])
    assert again["id"] == made["id"] and again["invitation"]["state"] == "not_sent" and note(on, made["id"]) == again["invitation"]


# ---- the two limits --------------------------------------------------------------------------------------------------


def refused_for_now(world, path):
    tries, before = world.tried(), world.state(ALEX, MAIL_ROW)
    r = world.alex.call("POST", path)
    assert r.status_code == 429 and isinstance(r.json()["detail"], str) and len(r.json()["detail"]) > 15, (r.status_code, r.text)
    assert world.tried() == tries and world.state(ALEX, MAIL_ROW) == before


@pytest.mark.parametrize("restart", [False, True], ids=["", "the server was restarted"])
def test_one_letter_in_ten_minutes(on, restart):
    made = on.invite(on.alex)
    path = f"/people/{made['id']}/invitation"
    refused_for_now(on, path)
    on.pass_time(minutes=9, seconds=59)
    if restart:
        on.restart()
    refused_for_now(on, path)
    on.pass_time(seconds=2)
    assert on.again(on.alex, made["id"])["invitation"]["state"] == "sent" and on.sent() == [NEW] * 2
    refused_for_now(on, path)


def test_a_letter_to_one_does_not_hold_up_another(on):
    a, b = on.invite(on.alex), on.invite(on.alex, "second.one@mail.example")
    assert a["invitation"]["state"] == b["invitation"]["state"] == "sent"


def test_clicks_that_were_refused_do_not_count(on):
    """Otherwise an impatient owner never gets a letter out."""
    made = on.invite(on.alex)
    for _ in range(9):
        on.pass_time(minutes=1)
        refused_for_now(on, f"/people/{made['id']}/invitation")
    on.pass_time(minutes=1, seconds=1)
    assert on.again(on.alex, made["id"])["invitation"]["state"] == "sent"


@pytest.mark.parametrize("second", [NEW, NEW.upper()])
def test_removed_and_added_again(on, second):
    """A new row with a new id, the same mailbox: no second letter within ten minutes."""
    made = on.invite(on.alex)
    on.alex.post(f"/people/{made['id']}/remove", {"confirm": NEW})
    again = on.invite(on.alex, second)
    assert again["id"] != made["id"] and assert_shape(again["invitation"]) == ("not_sent", "too_soon") and on.sent() == [NEW]
    on.pass_time(minutes=10, seconds=1)
    assert on.again(on.alex, again["id"])["invitation"]["state"] == "sent"


def test_removed_and_added_again_with_other_dots(on):
    a, b = "long.name.nobody.has.at.all.ever@gmail.com", "longnamenobodyhasatallever+x@gmail.com"
    made = on.invite(on.alex, a)
    on.alex.post(f"/people/{made['id']}/remove", {"confirm": a})
    assert assert_shape(on.invite(on.alex, b)["invitation"]) == ("not_sent", "too_soon") and on.sent() == [a]


def test_removed_and_added_again_when_nothing_was_sent(on):
    on.google.send_answer = no_route()
    made = on.invite(on.alex)
    on.alex.post(f"/people/{made['id']}/remove", {"confirm": NEW})
    on.google.send_answer = None
    assert on.invite(on.alex)["invitation"]["state"] == "sent" and on.sent() == [NEW]


def test_a_person_who_deletes_the_account_and_is_added_again(on):
    on.invite(on.alex)
    tab = on.stranger()
    on.sign_in_at(tab, NEW)
    tab.post("/account/delete", {"confirm": NEW})
    assert assert_shape(on.invite(on.alex)["invitation"]) == ("not_sent", "too_soon") and on.sent() == [NEW]


def test_fifty_in_a_day(on):
    """Forty-nine people and the test e-mail. The fifty-first person is invited, without a letter."""
    people_ = many(on, 49)
    assert assert_shape(on.alex.post("/people/sending/test")["invitation"]) == ("sent", None)
    late = on.invite(on.alex)
    assert late["status"] == "invited" and assert_shape(late["invitation"]) == ("not_sent", "limit") and on.tried() == 50
    on.pass_time(minutes=11)
    refused_for_now(on, f"/people/{late['id']}/invitation")
    refused_for_now(on, f"/people/{people_[0]['id']}/invitation")
    refused_for_now(on, "/people/sending/test")
    on.restart()
    refused_for_now(on, f"/people/{late['id']}/invitation")
    # Taking somebody off the list makes no room.
    on.alex.post(f"/people/{people_[0]['id']}/remove", {"confirm": people_[0]["email"]})
    refused_for_now(on, f"/people/{late['id']}/invitation")
    on.pass_time(hours=23, minutes=48)
    refused_for_now(on, f"/people/{late['id']}/invitation")
    on.pass_time(minutes=2)
    assert on.again(on.alex, late["id"])["invitation"]["state"] == "sent" and on.tried() == 51


def test_any_twenty_four_hours_not_a_calendar_day(mon):
    many(mon, 30)
    mon.pass_time(hours=20)
    many(mon, 20, start=30)
    mon.pass_time(hours=3, minutes=59)
    assert mon.invite(mon.alex)["invitation"]["reason"] == "limit"
    mon.pass_time(minutes=2)
    many(mon, 30, start=50)  # the first thirty are a day old, the twenty are not
    assert mon.invite(mon.alex, "one.too.many@mail.example")["invitation"]["reason"] == "limit" and len(mon.sent()) == 80


def test_what_failed_does_not_count_and_what_is_unclear_does(mon):
    many(mon, 48)
    mon.google.send_answer = no_route()
    for n in range(5):
        assert mon.invite(mon.alex, f"failed.{n}@mail.example")["invitation"]["state"] == "not_sent"
    mon.google.send_answer = read_timeout()
    assert mon.invite(mon.alex, "unclear.one@mail.example")["invitation"]["state"] == "unclear"
    mon.google.send_answer = None
    many(mon, 1, start=48)
    assert mon.invite(mon.alex)["invitation"]["reason"] == "limit"


# ---- two at once -----------------------------------------------------------------------------------------------------


def test_a_double_click_on_add(on):
    tabs = [on.alex.again() for _ in range(4)]
    got = together(*(lambda t=t: t.call("POST", "/people", json={"email": NEW}) for t in tabs))
    assert sorted(r.status_code for r in got) == [201, 409, 409, 409] and on.sent() == [NEW] and on.tried() == 1


def test_a_double_click_on_send_again(on):
    made = on.invite(on.alex)
    on.pass_time(minutes=11)
    tabs = [on.alex.again() for _ in range(4)]
    got = together(*(lambda t=t: t.call("POST", f"/people/{made['id']}/invitation") for t in tabs))
    codes = sorted(r.status_code for r in got)
    assert codes[0] == 200 and set(codes) <= {200, 429} and on.sent() == [NEW] * 2, codes


def test_the_second_click_comes_while_google_has_the_first(on):
    """The moment is chosen: the letter is handed over, and no answer is there yet."""
    made = on.invite(on.alex)
    on.pass_time(minutes=11)
    hold, one, two = on.google.hold("send"), on.alex.again(), on.alex.again()
    path = f"/people/{made['id']}/invitation"
    first = begin(lambda: one.call("POST", path))
    hold.wait()
    second = begin(lambda: two.call("POST", path))
    brief_moment(second.over, 0.3)
    assert on.tried() == 2, "the second click sent one as well"
    hold.release()
    assert first().status_code == 200 and second().status_code in (200, 429) and on.sent() == [NEW] * 2


def test_add_and_send_again_at_the_same_moment(on):
    """Another tab sees the new person in the list while the letter of "Add" is under way."""
    hold, tab = on.google.hold("send"), on.alex.again()
    adding = begin(lambda: on.invite(tab))
    hold.wait()
    who = next(u for u in on.place.rows("users") if u["email"] == NEW)["id"]
    other = on.alex.again()
    clicked = begin(lambda: other.call("POST", f"/people/{who}/invitation"))
    brief_moment(clicked.over, 0.3)
    hold.release()
    assert adding()["invitation"]["state"] == "sent" and clicked().status_code in (200, 429)
    assert on.sent() == [NEW] and note(on, who)["state"] == "sent"


def test_a_double_click_on_the_test_e_mail(on):
    tabs = [on.alex.again() for _ in range(3)]
    got = together(*(lambda t=t: t.call("POST", "/people/sending/test") for t in tabs))
    assert sorted(r.status_code for r in got)[0] == 200 and on.sent() == [ALEX.email]


def test_six_people_at_once_and_nothing_is_forgotten(on):
    """All the notes are in one row: two letters at the same moment must not write over each other."""
    tabs = [on.alex.again() for _ in range(6)]
    names = [f"guest.{n}@mail.example" for n in range(6)]
    got = together(*(lambda t=t, a=a: on.invite(t, a) for t, a in zip(tabs, names)))
    assert [p["invitation"]["state"] for p in got] == ["sent"] * 6 and sorted(on.sent()) == names
    assert {p["email"]: (p["invitation"] or {}).get("state") for p in on.alex.get("/people")["people"] if p["email"] in names} == dict.fromkeys(names, "sent")
    on.restart()
    for p in got:
        refused_for_now(on, f"/people/{p['id']}/invitation")


def test_the_last_free_place_of_the_day_is_given_once(mon):
    many(mon, 49)
    tabs = [mon.alex.again() for _ in range(4)]
    got = together(*(lambda t=t, n=n: mon.invite(t, f"late.{n}@mail.example") for n, t in enumerate(tabs)))
    assert sorted(p["invitation"]["state"] for p in got) == ["not_sent"] * 3 + ["sent"] and len(mon.sent()) == 50


def test_the_last_place_while_google_is_slow(mon):
    """The same without luck: the fiftieth stands at Google when the fifty-first is added."""
    many(mon, 49)
    hold, one, two = mon.google.hold("send"), mon.alex.again(), mon.alex.again()
    first = begin(lambda: mon.invite(one, "late.1@mail.example"))
    hold.wait()
    second = begin(lambda: mon.invite(two, "late.2@mail.example"))
    brief_moment(second.over, 0.5)
    tries = mon.tried()
    hold.release()
    assert first()["invitation"]["state"] == "sent" and assert_shape(second()["invitation"]) == ("not_sent", "limit") and tries == 50 == len(mon.sent())


# ---- joined, blocked or removed at the same moment -------------------------------------------------------------------


def after_statement(world, monkeypatch, n, something):
    """`something` begins in another thread right after the n-th statement on `users` that is made from now on. It gets a moment to finish and may also
    have to wait: both are right."""
    real, seen, started = PeopleQuery.execute, [], []

    def execute(self):
        result = real(self)
        if self.name == "users" and len(seen) < n:
            seen.append(self.op)
            if len(seen) == n:
                started.append(begin(something))
                brief_moment(started[0].over, 0.3)
        return result
    monkeypatch.setattr(PeopleQuery, "execute", execute)
    return started


@pytest.mark.parametrize("what", ["block", "remove", "join"])
@pytest.mark.parametrize("n", range(1, 9))
def test_in_any_gap_of_send_again(mon, monkeypatch, what, n):
    """Nobody who is blocked, gone or has joined when a letter is handed over gets one, and nothing is left behind of who is gone."""
    made = mon.invite(mon.alex)
    mon.pass_time(minutes=11)
    other, guest = mon.alex.again(), mon.stranger()
    path = f"/people/{made['id']}"
    do = {"block": lambda: other.call("POST", f"{path}/block").status_code, "remove": lambda: other.call("POST", f"{path}/remove", json={"confirm": NEW}).status_code,
          "join": lambda: mon.sign_in_at(guest, NEW)}[what]
    came = after_statement(mon, monkeypatch, n, do)
    r = mon.alex.call("POST", f"{path}/invitation")
    if not came:  # there are fewer statements than that: the plain case
        assert r.status_code == 200 and mon.sent() == [NEW] * 2
        return
    assert came[0]() in (200, f"{FRONT}/")
    assert r.status_code in (200, 404, 409), r.text
    for then in mon.google.seen[1:] if what != "join" else ():  # signing in waits for nothing: a letter may cross with it
        assert then.person and then.person["status"] == "invited", f"sent to somebody who is {then.person and then.person['status']}"
    assert mon.tried() <= 2
    row = next(iter(mon.place.rows("users", id=made["id"])), None)
    if what == "remove":
        assert row is None and not rows_naming(mon, NEW, made["id"]), "something of the removed person is left"
    else:
        assert row["status"] == {"block": "blocked", "join": "active"}[what]


@pytest.mark.parametrize("what", ["block", "remove", "join"])
def test_while_google_has_the_letter(on, what):
    hold, tab = on.google.hold("send"), on.alex.again()
    adding = begin(lambda: on.invite(tab))
    hold.wait()
    who = next(u for u in on.place.rows("users") if u["email"] == NEW)["id"]
    other, guest = on.alex.again(), on.stranger()
    path = f"/people/{who}"
    doing = begin({"block": lambda: other.call("POST", f"{path}/block").status_code, "remove": lambda: other.call("POST", f"{path}/remove", json={"confirm": NEW}).status_code,
                   "join": lambda: on.sign_in_at(guest, NEW)}[what])
    brief_moment(doing.over, 0.3)
    hold.release()
    made = adding()
    assert doing() in (200, f"{FRONT}/") and made["id"] == who and on.sent() == [NEW]
    if what == "remove":
        assert not rows_naming(on, NEW, who), "the note came back after the person was gone"
    else:
        assert on.entry(on.alex, who)["status"] == {"block": "blocked", "join": "active"}[what]
        assert note(on, who)["state"] == "sent"


def test_disconnected_while_google_has_the_letter(on):
    hold, tab, other = on.google.hold("send"), on.alex.again(), on.alex.again()
    adding = begin(lambda: on.invite(tab))
    hold.wait()
    ending = begin(lambda: other.post("/people/sending/disconnect"))
    brief_moment(ending.over, 0.3)
    hold.release()
    assert adding()["status"] == "invited" and ending()["sending"] == OFF and sending_of(on) == OFF


# ---- gone for good ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("how", ["removed by the owner", "deletes the account"])
def test_nothing_is_left_of_who_is_gone(on, how):
    made, stays = on.invite(on.alex), on.invite(on.alex, "second.one@mail.example")
    assert rows_naming(on, made["id"]), "the note is not where this test looks"
    if how == "removed by the owner":
        on.alex.post(f"/people/{made['id']}/remove", {"confirm": NEW})
    else:
        tab = on.stranger()
        on.sign_in_at(tab, NEW)
        tab.post("/account/delete", {"confirm": NEW})
    assert not rows_naming(on, NEW, made["id"])
    assert note(on, stays["id"])["state"] == "sent" and sending_of(on)["state"] == "on"


@pytest.mark.parametrize("how", ["removed by the owner", "deletes the account"])
def test_a_note_that_cannot_be_deleted_keeps_nobody_here(mon, how):
    made, tab = mon.invite(mon.alex), mon.stranger()
    mon.sign_in_at(tab, NEW)
    with mon.database_refuses(lambda op, keys: MAIL_ROW in keys):
        if how == "removed by the owner":
            assert mon.alex.post(f"/people/{made['id']}/remove", {"confirm": NEW})["removed"] is True
        else:
            assert tab.post("/account/delete", {"confirm": NEW})["deleted"] is True
    assert not mon.place.rows("users", id=made["id"]) and len(mon.alex.get("/people")["people"]) == 3


def test_a_removal_that_fails_keeps_what_is_known(mon, monkeypatch):
    """The database refuses the deletion: the person is still there, and so is what the list says of the letter."""
    made = mon.invite(mon.alex)
    def rpc(name, given=None, **kw):
        from people_db import refuse

        refuse("no", "57014")
    with monkeypatch.context() as mp:
        mp.setattr(mon.place.db, "rpc", rpc)
        assert mon.alex.call("POST", f"/people/{made['id']}/remove", json={"confirm": NEW}).status_code == 503
    assert note(mon, made["id"])["state"] == "sent"


# ---- the test e-mail -------------------------------------------------------------------------------------------------


def test_the_test_e_mail(on):
    on.invite(on.alex)
    on.google.outbox.clear()
    out = on.alex.post("/people/sending/test")
    assert set(out) == {"invitation", "sending"} and assert_shape(out["invitation"]) == ("sent", None) and out["sending"] == sending_of(on)
    letter, = on.google.outbox
    assert letter.to == ALEX.email and letter.sender == (FROM_NAME, SENDER) and letter.subject == f"Test: {SUBJECT}"
    words = letter.shown()
    for line in LINES:
        assert line.replace("{address}", ALEX.email) in words, "it is not the real invitation"
    refused_for_now(on, "/people/sending/test")
    on.pass_time(minutes=10, seconds=1)
    assert on.alex.post("/people/sending/test")["invitation"]["state"] == "sent"


def test_the_test_e_mail_with_an_address_of_ones_own(v):
    """The sending address may be the owner's own: a letter to oneself."""
    ready(v, ALEX.email)
    assert v.alex.post("/people/sending/test")["invitation"]["state"] == "sent"
    assert v.sent() == [ALEX.email] and v.google.outbox[0].sender == (FROM_NAME, ALEX.email)


def test_the_test_e_mail_says_what_is_wrong(on):
    on.google.send_answer = no_route()
    out = on.alex.post("/people/sending/test")
    assert assert_shape(out["invitation"]) == ("not_sent", "unreachable") and out["sending"]["state"] == "on"
    on.google.send_answer = None
    on.google.end_permission(SENDER)
    out = on.alex.post("/people/sending/test")
    assert assert_shape(out["invitation"]) == ("not_sent", "stopped") and out["sending"]["state"] == "stopped"


# ---- odd addresses ---------------------------------------------------------------------------------------------------

MUST_ARRIVE = {  # nothing unusual for a mail server
    "an apostrophe": "o'brien@mail.example", "an ampersand": "a&b@mail.example", "an entity": "a&amp@mail.example", "a plus": "a+b@mail.example", "a percent": "50%s@mail.example",
    "braces": "{address}@mail.example", "braces twice": "{{address}}{0}@mail.example", "a pipe": "a|b@mail.example", "a dollar": "$address${x}@mail.example", "a slash": "a/b@mail.example",
    "a question mark": "who?x=1@mail.example", "a hash": "a#b@mail.example", "a backtick": "`a`@mail.example", "capitals": "Other.ONE@Mail.Example", "a dash first": "-rf@mail.example",
    "a hundred": "x" * 40 + "." + "y" * 23 + "@" + "z" * 30 + ".example",
}
MAY_BE_REFUSED = {  # let through by people.is_address: sent to exactly this address, or not at all and the list says "address"
    "an encoded word": "=?utf-8?q?victim?=@mail.example", "an encoded word, b": "=?utf-8?b?dmljdGlt?=@mail.example", "with an address inside": "=?utf-8?q?victim=40evil.example=2C?=@mail.example",
    "with a line break inside": "=?utf-8?q?a=0D=0ABcc:x=40evil.example?=@mail.example".replace(":", "=3A"), "half an encoded word": "=?utf-8?q?x@mail.example",
    "two encoded words": "=?utf-8?q?a?==?utf-8?q?b?=@mail.example", "latin": "=?iso-8859-1?q?=E9?=@mail.example", "254 characters": "x" * 64 + "@" + "a" * 181 + ".example",
    "254, a long name": "x" * 241 + "@mail.example", "254 with dots": ".".join(["ab"] * 80) + "@mail.example", "a dot first": ".a@mail.example", "a dot last": "a.@mail.example",
    "two dots": "a..b@mail.example", "only dots": "...@mail.example", "equals": "a=b=40c=0A@mail.example", "254 with words": ("=?utf-8?q?a?=" * 18) + "@mail.example",
    "everything": "!#$%&'*+/=?^_`{|}~-@mail.example", "a long domain": "a@" + ".".join(["b" * 20] * 11) + ".example",
}


@pytest.mark.parametrize("what", [*MUST_ARRIVE, *MAY_BE_REFUSED])
def test_an_odd_address_changes_nothing_but_the_address(on, what):
    address = {**MUST_ARRIVE, **MAY_BE_REFUSED}[what]
    assert people.is_address(address), "the app does not let it through: this proves nothing"
    plain = on.invite(on.alex)
    made = on.invite(on.alex, address)
    assert made["status"] == "invited" and made["email"] == address
    if what in MAY_BE_REFUSED and made["invitation"]["state"] != "sent":
        assert assert_shape(made["invitation"]) == ("not_sent", "address") and on.tried() == 1
        return
    assert assert_shape(made["invitation"]) == ("sent", None)
    usual, odd = on.google.outbox
    assert odd.to == address and usual.to == plain["email"]
    assert odd.headers() == usual.headers(), "another header is different"
    assert [p.get_content_type() for p in odd.parts()] == ["text/plain", "text/html"] and not odd.msg.defects
    assert all(len(line) <= 998 for line in odd.blob.split(b"\n")), "a line longer than mail allows"
    assert f"Use this address when you join: {address}" in " ".join(odd.text.split())
    assert f"Use this address when you join: {address}" in odd.shown()
    # Everything around the address is the same letter, and in the HTML it stands escaped.
    forms = [address, html.escape(address), html.escape(address, quote=False), html.escape(address).replace("&#x27;", "&#39;")]
    page = odd.html
    for form in sorted(forms, key=len, reverse=True):
        page = page.replace(form, NEW)
    assert page == usual.html and odd.text.replace(address, NEW) == usual.text
    if "&" in address:
        assert address not in odd.html.replace("&#", "").replace("&amp;", "+"), "not escaped"


@pytest.mark.parametrize("sender", ["o'brien&co@mail.example", "a..b@mail.example", "first.last+jobs@mail.example", "x" * 60 + "@" + "b" * 60 + ".example"])
def test_an_odd_sending_address(v, sender):
    ready(v, sender)
    made = v.invite(v.alex)
    if made["invitation"]["state"] != "sent":
        assert made["invitation"]["reason"] == "address"
        return
    letter, = v.google.outbox
    assert letter.sender == (FROM_NAME, sender) and letter.to == NEW


# ---- what stays as it is ---------------------------------------------------------------------------------------------


def test_block_and_unblock_keep_the_note(on):
    made = on.invite(on.alex)
    on.alex.post(f"/people/{made['id']}/block"), on.alex.post(f"/people/{made['id']}/unblock")
    assert note(on, made["id"]) == made["invitation"]
    refused_for_now(on, f"/people/{made['id']}/invitation")


def test_letters_leave_everything_of_the_members_alone(on):
    with on.untouched(ANA, BEN):
        made = on.invite(on.alex)
        on.alex.post("/people/sending/test")
        on.alex.post(f"/people/{made['id']}/remove", {"confirm": NEW})
    assert {r["user_id"] for r in on.place.rows("sync_state", key=MAIL_ROW)} <= {ALEX.id}


def test_signing_in_and_syncs_send_nothing(on):
    made = on.invite(on.alex)
    on.sign_in_at(on.stranger(), NEW)
    for p in (ANA, BEN):
        tab = on.enter(p)
        on.start(tab), on.finish(tab)
    assert on.sent() == [NEW] and note(on, made["id"])["state"] == "sent"
