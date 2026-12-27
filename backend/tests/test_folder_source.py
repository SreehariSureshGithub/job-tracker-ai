"""FolderSource over an export written from a fake Gmail, and a whole sync replayed from it. Invented mail only."""
from datetime import datetime, timezone

import pytest

from app import sync
from app.folder_source import FolderSource
from scripts import export_mail as ex
from test_export_mail import OWNER, FakeGmail, raw
from test_sync import FakeStore, app, gmail_verdict

NOW = datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc)


def at(day, hour=9):
    return datetime(2026, 11, day, hour, tzinfo=timezone.utc)


def message(mid, frm, subject, text, **kw):
    msg = raw(mid, frm, subject, text, **kw)
    for h in msg["payload"]["headers"]:
        if h["name"] == "Authentication-Results":
            h["value"] = gmail_verdict(frm)
    return msg


MAILS = [
    message("m1", "Globex HR <hr@globex.example>", "Your application", "Unfortunately we will not be moving forward "
            "with your application.", thread="t1", at=at(20)),
    message("m2", f"Sam <{OWNER}>", "Application for Analyst", "Please find my CV attached.", thread="t2",
            to="jane@initech.example", cc="hr@initech.example", labels=("SENT",), files=["cv.pdf"], at=at(21)),
    message("m3", "A Friend <friend@gmail.com>", "Dinner?", "See you Friday.", at=at(22)),
    message("m4", "no-reply@ashbyhq.com", "Thank you for applying to Hooli", "We received your application.", at=at(23)),
    message("m5", "no-reply@ashbyhq.com", "Thank you for applying to Umbrella", "We received your application.", at=at(23)),
]


@pytest.fixture
def folder(tmp_path):
    ex.export(FakeGmail(*MAILS), tmp_path, own_address=OWNER, log=lambda *_: None)
    return tmp_path


def split_ids(folder, split):
    return {p.stem for p in (folder / split).glob("*.json")}


def test_holdout_is_left_out_unless_asked_for(tmp_path, monkeypatch):
    monkeypatch.setattr(ex, "split_of", lambda i: "holdout" if i == "m4" else "dev")
    ex.export(FakeGmail(*MAILS), tmp_path, own_address=OWNER, log=lambda *_: None)
    folder = tmp_path
    everything = FolderSource(folder, include_holdout=True)
    some = FolderSource(folder)
    assert {r.id for r in everything.list_refs("")} == {"m1", "m2", "m3", "m4", "m5"}
    held = split_ids(folder, "holdout")
    assert held == {"m4"}
    assert {r.id for r in some.list_refs("")} == {"m1", "m2", "m3", "m4", "m5"} - held
    assert some.fetch_full(sorted(held)) == {} and some.metadata(sorted(held)) == {}


def test_understands_exactly_the_queries_the_sync_sends(folder):
    src = FolderSource(folder, include_holdout=True)
    assert [r.id for r in src.list_refs(sync.gmail_query(at(21, 0)))] == ["m5", "m4", "m3", "m2"]  # newest first
    assert [r.id for r in src.list_refs(sync.sent_query(at(1)))] == ["m2"]
    assert src.list_refs(sync.gmail_query(at(23)))[0].thread_id == "t-m5"  # after: includes the exact second
    with pytest.raises(ValueError):
        src.list_refs("from:linkedin.com")


def test_drafts_are_excluded(tmp_path):
    ex.export(FakeGmail(message("d", f"Sam <{OWNER}>", "Application", "x", labels=("DRAFT",))), tmp_path,
              own_address=OWNER, log=lambda *_: None)
    src = FolderSource(tmp_path, include_holdout=True)
    assert src.list_refs(sync.gmail_query(at(1))) == [] and len(src.list_refs("")) == 1


def test_messages_come_back_as_gmail_would_give_them(folder):
    src = FolderSource(folder, include_holdout=True)
    assert src.own_address == OWNER and src.profile_history_id() is None
    meta, body = src.fetch_full(["m2", "gone"])["m2"]
    assert meta.is_sent and meta.thread_id == "t2" and meta.to_header == "jane@initech.example, hr@initech.example"
    assert meta.received_at == at(21) and meta.snippet == "Please find my CV attached."
    assert body.text == "Please find my CV attached." and body.html is None and body.attachments == ["cv.pdf"]
    assert src.metadata(["m2", "gone"]) == {"m2": meta}


def test_a_folder_without_an_export_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        FolderSource(tmp_path)


def replay(folder, store):
    src = FolderSource(folder, include_holdout=True)
    events = list(sync.run_sync(store, src, own_address=src.own_address, now=NOW))
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] in ("warning", "error")]
    return events


def test_a_whole_sync_replays_offline_and_is_identical_twice(folder):
    def fresh():
        return FakeStore([app("APP-001", "Globex", threads=["t1"])])

    first, second = fresh(), fresh()
    a, b = replay(folder, first), replay(folder, second)
    assert a == b
    assert (first.emails, first.review, first.apps, first.state) == (second.emails, second.review, second.apps, second.state)
    assert first.apps["APP-001"]["status"] == "Rejected" and first.emails["m2"]["direction"] == "out"
    assert "m3" not in first.emails  # personal mail

    # and again over the same store: nothing changes
    before = (dict(first.emails), list(first.review), {k: dict(v) for k, v in first.apps.items()}, len(first.updates))
    summary = replay(folder, first)[-1]["summary"]
    assert (first.emails, first.review, first.apps, len(first.updates)) == before
    assert summary["applications_updated"] == 0 and summary["review_items"] == 0
