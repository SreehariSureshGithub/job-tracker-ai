"""Mail the rules cannot read (brief, part 3): six simple answers, nothing that waits invisibly, and what a key added later may read."""
import random
import threading

import pytest

from accounts_support import ALEX, ANA, BEN, code, letter, mail_id, three, w  # noqa: F401
from app import config
from disconnect_support import hours_ago
from joining_support import (
    KINDS, REASON, UNSURE, ai_world, answer, app_row, asked_with, clear_rejection, gemini_key, mail_row, newcomer, nothing_waits_invisibly, open_about, owner_has_a_key,  # noqa: F401
    review, save_key, sync, tracked_app, unclear, unread, unsure, use_ai,
)

KEY = gemini_key("ana")
MOVES = {"received": "Waiting for Reply", "rejection": "Rejected", "interview": "Interview Scheduled", "test": "Moved to Next Stage", "reply": "Under Review",
         "not_job": "Waiting for Reply"}
ASKS_YOU = ("interview", "test", "reply")


def beginning(world, *, key=None):
    """Ana with two applications, and two mails nobody can read: one on the first application's thread, one from a stranger."""
    tab = newcomer(world, ANA, tracked_app(ANA, 1, "Umber Works"), tracked_app(ANA, 2, "Tidewell"), key=key, welcomed=True)
    world.deliver(ANA, unclear(ANA, 1, at=hours_ago(5, world.clock.now), thread="t-1", company="umberworks"), unclear(ANA, 9, at=hours_ago(4, world.clock.now), company="nowhere"))
    return tab


@pytest.fixture
def ana(w):
    tab = beginning(w)
    sync(w, tab)
    return tab


ON_AN_APPLICATION, ON_NONE = mail_id(1), mail_id(9)


# ---- the question ----------------------------------------------------------------------------------------------------


def test_mail_that_cannot_be_read_becomes_a_question(w, ana):
    page = ana.get("/review")
    items = {i["gmail_message_id"]: i for i in page["items"]}
    assert set(items) == {ON_AN_APPLICATION, ON_NONE} and len(page["items"]) == 2
    for i in items.values():
        assert (i["type"], i["reason"], i["group"], i["status"]) == (UNSURE, REASON, "unsure", "open")
        assert i["email"]["subject"] and i["can_create"] is False
    assert page["groups"]["unsure"] == 2 and page["counts"] == {UNSURE: 2}
    assert ana.get("/review/count")["open"] == 2
    assert items[ON_AN_APPLICATION]["app_code"] == code(1) and [a["app_code"] for a in items[ON_AN_APPLICATION]["applications"]] == [code(1)]
    assert not items[ON_NONE]["app_code"]
    assert nothing_waits_invisibly(w, ANA) == {ON_AN_APPLICATION, ON_NONE}


def test_a_question_is_asked_once_however_often_mail_is_synced(w, ana):
    before = w.place.rows("review_items", user_id=ANA.id)
    for _ in range(3):
        sync(w, ana)
    assert w.place.rows("review_items", user_id=ANA.id) == before


def test_the_mail_behind_it_can_be_read_in_the_app(w, ana):
    for i in unsure(ana).values():
        assert ANA.word in ana.get(f"/review/{i['id']}/email")["text"]


# ---- the owner -------------------------------------------------------------------------------------------------------


def owners_mail(world, *numbers):
    """Unclear mail for the owner: 40 on the thread of an application, the others on none."""
    now = world.clock.now
    world.deliver(ALEX, *(unclear(ALEX, n, at=hours_ago(2 if n == 40 else 1, now), thread="t-1" if n == 40 else None) for n in numbers))


def server_key(world, state="good"):
    key = owner_has_a_key(world)
    world.google.ai_keys[key] = state
    return key


def no_server_key(world):
    world.mp.setenv("GEMINI_API_KEY", "")
    config.get_settings.cache_clear()


@pytest.mark.parametrize("state", ["good", "used_up", "wrong", "overloaded"])
def test_with_a_server_key_the_owners_page_stays_as_it_is(three, state):
    """Read, or waiting for the AI as before: never a question of the new kind, whatever Google answers."""
    server_key(three, state)
    owners_mail(three, 40, 41)
    alex = three.enter(ALEX)
    before = alex.get("/review")
    sync(three, alex)
    now = alex.get("/review")
    assert not three.place.rows("review_items", user_id=ALEX.id, type=UNSURE)
    assert unread(three, ALEX) >= (set() if state == "good" else {mail_id(40), mail_id(41)})
    assert "unsure" not in now["groups"] and set(now["groups"]) == set(before["groups"])


def test_without_a_server_key_the_owner_is_asked_as_everybody_is(three):
    owners_mail(three, 40, 41)
    alex = three.enter(ALEX)
    sync(three, alex)
    items = unsure(alex)
    assert {mail_id(40), mail_id(41)} <= set(items)
    assert {(i["type"], i["reason"], i["group"], i["status"]) for i in items.values()} == {(UNSURE, REASON, "unsure", "open")}
    assert nothing_waits_invisibly(three, ALEX) >= {mail_id(40), mail_id(41)}
    before = three.place.rows("review_items", user_id=ALEX.id)
    sync(three, alex)
    assert three.place.rows("review_items", user_id=ALEX.id) == before, "asked twice"
    assert not [r for p in (ANA, BEN) for r in three.place.rows("review_items", user_id=p.id) if r["gmail_message_id"] in (mail_id(40), mail_id(41))]


def test_the_owner_can_answer_such_a_question(three):
    owners_mail(three, 40)
    alex = three.enter(ALEX)
    sync(three, alex)
    answer(alex, unsure(alex)[mail_id(40)], "rejection")
    assert app_row(three, ALEX, code(1))["status"] == "Rejected" and mail_id(40) not in unread(three, ALEX) and mail_id(40) not in unsure(alex)


def test_mail_that_already_waited_is_asked_about_once_the_server_has_no_key(three):
    """It was stored while a key was there and its limit was used up. The key goes: the mail does not wait where nobody sees it."""
    server_key(three, "used_up")
    owners_mail(three, 40, 41)
    alex = three.enter(ALEX)
    sync(three, alex)
    assert not unsure(alex) and {mail_id(40), mail_id(41)} <= unread(three, ALEX)
    no_server_key(three)
    sync(three, alex)
    assert mail_id(40) in unsure(alex)
    assert {mail_id(40), mail_id(41)} <= nothing_waits_invisibly(three, ALEX), "41 has the ordinary question it got before"


def test_a_server_key_that_comes_later_closes_the_owners_questions(three):
    """The mail is read, its question goes, and what the owner said meanwhile stays."""
    owners_mail(three, 40, 41, 42)
    alex = three.enter(ALEX)
    sync(three, alex)
    answer(alex, unsure(alex)[mail_id(40)], "rejection")
    said = mail_row(three, ALEX, mail_id(40)), app_row(three, ALEX, code(1))
    server_key(three)
    sync(three, alex)
    assert (mail_row(three, ALEX, mail_id(40)), app_row(three, ALEX, code(1))) == said
    assert not {mail_id(n) for n in (40, 41, 42)} & (set(unsure(alex)) | unread(three, ALEX))
    nothing_waits_invisibly(three, ALEX)  # mail 9 is not in Gmail any more: nobody can read it, and it stays a question
    assert mail_row(three, ALEX, mail_id(41))["summary_source"] == "ai"


def test_questions_from_before_stay_while_a_new_server_key_reads_nothing_and_no_new_one_comes(three):
    owners_mail(three, 40)
    alex = three.enter(ALEX)
    sync(three, alex)
    before = set(unsure(alex))
    server_key(three, "used_up")
    owners_mail(three, 41)
    sync(three, alex)
    assert mail_id(40) in before and set(unsure(alex)) == before and mail_id(41) in unread(three, ALEX)


# ---- the six answers -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_an_answer_about_an_application(w, ana, kind):
    """As if the rules had read it: the status and the history move, and what asks something of the person stands under "Waits for your answer"."""
    item, before = unsure(ana)[ON_AN_APPLICATION], app_row(w, ANA, code(1))
    other, history = app_row(w, ANA, code(2)), w.place.rows("activity_log", user_id=ANA.id)
    out = answer(ana, item, kind)
    assert set(out) == {"item_id", "status", "item", "application", "app_code"} and out["item_id"] == item["id"]
    assert (out["status"] == "open") == (out["item"] is not None and out["item"]["id"] == item["id"]), "open only as the ordinary question it has become"
    now = app_row(w, ANA, code(1))
    assert now["status"] == MOVES[kind]
    assert app_row(w, ANA, code(2)) == other
    log = [r for r in w.place.rows("activity_log", user_id=ANA.id) if r not in history]
    moved = [r["changes"]["status"] for r in log if "status" in (r["changes"] or {})]
    assert moved == ([] if MOVES[kind] == before["status"] else [{"from": before["status"], "to": MOVES[kind]}])
    if moved:
        assert out["application"]["app_code"] == out["app_code"] == code(1) and out["application"]["status"] == MOVES[kind]
    if kind == "not_job":
        assert now == before and out["item"] is None and out["application"] is None
    waiting = [i for i in review(ana) if i["group"] == "answer"]
    assert [i["gmail_message_id"] for i in waiting] == ([ON_AN_APPLICATION] if kind in ASKS_YOU else [])
    assert set(unsure(ana)) == {ON_NONE}, "the other question is still there, this one is not"
    assert ON_AN_APPLICATION not in unread(w, ANA)
    assert ana.get("/sync/status")["ai"]["waiting"] == 1
    assert ana.get(f"/applications/{code(1)}/timeline")


@pytest.mark.parametrize("kind", [k for k in KINDS if k != "not_job"])
def test_the_same_as_if_the_rules_had_read_it(w, kind):
    """Ana answers what Ben's mail says in plain words. Both applications end up the same."""
    plain = {"received": "Thank you for applying to Umber Works. We have received your application for the Data Analyst position and will be in touch.",
             "rejection": "Unfortunately we will not be moving forward with your application.",
             "interview": "We would like to invite you to an interview for this position. Please choose a time.",
             "test": "Please complete the online assessment for your application within five days.",
             "reply": "Thank you for your interest in the position. Could you please let us know your notice period and your expected salary?"}[kind]
    ana = newcomer(w, ANA, tracked_app(ANA, 1, "Umber Works"))
    ben = newcomer(w, BEN, tracked_app(BEN, 1, "Umber Works"))
    at = hours_ago(5, w.clock.now)
    w.deliver(ANA, unclear(ANA, 1, at=at, thread="t-1", company="umberworks"))
    w.deliver(BEN, letter(BEN, 1, at=at, thread="t-1", sender="Umber Works <jobs@umberworks.example>", subject="Your application", text=plain))
    sync(w, ana), sync(w, ben)
    assert mail_id(1) not in unread(w, BEN), "the mail to compare with must be one the rules can read"
    answer(ana, unsure(ana)[mail_id(1)], kind)
    keys = ("status", "last_update_date", "gmail_thread_ids", "status_locked", "follow_up_count", "interview_at")
    hers, his = app_row(w, ANA, code(1)), app_row(w, BEN, code(1))
    assert {k: hers[k] for k in keys} == {k: his[k] for k in keys}
    m, n = mail_row(w, ANA, mail_id(1)), mail_row(w, BEN, mail_id(1))
    assert m["app_code"] == n["app_code"]


@pytest.mark.parametrize("kind", KINDS)
def test_an_answer_about_mail_of_no_application(w, ana, kind):
    apps = w.place.rows("applications", user_id=ANA.id)
    item = unsure(ana)[ON_NONE]
    out = answer(ana, item, kind)
    assert w.place.rows("applications", user_id=ANA.id) == apps, "nothing is added or changed without being asked"
    assert out["application"] is None
    after = {i["gmail_message_id"]: i for i in review(ana)}
    if kind == "not_job":
        assert out["item"] is None and ON_NONE not in after
        return
    new = after[ON_NONE]
    assert out["item"]["id"] == new["id"] and out["item"]["type"] == new["type"] == ("new_application" if kind == "received" else "unmatched_email")
    assert len(open_about(w, ANA, ON_NONE)) == 1
    # The ordinary question can be answered as always.
    if kind == "received":
        made = ana.post(f"/review/{new['id']}/resolve", {"action": "approve", "application": {"company": "Nowhere", "role": "Data Analyst"}})
        assert made["application"]["company"] == "Nowhere" and mail_row(w, ANA, ON_NONE)["app_code"] == made["app_code"] == code(3)
    else:
        done = ana.post(f"/review/{new['id']}/resolve", {"action": "reassign", "app_code": code(2)})
        assert done["application"]["status"] == MOVES[kind] and mail_row(w, ANA, ON_NONE)["app_code"] == code(2)


@pytest.mark.parametrize("status,locked,kind", [("Rejected", False, "reply"), ("Offer", False, "reply"), ("Waiting for Reply", True, "rejection"), ("Interview Scheduled", False, "received")])
def test_an_answer_does_not_take_an_application_back_or_pass_a_lock_in_silence(w, status, locked, kind):
    """The rules of the tracker still hold: no step back, and a locked status is not changed by a click that says only what a mail is."""
    ana = newcomer(w, ANA, tracked_app(ANA, 1, "Umber Works", status=status, status_locked=locked))
    w.deliver(ANA, unclear(ANA, 1, at=hours_ago(5, w.clock.now), thread="t-1"))
    sync(w, ana)
    answer(ana, unsure(ana)[mail_id(1)], kind)
    row = app_row(w, ANA, code(1))
    assert (row["status"], row["status_locked"]) == (status, locked)


# ---- answered twice, wrongly, or by somebody else --------------------------------------------------------------------


@pytest.mark.parametrize("mid", [ON_AN_APPLICATION, ON_NONE])
def test_answered_twice(w, ana, mid):
    item = unsure(ana)[mid]
    answer(ana, item, "rejection")
    before = w.everything()
    for kind in KINDS:
        assert answer(ana, item, kind, status=409)
    assert w.everything() == before


@pytest.mark.parametrize("mid", [ON_AN_APPLICATION, ON_NONE])
def test_two_answers_at_the_same_moment(w, ana, mid):
    """Two devices: one answer counts, whole; the other is told that it came too late."""
    item, got, start = unsure(ana)[mid], [], threading.Barrier(2)

    def go(tab, kind):
        start.wait()
        got.append((tab.call("POST", f"/review/{item['id']}/answer", json={"kind": kind}).status_code, kind))

    threads = [threading.Thread(target=go, args=(ana.again(), k)) for k in ("rejection", "interview")]
    [t.start() for t in threads], [t.join(30) for t in threads]
    assert sorted(s for s, _ in got) == [200, 409], got
    won = next(k for s, k in got if s == 200)
    if mid == ON_AN_APPLICATION:
        assert app_row(w, ANA, code(1))["status"] == MOVES[won], "the answer that came too late has written something"
        assert len(open_about(w, ANA, mid)) == (won == "interview")
    else:
        assert len(open_about(w, ANA, mid)) == 1
    assert mid not in unread(w, ANA)


def test_an_answer_that_fails_in_the_middle_can_be_given_again(w, ana):
    """The database refuses the change of the application. The question is still there, and nothing says it was answered."""
    item = unsure(ana)[ON_AN_APPLICATION]
    from app import applications_repo

    real = applications_repo.update_application

    def refuse(*_a, **_kw):
        raise RuntimeError("the database went away")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(applications_repo, "update_application", refuse)
        assert ana.call("POST", f"/review/{item['id']}/answer", json={"kind": "rejection"}).status_code >= 500
    assert applications_repo.update_application is real
    assert set(unsure(ana)) == {ON_AN_APPLICATION, ON_NONE}
    answer(ana, item, "rejection")
    assert app_row(w, ANA, code(1))["status"] == "Rejected"


def test_only_these_six_words_and_only_this_kind_of_question(three):
    ana = three.enter(ANA)
    before = three.everything()
    for i in review(ana):
        assert i["type"] != UNSURE
        r = ana.call("POST", f"/review/{i['id']}/answer", json={"kind": "reply"})
        assert r.status_code == 400, r.text
    own = review(ana)[0]["id"]
    for body in ({"kind": "offer"}, {"kind": ""}, {"kind": None}, {}, {"kind": ["reply"]}, {"kind": "REPLY"}, {"kind": "reply", "app_code": code(1)}, None):
        assert ana.call("POST", f"/review/{own}/answer", json=body).status_code == 422, body
    assert ana.call("POST", "/review/12345/answer", json={"kind": "reply"}).status_code == 404
    assert three.everything() == before


def test_somebody_elses_question_is_no_question(w):
    """Ben answers Ana's, by every number it has."""
    from people_db import shown

    ana, ben = beginning(w), newcomer(w, BEN)
    sync(w, ana)
    raw = [r["id"] for r in w.place.rows("review_items", user_id=ANA.id)]
    never = ben.call("POST", "/review/987654/answer", json={"kind": "rejection"})
    assert never.status_code == 404
    before = w.everything()
    for n in [*raw, *(shown(r, ANA.id) for r in raw), *(shown(r, BEN.id) for r in raw)]:
        r = ben.call("POST", f"/review/{n}/answer", json={"kind": "rejection"})
        assert (r.status_code, r.text) == (never.status_code, never.text)
    assert w.everything() == before


def test_the_ordinary_way_of_answering_only_closes_it(w, ana):
    """approve and reassign would file a mail that nobody has read. dismiss closes the question for good."""
    item = unsure(ana)[ON_AN_APPLICATION]
    before = w.everything()
    for body in ({"action": "approve"}, {"action": "approve", "application": {"company": "X", "role": "Y"}}, {"action": "reassign", "app_code": code(2)}, {"action": "approve", "app_code": code(1)}):
        assert ana.call("POST", f"/review/{item['id']}/resolve", json=body).status_code in (400, 409, 422), body
    out = ana.post("/review/bulk", {"ids": [item["id"]], "action": "create"})
    assert (out["done"], out["failed"]) == (0, 1)
    assert w.everything() == before
    ana.post(f"/review/{item['id']}/resolve", {"action": "dismiss"})
    out = ana.post("/review/bulk", {"ids": [unsure(ana)[ON_NONE]["id"]], "action": "dismiss"})
    assert out["done"] == 1 and not review(ana)
    apps = w.place.rows("applications", user_id=ANA.id)
    sync(w, ana)
    assert not review(ana), "a question that was closed came back"
    assert w.place.rows("applications", user_id=ANA.id) == apps
    use_ai(w)
    save_key(w, ana, KEY)
    sync(w, ana)
    assert len(asked_with(w, KEY)) == 1, "a mail whose question was closed by hand was sent all the same"


# ---- nothing waits invisibly -----------------------------------------------------------------------------------------

OPENINGS = ["Hello Ana,", "Hi,", "", "Dear applicant,", "Good morning Ana"]
MIDDLES = ["a quick note about your application.", "we are still looking at it together with the team.", "your application moved to the other list.", "thanks for the note about your application.",
           "could you share a few more details about the work you did last year?", "the manager is back next week.", "Unfortunately we will not be moving forward with your application.",
           "We would like to invite you to an interview for this position.", "We have received your application.", "the role is on hold.", "please see the attached form.",
           "your candidate profile is open.", "Bewerbung eingegangen, wir melden uns.", "the position has been re-advertised.", "Your job alert for analyst.", "a decision was taken on your application."]
SENDERS = ["Kim Lowe <kim.lowe@umberworks.example>", "Talent Team <talent@tidewell.example>", "no-reply <no-reply@hiring.example>", "LinkedIn <jobs-noreply@linkedin.com>",
           "Omar Vale <omar@nowhere.example>", "Jobs <jobs@hooli.example>"]
SUBJECTS = ["Re: Application", "Your application", "Update", "Analyst position", "", "Next steps", "Application status", "Hello"]


def invented(seed, n=45):
    r = random.Random(seed)
    return [(r.choice(SENDERS), r.choice(SUBJECTS), " ".join([r.choice(OPENINGS), *r.sample(MIDDLES, r.randint(1, 3))]).strip(), r.choice(["t-1", "t-2", f"x-{i}", f"x-{i // 3}"])) for i in range(n)]


@pytest.mark.parametrize("seed", range(4))
def test_nothing_waits_invisibly_whatever_arrives(w, seed):
    """Many invented mails in random words, senders and threads, over several syncs, with answers in between. Then a key."""
    r = random.Random(1000 + seed)
    ana = newcomer(w, ANA, tracked_app(ANA, 1, "Umber Works"), tracked_app(ANA, 2, "Tidewell"))
    mails = [letter(ANA, 100 + i, at=hours_ago(60 - i, w.clock.now), sender=s, subject=subject, text=text, thread=t) for i, (s, subject, text, t) in enumerate(invented(seed))]
    answered = set()
    for part in range(3):
        w.deliver(ANA, *mails[part * 15:(part + 1) * 15])
        # mail of the later parts is older than the last sync: an import fetches it
        assert ana.call("POST", "/import", json={"days": 30}).status_code == 202
        st = w.finish(ana)
        assert st["job"]["error"] is None and st["job"]["summary"]["errors"] == 0
        waiting = nothing_waits_invisibly(w, ANA, answered)
        assert st["ai"]["waiting"] == len(waiting) == len(unread(w, ANA)), "the number the page shows"
        questions = unsure(ana)
        for mid in r.sample(sorted(questions), len(questions) // 3):
            answer(ana, questions[mid], r.choice(KINDS))
            answered.add(mid)
        nothing_waits_invisibly(w, ANA, answered)
        assert not unread(w, ANA) & answered
    kept = {m: mail_row(w, ANA, m) for m in answered}
    left = unread(w, ANA)
    assert answered and left, "this seed proves nothing"
    use_ai(w, "Irrelevant", "Nothing to do.")
    save_key(w, ana, KEY)
    calls = len(asked_with(w, KEY))
    sync(w, ana)
    assert not nothing_waits_invisibly(w, ANA, answered) and not unsure(ana)
    assert len(asked_with(w, KEY)) - calls == len(left)
    assert {m: mail_row(w, ANA, m) for m in answered} == kept


def asks_her(world, n=9):
    """A stranger asks her something: the rules see the question, not what the mail is about."""
    return letter(ANA, n, at=hours_ago(4, world.clock.now), subject="Your application",
                  text="Hi, thanks for the note about your application. Could you share a few more details about the work you did last year? Regards")


@pytest.mark.parametrize("how", ["dismiss", "reassign", "left open"])
def test_mail_with_an_ordinary_question_is_not_sent_once_that_is_answered(w, how):
    """Its one question is the ordinary one. Answered by hand it is done, and no key added later reads or changes it."""
    ana = newcomer(w, ANA, tracked_app(ANA, 1, "Umber Works"))
    w.deliver(ANA, asks_her(w))
    sync(w, ana)
    item, = review(ana)
    assert nothing_waits_invisibly(w, ANA) <= {mail_id(9)}
    if how != "left open":
        ana.post(f"/review/{item['id']}/resolve", {"action": how, **({"app_code": code(1)} if how == "reassign" else {})})
    before = mail_row(w, ANA, mail_id(9)), app_row(w, ANA, code(1)), w.place.rows("review_items", user_id=ANA.id)
    use_ai(w, "Rejection", "They chose somebody else.")
    save_key(w, ana, KEY)
    sync(w, ana)
    sent = len(asked_with(w, KEY)) - 1
    if how == "left open":
        assert sent <= 1 and len([i for i in review(ana)]) <= 1
    else:
        assert sent == 0, "a mail answered by hand was sent to Google"
        assert (mail_row(w, ANA, mail_id(9)), app_row(w, ANA, code(1)), w.place.rows("review_items", user_id=ANA.id)) == before


@pytest.mark.parametrize("still_there", [True, False], ids=["still in Gmail", "deleted in Gmail"])
def test_unread_mail_without_a_question_gets_one_with_the_next_sync(w, still_there):
    """A run cut short between the two writes, or a mail from before this phase, is asked about, not forgotten."""
    ben = newcomer(w, BEN)
    w.deliver(BEN, unclear(BEN, 7, at=hours_ago(4, w.clock.now)))
    sync(w, ben)
    row = mail_row(w, BEN, mail_id(7))
    w.place.change("review_items", {"user_id": BEN.id}, gmail_message_id=None, payload={})  # nothing names the mail any more
    assert not open_about(w, BEN, mail_id(7)) and row["summary_source"] == "pending"
    if not still_there:
        w.google.boxes[BEN.email].clear()
    sync(w, ben)
    assert [i["type"] for i in open_about(w, BEN, mail_id(7))] == [UNSURE], "nobody would ever hear of this mail"


def test_a_mail_that_cannot_be_fetched_again_can_still_be_answered(w, ana):
    """It was deleted in Gmail. The answer needs nothing from Google."""
    items = unsure(ana)
    w.google.boxes[ANA.email].clear()
    ana.post("/gmail/disconnect")
    answer(ana, items[ON_AN_APPLICATION], "rejection")
    answer(ana, items[ON_NONE], "interview")
    assert app_row(w, ANA, code(1))["status"] == "Rejected" and len(review(ana)) == 1


# ---- a key added later -----------------------------------------------------------------------------------------------


def test_a_key_added_later_reads_only_what_is_still_open(w, ana):
    use_ai(w, "Interview", "They would like to meet.")
    answer(ana, unsure(ana)[ON_AN_APPLICATION], "rejection")
    rows, app = mail_row(w, ANA, ON_AN_APPLICATION), app_row(w, ANA, code(1))
    save_key(w, ana, KEY)
    assert len(asked_with(w, KEY)) == 1, "saving a key sends the test call and nothing else"
    sync(w, ana)
    sent = asked_with(w, KEY)[1:]
    assert len(sent) == 1 and "nowhere" in sent[0]
    assert (mail_row(w, ANA, ON_AN_APPLICATION), app_row(w, ANA, code(1))) == (rows, app), "what was answered by hand was overwritten"
    assert not unsure(ana), "the question stays open although the mail has been read"
    assert [i["type"] for i in open_about(w, ANA, ON_NONE)] == ["unmatched_email"], "an ordinary question takes its place"
    assert mail_row(w, ANA, ON_NONE)["summary_source"] == "ai"
    before = w.place.rows("review_items", user_id=ANA.id)
    sync(w, ana)
    assert len(asked_with(w, KEY)) == 2 and w.place.rows("review_items", user_id=ANA.id) == before


def test_what_the_ai_calls_irrelevant_closes_the_question(w, ana):
    use_ai(w, "Irrelevant", "A newsletter.")
    save_key(w, ana, KEY)
    sync(w, ana)
    assert not review(ana) and not unread(w, ANA) and app_row(w, ANA, code(1))["status"] == "Waiting for Reply"


def test_what_the_ai_reads_on_an_application_is_applied(w, ana):
    use_ai(w, "Rejection", "They chose somebody else.")
    save_key(w, ana, KEY)
    sync(w, ana)
    assert app_row(w, ANA, code(1))["status"] == "Rejected" and ON_AN_APPLICATION not in {i["gmail_message_id"] for i in review(ana)}


@pytest.mark.parametrize("mid,kind", [(ON_AN_APPLICATION, "rejection"), (ON_AN_APPLICATION, "not_job"), (ON_NONE, "not_job"), (ON_NONE, "interview")])
def test_an_answer_given_while_the_ai_is_reading_wins(w, ana, mid, kind):
    """The mail is on its way to Gemini when Ana answers. Her answer is taken at once, and what the AI says afterwards changes nothing of it."""
    use_ai(w, "Assessment", "They ask for a test.")
    save_key(w, ana, KEY)
    item = unsure(ana)[mid]
    hold = w.google.hold("gemini", nth=1 if mid == ON_AN_APPLICATION else 2, who=ANA.email)
    w.start(ana)
    hold.wait()
    said = []
    t = threading.Thread(target=lambda: said.append(ana.again().call("POST", f"/review/{item['id']}/answer", json={"kind": kind})))
    t.start()
    t.join(8)
    in_time = not t.is_alive()

    def of_the_mail():
        return mail_row(w, ANA, mid), [r for r in w.place.rows("review_items", user_id=ANA.id) if r["gmail_message_id"] == mid]
    state = of_the_mail() if in_time else None
    hold.release()
    t.join(20)
    w.finish(ana)
    assert in_time, "the answer waits until Google has answered"
    assert said[0].status_code == 200, said[0].text
    assert of_the_mail() == state, "the AI's answer was written over hers"
    if mid == ON_AN_APPLICATION:
        assert app_row(w, ANA, code(1))["status"] == MOVES[kind]


@pytest.mark.parametrize("kind", ["not_job", "received", "reply"])
def test_mail_answered_before_its_turn_is_not_sent(w, ana, kind):
    """The sync has listed what waits and is at the first mail. Ana answers about the last one: what she told herself is nobody else's to read."""
    use_ai(w, "Assessment", "They ask for a test.")
    save_key(w, ana, KEY)
    items = unsure(ana)
    before = len(asked_with(w, KEY))
    hold = w.google.hold("gemini", nth=1, who=ANA.email)
    w.start(ana)
    hold.wait()
    answer(ana.again(), items[ON_NONE], kind)
    hold.release()
    w.finish(ana)
    assert len(asked_with(w, KEY)) - before == len(items) - 1, "a mail she had answered was sent"


def test_an_answer_given_during_a_sync_without_a_key_stands(w, ana):
    """The sync is fetching the next mails while Ana answers about an earlier one."""
    item = unsure(ana)[ON_AN_APPLICATION]
    w.deliver(ANA, *(unclear(ANA, n, at=hours_ago(2, w.clock.now)) for n in range(20, 24)))
    hold = w.google.hold("fetch", who=ANA.email)
    w.start(ana)
    hold.wait()
    answer(ana.again(), item, "interview")
    row = mail_row(w, ANA, ON_AN_APPLICATION)
    hold.release()
    w.finish(ana)
    assert mail_row(w, ANA, ON_AN_APPLICATION) == row and app_row(w, ANA, code(1))["status"] == "Interview Scheduled"
    assert nothing_waits_invisibly(w, ANA, {ON_AN_APPLICATION}) == {ON_NONE, *(mail_id(n) for n in range(20, 24))}


# ---- beside the rest of the tracker ----------------------------------------------------------------------------------


def test_clear_mail_is_still_read_by_the_rules(w):
    ana = newcomer(w, ANA, tracked_app(ANA, 1, "Umber Works"))
    w.deliver(ANA, clear_rejection(ANA, 1, at=hours_ago(3, w.clock.now), thread="t-1"))
    sync(w, ana)
    assert app_row(w, ANA, code(1))["status"] == "Rejected" and not review(ana) and not unread(w, ANA)


def test_a_member_without_a_key_whose_owner_has_one(w):
    owner_has_a_key(w)
    ana = beginning(w)
    st = sync(w, ana)
    assert st["ai"]["available"] is False and set(unsure(ana)) == {ON_AN_APPLICATION, ON_NONE} and not w.google.ai_calls


def test_the_notifications_and_the_numbers_count_it(w, ana):
    for path in ("/notifications", "/stats/actions", "/activity", "/stats/overview"):
        ana.get(path)
    for item in unsure(ana).values():
        answer(ana, item, "not_job")
    assert ana.get("/review/count")["open"] == 0 and ana.get("/ai/usage")["waiting"] == 0
