"""The dry run writes nothing, and its repair preview proposes what the mail and the tracker disagree on."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import sync, zone
from phase1_support import FIX, NOW, MemDB, Mailbox, fixture_msg, msg, sent_msg, stated, substitute, tracked
from scripts import repair_preview, sync_dry_run
from scripts.sync_dry_run import DryRunStore, ReadOnly, Recording

# What a store may ask. Everything else SupabaseStore can do writes, and the dry run has to replace it.
READS = {
    "fetch_apps", "get_state", "existing_email_ids", "app_emails", "schema_ready", "pending_emails", "count_pending",
    "open_new_applications", "unfinished_emails", "items_about", "thread_apps", "status_actor",
}


def about(name, company, role, day="2026-12-09"):
    """The fixture e-mail, about this job; a confirmation states `day`."""
    f = stated(FIX[name], day) if name.startswith("li_sent") else FIX[name]
    job = f["expected"]["jobs"][0]
    return substitute(f, {job["company"]: company, job["role"]: role})


def preview(apps, mails):
    """One replay over `mails`; returns the printed repair preview, the store and the database."""
    db = MemDB(apps)
    store = DryRunStore(db.mine, replay=True, assume_cleaned=False)
    source = Recording(Mailbox(mails))
    events = list(sync.run_sync(store, source, own_address="me@example.com", now=NOW))
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "warning"], events
    said: list[str] = []
    repair_preview.report(store, store.stored_links(), source.opened, out=said.append)
    return "\n".join(said), store, db


def section(text, title):
    """The lines under one heading of the preview."""
    part = text.split(f"\n{title}:", 1)[1]
    return part.split("\n\n", 1)[0]


def test_every_write_of_the_real_store_is_replaced():
    writes = {n for n in vars(sync.SupabaseStore) if not n.startswith("_")} - READS
    assert writes and writes <= set(vars(DryRunStore)), sorted(writes - set(vars(DryRunStore)))


def test_the_client_it_holds_can_only_select():
    store = DryRunStore(MemDB().mine, replay=False, assume_cleaned=False)
    assert isinstance(store.c, ReadOnly)
    table = store.c.table("applications")
    for write in ("insert", "update", "upsert", "delete"):
        with pytest.raises(AttributeError):
            getattr(table, write)
    for other in ("rpc", "storage", "auth", "from_"):
        with pytest.raises(AttributeError):
            getattr(store.c, other)
    # a write that reaches the real store's code by any way stops at that client
    with pytest.raises(AttributeError):
        sync.SupabaseStore.insert_email(store, {"gmail_message_id": "m1"})
    with pytest.raises(AttributeError):
        sync.SupabaseStore.set_state(store, "k", {})


def test_a_replay_writes_nothing():
    apps = [tracked(1, "Palm Circuit", "AI Engineer", threads=["t-r"])]
    before = MemDB(apps).dump()
    _, _, db = preview(apps, [
        fixture_msg(about("li_sent_1", "Palm Circuit", "Data Engineer"), "new"),
        msg("r", "Recruiting <hr@palmcircuit.example>", "Your application",
            "Unfortunately we will not be moving forward with your application.", thread="t-r"),
    ])
    assert db.dump() == before and db.writes == 0


def test_a_rejection_and_a_missing_application_are_proposed():
    apps = [tracked(1, "Palm Circuit", "AI Engineer", applied="2026-12-09")]
    text, _, _ = preview(apps, [
        fixture_msg(about("li_update_6", "Palm Circuit", "AI Engineer"), "no"),
        fixture_msg(about("li_sent_1", "Lantern Bay", "Data Engineer"), "new"),
    ])
    assert "Waiting for Reply -> Rejected" in section(text, "STATUS CHANGES")
    assert "Lantern Bay | Data Engineer" in section(text, "APPLICATIONS TO CREATE")


def test_a_wrong_company_is_proposed_from_the_confirmation_on_its_thread():
    apps = [tracked(1, "Marlin Peak", "AI Engineer", applied="2026-12-09", threads=["t-m"])]
    text, _, _ = preview(apps, [fixture_msg(about("li_sent_1", "Palm Circuit", "AI Engineer"), "m", thread="t-m")])
    assert "company -> Palm Circuit" in section(text, "COMPANY / ROLE TO CORRECT")


def test_a_role_another_application_has_is_a_misplaced_thread_not_a_wrong_field():
    apps = [tracked(1, "Palm Circuit", "AI Engineer", applied="2026-12-09", threads=["t-x"]),
            tracked(2, "Palm Circuit", "Payroll Accountant", applied="2026-12-09")]
    text, _, _ = preview(apps, [fixture_msg(about("li_sent_1", "Palm Circuit", "Payroll Accountant"), "x", thread="t-x")])
    assert section(text, "COMPANY / ROLE TO CORRECT").strip() == "0"
    moved = section(text, "LINKS TO MOVE OR REMOVE")
    assert "APP-001" in moved and "thread" in moved and "APP-002" in moved


def test_a_later_confirmation_stored_on_an_application_is_proposed_as_another_one():
    apps = [tracked(1, "Palm Circuit", "AI Engineer", applied="2026-11-12", threads=["t-first"])]
    db_row = {"gmail_message_id": "later", "gmail_thread_id": "t-later", "app_code": "APP-001", "from_address": None,
              "subject": "x", "received_at": "2026-12-09T09:00:00+00:00", "direction": "in", "needs_review": False,
              "summary_source": "rules", "classification": "Application Confirmation", "confidence": 0.9, "summary": None}
    db = MemDB(apps)
    db.tables["emails"].append(db_row)
    store = DryRunStore(db.mine, replay=True, assume_cleaned=False)
    first = about("li_sent_1", "Palm Circuit", "AI Engineer", day="2026-11-12")
    source = Recording(Mailbox([
        fixture_msg(first, "first", thread="t-first", at="2026-11-12T09:00:00+00:00"),
        fixture_msg(about("li_sent_1", "Palm Circuit", "AI Engineer"), "later", thread="t-later"),
    ]))
    list(sync.run_sync(store, source, own_address="me@example.com", now=NOW))
    said: list[str] = []
    repair_preview.report(store, store.stored_links(), source.opened, out=said.append)
    assert "a separate application, or a second attempt" in section("\n".join(said), "LINKS TO MOVE OR REMOVE")
    assert db.writes == 0


def test_an_application_that_bounced_is_listed_as_not_delivered():
    apps = [tracked(1, "Palm Circuit", "AI Engineer", platform="Direct Email", threads=["t-b"])]
    text, _, _ = preview(apps, [msg(
        "b", "Mail Delivery Subsystem <mailer-daemon@googlemail.com>", "Delivery Status Notification (Failure)",
        "Address not found. Your message wasn't delivered to jobs@palmcircuit.example.", thread="t-b")])
    assert "APP-001" in section(text, "NOT DELIVERED")


def test_a_second_opening_stored_on_the_first_is_proposed_to_move():
    """One title at one employer under two LinkedIn numbers, both stored on an application that has no number yet."""
    def mail(mid, number, at):
        f = about("li_sent_1", "Umber Works", "Tidal Data Engineer")
        html = f["html"].replace("<a>", f'<a href="https://www.linkedin.com/comm/jobs/view/{number}/">', 1)
        return fixture_msg({**f, "html": html}, mid, thread="t", at=at)

    mails = [mail("one", "4811000001", "2026-12-09T09:00:00+00:00"), mail("two", "4811000002", "2026-12-09T09:05:00+00:00")]
    db = MemDB([tracked(1, "Umber Works", "Tidal Data Engineer", applied="2026-12-09", threads=["t"])])
    db.tables["emails"] += [{"gmail_message_id": m.id, "gmail_thread_id": "t", "app_code": "APP-001", "direction": "in"}
                            for m, _ in mails]
    store = DryRunStore(db.mine, replay=True, assume_cleaned=False)
    source = Recording(Mailbox(mails))
    list(sync.run_sync(store, source, own_address="me@example.com", now=NOW))
    said: list[str] = []
    repair_preview.report(store, store.stored_links(), source.opened, out=said.append)
    text = "\n".join(said)
    assert "NEW-1" in section(text, "APPLICATIONS TO CREATE") and "-> NEW-1" in section(text, "LINKS TO MOVE OR REMOVE")
    assert db.writes == 0


def test_the_whole_script_with_an_application_found_in_sent_mail(monkeypatch, capsys):
    """It prints what it would ask about a mail in which somebody applied, and ends well."""
    db = MemDB([])
    before = db.dump()
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()  # the script has no clock of its own
    box = Mailbox([sent_msg("s1", "hr@umberworks.example", "My application", at=yesterday)])
    monkeypatch.setattr(sync_dry_run, "_source", lambda client, settings: (box, "me@example.com"))
    monkeypatch.setattr(sync_dry_run, "owner_db", lambda: db.mine)
    monkeypatch.setattr(sync_dry_run.people, "owner", lambda: SimpleNamespace(time_zone="Asia/Dubai"))
    monkeypatch.setattr(sync_dry_run.sys, "argv", ["sync_dry_run"])
    with zone.using("Asia/Dubai"):  # what it sets ends with this test
        assert sync_dry_run.main() == 0
    said = capsys.readouterr().out
    assert "NEW-APPLICATION DRAFTS FROM SENT MAIL: 1" in said and "subject: My application" in said
    assert "Alex_Morgan_CV.pdf" not in said and db.dump() == before and db.writes == 0
