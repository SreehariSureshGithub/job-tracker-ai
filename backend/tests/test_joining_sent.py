"""What is kept of the mail a member sends: of a private mail only that it was sent, and when. The owner's is kept as before (decision D10)."""
from datetime import timedelta

import pytest

from accounts_support import ALEX, ANA, BEN, mail, seen_by, w  # noqa: F401
from joining_support import gemini_key, newcomer, rows_naming, save_key, sync, tracked_app, use_ai

HIDDEN = ("Peppercorn", "Quillfeather", "aunt.may", "Marzipan")  # the subject, the text, the address and the name of a private mail


def out(p, n, subject, text, *, to="Hiring <jobs@umberworks.example>", days=2, world, thread=None, files=()):
    return mail(f"s-{n}", f"{p.name} <{p.email}>", subject, text, thread=thread or f"own-{n}", at=world.clock.now - timedelta(days=days), labels=("SENT",), to=to, files=files)


def private(p, n, world, *, subject="Peppercorn party on Sunday", days=2):
    return out(p, n, subject, "Quillfeather will bring the cake. See you at the lake.", to="Marzipan May <aunt.may@family.example>", days=days, world=world)


def kept(world, p, mid):
    rows = world.place.rows("emails", user_id=p.id, gmail_message_id=mid)
    assert len(rows) == 1, mid
    return rows[0]


@pytest.mark.parametrize("with_key", [False, True], ids=["no key", "with a key"])
def test_of_a_members_private_mail_only_that_it_was_sent(w, with_key):
    use_ai(w)
    tab, key = newcomer(w, ANA, tracked_app(ANA, 1, "Umber Works")), gemini_key("ana")
    if with_key:
        save_key(w, tab, key)
    w.deliver(ANA, private(ANA, 1, w))
    sync(w, tab)
    row = kept(w, ANA, "s-1")
    assert row["direction"] == "out" and not row["subject"] and not row["summary"] and row["app_code"] is None
    assert row["received_at"][:10] == (w.clock.now - timedelta(days=2)).isoformat()[:10]
    assert not rows_naming(w, *HIDDEN), "a private mail left a trace in the database"
    assert not [t for _, t in w.google.ai_calls if any(h in t for h in HIDDEN)], "a private mail went to Gemini"
    for path in ("/review", "/activity", "/notifications", "/sync/status", "/account/export", "/applications"):
        assert not [h for h in HIDDEN if h.lower() in seen_by(tab.http.get(path)).lower()], path


@pytest.mark.parametrize("subject", ["Fwd: Peppercorn party on Sunday", "FW: Peppercorn party", "Fw: Fwd: Peppercorn", "WG: Peppercorn", "Tr: Peppercorn"])
def test_of_a_forwarded_one_at_most_that_it_was_forwarded(w, subject):
    tab = newcomer(w, ANA)
    w.deliver(ANA, private(ANA, 1, w, subject=subject))
    sync(w, tab)
    row = kept(w, ANA, "s-1")
    assert row["subject"] in (None, "", "Fwd:") and not row["summary"]
    if subject.lower().startswith("fwd:"):
        assert row["subject"] == "Fwd:"
    assert not rows_naming(w, *HIDDEN)


def test_the_owners_is_kept_as_before(w):
    tab = newcomer(w, ALEX)
    w.deliver(ALEX, private(ALEX, 1, w))
    sync(w, tab)
    row = kept(w, ALEX, "s-1")
    assert row["subject"] == "Peppercorn party on Sunday" and "Quillfeather" in row["summary"]


@pytest.mark.parametrize("person", [ANA, ALEX], ids=["a member", "the owner"])
def test_an_application_and_a_follow_up_keep_both(w, person):
    tab = newcomer(w, person, tracked_app(person, 1, "Umber Works", last_update_date="2026-12-09"))
    w.deliver(person, out(person, 3, "Application as an analyst", "Dear team, please find my CV attached.", thread="t-1", days=20, files=["cv.pdf"], world=w),
              out(person, 1, "Application for Data Analyst", "Dear team, please find my CV attached.", to="hr@sidonia.example", files=["cv.pdf"], world=w),
              out(person, 2, "Following up on my application", "Dear team, I would like to follow up on my application. Kind regards", thread="t-1", days=1, world=w))
    sync(w, tab)
    for mid, subject, word in (("s-1", "Application for Data Analyst", "CV"), ("s-2", "Following up on my application", "follow up")):
        row = kept(w, person, mid)
        assert row["app_code"] and row["subject"] == subject and word in row["summary"], row
    assert w.place.rows("applications", user_id=person.id, app_code="APP-001")[0]["follow_up_count"] == 1


def test_two_people_at_once_each_by_their_own_rule(w):
    """The member's rule does not leak into the owner's rows, nor his into hers."""
    tabs = {p: newcomer(w, p) for p in (ALEX, ANA, BEN)}
    for p in tabs:
        w.deliver(p, private(p, 1, w))
    for p, tab in tabs.items():
        w.start(tab)
    w.finish_all()
    assert kept(w, ALEX, "s-1")["subject"] and not kept(w, ANA, "s-1")["subject"] and not kept(w, BEN, "s-1")["subject"]


def test_also_in_a_first_import_and_when_it_is_read_again(w):
    tab = newcomer(w, ANA)
    w.deliver(ANA, private(ANA, 1, w, days=40), private(ANA, 2, w, days=3))
    for _ in range(2):
        assert tab.call("POST", "/import", json={"days": 60}).status_code == 202
        w.finish(tab)
        assert not rows_naming(w, *HIDDEN) and len(w.place.rows("emails", user_id=ANA.id)) == 2


def test_what_the_import_found_does_not_count_private_mail(w):
    """The last step says how much was found about jobs: what somebody writes to an aunt is not that."""
    tab = newcomer(w, ANA)
    w.deliver(ANA, private(ANA, 1, w), private(ANA, 2, w, subject="Fwd: Peppercorn"))
    sync(w, tab)
    assert len(w.place.rows("emails", user_id=ANA.id)) == 2 and tab.get("/welcome")["found"] == {"applications": 0, "mails": 0, "questions": 0}
