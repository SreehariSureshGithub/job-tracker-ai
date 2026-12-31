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


PAGES = {"titles opened": "<title>", "half titles": "<title", "a long title": " at", "scripts": "<script", "data": "<script type=\"application/ld+json\">", "half data": "<script type='application/ld+json' ",
         "half meta": "<meta property=\"og:title\" ", "meta": "<meta property=\"og:title\" content=", "signs": "<", "comments": "<!--", "links": "<a ", "ands": "&", "numbers": "&#", "ends": "</",
         "cdata": "<![CDATA[", "quotes": "<title a='", "spaces": " ", "lines": "\n", "brackets": "[", "boxes": "<div><span>", "nested": "<script type=\"application/ld+json\">" + "[" * 5000}


@pytest.mark.parametrize("size,seconds", [(70_000, 2), (400_000, SECONDS)])
@pytest.mark.parametrize("piece", PAGES)
def test_no_page_of_somebody_elses_holds_up_the_app(piece, size, seconds):
    """Whoever puts a page on the web decides what is in it."""
    page = ("<html><head><title>" if piece == "a long title" else "<html><head>") + (PAGES[piece] * size)[:size]
    start = time.perf_counter()
    try:
        extract.extract(url="https://jobs.umberworks.example/1", fetch=lambda url: (url, page))
    except extract.ExtractError:
        pass
    took = time.perf_counter() - start
    assert took < seconds, f"{took:.1f} s"


def read_page(page):
    return extract.extract(url="https://jobs.umberworks.example/1", fetch=lambda url: (url, page))["fields"]


JOB = {"@context": "https://schema.org", "@type": "JobPosting", "title": "Data Analyst", "hiringOrganization": {"@type": "Organization", "name": "Müller & Söhne"},
       "jobLocation": {"@type": "Place", "address": {"addressLocality": "Dubai", "addressCountry": "AE"}}}


@pytest.mark.parametrize("data", [JOB, [JOB], {"@graph": [{"@type": "WebPage"}, JOB]}], ids=["alone", "in a list", "in a graph"])
def test_the_data_of_a_job_page_is_read(data):
    got = read_page(f"<html><head><title>x</title><script type='application/ld+json'>{json.dumps(data)}</script></head></html>")
    assert (got["company"], got["role"]) == ("Müller & Söhne", "Data Analyst") and "Dubai" in got["location"]


@pytest.mark.parametrize("bad", ["{no json", "[" * 100_000, "{\"a\":" * 50_000, "", "null", "3", "{\"@graph\": 7}", "{\"@graph\": [3, null, []]}"], ids=range(8))
def test_a_block_that_cannot_be_read_does_not_hide_the_good_one(bad):
    page = f"<script type=\"application/ld+json\">{bad}</script><SCRIPT TYPE=\"application/ld+json\">{json.dumps(JOB)}</SCRIPT>"
    assert read_page(page)["role"] == "Data Analyst"


def test_the_title_made_for_sharing_wins():
    for page in ("<title>Wrong Clerk at Nowhere</title><meta property=\"og:title\" content=\"Data Analyst at Umber Works\">",
                 "<META content='Data Analyst at Umber Works' PROPERTY='og:title'><title>Wrong Clerk at Nowhere</title>"):
        got = read_page(f"<html><head>{page}</head></html>")
        assert (got["role"], got["company"]) == ("Data Analyst", "Umber Works")
    assert read_page("<title>Data\n Analyst at   Umber Works</title>")["role"] == "Data Analyst"


@pytest.mark.parametrize("link", ["http://[bad", "https://[::1", "http://", "nonsense", "https://jobs.example:notaport/x"])
def test_a_link_that_is_none_is_no_fault_of_the_server(w, link):
    tab = newcomer(w, ANA)
    assert tab.call("POST", "/extract-job", json={"url": link}).status_code == 422
    assert tab.call("POST", "/extract-job", json={"url": link, "text": "Data Analyst at Umber Works in Dubai."}).status_code in (200, 422)


@pytest.mark.parametrize("to", ["http://[bad", "https://[::1", "//[bad/x", "http://"])
def test_a_page_that_leads_to_no_address(to):
    """The site answers with a new address that is none."""
    from types import SimpleNamespace

    asked = []

    def opener(url, ip, timeout):
        asked.append(url)
        return SimpleNamespace(status=302, headers={"Location": to})
    with pytest.raises(extract.ExtractError):
        extract.fetch_page("https://jobs.umberworks.example/1", opener=opener, resolve=lambda *a: ["93.184.216.34"])
    assert asked


def test_a_job_post_keeps_its_names_and_a_masked_field_stays_empty(w):
    """What is asked for are names and places, so only an announced code is taken out; and stars are no name of a company."""
    key = gemini_key("ana")
    use_ai(w)
    tab = newcomer(w, ANA)
    save_key(w, tab, key)
    before = len(asked_with(w, key))
    w.google.gemini = json.dumps({"company": "Umber ******", "role": "Data Analyst", "location": "Dubai", "platform": None})
    r = tab.call("POST", "/extract-job", json={"text": "BMW-Group looks for somebody who knows 1Password and S4HANA, on a campus of 45000 sqm in Dubai."})
    tab.call("POST", "/extract-job", json={"text": "Umber Works looks for somebody who likes data. Your verification code is KTAREM."})
    post, coded = asked_with(w, key)[before:]
    assert not [k for k in ("BMW-Group", "1Password", "S4HANA", "45000") if k not in post]
    assert "likes data" in coded and "KTAREM" not in coded
    fields = r.json()["fields"]
    assert fields["role"] == "Data Analyst" and not fields["company"], fields


@pytest.mark.parametrize("length", [5_000, 100_000])
def test_a_long_text_without_spaces_is_cut_and_not_lost(length):
    from app.prompting import cut

    text = ("応募ありがとうございます。" * length)[:length]
    assert cut(text, 1000) == text[:1000] and cut(text[:900], 1000) == text[:900]
    assert build_prompt(from_header=None, subject=text, body=text, names=[]).count("応募ありがとうございます") > 50
    assert cut("Hi " + text, 1000) == "Hi " + text[:997], "one early space does not cost the rest"
    words = "word " * length
    assert cut(words, 1001).split() == ["word"] * 200, "only whole words"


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


def test_a_database_that_fails_at_the_first_look_is_answered_like_any_other(three):
    """The same 503 as when it fails later, and everything is still there."""
    from app import leaving, people

    w = three
    alex, ana, before = w.enter(ALEX), w.enter(ANA), w.whose(ANA.id)
    db = w.place.db if isinstance(w.place, Memory) else w.place.client
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(db, "rpc", lambda *a, **kw: Down(), raising=False)
        later = {path: tab.call("POST", path, json=WANTED).json() for tab, path in ((w.enter(ANA), "/account/delete"), (alex, f"/people/{ANA.id}/remove"))}
    ana = w.enter(ANA)

    class Failing:
        """The module as `leaving` sees it, whose first look fails. The look at the session goes well."""

        def __getattr__(self, name):
            return getattr(people, name)

        def get(self, *_a):
            raise httpx.ConnectError("the database cannot be reached")
    for tab, path in ((alex, f"/people/{ANA.id}/remove"), (ana, "/account/delete")):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(leaving, "people", Failing())
            r = tab.call("POST", path, json=WANTED)
        assert r.status_code == 503 and r.json() == later[path], r.text
    now = w.whose(ANA.id)
    assert w.user(ANA) and all(now[t] == before[t] for t in ("applications", "emails", "review_items", "activity_log", "ai_usage"))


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


def _multi(*parts, kind="mixed"):
    return {"mimeType": f"multipart/{kind}", "filename": "", "body": {}, "parts": list(parts)}


def test_attached_without_a_name_and_a_text_with_one():
    """An attachment says so in its headers, name or not. Some programs give the text itself a name: it counts where the forms of one text stand, if there is no other."""
    nameless = _part("text/plain", "Quillfeather.", headers=[("Content-Disposition", "attachment")])
    capitals = _part("text/html", "<p>Quillfeather.</p>", headers=[("content-disposition", " ATTACHMENT; filename=x")])
    text, named = _part("text/plain", "The real text."), _part("text/plain", "The named text.", "body.txt")
    for payload in (_multi(nameless, text), _multi(text, nameless), _multi(capitals, text), _multi(_multi(text, kind="alternative"), capitals),
                    _multi(_multi(text, nameless, capitals, kind="alternative"))):
        got = gmail.message_body({"payload": payload})
        assert got.text.strip() == "The real text." and "Quillfeather" not in str(got.html)
    for payload in (_multi(nameless, capitals), nameless, _multi(named)):
        assert not gmail.message_body({"payload": payload}).text
    assert gmail.message_body({"payload": _multi(_multi(named, kind="alternative"))}).text.strip() == "The named text."
    for order in ((named, text), (text, named)):
        assert gmail.message_body({"payload": _multi(_multi(*order, kind="alternative"))}).text.strip() == "The real text."


@pytest.mark.parametrize("mime", ["text/plain", "text/html"])
def test_a_text_with_a_file_name_counts_when_the_mail_shows_it(mime):
    """Beside its pictures (multipart/related) or marked "inline". Never what is marked as attached, and never when the mail has another text."""
    def named(*headers, text="The named text."):
        return _part(mime, text, "body.txt", headers)

    def read(payload):
        got = gmail.message_body({"payload": payload})
        return f"{got.text or ''}{got.html or ''}"

    inline, picture = ("Content-Disposition", ' Inline; filename="body.txt"'), _part("image/png", "x", "logo.png", [inline_sign := ("Content-Disposition", "inline")])
    for shown in (_multi(named(), picture, kind="related"), _multi(named(), kind="alternative"), _multi(named(inline)), _multi(named(inline_sign), picture), named(inline),
                  _multi(_multi(named(), picture, kind="related"), _part("application/pdf", "x", "cv.pdf"))):
        assert read(shown) == "The named text.", shown
        assert read(_multi(shown, _part(mime, "The real text."))) == read(_multi(_part(mime, "The real text."), shown)) == "The real text."
    attached = ("Content-Disposition", 'attachment; filename="body.txt"')
    for kind in ("mixed", "related", "alternative"):
        assert not read(_multi(named(attached, text="Quillfeather."), kind=kind)), kind
    assert not read(_multi(named(text="Quillfeather."), picture)), "a file beside other files"


def test_a_subject_is_cut():
    """Whoever writes to somebody decides how long it is."""
    got = gmail._meta({"id": "m", "threadId": "t", "internalDate": "0", "payload": {"headers": [{"name": "Subject", "value": "Update " + "x" * 30_000}]}})
    assert got.subject == "Update " + "x" * 993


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
