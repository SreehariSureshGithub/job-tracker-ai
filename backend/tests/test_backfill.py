"""The one-time sent-mail backfill, and follow-ups counted at the end of the run from complete data."""
from datetime import datetime, timedelta, timezone

from test_outbound import APPLIED, GLOBEX, followup, sent
from test_sync import FakeSource, FakeStore, mail, run

from app import sync
from app.gmail import RateLimited

NOW = datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc)
RECENT = {"at": NOW.isoformat()}  # the previous sync was "just now": the incremental window only reaches back 6 hours


def store_after_a_sync_that_predates_sent_mail(apps=None, **kw):
    return FakeStore(apps or [GLOBEX()], state={sync.KEY_LAST_SYNC: RECENT}, **kw)


OLD_SENT = [APPLIED, followup("s1", 12), followup("s2", 18)]  # 10-18 Nov: far outside the incremental window


def sent_queries(src):
    return [q for q in src.queries if "in:sent" in q and "-in:sent" not in q]


def test_the_backfill_finds_old_sent_mail_the_incremental_window_would_never_reach():
    store, src = store_after_a_sync_that_predates_sent_mail(), None
    src = FakeSource(OLD_SENT)
    _, done = run(store, src)
    assert set(store.emails) == {"s0", "s1", "s2"} and all(e["direction"] == "out" for e in store.emails.values())
    first = int(datetime(2026, 11, 10, tzinfo=timezone(timedelta(hours=4))).timestamp())  # earliest date_applied, midnight Dubai
    assert len(sent_queries(src)) == 1 and f"after:{first} " in sent_queries(src)[0]
    a = store.apps["APP-001"]
    assert (a["follow_up_count"], a["last_follow_up_date"]) == (2, "2026-11-18")
    assert done["summary"]["sent_backfill"] == {"ran": True, "listed": 3, "completed": True}


def test_it_runs_once_and_is_recorded_in_sync_state():
    store = store_after_a_sync_that_predates_sent_mail()
    run(store, FakeSource(OLD_SENT))
    assert store.state[sync.KEY_SENT_BACKFILL]["listed"] == 3 and "since" in store.state[sync.KEY_SENT_BACKFILL]
    # a later sync does NOT go back for old sent mail, even if some exists that was never stored
    src = FakeSource([sent("late", "t0", "hr@globex.example", "Following up", at="2026-11-19T08:00:00+00:00")])
    _, done = run(store, src)
    assert sent_queries(src) == [] and "late" not in store.emails
    assert done["summary"]["sent_backfill"]["ran"] is False


def test_already_stored_sent_mail_is_not_processed_again():
    store = store_after_a_sync_that_predates_sent_mail()
    store.emails["s0"] = {"gmail_message_id": "s0", "gmail_thread_id": "t0", "app_code": "APP-001", "received_at": "2026-11-10T06:00:00+00:00",
                          "classification": None, "summary_source": "rules", "direction": "out", "needs_review": False}
    src = FakeSource(OLD_SENT)
    _, done = run(store, src)
    assert "s0" not in src.fetched and sorted(src.fetched) == ["s1", "s2"]
    assert store.apps["APP-001"]["follow_up_count"] == 2  # still derived from all three stored rows


def test_it_is_not_recorded_after_a_rate_limited_run_and_resumes_next_time(monkeypatch):
    monkeypatch.setattr(sync, "CHUNK", 1)
    store = store_after_a_sync_that_predates_sent_mail()
    src = FakeSource(OLD_SENT)
    real, n = src.fetch_full, []

    def limited(ids):
        n.append(ids)
        if len(n) == 2:
            raise RateLimited("Gmail rate limit persisted")
        return real(ids)

    src.fetch_full = limited
    _, done = run(store, src)
    assert done["summary"]["partial"] and sync.KEY_SENT_BACKFILL not in store.state
    assert store.apps["APP-001"]["follow_up_count"] == 0                      # no counting from incomplete data...
    assert store.state[sync.KEY_FU_DIRTY]["codes"] == ["APP-001"]              # ...but remembered
    src.fetch_full = real
    _, done2 = run(store, src)
    assert sync.KEY_SENT_BACKFILL in store.state and set(store.emails) == {"s0", "s1", "s2"}
    assert store.apps["APP-001"]["follow_up_count"] == 2 and store.state[sync.KEY_FU_DIRTY]["codes"] == []


def test_a_failing_email_keeps_the_backfill_open(monkeypatch):
    store = store_after_a_sync_that_predates_sent_mail()
    original = sync.clean_body
    monkeypatch.setattr(sync, "clean_body", lambda t, h: (_ for _ in ()).throw(RuntimeError("boom")) if t == "BOOM" else original(t, h))
    src = FakeSource([APPLIED, sent("bad", "t0", "hr@globex.example", "x", "BOOM", at="2026-11-12T08:00:00+00:00")])
    _, done = run(store, src)
    assert done["summary"]["errors"] == 1 and sync.KEY_SENT_BACKFILL not in store.state


def test_a_dry_run_style_store_that_discards_state_would_run_the_backfill_every_time():
    """The preview must never mark the backfill done: DryRunStore.set_state is a no-op, so it stays 'needed'."""
    store = store_after_a_sync_that_predates_sent_mail()
    store.set_state = lambda k, v: None
    src1, src2 = FakeSource(OLD_SENT), FakeSource(OLD_SENT)
    run(store, src1)
    run(store, src2)
    assert len(sent_queries(src1)) == 1 and len(sent_queries(src2)) == 1


def test_on_a_first_run_the_normal_window_already_covers_it_so_no_extra_listing_is_made():
    store = FakeStore([GLOBEX()])  # no cursor: first run starts at the earliest date_applied anyway
    src = FakeSource(OLD_SENT)
    _, done = run(store, src)
    assert sent_queries(src) == [] and store.apps["APP-001"]["follow_up_count"] == 2
    assert sync.KEY_SENT_BACKFILL in store.state and done["summary"]["sent_backfill"]["completed"] is True


# ---- follow-ups are counted from complete data ------------------------------------------------------------------


def test_follow_ups_are_counted_only_after_all_of_the_runs_mail_is_stored():
    store = FakeStore([GLOBEX()])
    seen = []
    original = store.update_app

    def spy(code, changes, expected):
        seen.append((len(store.emails), dict(changes)))
        return original(code, changes, expected)

    store.update_app = spy
    reply = mail("r1", "t0", "hr@globex.example", "Re: Application", "We will review.", at="2026-11-13T08:00:00+00:00")
    run(store, FakeSource([APPLIED, followup("s1", 12), reply, followup("s2", 18)]))
    assert seen == [(4, {"follow_up_count": 1, "last_follow_up_date": "2026-11-12"})]  # one write, after all four rows were stored


def test_a_reply_stored_in_an_earlier_sync_still_closes_the_window_for_backfilled_sent_mail():
    """The overcount trap: a stored reply (11-13) means the 11-18 mail is not a follow-up, whatever order things arrive in."""
    store = store_after_a_sync_that_predates_sent_mail()
    store.emails["r1"] = {"gmail_message_id": "r1", "gmail_thread_id": "t0", "app_code": "APP-001", "received_at": "2026-11-13T08:00:00+00:00",
                          "classification": "Recruiter Reply", "summary_source": "rules", "direction": "in", "needs_review": False}
    run(store, FakeSource(OLD_SENT))
    assert store.apps["APP-001"]["follow_up_count"] == 1  # only s1 (12 Nov), sent before the reply


def test_stored_values_stay_when_the_backfill_finds_less():
    """Claude/the scheduled task recorded 3; the original thread shows 2: nothing is lowered."""
    store = store_after_a_sync_that_predates_sent_mail([GLOBEX(count=3, last="2026-11-24")])
    run(store, FakeSource(OLD_SENT))
    assert store.apps["APP-001"]["follow_up_count"] == 3 and store.apps["APP-001"]["last_follow_up_date"] == "2026-11-24"
    assert store.updates == []
