"""Faults that a fresh reader found in this phase, one after the other: a long text that held up everybody, links of job posts, a block undone by a deletion that
failed, Google's long pauses, an application added twice, what is kept of a sent mail, and more questions than fit on a page."""
import base64
import json
import threading
import time
from datetime import timedelta

import httpx
import pytest

import disconnect_support
from accounts_support import ALEX, ANA, BEN, Memory, code, letter, mail, mail_id, three, w  # noqa: F401
from app import ai, extract, gmail, own_key
from app.prompting import build_prompt
from disconnect_support import FRONT, until
from joining_support import (UNSURE, ai_key, answer, asked_with, gemini_key, newcomer, nothing_waits_invisibly, review, rows_naming, save_key, sync, tracked_app, unclear, unread,
                             unsure, use_ai)

WANTED = {"confirm": ANA.email}
SECONDS = 6  # far more than it takes, far less than a search that starts again at every letter


# ---- 1. one long text holds up nobody ----------------------------------------------------------------------------------

FILLS = ["a", "A", "1", ".", "-", "+", "'", "_", " ", "\n", "@", "/", "é", "漢", "a.", "a-", "1 ", "+1 ", "1-", "1/", "0/", "A-", "1,", "a@", "http://", "<", "a1", "\u200b", "1\u200b", "AB ", "Ö", "\u00a0", "1 - "]


@pytest.mark.parametrize("fill", FILLS, ids=ascii)
def test_a_long_mail_is_read_quickly(fill):
    subject, body = (fill * 100_000)[:20_000], (fill * 100_000)[:100_000]
    start = time.perf_counter()
    build_prompt(from_header=f"Kim <{fill[:1] * 200}@umberworks.example>", subject=subject, body=body, names=["ana", "finch"])
    took = time.perf_counter() - start
    assert took < SECONDS, f"{took:.1f} s"


@pytest.mark.parametrize("fill", FILLS, ids=ascii)
def test_a_long_job_post_is_read_quickly(w, fill):
    use_ai(w)
    tab = newcomer(w, ANA)
    save_key(w, tab, gemini_key("ana"))
    start = time.perf_counter()
    r = tab.call("POST", "/extract-job", json={"text": f"x{fill * 50_000}"[:50_000]})
    took = time.perf_counter() - start
    assert r.status_code in (200, 422) and took < SECONDS, (r.status_code, took)


def test_what_stands_at_the_front_of_a_long_mail_is_still_sent_and_masked():
    out = build_prompt(from_header=None, subject="s", body="We met on 14 January 2027. Vlorp 481926. " + "word " * 40_000, names=[])
    assert "14 January 2027" in out and "481926" not in out


def test_twenty_job_posts_a_minute_and_then_a_pause_for_this_person_only(three):
    ana, ben = three.enter(ANA), three.enter(BEN)
    post = {"text": "Data Analyst at Umber Works in Dubai. We look for an analyst who likes data."}
    assert [ana.call("POST", "/extract-job", json=post).status_code for _ in range(21)] == [200] * 20 + [429]
    assert ana.call("POST", "/extract-job", json=post).json()["detail"], "it says what to do"
    assert ben.call("POST", "/extract-job", json=post).status_code == 200
    assert ana.get("/applications")["total"], "everything else goes on"


# ---- 3. of a job post only its site is sent ----------------------------------------------------------------------------


class Reader:
    """Stands where an AiService does."""

    def __init__(self):
        self.available = self.configured = True
        self.own_names = ["Ana Finch"]


def test_the_link_of_a_job_post_is_not_sent(w):
    """The rest of a link can hold a name, an address or a pass to somebody's account."""
    key = gemini_key("ana")
    use_ai(w)
    tab = newcomer(w, ANA)
    save_key(w, tab, key)
    before = len(asked_with(w, key))
    link = "https://jobs.umberworks.example/apply/ana-secretpath/view?candidate=quillfeather&token=Zx81pass#frag-mark"
    page = "<html><body><p>Umber Works wants somebody who likes data. Ana Finch may write to us, says Ana.</p></body></html>"
    w.mp.setitem(extract.extract.__kwdefaults__, "fetch", lambda url: (url, page))
    r = tab.call("POST", "/extract-job", json={"url": link})
    assert r.status_code == 200, r.text
    sent = " ".join(asked_with(w, key)[before:])
    assert "jobs.umberworks.example" in sent and "likes data" in sent, "nothing was sent: the test proves nothing"
    for part in ("secretpath", "quillfeather", "Zx81pass", "frag-mark", "/apply", "candidate=", "token=", "https://jobs"):
        assert part not in sent, part
    assert "Finch" not in sent and "Ana" not in sent, "the name of the person"


# ---- 4. a deletion and what happens beside it --------------------------------------------------------------------------


class Down:
    def execute(self):
        raise httpx.ConnectError("the database cannot be reached")


def in_a_thread(call):
    out = []
    t = threading.Thread(target=lambda: out.append(call()))
    t.start()
    return t, out


@pytest.mark.parametrize("fails", [True, False], ids=["the deletion fails", "it works"])
def test_a_block_during_a_deletion_stays(three, fails):
    """She deletes her account, the owner blocks her while Google is asked, and then the database fails. She was active when it began; she is blocked now."""
    w = three
    ana, alex = w.enter(ANA), w.enter(ALEX)
    db = w.place.db if isinstance(w.place, Memory) else w.place.client
    if fails:
        w.mp.setattr(db, "rpc", lambda *a, **kw: Down(), raising=False)
    hold = w.google.hold("revoke")
    t, gone = in_a_thread(lambda: ana.call("POST", "/account/delete", json=WANTED))
    hold.wait()
    b, blocked = in_a_thread(lambda: alex.again().call("POST", f"/people/{ANA.id}/block"))
    b.join(1.5)  # it may wait for the deletion, or not
    hold.release()
    t.join(20), b.join(20)
    assert gone[0].status_code == (503 if fails else 200)
    if fails:
        assert blocked[0].status_code == 200 and w.user(ANA)["status"] == "blocked", "the block was undone"
        tab = w.stranger()
        assert w.sign_in_at(tab, ANA.email) != f"{FRONT}/" and not tab.signed_in
        assert w.whose(ANA.id)["applications"]
    else:
        assert blocked[0].status_code in (200, 404) and w.user(ANA) is None and not rows_naming(w, ANA.email, ANA.id)


def test_a_block_made_just_before_a_deletion_stays(three):
    """The block is there when the deletion begins, but the request to delete was let in before it: what counts is how she is now, not how she was."""
    from app import people

    w = three
    ana = w.enter(ANA)
    db = w.place.db if isinstance(w.place, Memory) else w.place.client
    w.mp.setattr(db, "rpc", lambda *a, **kw: Down(), raising=False)
    with people.changing(ANA.id):  # as the owner's block does
        t, out = in_a_thread(lambda: ana.call("POST", "/account/delete", json=WANTED))
        t.join(1.5)
        assert not out, "it did not wait"
        w.place.change("users", {"id": ANA.id}, status="blocked")
    t.join(20)
    assert out[0].status_code == 503 and w.user(ANA)["status"] == "blocked", "the block was undone"


@pytest.mark.parametrize("second", ["herself, on another device", "the owner"])
def test_two_deletions_at_the_same_time(three, second):
    w = three
    ana, phone, alex = w.enter(ANA), w.enter(ANA), w.enter(ALEX)
    hold = w.google.hold("revoke")
    first, a = in_a_thread(lambda: ana.call("POST", "/account/delete", json=WANTED))
    hold.wait()
    other = (lambda: alex.again().call("POST", f"/people/{ANA.id}/remove", json=WANTED)) if second == "the owner" else (
        lambda: phone.call("POST", "/account/delete", json=WANTED))
    t, b = in_a_thread(other)
    t.join(1.5)
    hold.release()
    first.join(20), t.join(20)
    assert a[0].status_code == 200 and b[0].status_code in (200, 401, 404), (a[0].text, b[0].text)
    assert w.user(ANA) is None and not rows_naming(w, ANA.email, ANA.id)


def test_a_connection_finished_for_somebody_who_is_gone_is_withdrawn(three):
    """She presses Allow at Google, and while the answer is on its way she is removed. Nobody could ever withdraw that permission afterwards."""
    w = three
    ana, alex = w.enter(ANA), w.enter(ALEX)
    ana.post("/gmail/disconnect")
    coming = w.google.consent(w.start_connect(http=ana.http), ANA.email)
    hold = w.google.hold("exchange")
    t, out = in_a_thread(lambda: ana.http.get("/auth/callback", params=coming))
    hold.wait()
    d, removed = in_a_thread(lambda: alex.post(f"/people/{ANA.id}/remove", WANTED))
    d.join(20)
    hold.release()
    t.join(20)
    assert removed and out[0].status_code == 302 and "gmail=connected" not in out[0].headers["location"], out
    assert w.user(ANA) is None and not rows_naming(w, ANA.email, ANA.id)
    assert not w.google.accounts.get(ANA.email), "a permission for her mail is left at Google, and nobody has it"


def test_a_connection_of_somebody_who_is_only_blocked_is_not_kept(three):
    w = three
    ana, alex = w.enter(ANA), w.enter(ALEX)
    ana.post("/gmail/disconnect")
    coming = w.google.consent(w.start_connect(http=ana.http), ANA.email)
    hold = w.google.hold("exchange")
    t, out = in_a_thread(lambda: ana.http.get("/auth/callback", params=coming))
    hold.wait()
    alex.post(f"/people/{ANA.id}/block")
    hold.release()
    t.join(20)
    assert out[0].status_code == 302 and not [r for r in w.place.rows("sync_state", user_id=ANA.id, key="gmail_refresh_token") if r["value"]]


# ---- 8. the owner is told when Google did not confirm ------------------------------------------------------------------


def test_the_owner_hears_only_when_a_permission_may_remain(three):
    w = three
    alex = w.enter(ALEX)
    assert alex.post(f"/people/{BEN.id}/remove", {"confirm": BEN.email}) == {"removed": True}
    w.google.revoke_answer = (500, {"error": "internal"})
    assert alex.post(f"/people/{ANA.id}/remove", WANTED) == {"removed": True, "permission_may_remain": True}


def test_without_a_connection_nothing_may_remain(w):
    w.move_in(ALEX)
    newcomer(w, ANA, gmail=False, enter=False)
    w.google.revoke_answer = (500, {"error": "internal"})
    assert w.enter(ALEX).post(f"/people/{ANA.id}/remove", WANTED) == {"removed": True}


# ---- 5. Google asks to wait --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seconds,waits", [(3600, False), (86_400, False), (66, False), (64, True), (30, True)])
def test_a_long_pause_is_not_waited_for(w, seconds, waits):
    """A person's own key, used up for the day: the sync ends, the mail stays a question. Nobody else would get a turn while it slept for an hour."""
    use_ai(w)
    slept, state = [], {"busy": False}

    def sleep(s):
        slept.append(s)
        assert s < 100, "it would really have waited this long"
        state["busy"] = False
    w.mp.setitem(ai.AiService.__init__.__kwdefaults__, "sleep", sleep)
    key = gemini_key("ana")
    tab = newcomer(w, ANA)
    save_key(w, tab, key)
    w.mp.setitem(disconnect_support.AI_TROUBLE, "wait", lambda _k: disconnect_support._refused(429, "RESOURCE_EXHAUSTED", "Quota.", retryDelay=f"{seconds}s") if state["busy"] else None)
    w.google.ai_keys[key] = "wait"
    state["busy"] = True
    w.deliver(ANA, *(unclear(ANA, n, at=w.clock.now - timedelta(days=n)) for n in (1, 2, 3)))
    st = sync(w, tab)
    assert st["job"]["error"] is None
    if waits:
        assert sum(slept) >= seconds - 1 and not unread(w, ANA) and not unsure(tab)
    else:
        assert not sum(slept) and set(unsure(tab)) == {mail_id(n) for n in (1, 2, 3)}
        assert len(asked_with(w, key)) == 2, "one refusal is enough"
        assert ai_key(tab)["state"] == "used_up"
        nothing_waits_invisibly(w, ANA)
        state["busy"] = False
        w.clock.now += timedelta(days=1)
        w.reset_memory()
        sync(w, w.enter(ANA))
        assert not unread(w, ANA)


# ---- 6. an application that was added since ----------------------------------------------------------------------------


def about_a_job(w, n, company="Umber Works", role="Data Analyst"):
    return letter(ANA, n, at=w.clock.now - timedelta(days=1), thread=f"t-new-{n}", sender=f"{company} <jobs@{company.lower().replace(' ', '')}.example>",
                  subject=f"Your application for {role} at {company}", text=f"Hello, a quick note about your application for {role} at {company}. We are still looking at it together.")


def test_received_suggests_the_application_that_was_added_since(w):
    tab = newcomer(w, ANA)
    w.deliver(ANA, about_a_job(w, 1))
    sync(w, tab)
    item = next(iter(unsure(tab).values()), None)
    if item is None:
        pytest.fail(f"the mail did not become a question: {review(tab)}")
    made = tab.post("/applications", {"company": "Umber Works", "role": "Data Analyst"}, status=201)
    out = answer(tab, item, "received")["item"]
    assert out["type"] == "new_application" and out["payload"]["similar_app_code"] == made["app_code"] and out["group"] == "duplicate", out


def test_received_suggests_nobody_elses(w):
    """Ben has tracked the very same job. Ana is not told."""
    tab, ben = newcomer(w, ANA), newcomer(w, BEN)
    w.deliver(ANA, about_a_job(w, 1))
    sync(w, tab)
    item = next(iter(unsure(tab).values()))
    ben.post("/applications", {"company": "Umber Works", "role": "Data Analyst"}, status=201)
    out = answer(tab, item, "received")["item"]
    assert out["type"] == "new_application" and not out["payload"].get("similar_app_code") and out["group"] != "duplicate"


def test_received_of_another_company_suggests_nothing(w):
    tab = newcomer(w, ANA, tracked_app(ANA, 1, "Sidonia Foods"))
    w.deliver(ANA, about_a_job(w, 1))
    sync(w, tab)
    out = answer(tab, next(iter(unsure(tab).values())), "received")["item"]
    assert not out["payload"].get("similar_app_code")


# ---- 7. what is kept of a mail that was sent, and what of a mail is its text -------------------------------------------


@pytest.mark.parametrize("person", [ALEX, ANA], ids=["the owner", "a member"])
def test_the_question_about_a_sent_mail_keeps_no_file_names_and_no_code(w, person):
    tab = newcomer(w, person)
    w.deliver(person, mail("s-1", f"{person.name} <{person.email}>", "Application, your one-time code is 481926", "Dear team, please find my CV attached.", thread="own-1",
                           at=w.clock.now - timedelta(days=2), labels=("SENT",), to="Kim Lowe <kim.lowe@webmail.example>, hr@umberworks.example",
                           files=["Quillfeather_CV.pdf", "Passport_Peppercorn.pdf"]))
    sync(w, tab)
    assert w.place.rows("emails", user_id=person.id, gmail_message_id="s-1"), "the mail was not read"
    for needle in ("Quillfeather", "Passport_Peppercorn", "481926"):
        assert not rows_naming(w, needle), f"{needle}: {[(t, r['payload'] if t == 'review_items' else r) for t, r in rows_naming(w, needle)]}"


def _part(mime, text, name="", headers=()):
    return {"mimeType": mime, "filename": name, "headers": [{"name": k, "value": v} for k, v in headers], "body": {"data": base64.urlsafe_b64encode(text.encode()).decode()}}


def test_an_attached_text_is_never_the_text_of_the_mail():
    """An attached diary or letter is a file like any other: it is not opened."""
    note = _part("text/plain", "Dear diary, Quillfeather.", "diary.txt")
    page = _part("text/html", "<p>Quillfeather</p>", "page.html")
    attached = {"mimeType": "message/rfc822", "filename": "", "body": {}, "parts": [{"mimeType": "multipart/mixed", "body": {}, "parts": [_part("text/plain", "Quillfeather, in a mail that was attached.")]}]}
    for parts in ([note], [page], [attached], [note, page, attached]):
        got = gmail.message_body({"payload": {"mimeType": "multipart/mixed", "filename": "", "body": {}, "parts": parts}})
        assert "Quillfeather" not in f"{got.text}{got.html}"
        for order in ([*parts, _part("text/plain", "The real text.")], [_part("text/plain", "The real text."), *parts]):
            got = gmail.message_body({"payload": {"mimeType": "multipart/mixed", "filename": "", "body": {}, "parts": order}})
            assert got.text.strip() == "The real text." and "Quillfeather" not in str(got.html)


def test_the_ordinary_forms_of_a_mail_are_read_as_before():
    plain, html = _part("text/plain", "The real text."), _part("text/html", "<p>The real page.</p>")
    both = {"mimeType": "multipart/alternative", "filename": "", "body": {}, "parts": [plain, html]}
    for payload, text, page in ((plain, True, False), (html, False, True), (both, True, True),
                                ({"mimeType": "multipart/mixed", "filename": "", "body": {}, "parts": [both, _part("application/pdf", "x", "cv.pdf")]}, True, True)):
        got = gmail.message_body({"payload": payload})
        assert (bool(got.text), bool(got.html)) == (text, page)


# ---- 9. more questions than fit on a page ------------------------------------------------------------------------------


@pytest.mark.parametrize("n", [499, 500, 501, 1234])
def test_the_total_is_the_real_number(w, n):
    tab, ben = newcomer(w, ANA), newcomer(w, BEN)
    now = w.clock.now
    w.place.put({"review_items": [{"id": 9000 + k, "user_id": p.id, "type": UNSURE, "app_code": None, "gmail_message_id": None, "reason": "r", "status": "open", "payload": {"group": "unsure"},
                                   "created_at": (now - timedelta(minutes=k % 1000)).isoformat(), "resolved_at": None}
                                  for p, start, many in ((ANA, 0, n), (BEN, n, 3)) for k in range(start, start + many)]})
    page = tab.get("/review")
    assert page["total"] == n and len(page["items"]) == min(n, 500)
    assert tab.get("/review/count")["open"] == n and ben.get("/review")["total"] == 3
