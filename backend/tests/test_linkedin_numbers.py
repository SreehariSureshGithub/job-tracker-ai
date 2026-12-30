"""Ruling 47: LinkedIn's own job number. Written from the ruling, before the implementation. Everything here is invented.

One company and one title, but two numbers in the job card's link: two applications, also on the same day and in the same Gmail thread, and each
rejection belongs to the application with its number. Without a number on both sides nothing is different from before."""
import re
from datetime import date, datetime, timezone
from itertools import permutations
from urllib.parse import quote

import pytest
from phase1_support import FIX, MemDB, do_extract, draft_of, fixture_msg, items_for, run_sync, stated, substitute, tracked, unchanged
from test_phase1_fixes_tracking import asked_about, oracle

from app import review

UMBER, QUILL, ROLE = "Umber Works", "Quill Harbor", "Tidal Data Engineer"
ONE, TWO, THREE = "4811000001", "4811000002", "4811000003"
LAYOUTS = {"sent": "li_sent_1", "viewed": "li_viewed_5", "update": "li_update_6"}
RECOMMENDED = re.compile(r"Now, take these next steps|Explore similar jobs|Top jobs looking for your skills")
VIEW = "https://www.linkedin.com/comm/jobs/view/{}/?trackingId=aB3%2FdE%3D%3D&refId=x9&trk=eml-card&midToken=AQ7&eid=k2-m4"
layouts = pytest.mark.parametrize("name", LAYOUTS.values(), ids=LAYOUTS)


def ref(number):
    return f"https://www.linkedin.com/jobs/view/{number}"


def with_links(f, card=(), others=(), text=()):
    """The mail as LinkedIn sends it: every link of the job card carries its address, and each recommended job has one of its own. `card` is
    repeated over the card's links; an empty one leaves them without an address, as the fixtures are."""
    html, start = f["html"], RECOMMENDED.search(f["html"]).start()
    end = html.index("This email was intended")

    def fill(part, links):
        n = iter(range(10**6))
        return re.sub(r"<a>", lambda m: f'<a href="{links[next(n) % len(links)]}">'.replace("&", "&amp;") if links else "<a>", part)

    plain = f["text"]
    for link in text:
        plain = plain.replace("https://example.com/j", link, 1)
    return {**f, "html": fill(html[:start], card) + fill(html[start:end], others) + html[end:], "text": plain}


def mail(name, mid, number=None, *, company=UMBER, role=ROLE, day=None, **kw):
    """A LinkedIn mail about this job. The recommendations always have numbers, and none of them may ever count."""
    f = stated(FIX[name], day) if day else FIX[name]
    job = f["expected"]["jobs"][0]
    f = substitute(f, {job["company"]: company, job["role"]: role})
    f = with_links(f, [VIEW.format(number)] if number else [], [VIEW.format(n) for n in ("4999000007", "4999000008")],
                   [VIEW.format(number)] if number and name == LAYOUTS["sent"] else [])
    return fixture_msg(f, mid, **kw)


def sent(mid, number=None, day="2026-12-09", **kw):
    return mail(LAYOUTS["sent"], mid, number, day=day, **{"at": f"{day}T09:00:00Z", **kw})


def rejection(mid, number=None, at="2026-12-09T15:00:00Z", **kw):
    return mail(LAYOUTS["update"], mid, number, at=at, **kw)


def viewed(mid, number=None, at="2026-12-09T12:00:00Z", **kw):
    return mail(LAYOUTS["viewed"], mid, number, at=at, **kw)


def row(n, number=None, **kw):
    return tracked(n, UMBER, ROLE, **{"job_ref": number and ref(number), "applied": "2026-12-09", **kw})


def synced(apps, *mails):
    """One sync, then the whole mailbox once more with the sync's cursor forgotten: that changes nothing."""
    db = MemDB(apps)
    run_sync(db, list(mails))
    before = db.snapshot()
    db.tables["sync_state"].clear()
    run_sync(db, list(mails))
    assert db.snapshot() == before, "a second sync changed something"
    return db


def by_ref(db):
    found = {a["job_ref"]: a for a in db.apps.values()}
    assert len(found) == len(db.apps), [a["job_ref"] for a in db.apps.values()]
    return found


def bulk_create(db):
    return review.bulk(review.SupabaseReviewStore(db.mine), [r["id"] for r in db.open_reviews], "create", today=date(2026, 12, 10))


# ---- reading the number ----------------------------------------------------------------------------------------------------------


def posting(f, **over):
    ex = do_extract(f, **over)
    (job,) = ex.jobs
    assert ex.complete, "a number never makes a mail incomplete"
    return job.posting


@layouts
@pytest.mark.parametrize("link", [
    VIEW, "https://www.linkedin.com/jobs/view/{}", "https://www.linkedin.com/comm/jobs/view/{}?trk=x", "https://linkedin.com/jobs/view/{}/",
    "https://www.linkedin.com/comm/redir?url=" + quote("https://www.linkedin.com/comm/jobs/view/", safe="") + "{}%3Ftrk%3Dx",
], ids=["as sent", "plain", "no slash", "no www", "percent-encoded"])
def test_the_number_is_in_the_links_of_the_job_card(name, link):
    assert posting(with_links(FIX[name], [link.format(ONE)], [VIEW.format(TWO)])) == ONE


def test_the_plain_part_has_it_when_the_html_does_not():
    assert posting(with_links(FIX[LAYOUTS["sent"]], text=[VIEW.format(ONE)])) == ONE


@layouts
def test_a_number_in_the_recommendations_is_not_this_jobs(name):
    assert posting(with_links(FIX[name], others=[VIEW.format(ONE)])) is None
    assert posting(FIX[name]) is None


def test_a_recommendation_in_the_plain_part_is_not_this_jobs_either():
    f = FIX[LAYOUTS["sent"]]
    assert posting({**f, "text": f"{f['text']}\nView job: {VIEW.format(ONE)}"}) is None


@layouts
def test_two_numbers_in_one_card_are_none(name):
    assert posting(with_links(FIX[name], [VIEW.format(ONE), VIEW.format(TWO)])) is None


@layouts
@pytest.mark.parametrize("link", [
    "https://linkedin.com.jobs-mail.example/jobs/view/{}", "https://jobs-mail.example/jobs/view/{}", "https://notlinkedin.com/jobs/view/{}",
    "https://www.linkedin.com/company/{}", "https://www.linkedin.com/comm/jobs/search?keywords={}",
])
def test_other_links_have_no_job_number(name, link):
    assert posting(with_links(FIX[name], [link.format(ONE)])) is None


# ---- applying: two numbers are two applications ------------------------------------------------------------------------------------


@pytest.mark.parametrize("threads", [("t", "t"), ("t", "u")], ids=["one thread", "two threads"])
def test_two_numbers_on_one_day_are_two_applications(threads):
    db = synced([], sent("a", ONE, thread=threads[0]), sent("b", TWO, thread=threads[1], at="2026-12-09T09:05:00Z"))
    apps = by_ref(db)
    assert set(apps) == {ref(ONE), ref(TWO)} and not db.open_reviews
    assert {(a["company"], a["role"], a["date_applied"], a["status"]) for a in apps.values()} == {(UMBER, ROLE, "2026-12-09", "Waiting for Reply")}
    assert db.emails["a"]["app_code"] == apps[ref(ONE)]["app_code"] and db.emails["b"]["app_code"] == apps[ref(TWO)]["app_code"]


@pytest.mark.parametrize("threads", [("t", "t"), ("t", "u")], ids=["one thread", "two threads"])
@pytest.mark.parametrize("held", [None, ONE], ids=["no number yet", "number known"])
def test_the_first_mail_is_the_tracked_application_and_the_second_is_new(held, threads):
    db = synced([row(1, held)], sent("a", ONE, thread=threads[0]), sent("b", TWO, thread=threads[1], at="2026-12-09T09:05:00Z"))
    assert {a["app_code"]: a["job_ref"] for a in db.apps.values()} == {"APP-001": ref(ONE), "APP-002": ref(TWO)}
    assert db.emails["a"]["app_code"] == "APP-001" and db.emails["b"]["app_code"] == "APP-002" and not db.open_reviews


@pytest.mark.parametrize("day", ["2026-12-09", "2026-11-12"], ids=["same day", "weeks ago"])
@pytest.mark.parametrize("on_thread", [False, True])
def test_another_number_is_a_new_application_and_no_question(day, on_thread):
    apps = [row(1, ONE, applied=day, threads=["t"] if on_thread else [])]
    db = synced(apps, sent("b", TWO, thread="t"))
    assert db.apps["APP-001"]["status"] == "Waiting for Reply" and db.apps["APP-001"]["job_ref"] == ref(ONE)
    assert set(by_ref(db)) == {ref(ONE), ref(TWO)} and not db.open_reviews


def test_the_same_number_soon_after_is_its_confirmation():
    db = synced([row(1, ONE, applied="2026-12-08")], sent("a", ONE))
    assert len(db.apps) == 1 and db.emails["a"]["app_code"] == "APP-001" and not db.open_reviews


def test_the_same_number_weeks_later_is_asked_about():
    apps = [row(1, ONE, applied="2026-11-12")]
    db = synced(apps, sent("a", ONE))
    assert unchanged(db, apps) and asked_about(db, "APP-001", "a")


@pytest.mark.parametrize("held", ["REQ-77415", ref(ONE) + "/", f"https://www.linkedin.com/comm/jobs/view/{ONE}/?trk=mail"])
def test_what_the_row_holds_is_never_overwritten(held):
    db = synced([tracked(1, UMBER, ROLE, applied="2026-12-09", job_ref=held)], sent("a", ONE))
    assert len(db.apps) == 1 and db.apps["APP-001"]["job_ref"] == held and db.emails["a"]["app_code"] == "APP-001"


def test_a_locked_row_is_not_filled():
    apps = [row(1, locked=True)]
    db = synced(apps, sent("a", ONE))
    assert unchanged(db, apps)


# ---- news goes to the application with its number -----------------------------------------------------------------------------------


@pytest.mark.parametrize("on_thread", [False, True])
@pytest.mark.parametrize("order", [*permutations([ONE, TWO])], ids=["first first", "second first"])
def test_each_rejection_goes_to_its_own_application(order, on_thread):
    """Both are open, and all mail is in one Gmail thread. After the first rejection only its own application is closed."""
    apps = [row(1, ONE, threads=["t"] if on_thread else []), row(2, TWO, threads=["t"] if on_thread else [])]
    box = [rejection(n, n, at=f"2026-12-09T1{k}:00:00Z", thread="t") for k, n in enumerate(order)]
    codes = {ONE: "APP-001", TWO: "APP-002"}
    db = synced(apps, box[0])
    assert {c: a["status"] for c, a in db.apps.items()} == {codes[order[0]]: "Rejected", codes[order[1]]: "Waiting for Reply"}
    db = synced(apps, *box)
    assert {a["status"] for a in db.apps.values()} == {"Rejected"} and len(db.apps) == 2 and not db.open_reviews
    assert {n: db.emails[n]["app_code"] for n in order} == codes


@pytest.mark.parametrize("order", [*permutations([ONE, TWO])], ids=["first first", "second first"])
def test_the_whole_story_in_one_thread(order):
    """Both sent, both viewed, both rejected, seen by one first sync."""
    db = synced([], sent("a", ONE, thread="t"), sent("b", TWO, thread="t", at="2026-12-09T09:01:00Z"), viewed("v", TWO, thread="t"),
                *(rejection(n, n, at=f"2026-12-09T1{5 + k}:00:00Z", thread="t") for k, n in enumerate(order)))
    apps = by_ref(db)
    assert {a["status"] for a in apps.values()} == {"Rejected"} and len(apps) == 2 and not db.open_reviews
    assert db.emails[ONE]["app_code"] == apps[ref(ONE)]["app_code"] and db.emails[TWO]["app_code"] == apps[ref(TWO)]["app_code"]


@pytest.mark.parametrize("on_thread", [False, True])
def test_a_rejection_with_a_number_nothing_has_is_proposed(on_thread):
    apps = [row(1, ONE, threads=["t"] if on_thread else []), row(2, TWO)]
    db = synced(apps, rejection("m", THREE, thread="t"))
    (item,) = items_for(db, "m")
    draft = draft_of(item)
    assert unchanged(db, apps) and item["type"] == "new_application" and db.emails["m"]["app_code"] is None
    assert (draft["status"], draft["company"], draft["role"], draft["job_ref"]) == ("Rejected", UMBER, ROLE, ref(THREE))


def test_a_row_without_a_number_is_the_one_left():
    """APP-001 is another job by its number, so this can only be about APP-002, whose number nobody knows."""
    db = synced([row(1, ONE), row(2)], rejection("m", TWO))
    assert db.apps["APP-001"]["status"] == "Waiting for Reply" and db.apps["APP-002"]["status"] == "Rejected"


def test_an_open_question_about_one_number_does_not_hold_up_the_other():
    apps = [row(1, ONE, applied="2026-11-12"), row(2, TWO)]
    db = synced(apps, sent("again", ONE), rejection("m", TWO))
    assert asked_about(db, "APP-001", "again") and db.apps["APP-001"]["status"] == "Waiting for Reply" and db.apps["APP-002"]["status"] == "Rejected"


# ---- a number alone proves nothing ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("company,role", [(QUILL, ROLE), (UMBER, "Payroll Accountant")], ids=["another company", "another title"])
def test_the_same_number_under_another_name_is_no_match(company, role):
    apps = [row(1, ONE)]
    db = synced(apps, rejection("m", ONE, company=company, role=role))
    assert unchanged(db, apps) and db.emails["m"]["app_code"] is None and draft_of(items_for(db, "m")[0])["company"] == company


def test_the_same_number_at_another_company_adds_its_application():
    db = synced([row(1, ONE)], sent("a", ONE, company=QUILL))
    assert {a["company"] for a in db.apps.values()} == {UMBER, QUILL} and db.emails["a"]["app_code"] == "APP-002" and not db.open_reviews


def test_a_posting_number_is_never_a_requisition_number():
    apps = [tracked(1, UMBER, ROLE, applied="2026-12-07", job_ref=ref(ONE))]
    db = synced(apps, oracle(QUILL, "Payroll Accountant", ONE, "m"))
    assert db.apps["APP-001"]["status"] == "Waiting for Reply" and not asked_about(db, "APP-001") and db.emails["m"]["app_code"] != "APP-001"


# ---- no number on one side: as before ---------------------------------------------------------------------------------------------------

STORIES = {
    "sent the same day": lambda n: ([dict(n=1)], [sent("m", n)]),
    "sent weeks later": lambda n: ([dict(n=1, applied="2026-11-12")], [sent("m", n)]),
    "sent on its thread": lambda n: ([dict(n=1, applied="2026-11-12", threads=["t"])], [sent("m", n, thread="t")]),
    "rejected": lambda n: ([dict(n=1)], [rejection("m", n)]),
    "rejected, two of that name": lambda n: ([dict(n=1, applied="2026-11-12"), dict(n=2)], [rejection("m", n)]),
    "rejected, the last one closed": lambda n: ([dict(n=1, applied="2026-11-12"), dict(n=2, status="Rejected")], [rejection("m", n)]),
    "viewed": lambda n: ([dict(n=1)], [viewed("m", n)]),
    "sent and rejected": lambda n: ([dict(n=1)], [sent("m", n), rejection("m2", n)]),
}


@pytest.mark.parametrize("side", ["mail", "row"])
@pytest.mark.parametrize("story", STORIES)
def test_a_number_on_one_side_only_changes_nothing(story, side):
    """The same story without any number at all is the measure."""
    def end(mail_number, row_number):
        rows, mails = STORIES[story](mail_number)
        db = synced([row(r["n"], row_number and str(int(row_number) + r["n"]), **{k: v for k, v in r.items() if k != "n"}) for r in rows], *mails)
        apps = [{k: v for k, v in a.items() if k not in ("job_ref", "updated_at", "created_at")} for a in db.apps.values()]
        items = [(r["type"], r["status"], r["app_code"], r["gmail_message_id"], r["payload"].get("group"), r["payload"].get("similar_app_code"),
                  {k: v for k, v in draft_of(r).items() if k != "job_ref"}) for r in db.reviews]
        return apps, items, {i: e["app_code"] for i, e in db.emails.items()}

    assert end(*((ONE, None) if side == "mail" else (None, ONE))) == end(None, None)


def test_two_mails_without_a_number_are_still_one_application():
    db = synced([], sent("a", thread="t"), sent("b", thread="u", at="2026-12-09T09:05:00Z"))
    assert len(db.apps) == 1 and not next(iter(db.apps.values()))["job_ref"]


# ---- drafts that wait for you --------------------------------------------------------------------------------------------------------------


def test_drafts_with_two_numbers_stay_two_and_become_two():
    db = synced([], sent("a", ONE, auth="fail", thread="t"), sent("b", TWO, auth="fail", thread="t", at="2026-12-09T09:05:00Z"))
    assert db.apps == {} and sorted(draft_of(i)["job_ref"] for i in db.open_reviews) == [ref(ONE), ref(TWO)]
    bulk_create(db)
    assert set(by_ref(db)) == {ref(ONE), ref(TWO)} and not db.open_reviews


def test_two_proposed_rejections_become_two_applications():
    db = synced([], rejection("a", ONE, thread="t"), rejection("b", TWO, thread="t", at="2026-12-09T16:00:00Z"))
    assert db.apps == {} and len(db.open_reviews) == 2
    bulk_create(db)
    assert {r: a["status"] for r, a in by_ref(db).items()} == {ref(ONE): "Rejected", ref(TWO): "Rejected"}


def test_a_draft_of_a_job_already_listed_under_another_number_is_added():
    db = synced([row(1, ONE)], sent("b", TWO, auth="fail"))
    assert len(db.apps) == 1 and len(db.open_reviews) == 1
    bulk_create(db)
    assert set(by_ref(db)) == {ref(ONE), ref(TWO)}


def test_a_draft_of_the_same_number_is_not_added_twice():
    db = synced([row(1, ONE)], sent("a", ONE, auth="fail"))
    bulk_create(db)
    assert len(db.apps) == 1


@pytest.mark.parametrize("runs", [1, 2])
def test_a_rejection_closes_the_waiting_draft_with_its_number_only(runs):
    waiting = [sent("a", ONE, auth="fail"), sent("b", TWO, auth="fail", at="2026-12-09T09:05:00Z")]
    db = MemDB()
    if runs == 2:
        run_sync(db, waiting, now=datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc))
        assert len(db.open_reviews) == 2
    run_sync(db, [*waiting, rejection("m", TWO)])
    (app,) = db.apps.values()
    assert (app["status"], app["job_ref"]) == ("Rejected", ref(TWO))
    assert [draft_of(i)["job_ref"] for i in db.open_reviews] == [ref(ONE)]


def test_a_verified_confirmation_closes_the_draft_with_its_number_only():
    db = synced([], sent("a", ONE, auth="fail"), sent("b", TWO, auth="fail", at="2026-12-09T09:05:00Z"), sent("c", TWO, at="2026-12-09T10:00:00Z"))
    (app,) = db.apps.values()
    assert app["job_ref"] == ref(TWO) and [draft_of(i)["job_ref"] for i in db.open_reviews] == [ref(ONE)]
