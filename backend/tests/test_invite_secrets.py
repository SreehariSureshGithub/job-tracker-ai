"""Neither the token of the sending address nor anybody's address is anywhere it does not belong: in no log line of any logger, in no answer to somebody else, in no
download, in no error (brief: "The token and the invited address are in no log line"; contract: "Logs: never the token, an address or Google's text").

They are looked for whole, in parts, and in other forms: see joining_support.assert_no_secret. Every logger is turned up to DEBUG, also Google's and urllib3's."""
import json
import logging
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from postgrest import SyncPostgrestClient

import recorded
from accounts_support import ALEX, ANA, BEN, EVERYBODY, FRONT, seen_by
from app import config, logs
from disconnect_support import cookie_of
from invite_support import (MAIL_ROW, NEW, SEND, SENDER, SENDER_ROW, WITHDRAWN, connect_timeout, cut_off, google_error, m, mon, no_route, on, read_timeout,  # noqa: F401
                            ready, result_of, v)
from joining_support import assert_no_secret, pieces, rows_naming
from test_accounts_routes import PAGES, shown
from test_joining_export import download, texts
from test_joining_secrets import quiet

OTHER_SENDER = "second.box@mail.example"
THIRD = "third.one@mail.example"


@pytest.fixture
def every_line(monkeypatch):
    """Everything that is logged by anybody at any level, with what stands behind it: the arguments, and the whole traceback with its messages. (httpx is the test's own
    browser and, with Postgres, the client of the database. That one, and what requests_oauthlib says at DEBUG, have tests of their own.)"""
    lines = []

    def keep(self, record):
        if record.name.startswith(("httpx", "httpcore")) or record.name.startswith("requests_oauthlib") and record.levelno < logging.INFO:
            return
        lines.append(f"{record.name} {record.getMessage()} {record.args!r}")
        if record.exc_info and record.exc_info[1]:
            lines.append("".join(traceback.format_exception(*record.exc_info)))
    monkeypatch.setattr(logging.Logger, "handle", keep)
    for name in [None, *list(logging.Logger.manager.loggerDict), "google", "google.auth", "urllib3", "urllib3.connectionpool", "requests_oauthlib", "oauthlib", "uvicorn", "uvicorn.access",
                 "uvicorn.error", "googleapiclient"]:
        logger = logging.getLogger(name)
        monkeypatch.setattr(logger, "level", logging.DEBUG)
        monkeypatch.setattr(logger, "disabled", False)
        logger.manager._clear_cache()
    yield lines
    logging.getLogger().manager._clear_cache()


def tokens(world):
    return [t for live in world.google.accounts.values() for t in live] + list(world.google.scopes) + [t for t in world.google.identities]


def sealed(world):
    row = world.state(ALEX, SENDER_ROW)
    return json.dumps(row["token"]) if row else ""


def no_token(world, text, where, old_seals=()):
    assert_no_secret(text, *set(tokens(world)), "test-client-secret", where=where)
    for box in (sealed(world), *old_seals):
        for value in json.loads(box).values() if box else ():
            if isinstance(value, str) and len(value) > 40:
                assert not [p for p in pieces(value[20:], 12) if p in text], f"{where} holds a part of the sealed token"


def no_address(text, *addresses, where=""):
    low = text.lower()
    for a in addresses:
        for form in (a, a.replace("@", "%40"), a.split("@")[0], repr(a)):
            assert form.lower() not in low, f"{where} names {form}: {[line for line in low.splitlines() if form.lower() in line][:3]}"


EVERY_ADDRESS = (SENDER, OTHER_SENDER, NEW, THIRD, *(p.email for p in EVERYBODY))


def test_the_recorder_hears_everything(every_line):
    """Otherwise the tests below prove nothing."""
    for name in ("jobtracker", "app.something", "uvicorn.access", "urllib3.connectionpool", "google.auth.transport.requests"):
        logging.getLogger(name).debug("a word to %s", NEW)
        logging.getLogger(name).error("quoted", exc_info=ValueError(NEW))
    assert sum(NEW in line for line in every_line) == 10
    with pytest.raises(AssertionError):
        no_address("\n".join(every_line), NEW)


def test_no_log_line_in_a_whole_story(v, every_line):
    """Connecting in every way, letters that arrive and that fail, sending again, limits, the test e-mail, stopping, disconnecting, removing."""
    seals, answers = [], []

    def note(r):
        answers.append(r)
        seals.append(sealed(v))
        return r
    for consent in ({"untick": (SEND,)}, {"verified": False}):
        assert v.sending(v.alex, **consent) != "connected"
    ready(v)
    note(v.alex.http.get("/people"))
    made = note(v.alex.call("POST", "/people", json={"email": NEW})).json()
    path = f"/people/{made['id']}/invitation"
    note(v.alex.call("POST", path))
    quotes = [google_error(400, f"Invalid To header: {NEW}", "invalidArgument"), (500, f"<html>{NEW} {SENDER}</html>".encode()),
              ConnectionError(f"{NEW} and {' '.join(tokens(v))}"), no_route(), connect_timeout(), RuntimeError(f"{NEW} {' '.join(tokens(v))}"), cut_off(), read_timeout()]
    for answer in quotes:
        v.pass_time(minutes=11)
        v.google.send_answer = answer
        note(quiet(v, v.alex).post(path))
        note(quiet(v, v.alex).post("/people/sending/test"))
    v.google.send_answer = None
    for answer in ((400, {"error": "invalid_scope", "error_description": f"{SENDER} {' '.join(tokens(v))}"}), (503, b"busy"), no_route(), RuntimeError(f"{tokens(v)}"), WITHDRAWN):
        v.pass_time(minutes=11)
        v.google.refresh_answer = answer
        note(quiet(v, v.alex).post(path))
    v.google.refresh_answer = None
    note(v.alex.http.get("/people"))
    v.app.state.auth_limits.__init__()
    assert v.sending(v.alex) == "connected" and v.sending(v.alex, OTHER_SENDER) == "connected"
    note(v.alex.call("POST", "/people", json={"email": THIRD}))
    v.google.revoke_answer = RuntimeError(f"{tokens(v)}")
    note(v.alex.call("POST", "/people/sending/disconnect"))
    note(v.alex.call("POST", f"/people/{made['id']}/remove", json={"confirm": NEW}))
    log = "\n".join(every_line)
    no_token(v, log, "the log", seals)
    no_address(log, *EVERY_ADDRESS, where="the log")
    assert made["id"] not in log and SEND not in log
    for r in answers:
        no_token(v, seen_by(r), f"{r.request.method} {r.request.url.path} ({r.status_code})", seals)
        for word in ("Invalid To header", "invalid_grant", "gmail.send", "ciphertext", "Traceback"):
            assert word not in r.text, r.text
    assert log.count("failed") > 3, "nothing was logged at all: this test proves nothing"


def test_the_callback_when_google_or_the_database_quotes(mon, every_line):
    """The code, the token and the address stand in what goes wrong there."""
    params = mon.google.consent(mon.way_to_google(mon.alex), OTHER_SENDER)
    mon.google.exchange_answer = RuntimeError(f"{params['code']} {OTHER_SENDER}")
    first = mon.alex.http.get("/auth/callback", params=params)
    mon.google.exchange_answer = None
    params2 = mon.google.consent(mon.way_to_google(mon.alex), OTHER_SENDER)
    with mon.database_refuses(lambda op, keys: op != "select" and SENDER_ROW in keys):
        second = quiet(mon, mon.alex).get("/auth/callback", params=params2)
    log = "\n".join(every_line)
    no_token(mon, log, "the log")
    no_address(log, *EVERY_ADDRESS, where="the log")
    for r in (first, second):
        text = seen_by(r)
        no_token(mon, text, "the callback")
        assert OTHER_SENDER not in text and params["code"] not in text and params2["code"] not in text
    assert params["code"] not in log and params2["code"] not in log


def test_the_library_that_fetches_the_token_is_kept_quiet(m):
    """requests_oauthlib writes whole answers of Google at DEBUG, the refresh token included. Somebody who turns the log up to look for an error must not get them:
    the app gives that logger a level of its own, which the root logger's does not change."""
    lines = []

    class Keep(logging.Handler):
        def emit(self, record):
            if not record.name.startswith(("httpx", "httpcore")):  # the test's own browser, as above
                lines.append(record.getMessage())
    root, keep = logging.getLogger(), Keep()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(root, "handlers", [*root.handlers, keep])
        mp.setattr(root, "level", logging.DEBUG)
        root.manager._clear_cache()
        ready(m)
    root.manager._clear_cache()
    assert_no_secret("\n".join(lines), *set(tokens(m)), where="the log of requests_oauthlib at DEBUG")


def test_the_client_of_the_database_is_kept_quiet(monkeypatch):
    """httpx writes the address of every request to the database at INFO, httpcore its parts at DEBUG, and the address holds what is looked for: somebody's e-mail address.
    Here they do count: the kind of client the app uses, a server that answers, and the root logger as low as it goes."""
    class Database(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *args):
            pass
    lines, root, loud = [], logging.getLogger(), [logging.getLogger(n) for n in ("httpx", "httpcore")]

    class Keep(logging.Handler):
        def emit(self, record):
            lines.append(f"{record.name} {record.getMessage()} {record.args!r}")

    def look_for(address):
        lines.clear()
        client.table("users").select("id").eq("email", address).execute()
        return "\n".join(lines)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Database)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        client = SyncPostgrestClient(f"http://127.0.0.1:{server.server_port}", http_client=httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}", http2=False))
        monkeypatch.setattr(root, "handlers", [Keep()])
        monkeypatch.setattr(root, "level", logging.DEBUG)
        for logger in loud:
            monkeypatch.setattr(logger, "level", logging.NOTSET)
        root.manager._clear_cache()
        before = look_for(NEW)
        assert "httpx HTTP Request" in before and "httpcore" in before, "these libraries say nothing any more: this test proves nothing"
        with pytest.raises(AssertionError):
            no_address(before, NEW)
        logs.setup()
        after = look_for(NEW)
        assert "httpx" not in after and "httpcore" not in after
        no_address(after, NEW, where="the log of the database client")
    finally:
        server.shutdown()
        server.server_close()
        monkeypatch.undo()
        root.manager._clear_cache()


def test_when_the_database_quotes_the_rows(mon, every_line):
    """A refused row stands in the database's message with all it holds."""
    made = mon.invite(mon.alex)
    mon.pass_time(minutes=11)
    for match in (lambda op, keys: MAIL_ROW in keys, lambda op, keys: SENDER_ROW in keys, lambda op, keys: op != "select" and keys & {MAIL_ROW, SENDER_ROW}):
        with mon.database_refuses(match):
            for method, path, body in (("GET", "/people", None), ("POST", f"/people/{made['id']}/invitation", None), ("POST", "/people/sending/test", None),
                                       ("POST", "/people/sending/disconnect", None), ("GET", "/gmail/status", None)):
                r = quiet(mon, mon.alex).request(method, path, json=body)
                no_token(mon, seen_by(r), path)
                assert "refused by the test" not in r.text
    log = "\n".join(every_line)
    no_token(mon, log, "the log")
    no_address(log, *EVERY_ADDRESS, where="the log")
    assert made["id"] not in log


def test_the_paths_in_the_servers_own_log():
    """uvicorn writes the path of every request: without the id of the person, and without the code Google sends back."""
    who = "0b0b0b0b-2222-4222-8222-000000000002"
    for path in (f"/people/{who}/invitation", f"/people/{who}/invitation?x={NEW}", "/people/sending/test", "/people/sending/disconnect", "/auth/callback?code=4/0Ab&state=send.abc",
                 "/auth/connect-sending?x=1"):
        logs.setup()
        rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', ("1.2.3.4:5", "POST", path, "1.1", 200), None)
        for f in logging.getLogger("uvicorn.access").filters:
            f.filter(rec)
        said = rec.getMessage()
        assert who not in said and "?" not in said and "send.abc" not in said and "@" not in said, said


# ---- answers ---------------------------------------------------------------------------------------------------------


def test_only_the_owners_page_of_people_names_the_sending_address(on):
    made = on.invite(on.alex)
    on.alex.post("/people/sending/test")
    words = (SENDER, SENDER.split("@")[0], SENDER_ROW, MAIL_ROW, "ciphertext")
    for p in EVERYBODY:
        tab = on.enter(p)
        for path, params in PAGES:
            r = tab.http.get(path.replace(str(BEN.base + 1), str(shown(p.base + 1, p.id))), params=params)
            assert r.status_code == 200, path
            text = seen_by(r)
            no_token(on, text, path)
            assert not [x for x in words if x in text], (p.key, path)
            if p is not ALEX:
                assert NEW not in text and made["id"] not in text and "also_sends" not in text and "invitation" not in text, (p.key, path)
        assert not [k for k in cookie_of(tab.http) if "send" in k]
    page = on.alex.http.get("/people")
    no_token(on, seen_by(page), "/people")
    assert SENDER in page.text and SENDER_ROW not in page.text and "ciphertext" not in page.text and "google_id" not in page.text
    assert on.google.profile(SENDER)["sub"] not in page.text and on.state(ALEX, SENDER_ROW)["id"] not in page.text


@pytest.mark.parametrize("person", [ALEX, ANA], ids=["the owner", "a member whose account sends"])
def test_the_download_has_nothing_of_it_and_says_so(v, person):
    ready(v, ANA.email if person is ANA else SENDER)
    made = v.invite(v.alex)
    files = download(v.enter(person))
    content = texts({n: f for n, f in files.items() if n != "README.txt"})
    no_token(v, content, "the download")
    for word in (SENDER_ROW, MAIL_ROW, NEW, made["id"], "ciphertext", "gmail.send", SENDER, '"invitation"', "sends_invitations", "sending"):
        assert word not in content, word
    readme = " ".join(files["README.txt"].decode("utf-8").split()).lower()
    assert "invitation" in readme and "send" in readme, "the README of the download says nothing of what is left out"


def test_where_things_lie(on):
    """The token sealed in one row, the addresses only where they are needed."""
    made = on.invite(on.alex)
    on.alex.post("/people/sending/test")
    for t in on.place.tables():
        assert_no_secret(json.dumps(on.place.rows(t), ensure_ascii=False), *set(tokens(on)), where=t)
    assert [(t, r.get("key")) for t, r in rows_naming(on, SENDER)] == [("sync_state", SENDER_ROW)]
    assert [t for t, _ in rows_naming(on, NEW)] == ["users"], "the address of an invited person is stored a second time"
    assert NEW not in json.dumps(on.state(ALEX, MAIL_ROW)) and made["id"] in json.dumps(on.state(ALEX, MAIL_ROW))
    assert not on.place.rows("sign_ins")


def test_a_malformed_request_is_not_repeated(on, every_line):
    """Whatever is sent to the new routes: no answer and no line repeats it."""
    made = on.invite(on.alex)
    on.google.calls.clear()
    odd = "odd.text@mail.example"
    for path in (f"/people/{made['id']}/invitation", "/people/sending/test", "/people/sending/disconnect", f"/people/{odd}/invitation", "/people/sending/other"):
        for body in ({"email": odd, odd: odd}, odd, [odd]):
            r = quiet(on, on.alex).post(path, json=body)
            assert r.status_code < 500 and odd not in r.text, (path, r.status_code, r.text)
    no_address("\n".join(every_line), odd, where="the log")
    assert set(on.sent()) <= {NEW, ALEX.email}, "a body chose who gets a letter"


def test_a_backup_holds_the_sending_token_only_sealed_or_not_at_all(on, tmp_path, capsys):
    from scripts import export_backup

    on.invite(on.alex)
    with recorded.unscoped("a backup is of everybody"):
        export_backup.export(on.place.client, tmp_path)
    text = "\n".join(f.read_text(encoding="utf-8") for f in tmp_path.rglob("*.json")) + capsys.readouterr().out
    assert_no_secret(text, *set(tokens(on)), where="the backup")


def test_the_sealed_token_opens_only_with_the_servers_key(on):
    from app import crypto

    row = on.state(ALEX, SENDER_ROW)
    on.mp.setenv("TOKEN_ENCRYPTION_KEY", "Another-Key-Of-The-Server-0123456789abcdefghijk")
    config.get_settings.cache_clear()
    with pytest.raises(Exception):
        crypto.open_token(row["token"], config.get_settings())


def test_the_settings_address_of_the_callback_holds_only_a_word(on):
    """`/settings?sending=<code>`: no address, no reason of Google's."""
    for consent in ({}, {"untick": (SEND,)}):
        r = on.alex.http.get("/auth/callback", params=on.google.consent(on.way_to_google(on.alex), OTHER_SENDER, **consent))
        assert result_of(r.headers["location"]) in ("connected", "not_granted")
        text = seen_by(r)
        assert OTHER_SENDER not in text and FRONT in text
        no_token(on, text, "the callback")
