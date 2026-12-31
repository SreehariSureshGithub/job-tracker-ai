"""A Gemini key of one's own (brief, part 2, and tests "no key; wrong key; key removed during a sync")."""
import json
import re
import threading
from datetime import timedelta
from pathlib import Path

import pytest

from accounts_support import ALEX, ANA, BEN, Memory, letter, mail_id, three, w  # noqa: F401
from disconnect_support import hours_ago, until
from joining_support import (
    KEY_ROW, UNSURE, ai_key, ai_world, asked_with, gemini_key, key_body, newcomer, nothing_waits_invisibly, owner_has_a_key, remembered, save_key, sync, try_key, unclear, unread,  # noqa: F401
    unsure, use_ai,
)

ANAS, BENS, NEW = gemini_key("ana"), gemini_key("ben"), gemini_key("ana, a second one")
REPO = Path(__file__).resolve().parents[2]
SHAPE = {"allowed", "saved", "last4", "added_at", "state", "message", "key_page", "consent", "offer"}


def row(world, p=ANA):
    got = world.place.rows("sync_state", user_id=p.id, key=KEY_ROW)
    return got[0] if got else None


def nothing_saved(world, tab):
    out = ai_key(tab)
    assert (out["saved"], out["last4"], out["added_at"], out["state"]) == (False, None, None, None), out
    assert not (row(world, tab.person) or {}).get("value")


def unclear_mails(world, p, *numbers):
    world.deliver(p, *(unclear(p, n, at=hours_ago(10 - n / 10, world.clock.now)) for n in numbers))


# ---- before there is one ---------------------------------------------------------------------------------------------


def test_what_is_told_before_a_key_is_there(ai_world):
    out = ai_key(newcomer(ai_world, ANA))
    assert set(out) == SHAPE and out["allowed"] is True
    assert (out["saved"], out["last4"], out["added_at"], out["state"], out["message"]) == (False, None, None, None, None)
    assert out["key_page"].startswith("https://aistudio.google.com/") or out["key_page"].startswith("https://ai.google.dev/")


BILLING = "This key belongs to a Google project with billing switched on."


def test_the_text_to_agree_to_says_what_is_sent_and_which_key_it_takes(ai_world):
    """Which parts of a mail go to Google, that the key must be a paid one and why, from which age, and that the step can be skipped."""
    consent = ai_key(newcomer(ai_world, ANA))["consent"]
    assert set(consent) == {"version", "points", "billing"} and len(consent["points"]) >= 2
    assert consent["billing"] == BILLING
    assert consent["version"] not in ("", "1"), "the text changed, so whoever agreed to the first one has not agreed to this"
    text = " ".join(consent["points"]).lower()
    for word in ("google", "subject", "billing switched on", "do not allow personal information", "18 or older", "skip this step", "works without it"):
        assert word in text, word


FREE = re.compile(r"\bfree\b[^.\n]{0,20}\bkey|\bkey\b[^.\n]{0,20}\bfree\b", re.I)
TOLD = ["README.md", "spec.md", "backend/app/own_key.py", "backend/.env.example", "backend/app/routers/ai.py",
        *sorted(f.relative_to(REPO).as_posix() for f in (REPO / "frontend" / "src").rglob("*.tsx"))]


@pytest.mark.parametrize("path", TOLD)
def test_no_text_suggests_a_free_key(path):
    said = (REPO / path).read_text(encoding="utf-8")
    assert not FREE.findall(said) and not re.search(r"gemini[\w' ]{0,12} free tier", said, re.I)


@pytest.mark.parametrize("path", ["README.md", "spec.md", "frontend/src/app/privacy/page.tsx", "frontend/src/components/settings-dialog.tsx"])
def test_every_text_about_the_key_names_billing_and_the_age(path):
    said = " ".join((REPO / path).read_text(encoding="utf-8").split())
    assert "billing switched on" in said and "18 or older" in said


@pytest.mark.parametrize("path", ["README.md", "spec.md", "backend/app/routers/ai.py", "frontend/src/app/privacy/page.tsx", "frontend/src/components/welcome-view.tsx"])
def test_no_text_speaks_of_a_step_that_is_gone(path):
    """The key is no step any more. (The text a person agrees to keeps its words, and so its version: test_the_text_to_agree_to_... above.)"""
    assert "skip this step" not in " ".join((REPO / path).read_text(encoding="utf-8").split()).lower()


def test_the_owner_keeps_the_servers_key_and_has_none_here(three):
    owner_has_a_key(three)
    alex = three.enter(ALEX)
    out = ai_key(alex)
    assert out["allowed"] is False and not out["saved"] and out["last4"] is None and out["state"] is None
    before = three.everything()
    r = alex.call("POST", "/ai/key", json=key_body(alex, NEW))
    assert r.status_code == 403, r.text
    assert alex.call("POST", "/ai/key/remove").status_code in (200, 403)
    assert three.everything() == before and not asked_with(three, NEW)


def test_without_a_key_gemini_is_never_asked(three):
    """The owner's key is configured and works. Ana syncs, imports, answers, pastes a job and asks for the insight: nothing of hers is sent."""
    owner_has_a_key(three)
    ana = three.enter(ANA)
    unclear_mails(three, ANA, 20, 21, 22, 23)
    sync(three, ana)
    assert ana.call("POST", "/import", json={"days": 60}).status_code == 202
    three.finish(ana)
    ana.post("/stats/insight/refresh")
    ana.http.post("/extract-job", json={"text": "Data Analyst at Globex in Dubai. We look for an analyst who likes data."})
    for item in unsure(ana).values():
        ana.post(f"/review/{item['id']}/answer", {"kind": "reply"})
    sync(three, ana)
    assert three.google.ai_calls == []


# ---- saving one ------------------------------------------------------------------------------------------------------


def test_a_good_key_is_tried_once_and_saved(ai_world):
    w = ai_world
    tab = newcomer(w, ANA)
    out = save_key(w, tab, ANAS)
    assert set(out) == SHAPE and (out["saved"], out["last4"], out["state"], out["allowed"]) == (True, ANAS[-4:], "ok", True)
    assert out["added_at"].startswith("2026-12-29") and out == ai_key(tab)
    sent, = asked_with(w, ANAS)
    assert len(sent) < 2000
    for trace in (*ANA.traces, "finch", "mail.example"):
        assert trace not in sent.lower(), "the test call carries something of hers"
    assert row(w)["value"] and ANAS not in json.dumps(w.everything())
    w.reset_memory()
    assert ai_key(w.enter(ANA)) == out


def test_what_was_agreed_to_is_kept_with_the_key(ai_world):
    """The version of the text and the word about billing, each on its own."""
    tab = newcomer(ai_world, ANA)
    save_key(ai_world, tab, ANAS)
    kept = row(ai_world)["value"]
    assert kept["agreed"] == ai_key(tab)["consent"]["version"] and kept["billing"] is True


def test_the_test_call_is_the_same_for_everybody(ai_world):
    w = ai_world
    for p, key in ((ANA, ANAS), (BEN, BENS)):
        save_key(w, newcomer(w, p), key)
    assert asked_with(w, ANAS) == asked_with(w, BENS)


@pytest.mark.parametrize("over", [{"agreed": False}, {"agreed": None}, {"agreed": "no"}, {"billing": False}, {"billing": None}, {"billing": "no"}, {"version": "1"}, {"version": "an-old-one"}, {"version": ""}, {"version": None}], ids=str)
def test_without_agreeing_to_the_text_as_it_is_now_nothing_is_tried(ai_world, over):
    w = ai_world
    tab = newcomer(w, ANA)
    r = try_key(w, tab, ANAS, **over)
    assert r.status_code == 422, r.text
    assert ANAS not in r.text and w.google.ai_calls == []
    nothing_saved(w, tab)


def test_leaving_the_agreement_out_is_not_agreeing(ai_world):
    w = ai_world
    tab = newcomer(w, ANA)
    whole = key_body(tab, ANAS)
    for missing in ("agreed", "billing", "version", "key"):
        r = tab.call("POST", "/ai/key", json={k: v for k, v in whole.items() if k != missing})
        assert r.status_code == 422 and ANAS not in r.text, (missing, r.text)
    assert w.google.ai_calls == []
    nothing_saved(w, tab)


NOT_KEYS = ["", "   ", "hello", "x" * 5000, "my key is " + ANAS, ANAS[:20] + "\r\nX-Other: 1" + ANAS[20:], ANAS[:20] + "\u00e9" + ANAS[21:], ANAS + "\x00", 5, None, [ANAS], {"k": ANAS},
            "https://aistudio.google.com/apikey", ANAS + "/../models?key=1"]


@pytest.mark.parametrize("key", NOT_KEYS, ids=lambda k: str(k)[:12].encode("ascii", "ignore").decode().strip() or "blank")
def test_what_cannot_be_a_key_is_not_sent_to_google(ai_world, key):
    w = ai_world
    tab = newcomer(w, ANA)
    r = tab.call("POST", "/ai/key", json=key_body(tab, key))
    assert r.status_code == 422, r.text
    assert w.google.ai_calls == [] and ANAS not in r.text
    nothing_saved(w, tab)


@pytest.mark.parametrize("state", ["wrong", "expired", "suspended", "unknown"])
def test_a_key_google_refuses_is_not_saved(ai_world, state):
    w = ai_world
    tab = newcomer(w, ANA)
    w.google.ai_keys[ANAS] = state
    r = try_key(w, tab, ANAS)
    assert r.status_code == 400 and isinstance(r.json()["detail"], str) and ANAS not in r.text, r.text
    assert "key" in r.json()["detail"].lower()
    nothing_saved(w, tab)


@pytest.mark.parametrize("state", ["down", "slow", "overloaded"])
def test_a_google_that_does_not_answer_saves_nothing(ai_world, state):
    w = ai_world
    tab = newcomer(w, ANA)
    w.google.ai_keys[ANAS] = state
    r = try_key(w, tab, ANAS)
    assert r.status_code == 503 and isinstance(r.json()["detail"], str) and ANAS not in r.text, r.text
    nothing_saved(w, tab)
    w.google.ai_keys[ANAS] = "good"
    save_key(w, tab, ANAS)


def test_a_key_whose_limit_is_used_up_is_saved_and_says_so(ai_world):
    w = ai_world
    tab = newcomer(w, ANA)
    w.google.ai_keys[ANAS] = "used_up"
    out = save_key(w, tab, ANAS)
    assert out["state"] == "used_up" and out["message"]
    assert len(asked_with(w, ANAS)) == 1, "one small call, not four"


def test_ten_tries_and_then_a_pause_for_this_person_only(ai_world):
    w = ai_world
    ana, ben = newcomer(w, ANA), newcomer(w, BEN)
    w.google.ai_keys[ANAS] = "wrong"
    body = key_body(ana, ANAS)
    got = [ana.call("POST", "/ai/key", json=body).status_code for _ in range(12)]
    assert got == [400] * 10 + [429] * 2 and len(asked_with(w, ANAS)) == 10
    save_key(w, ben, BENS)
    assert ana.get("/ai/key")["saved"] is False
    assert ana.call("POST", "/ai/key/remove").status_code == 200


# ---- replacing and removing ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("state,status", [("wrong", 400), ("suspended", 400), ("down", 503), ("overloaded", 503)])
def test_a_replacement_that_fails_keeps_the_old_key(ai_world, state, status):
    w = ai_world
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    was = row(w)
    w.google.ai_keys[NEW] = state
    assert try_key(w, tab, NEW).status_code == status
    assert row(w) == was and ai_key(tab)["last4"] == ANAS[-4:]
    unclear_mails(w, ANA, 1)
    sync(w, tab)
    assert len(asked_with(w, ANAS)) == 2 and len(asked_with(w, NEW)) == 1


def test_after_replacing_only_the_new_key_is_used(ai_world):
    w = ai_world
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    assert save_key(w, tab, NEW)["last4"] == NEW[-4:]
    unclear_mails(w, ANA, 1, 2)
    sync(w, tab)
    assert len(asked_with(w, ANAS)) == 1 and len(asked_with(w, NEW)) == 3
    assert not remembered(w, ANAS)


def test_removing_a_key_and_removing_it_again(ai_world):
    w = ai_world
    tab = newcomer(w, ANA)
    nothing = tab.post("/ai/key/remove")
    assert set(nothing) == SHAPE and nothing["saved"] is False
    save_key(w, tab, ANAS)
    for _ in range(2):
        out = tab.post("/ai/key/remove")
        assert set(out) == SHAPE and (out["saved"], out["last4"], out["state"]) == (False, None, None)
    nothing_saved(w, tab)
    assert not remembered(w, ANAS), "the key is still in the memory of the process"
    unclear_mails(w, ANA, 1)
    sync(w, tab)
    assert len(asked_with(w, ANAS)) == 1 and set(unsure(tab)) == {mail_id(1)}


@pytest.mark.parametrize("nth", [1, 3])
def test_a_key_removed_during_a_sync_is_not_used_again(ai_world, nth):
    """The call that was already under way ends; no other one is made with it, and what was not read waits as questions."""
    w = ai_world
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    unclear_mails(w, ANA, *range(1, 9))
    hold = w.google.hold("gemini", nth=nth, who=ANA.email)
    w.start(tab)
    hold.wait()
    assert tab.again().post("/ai/key/remove")["saved"] is False
    so_far = len(w.google.asked("gemini"))
    hold.release()
    st = w.finish(tab)
    assert st["job"]["error"] is None and st["last_error"] is None
    assert len(w.google.asked("gemini")) == so_far, "a call was made with a key that had been removed"
    assert len(nothing_waits_invisibly(w, ANA)) >= 8 - nth
    assert not remembered(w, ANAS)


def test_a_key_replaced_during_a_sync_is_not_used_again(ai_world):
    w = ai_world
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    unclear_mails(w, ANA, *range(1, 9))
    hold = w.google.hold("gemini", nth=2, who=ANA.email)
    w.start(tab)
    hold.wait()
    other = tab.again()
    save_key(w, other, NEW)
    old = len(asked_with(w, ANAS))
    hold.release()
    w.finish(tab)
    assert len(asked_with(w, ANAS)) <= old + 1, "the old key was used after it had been replaced"  # the held call is counted when it ends
    nothing_waits_invisibly(w, ANA)


# ---- later on --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("state", ["wrong", "expired", "suspended", "unknown"])
def test_a_key_withdrawn_at_google_later_gets_a_calm_word(ai_world, state):
    w = ai_world
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    w.google.ai_keys[ANAS] = state
    unclear_mails(w, ANA, *range(1, 6))
    st = sync(w, tab)  # no error of the sync
    assert len(asked_with(w, ANAS)) == 2, "one refusal is enough"
    assert st["job"]["warning"] is None
    out = ai_key(tab)
    assert (out["saved"], out["state"], out["last4"]) == (True, "refused", ANAS[-4:]) and out["message"] and ANAS not in json.dumps(out)
    assert set(unsure(tab)) == {mail_id(n) for n in range(1, 6)}
    nothing_waits_invisibly(w, ANA)
    save_key(w, tab, NEW)
    assert ai_key(tab)["state"] == "ok"
    sync(w, tab)
    assert not unsure(tab) and len(asked_with(w, NEW)) == 6


@pytest.mark.parametrize("state", ["wrong", "used_up"])
def test_what_google_says_of_the_old_key_is_not_held_against_the_new_one(ai_world, state):
    """The old key is replaced while a call with it is under way, and that call is refused."""
    w = ai_world
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    unclear_mails(w, ANA, 1)
    w.google.ai_keys[ANAS] = state
    hold = w.google.hold("gemini", nth=1, who=ANA.email)
    w.start(tab)
    hold.wait()
    save_key(w, tab.again(), NEW)
    hold.release()
    w.finish(tab)
    assert ai_key(tab)["state"] == "ok" and ai_key(tab)["last4"] == NEW[-4:]


def test_a_word_about_a_key_does_not_bring_it_back(ai_world, monkeypatch):
    """Google refuses the key, and in the very moment in which that is written down the row goes (another process of the server, a deleted account)."""
    w = ai_world
    if not isinstance(w.place, Memory):
        pytest.skip("the moment is made in the store of this process")
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    w.google.ai_keys[ANAS] = "wrong"
    unclear_mails(w, ANA, 1)
    gone = []

    def before_write(table):
        db = w.place.db
        if table == "sync_state" and w.google.asked("gemini") and row(w) and not gone and len(asked_with(w, ANAS)) == 2:
            gone.append(1)
            db.tables["sync_state"] = [r for r in db.tables["sync_state"] if r["key"] != KEY_ROW]
    monkeypatch.setattr(w.place.db, "before_write", before_write)
    sync(w, tab)
    assert gone and row(w) is None, "a removed key came back"


def test_a_limit_used_up_later_waits_and_goes_on_another_day(ai_world):
    w = ai_world
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    w.google.ai_keys[ANAS] = "used_up"
    unclear_mails(w, ANA, 1, 2, 3)
    sync(w, tab)
    out = ai_key(tab)
    assert (out["saved"], out["state"]) == (True, "used_up") and out["message"]
    assert set(unsure(tab)) == {mail_id(n) for n in (1, 2, 3)}
    w.google.ai_keys[ANAS] = "good"
    w.clock.now += timedelta(days=1, hours=2)
    w.reset_memory()
    tab = w.enter(ANA)
    sync(w, tab)
    assert not unsure(tab) and not nothing_waits_invisibly(w, ANA) and ai_key(tab)["state"] == "ok"


def test_a_google_that_fails_for_a_moment_does_not_blame_the_key(ai_world):
    w = ai_world
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    w.google.ai_keys[ANAS] = "overloaded"
    unclear_mails(w, ANA, 1, 2)
    sync(w, tab)
    assert ai_key(tab)["state"] == "ok" and set(unsure(tab)) == {mail_id(1), mail_id(2)}


# ---- used for its owner only -----------------------------------------------------------------------------------------


def words_sent(world, key):
    return " ".join(asked_with(world, key)).lower()


def test_three_keys_at_the_same_time_and_each_carries_only_its_own_mail(w):
    """The owner, Ana and Ben sync together, all with mail for the AI. Nobody's text goes out with another one's key."""
    server = owner_has_a_key(w)
    w.move_in(ALEX)
    alex, ana, ben = w.enter(ALEX), newcomer(w, ANA), newcomer(w, BEN)
    save_key(w, ana, ANAS), save_key(w, ben, BENS)
    for p in (ALEX, ANA, BEN):
        unclear_mails(w, p, *range(20, 26))
    holds = [w.google.hold("gemini", nth=1, who=p.email) for p in (ANA, BEN)]
    w.start(ana), w.start(ben)
    for h in holds:
        h.wait()
    w.start(alex)
    for h in holds:
        h.release()
    for t in (alex, ana, ben):
        w.finish(t)
    assert {k for k, _ in w.google.ai_calls} == {server, ANAS, BENS}
    for key, own, others in ((server, ALEX, (ANA, BEN)), (ANAS, ANA, (ALEX, BEN)), (BENS, BEN, (ALEX, ANA))):
        sent = words_sent(w, key)
        assert own.word.lower() in sent, own.key
        assert not [t for p in others for t in p.traces if t in sent], f"{own.key}'s key carried somebody else's mail"
    for p, key, n in ((ANA, ANAS, 7), (BEN, BENS, 7)):
        assert len(asked_with(w, key)) == n, p.key


def test_one_with_a_key_and_one_without(w):
    owner_has_a_key(w)
    ana, ben = newcomer(w, ANA), newcomer(w, BEN)
    save_key(w, ana, ANAS)
    for p in (ANA, BEN):
        unclear_mails(w, p, 1, 2)
    hold = w.google.hold("gemini", who=ANA.email)
    w.start(ana)
    hold.wait()
    sync(w, ben)
    hold.release()
    w.finish(ana)
    assert {k for k, _ in w.google.ai_calls} == {ANAS} and BEN.word.lower() not in words_sent(w, ANAS)
    assert set(unsure(ben)) == {mail_id(1), mail_id(2)} and not unsure(ana)


def test_everything_a_member_with_a_key_does_uses_that_key_only(three):
    """Pasting a job and the weekly insight too: her own key or no AI, never the server's."""
    server = owner_has_a_key(three)
    ana = three.enter(ANA)
    save_key(three, ana, ANAS)
    unclear_mails(three, ANA, 20, 21)
    sync(three, ana)
    ana.post("/stats/insight/refresh")
    ana.http.post("/extract-job", json={"text": "Data Analyst at Globex in Dubai. We look for an analyst who likes data."})
    assert {k for k, _ in three.google.ai_calls} == {ANAS} and not asked_with(three, server)


@pytest.mark.parametrize("how", ["copied", "swapped"])
def test_a_key_row_copied_to_somebody_else_is_worth_nothing(ai_world, how):
    """Whoever could write to the database still cannot make Ben use Ana's key, or see any part of it."""
    w = ai_world
    ana, ben = newcomer(w, ANA), newcomer(w, BEN)
    save_key(w, ana, ANAS)
    if how == "swapped":
        save_key(w, ben, BENS)
        w.place.change("sync_state", {"user_id": BEN.id, "key": KEY_ROW}, value=row(w)["value"])
    else:
        w.place.put({"sync_state": [{**row(w), "user_id": BEN.id}]})
    w.reset_memory()
    before = len(asked_with(w, ANAS))
    unclear_mails(w, BEN, 1, 2)
    ben = w.enter(BEN)
    st = sync(w, ben)
    ben.post("/stats/insight/refresh")
    assert st["job"]["error"] is None and len(asked_with(w, ANAS)) == before, "Ben's mail went out with Ana's key"
    assert set(unsure(ben)) == {mail_id(1), mail_id(2)}
    r = ben.http.get("/ai/key")
    assert r.status_code == 200 and ANAS[-4:] not in r.text and (r.json()["last4"], r.json()["state"]) == (None, "refused"), f"Ben is shown a part of Ana's key: {r.text[:120]}"
    ben.post("/ai/key/remove")
    save_key(w, ben, BENS)
    assert ai_key(w.enter(ANA))["last4"] == ANAS[-4:]


@pytest.mark.parametrize("damage", ["nothing in it", "no text", "another version", "null", "other letters", "a list"])
def test_a_key_row_that_cannot_be_opened_breaks_nothing(ai_world, damage):
    """The server's encryption key was changed, or the row is damaged: the person is told, and can save a key again."""
    w = ai_world
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    good = row(w)["value"]
    bad = {"nothing in it": {}, "no text": {"v": 1}, "another version": {"v": 99, "ciphertext": "x"}, "null": {k: None for k in good}, "a list": [],
           "other letters": {k: "x" * 20 if isinstance(v, str) else v for k, v in good.items()}}[damage]
    w.place.change("sync_state", {"user_id": ANA.id, "key": KEY_ROW}, value=bad)
    w.reset_memory()
    tab = w.enter(ANA)
    for path in ("/ai/key", "/sync/status", "/ai/usage", "/review", "/welcome"):
        tab.get(path)
    said = ai_key(tab)
    want = (True, None, "refused") if bad else (False, None, None)  # an empty value is no key at all
    assert (said["saved"], said["last4"], said["state"]) == want, "there is a key, it does not work, and nothing more can be said"
    unclear_mails(w, ANA, 1)
    sync(w, tab)
    assert len(asked_with(w, ANAS)) == 1 and set(unsure(tab)) == {mail_id(1)}
    save_key(w, tab, ANAS)


def test_the_same_key_for_two_people_is_two_rows(ai_world):
    """Two people of one household may paste the same key. Their rows do not look alike, and removing one leaves the other."""
    w = ai_world
    ana, ben = newcomer(w, ANA), newcomer(w, BEN)
    save_key(w, ana, ANAS), save_key(w, ben, ANAS)
    a, b = json.dumps(row(w)["value"]), json.dumps(row(w, BEN)["value"])
    assert a != b
    ana.post("/ai/key/remove")
    assert ai_key(ben)["saved"] is True and ai_key(ana)["saved"] is False


# ---- limits of one's own ---------------------------------------------------------------------------------------------


def test_what_a_member_uses_counts_for_nobody_else(three):
    owner_has_a_key(three)
    alex, ana = three.enter(ALEX), three.enter(ANA)
    before = alex.get("/ai/usage")["today"]
    save_key(three, ana, ANAS)
    unclear_mails(three, ANA, *range(20, 30))
    sync(three, ana)
    assert len(asked_with(three, ANAS)) >= 11
    assert alex.get("/ai/usage")["today"] == before
    assert not [r for r in three.place.rows("ai_usage", user_id=ALEX.id) if r["model"] == "gemini-test"]
    mine = [r for r in three.place.rows("ai_usage", user_id=ANA.id) if r["model"] == "gemini-test"]
    assert len(mine) >= 10


def test_saving_and_removing_at_the_same_moment_leaves_one_clear_state(ai_world):
    w = ai_world
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    body, start, got = key_body(tab, NEW), threading.Barrier(4), []

    def go(t, path, sent):
        start.wait()
        got.append(t.call("POST", path, **({"json": sent} if sent else {})).status_code)

    threads = [threading.Thread(target=go, args=(tab.again(), path, sent)) for path, sent in (("/ai/key", body), ("/ai/key/remove", None)) * 2]
    [t.start() for t in threads], [t.join(30) for t in threads]
    assert got == [200] * 4
    out = ai_key(tab)
    assert (out["saved"], out["last4"]) in ((True, NEW[-4:]), (False, None))
    tab.post("/ai/key/remove")
    until(lambda: not remembered(w, NEW), "the key is still in the memory of the process")
    nothing_saved(w, tab)


def test_mail_read_with_a_key_leaves_no_question(ai_world):
    """What the AI could read is not asked about as unreadable."""
    w = ai_world
    tab = newcomer(w, ANA)
    save_key(w, tab, ANAS)
    unclear_mails(w, ANA, 1, 2, 3)
    w.deliver(ANA, letter(ANA, 9, at=hours_ago(1, w.clock.now), text=f"Unfortunately we will not be moving forward with your application. {ANA.word}"))
    sync(w, tab)
    assert not unread(w, ANA) and not w.place.rows("review_items", user_id=ANA.id, type=UNSURE)
