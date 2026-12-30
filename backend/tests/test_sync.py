"""End-to-end sync tests with an in-memory store and a fake Gmail. No network, no Supabase."""
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app import intake, sync
from app.applications_repo import WRITABLE_COLUMNS
from app.constants import PLATFORMS, STATUSES
from app.gmail import MailBody, MailMeta, MailRef

NOW = datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc)


class FakeStore:
    user_id = "the-one-person"  # whose data it is: the sync keeps one lock per person

    def __init__(self, apps, *, state=None, actors=None, conflict_on=()):
        self.apps = {a["app_code"]: dict(a) for a in apps}
        self.state: dict[str, Any] = dict(state or {})
        self.emails: dict[str, dict] = {}
        self.email_updates: list[tuple[str, dict]] = []
        self.review: list[dict] = []
        self.updates: list[tuple[str, dict, str]] = []
        self.inserts: list[str] = []
        self.actors = actors or {}
        self.conflict_on = set(conflict_on)
        self._tick = 0

    def fetch_apps(self):
        return [dict(a) for a in self.apps.values()]

    def get_state(self, key):
        return self.state.get(key)

    def set_state(self, key, value):
        self.state[key] = value

    def existing_email_ids(self, ids):
        return {i for i in ids if i in self.emails}

    def insert_email(self, row):
        if row["gmail_message_id"] in self.emails:
            return False
        self.emails[row["gmail_message_id"]] = row
        return True

    def create_review_item(self, type_, *, app_code, gmail_message_id, payload, reason):
        # The unique index: one open item per (type, e-mail). NULL equals nothing, so items without an e-mail never collide.
        if gmail_message_id is not None and any(
                r["type"] == type_ and r["gmail_message_id"] == gmail_message_id and r["status"] == "open" for r in self.review):
            return False
        assert gmail_message_id is None or gmail_message_id in self.emails, "FK: the email row must exist before its review item"
        assert app_code is None or app_code in self.apps, "FK: the application must exist before a review item names it"
        self.review.append(dict(id=len(self.review) + 1, type=type_, app_code=app_code, gmail_message_id=gmail_message_id,
                                payload=payload, reason=reason, status="open", resolved_at=None))
        return True

    def open_review_items(self):
        return [dict(r) for r in self.review if r["status"] == "open"]

    def update_review_item(self, item_id, fields):
        """Only an open item can change."""
        for r in self.review:
            if r["id"] == item_id and r["status"] == "open":
                assert not {"id", "status", "resolved_at"} & set(fields), fields
                r.update(fields)
                return True
        return False

    @staticmethod
    def _mails_of(item):
        """The e-mails an item is about: its own, and those folded into it."""
        p = item["payload"]
        return {item["gmail_message_id"] or p.get("source_message_id"), *(r["id"] for r in p.get("related") or [])}

    def open_new_applications(self):
        return [dict(r) for r in self.review if r["type"] == "new_application" and r["status"] == "open"]

    def close_review_item(self, item_id, status):
        """Only an open item can be closed, once. Closes the item and nothing else."""
        assert status in ("approved", "dismissed", "reassigned"), f"check constraint: {status!r}"
        for r in self.review:
            if r["id"] == item_id and r["status"] == "open":
                r.update(status=status, resolved_at=NOW.isoformat())
                return True
        return False

    def close_answer_items(self, thread_id, before_iso):
        """You wrote on this thread at `before_iso`: the questions that had arrived there by then are answered."""
        before, closed = datetime.fromisoformat(before_iso), 0
        for r in self.review:
            e = self.emails.get(r["gmail_message_id"] or r["payload"].get("source_message_id"))
            if (r["status"] == "open" and r["payload"].get("group") == "answer" and e and e["gmail_thread_id"] == thread_id
                    and datetime.fromisoformat(str(e["received_at"])) < before):
                closed += self.close_review_item(r["id"], "approved")
        return closed

    def unfinished_emails(self, limit):
        """Stored as needing review, but no review item of any status is about them: the run died in between."""
        named = {m for r in self.review for m in self._mails_of(r)}
        return [dict(e) for i, e in self.emails.items() if e.get("needs_review") and i not in named][:limit]

    def insert_app(self, data):
        """The code comes from the sequence and the actor is the app; the checks are those of the live table."""
        assert set(data) <= WRITABLE_COLUMNS, f"not writable: {sorted(set(data) - WRITABLE_COLUMNS)}"
        today = NOW.date().isoformat()
        code = f"APP-{max([int(c.split('-')[1]) for c in self.apps] or [0]) + 1:03d}"
        self._tick += 1
        row = {"date_applied": today, "location": None, "platform": "Other", "job_ref": None, "contact": None, "status": "Waiting for Reply",
               "last_update_date": today, "latest_reply_summary": None, "notes": None, "gmail_thread_ids": [], "follow_up_count": 0,
               "last_follow_up_date": None, "status_locked": False, "interview_at": None, **data, "app_code": code, "updated_by": "app",
               "updated_at": f"2026-11-25T10:00:0{self._tick}+00:00"}
        for col in ("company", "role", "date_applied", "last_update_date", "gmail_thread_ids", "follow_up_count", "status_locked"):
            assert row[col] is not None, f"NOT NULL: {col}"
        assert row["platform"] in PLATFORMS and row["status"] in STATUSES, (row["platform"], row["status"])
        self.apps[code] = row
        self.inserts.append(code)
        return dict(row)

    def update_app(self, app_code, changes, expected_updated_at):
        self.updates.append((app_code, dict(changes), expected_updated_at))
        row = self.apps[app_code]
        if app_code in self.conflict_on or row["updated_at"] != expected_updated_at:
            return None
        self._tick += 1
        row.update(changes, updated_by="app", updated_at=f"2026-11-25T10:00:0{self._tick}+00:00")
        return dict(row)

    def status_actor(self, app_code):
        return self.actors.get(app_code, "app")

    def schema_ready(self):
        return True

    def pending_emails(self, limit):
        return [dict(e) for e in self.emails.values() if e["summary_source"] == "pending" and (e.get("direction") or "in") == "in"][:limit]

    def update_email(self, message_id, fields):
        self.emails[message_id].update(fields)
        self.email_updates.append((message_id, dict(fields)))

    def count_pending(self):
        return sum(1 for e in self.emails.values() if e["summary_source"] == "pending")

    def items_about(self, message_id):
        return [dict(r) for r in self.review if message_id in self._mails_of(r)]

    def thread_apps(self, thread_id):
        return sorted({e["app_code"] for e in self.emails.values() if e["gmail_thread_id"] == thread_id and e["app_code"]})

    def app_emails(self, app_code, thread_ids):
        return [e for e in self.emails.values() if e["app_code"] == app_code or e["gmail_thread_id"] in thread_ids]


class FakeSource:
    def __init__(self, mails):
        # mails: list of (MailMeta, text body, attachment file names)
        self.mails = {m.id: (m, body, files) for m, body, files in mails}
        self.queries: list[str] = []
        self.fetched: list[str] = []
        self.metadata_calls: list[str] = []

    def profile_history_id(self):
        return "hist-1"

    def list_refs(self, query):
        """Honours the two query terms the sync relies on: after:<epoch> and in:sent. Newest first, like Gmail."""
        import re as _re

        self.queries.append(query)
        m = _re.search(r"after:(\d+)", query)
        after = int(m.group(1)) if m else 0
        sent_only = "in:sent" in query and "-in:sent" not in query
        ms = [x for x, *_ in self.mails.values() if x.received_at.timestamp() >= after and (not sent_only or "SENT" in x.labels)]
        ms.sort(key=lambda x: x.received_at, reverse=True)
        return [MailRef(x.id, x.thread_id) for x in ms]

    def metadata(self, ids):
        self.metadata_calls.extend(ids)
        return {i: self.mails[i][0] for i in ids}

    def fetch_full(self, ids):
        self.fetched.extend(ids)
        return {i: (self.mails[i][0], MailBody(text=self.mails[i][1], html=None, attachments=self.mails[i][2])) for i in ids}


def gmail_verdict(frm, result="pass"):
    """The Authentication-Results header Gmail adds for a sender whose domain checks out (or fails)."""
    from app.matcher import domain_of, split_from

    d = domain_of(split_from(frm)[1]) or "unknown.example"
    return (f"mx.google.com; dkim={result} header.i=@{d} header.s=s1; spf={result} (google.com: domain of bounce@{d}) "
            f"smtp.mailfrom=bounce@{d}; dmarc={result} (p=NONE sp=NONE dis=NONE) header.from={d}")


def mail(mid, thread, frm, subject, body, *, at="2026-11-24T08:00:00+00:00", labels=("INBOX",), to="", files=(), auth="pass"):
    """auth: "pass" (Gmail verified the sender's domain, as for most real employer mail), "fail", or None (no header)."""
    ar = gmail_verdict(frm, auth) if auth else ""
    return (MailMeta(mid, thread, frm, subject, datetime.fromisoformat(at), list(labels), to_header=to, auth_results=ar),
            body, list(files))


def app(code, company, *, status="Waiting for Reply", last="2026-11-10", threads=(), locked=False, by="app",
        role="AI Engineer", date_applied="2026-11-10", summary=None, platform="LinkedIn"):
    return {
        "app_code": code, "company": company, "role": role, "platform": platform, "status": status, "last_update_date": last,
        "gmail_thread_ids": list(threads), "status_locked": locked, "updated_by": by,
        "updated_at": f"2026-11-1{code[-1]}T00:00:00+00:00", "date_applied": date_applied, "contact": None,
        "latest_reply_summary": summary,
    }


def run(store, source):
    events = list(sync.run_sync(store, source, own_address="me@example.com", now=NOW))
    return events, events[-1]


REJECT = "Unfortunately we will not be moving forward with your application."
INTERVIEW = "We would like to schedule an interview with you."


def test_rejection_on_a_tracked_thread_updates_the_application():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    events, done = run(store, FakeSource([mail("m1", "t1", "hr@globex.example", "Update", REJECT)]))
    assert done["type"] == "done"
    a = store.apps["APP-001"]
    assert a["status"] == "Rejected" and a["updated_by"] == "app"
    assert a["last_update_date"] == "2026-11-24"
    assert a["latest_reply_summary"] == "Globex is not moving forward with your application for AI Engineer."
    # only the columns that changed were written
    (_, changes, _), = store.updates
    assert set(changes) == {"status", "last_update_date", "latest_reply_summary"}
    assert store.emails["m1"]["app_code"] == "APP-001" and store.emails["m1"]["summary_source"] == "rules"
    assert done["away"][0]["status_to"] == "Rejected"


def test_every_write_goes_through_the_repo_helper_with_the_app_actor():
    """The real store routes writes via applications_repo.update_application(actor='app')."""
    import inspect

    src = inspect.getsource(sync.SupabaseStore.update_app)
    assert 'actor="app"' in src and "applications_repo.update_application" in src
    # and the sync module never touches the applications table directly
    assert 'table("applications")' not in inspect.getsource(sync)


def test_second_run_is_idempotent():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    src = FakeSource([mail("m1", "t1", "hr@globex.example", "Update", REJECT)])
    run(store, src)
    before = (dict(store.apps["APP-001"]), len(store.updates), len(store.review))
    _, done = run(store, src)
    assert (dict(store.apps["APP-001"]), len(store.updates), len(store.review)) == before
    assert done["summary"]["new_messages"] == 0


def test_locked_status_is_never_touched_and_a_suggestion_is_raised():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"], locked=True)])
    run(store, FakeSource([mail("m1", "t1", "hr@globex.example", "Update", INTERVIEW)]))
    assert store.updates == []
    assert store.apps["APP-001"]["status"] == "Waiting for Reply"
    (item,) = store.review
    assert item["type"] == "blocked_status_change" and item["payload"]["suggested_status"] == "Interview Scheduled"
    assert store.emails["m1"]["needs_review"] is True


def test_never_regresses_a_more_advanced_status():
    store = FakeStore([app("APP-001", "Globex", status="Interview Scheduled", threads=["t1"], by="user")])
    run(store, FakeSource([mail("m1", "t1", "hr@globex.example", "Hi", "We have decided to move to assessment: please do the HackerRank challenge.")]))
    assert store.apps["APP-001"]["status"] == "Interview Scheduled"
    assert not any("status" in changes for _, changes, _ in store.updates)
    # the lower status is not even suggested; the challenge itself still waits for an answer
    (item,) = store.review
    assert item["type"] == "unmatched_email" and item["app_code"] == "APP-001" and item["payload"]["group"] == "answer"
    assert "suggested_status" not in item["payload"]


def test_rejection_after_an_interview_the_user_set_asks_instead_of_overwriting():
    store = FakeStore([app("APP-001", "Globex", status="Interview Scheduled", threads=["t1"], by="user")],
                      actors={"APP-001": "user"})
    run(store, FakeSource([mail("m1", "t1", "hr@globex.example", "Update", REJECT)]))
    assert store.apps["APP-001"]["status"] == "Interview Scheduled"
    assert [r["type"] for r in store.review] == ["blocked_status_change"]
    # the reply itself is still recorded
    assert store.apps["APP-001"]["latest_reply_summary"]


def test_a_lost_race_becomes_a_conflict_item_and_writes_nothing():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])], conflict_on={"APP-001"})
    events, done = run(store, FakeSource([mail("m1", "t1", "hr@globex.example", "Update", REJECT)]))
    assert store.apps["APP-001"]["status"] == "Waiting for Reply"
    assert [r["type"] for r in store.review] == ["conflict"]
    assert store.review[0]["payload"]["proposed_changes"]["status"] == "Rejected"
    assert done["summary"]["conflicts"] == 1 and done["away"][0]["status_to"] is None


def test_old_email_is_stored_but_does_not_rewrite_the_application():
    # Claude already updated this application on 2026-11-20; a reply from the 12th is backfill only.
    store = FakeStore([app("APP-001", "Globex", threads=["t1"], last="2026-11-20", summary="Claude's summary")])
    _, done = run(store, FakeSource([mail("m1", "t1", "hr@globex.example", "Update", REJECT, at="2026-11-12T08:00:00+00:00")]))
    assert store.updates == [] and store.apps["APP-001"]["status"] == "Waiting for Reply"
    assert "m1" in store.emails and done["away"] == []


def test_same_day_email_keeps_an_existing_richer_summary():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"], last="2026-11-24", summary="Claude's richer summary")])
    run(store, FakeSource([mail("m1", "t1", "hr@globex.example", "Update", REJECT, at="2026-11-24T08:00:00+00:00")]))
    a = store.apps["APP-001"]
    assert a["status"] == "Rejected" and a["latest_reply_summary"] == "Claude's richer summary"


def test_auto_ack_does_not_count_as_a_reply():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    _, done = run(store, FakeSource([mail("m1", "t1", "no-reply@greenhouse-mail.io", "Application received",
                                          "We have received your application.")]))
    a = store.apps["APP-001"]
    assert a["status"] == "Waiting for Reply" and a["last_update_date"] == "2026-11-10"
    assert store.emails["m1"]["classification"] == "Auto-ack" and done["away"] == []


def test_thread_id_is_remembered_when_matched_another_way():
    store = FakeStore([app("APP-001", "Globex")])
    run(store, FakeSource([mail("m1", "new-thread", "Globex Talent <hr@globex.example>", "Thanks",
                                "Thank you for applying for the AI Engineer position. We have received your application.")]))
    assert "new-thread" in store.apps["APP-001"]["gmail_thread_ids"]


def test_low_confidence_email_is_stored_pending_and_changes_nothing():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    run(store, FakeSource([mail("m1", "t1", "hr@globex.example", "Hello", "Thanks for the interview yesterday.")]))
    assert store.updates == []
    assert store.emails["m1"]["summary_source"] == "pending"


def test_unmatched_job_email_goes_to_review():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    run(store, FakeSource([mail("m1", "zzz", "talent@linkedin.com", "Next steps", INTERVIEW)]))
    (item,) = store.review
    assert item["type"] == "unmatched_email" and item["app_code"] is None
    assert store.emails["m1"]["needs_review"] is True and store.emails["m1"]["app_code"] is None


def test_weak_match_is_suggested_not_applied():
    store = FakeStore([app("APP-001", "Globex")])
    run(store, FakeSource([mail("m1", "zzz", "talent@linkedin.com", "Update", "About Globex: " + REJECT)]))
    assert store.updates == [] and store.apps["APP-001"]["status"] == "Waiting for Reply"
    assert store.review[0]["payload"]["suggested_app_code"] == "APP-001"


def test_ambiguous_match_is_never_guessed():
    store = FakeStore([app("APP-001", "Globex", role="AI Engineer"), app("APP-002", "Globex", role="Data Analyst")])
    run(store, FakeSource([mail("m1", "zzz", "hr@globex.example", "Update", REJECT)]))
    assert store.updates == []
    assert set(store.review[0]["payload"]["candidates"]) == {"APP-001", "APP-002"}


def test_confirmation_with_no_application_suggests_a_new_one():
    store = FakeStore([app("APP-001", "Globex")])
    run(store, FakeSource([mail("m1", "zzz", "LinkedIn <jobs-noreply@linkedin.com>",
                                "Sam, your application was sent to Hooli", "Your application was sent to Hooli.")]))
    (item,) = store.review
    assert item["type"] == "new_application"
    assert item["payload"]["draft"]["company"] == "Hooli" and item["payload"]["draft"]["platform"] == "LinkedIn"


@pytest.mark.parametrize(
    "sender,subject",
    [
        ("LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>", "Nimbus Staffing | Managed Services, Recruitment Agency & Staffing"),
        ("Indeed <donotreply@jobalert.indeed.com>", "AI Engineer - Junior at Globex. 6 more junior ai engineer jobs"),
        ("Indeed <donotreply@match.indeed.com>", "AI Integration Specialist at Globex in Dubai"),
        ("Meera <meera@updates.careerhub.example>", "Sam, have you registered for the Globex Tech Hackathon?"),
        ("LinkedIn <jobs-noreply@linkedin.com>", "Sam, apply now to 'AI Engineer' at Globex"),
        ("LinkedIn <jobs-noreply@linkedin.com>", "Globex is hiring AI Engineers"),
    ],
)
def test_job_alerts_and_marketing_are_filtered_out_before_anything_is_fetched_or_linked(sender, subject):
    """Real cases: these were company-matched and their thread IDs appended to unrelated applications."""
    store = FakeStore([app("APP-001", "Globex")])
    src = FakeSource([mail("m1", "zzz", sender, subject, "Jobs you may be interested in at Globex")])
    _, done = run(store, src)
    assert store.emails == {} and store.updates == [] and store.review == []
    assert src.fetched == [] and done["summary"]["relevant"] == 0


def test_irrelevant_mail_is_never_linked_even_when_it_names_a_tracked_company():
    store = FakeStore([app("APP-001", "Globex")])
    run(store, FakeSource([mail("m1", "zzz", "LinkedIn <jobs-noreply@linkedin.com>", "Your application was viewed by Globex",
                                "Globex viewed your application.")]))
    assert store.emails["m1"]["classification"] == "Irrelevant" and store.emails["m1"]["app_code"] is None
    assert store.updates == [] and store.review == []


def test_irrelevant_mail_on_a_tracked_thread_is_not_linked_either():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    run(store, FakeSource([mail("m1", "t1", "LinkedIn <jobs-noreply@linkedin.com>", "Your application was viewed by Globex",
                                "Globex viewed your application.")]))
    assert store.emails["m1"]["app_code"] is None and store.updates == []


def test_unknown_mail_matched_only_by_company_name_is_not_linked_or_appended():
    store = FakeStore([app("APP-001", "Northbank")])
    run(store, FakeSource([mail("m1", "zzz", "Someone <hello@candidates.workablemail.com>", "Join the Northbank Tech challenge",
                                "Registrations are open.")]))
    assert store.updates == [] and store.emails["m1"]["app_code"] is None


def test_unknown_mail_on_a_tracked_thread_is_linked_without_touching_the_application():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    run(store, FakeSource([mail("m1", "t1", "hr@globex.example", "Hello", "Nothing recognisable here.")]))
    assert store.emails["m1"]["app_code"] == "APP-001" and store.updates == []


def test_confirmation_for_a_different_role_at_the_same_company_is_not_linked():
    """Real case: 'Your application to Head of Digital Marketing at Confidentiel' went onto an AI Engineer application."""
    store = FakeStore([app("APP-001", "Globex", role="AI Engineer")])
    run(store, FakeSource([mail("m1", "zzz", "LinkedIn <jobs-noreply@linkedin.com>",
                                "Sam, your application was sent to Globex",
                                "Your application was sent to Globex. Head of Digital Marketing, Dubai.")]))
    assert store.updates == [] and store.emails["m1"]["app_code"] is None
    (item,) = store.review
    assert item["type"] == "new_application" and item["payload"]["similar_app_code"] == "APP-001"
    assert item["payload"]["draft"]["company"] == "Globex"


# The plain part of each board's confirmation, with every row its layout has.
LINKEDIN_SENT = ("Your application was sent to Globex\n\nAI Engineer\nGlobex \u00b7 Dubai, United Arab Emirates (On-site)\n"
                 "Applied on November 24, 2026\n")
INDEED_SENT = "Application submitted\nAI Engineer\nGlobex - Dubai\nThe following items were sent to Globex. Good luck!\n\u2022 Application\n"


def test_confirmation_for_the_same_role_is_linked_and_the_thread_remembered():
    store = FakeStore([app("APP-001", "Globex", role="AI Engineer", date_applied="2026-11-22")])  # two days before the mail
    run(store, FakeSource([mail("m1", "zzz", "LinkedIn <jobs-noreply@linkedin.com>",
                                "Sam, your application was sent to Globex", LINKEDIN_SENT)]))
    assert store.emails["m1"]["app_code"] == "APP-001"
    assert store.apps["APP-001"]["gmail_thread_ids"] == ["zzz"] and store.review == []


@pytest.mark.parametrize("sender,subject,body", [
    ("LinkedIn <jobs-noreply@linkedin.com>", "Sam, your application was sent to Globex", "Your application was sent to Globex. AI Engineer, Dubai."),
    ("Indeed <indeedapply@indeed.com>", "Indeed Application: AI Engineer", "Your application has been submitted to Globex."),
])
def test_a_confirmation_with_parts_of_its_layout_missing_writes_nothing_and_asks(sender, subject, body):
    before = app("APP-001", "Globex", date_applied="2026-11-22", platform="Indeed" if "indeed" in sender else "LinkedIn")
    store = FakeStore([before])
    run(store, FakeSource([mail("m1", "zzz", sender, subject, body)]))
    assert store.apps == {"APP-001": before} and store.emails["m1"]["app_code"] is None
    assert len(store.review) == 1 and "APP-001" in repr(store.review[0]["payload"])


def test_summary_never_starts_with_separator_lines():
    """Real case: a summary that began with a row of dashes."""
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    body = "-------------------------------------------------------------------------------\nThank you so much for your interest in the AI role. " + REJECT
    # the summary quotes the text only of mail the rules do not decide (ruling 48)
    unsure = "-------------------------------------------------------------------------------\nThank you so much for your interest in the AI role. The desk is taken."
    run(store, FakeSource([mail("m1", "t1", "hr@globex.example", "Update", body),
                           mail("m2", "t1", "hr@globex.example", "Update", unsure, at="2026-11-24T09:00:00+00:00")]))
    assert "---" not in store.emails["m1"]["summary"] and "---" not in store.apps["APP-001"]["latest_reply_summary"]
    assert store.emails["m2"]["summary"].startswith("Thank you so much")


def test_drafts_and_scheduled_mail_are_not_listed_but_sent_mail_is():
    store = FakeStore([app("APP-001", "Globex")])
    src = FakeSource([])
    run(store, src)
    q = src.queries[0]
    assert "-in:drafts" in q and "-in:scheduled" in q and "-in:sent" not in q


def test_unrelated_senders_are_ignored_entirely_and_stray_own_address_mail_is_not_a_reply():
    store = FakeStore([app("APP-001", "Globex")])
    _, done = run(store, FakeSource([
        mail("m1", "z1", "deals@shop.example", "50% off", "sale"),
        mail("m3", "z3", "Me <me@example.com>", "Note to self", "x"),  # from my address but not in Sent
    ]))
    assert store.emails == {} and done["summary"]["relevant"] == 0 and done["summary"]["ignored"] == 2


def test_one_bad_email_does_not_stop_the_sync_and_holds_the_cursor_back():
    store = FakeStore([app("APP-001", "Globex", threads=["t1", "t2"])])
    src = FakeSource([mail("m1", "t1", "hr@globex.example", "x", REJECT, at="2026-11-23T08:00:00+00:00"),
                      mail("m2", "t2", "hr@globex.example", "y", REJECT, at="2026-11-24T08:00:00+00:00")])
    original = intake.clean_body

    def flaky(text, html):
        if text == "boom":
            raise RuntimeError("boom")
        return original(text, html)

    src.mails["m1"] = (src.mails["m1"][0], "boom", [])
    intake.clean_body = flaky
    try:
        events, done = run(store, src)
    finally:
        intake.clean_body = original
    assert any(e["type"] == "warning" for e in events)
    assert "m2" in store.emails and "m1" not in store.emails
    assert done["summary"]["errors"] == 1
    assert sync.KEY_LAST_SYNC not in store.state  # not advanced: m1 is retried next time


def test_clean_run_saves_sync_state_and_progress_events():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    events, done = run(store, FakeSource([mail("m1", "t1", "hr@globex.example", "x", REJECT)]))
    assert [e["type"] for e in events] == ["start", "listed", "progress", "progress", "done"]  # per e-mail, then per chunk
    assert events[2] == {"type": "progress", "done": 1, "total": 1}
    assert store.state[sync.KEY_LAST_SYNC]["at"] == NOW.isoformat()
    assert store.state[sync.KEY_HISTORY] == {"id": "hist-1"}
    assert [i["gmail_message_id"] for i in store.state[sync.KEY_AWAY]["items"]] == ["m1"]


def test_first_run_starts_at_the_earliest_date_applied_then_incremental():
    apps = [app("APP-001", "Globex", date_applied="2026-11-10"), app("APP-002", "Hooli", date_applied="2026-11-18")]
    store = FakeStore(apps)
    src = FakeSource([])
    events, _ = run(store, src)
    assert events[0]["first_run"] is True
    first = datetime(2026, 11, 10, tzinfo=timezone(timedelta(hours=4)))  # midnight Dubai
    assert src.queries[0] == f"after:{int(first.timestamp())} -in:chats -in:drafts -in:scheduled"
    events, _ = run(store, src)
    assert events[0]["first_run"] is False
    assert src.queries[1] == f"after:{int((NOW - sync.OVERLAP).timestamp())} -in:chats -in:drafts -in:scheduled"


def test_two_replies_in_one_run_are_applied_in_order():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    run(store, FakeSource([
        mail("m2", "t1", "hr@globex.example", "Next", INTERVIEW, at="2026-11-23T08:00:00+00:00"),
        mail("m3", "t1", "hr@globex.example", "Sorry", REJECT, at="2026-11-24T08:00:00+00:00"),
    ]))
    assert store.apps["APP-001"]["status"] == "Rejected"  # interview first, then the later rejection
    assert [u[1].get("status") for u in store.updates] == ["Interview Scheduled", "Rejected"]


def test_only_one_sync_runs_at_a_time():
    store = FakeStore([app("APP-001", "Globex")])
    gen = sync.run_sync(store, FakeSource([]), now=NOW)
    next(gen)  # holds the lock
    assert sync.is_running(store.user_id)
    try:
        assert list(sync.run_sync(store, FakeSource([]), now=NOW))[0]["type"] == "busy"
    finally:
        gen.close()
    assert not sync.is_running(store.user_id)


def test_tracked_thread_mail_is_fetched_once_in_full_without_a_metadata_call():
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    src = FakeSource([
        mail("m1", "t1", "hr@globex.example", "x", REJECT),
        mail("m2", "other", "deals@shop.example", "sale", "50% off"),
        mail("m3", "other2", "hr@globex.example", "y", INTERVIEW),
    ])
    run(store, src)
    assert "m1" not in src.metadata_calls            # on a tracked thread: straight to full fetch
    assert sorted(src.metadata_calls) == ["m2", "m3"]  # others: cheap headers first
    assert sorted(src.fetched) == ["m1", "m3"]        # m2 failed the pre-filter, never fetched in full


def test_irrelevant_by_headers_alone_is_stored_without_fetching_its_body():
    """A platform mailer the noise filter does not know, but whose subject the classifier recognises."""
    store = FakeStore([app("APP-001", "Globex")])
    src = FakeSource([mail("m1", "z", "LinkedIn <jobs-noreply@linkedin.com>", "See who viewed your profile", "ignored body")])
    run(store, src)
    assert src.fetched == [] and store.emails["m1"]["classification"] == "Irrelevant"


def test_rate_limit_stops_cleanly_keeps_progress_and_holds_the_cursor(monkeypatch):
    from app.gmail import RateLimited

    monkeypatch.setattr(sync, "CHUNK", 1)
    store = FakeStore([app("APP-001", "Globex", threads=["t1", "t2"])])
    src = FakeSource([
        mail("m1", "t1", "hr@globex.example", "x", INTERVIEW, at="2026-11-22T08:00:00+00:00"),
        mail("m2", "t2", "hr@globex.example", "y", REJECT, at="2026-11-24T08:00:00+00:00"),
    ])
    real = src.fetch_full
    calls = []

    def limited(ids):
        calls.append(ids)
        if len(calls) == 2:
            raise RateLimited("Gmail rate limit persisted")
        return real(ids)

    src.fetch_full = limited
    events, done = run(store, src)
    assert done["type"] == "done" and done["summary"]["partial"] is True
    assert "m1" in store.emails and "m2" not in store.emails      # progress kept: oldest first
    assert sync.KEY_LAST_SYNC not in store.state                   # next run re-scans from the same point
    # ...and the next run finishes the job without redoing the first email
    src.fetch_full = real
    _, done2 = run(store, src)
    assert "m2" in store.emails and done2["summary"]["partial"] is False and sync.KEY_LAST_SYNC in store.state


def test_conditional_wording_in_an_automated_confirmation_does_not_change_status():
    """Real-mail regression: 'if you are shortlisted we will schedule an interview' is not an interview."""
    store = FakeStore([app("APP-001", "Globex", threads=["t1"])])
    run(store, FakeSource([mail("m1", "t1", "candidates@workablemail.com", "AI Engineer - Globex",
                                "Thank you for applying. If you are shortlisted, we will schedule an interview with you.")]))
    assert store.apps["APP-001"]["status"] == "Waiting for Reply"
    assert store.emails["m1"]["classification"] == "Auto-ack"


def test_hirevue_invite_is_not_auto_promoted_to_interview_scheduled():
    store = FakeStore([app("APP-001", "Globex", status="Moved to Next Stage", threads=["t1"], by="claude")])
    run(store, FakeSource([mail("m1", "t1", "HireVue <no-reply@mail.hirevue-app.eu>", "You are invited to interview with Globex",
                                "Please schedule an interview slot using the link.")]))
    assert store.apps["APP-001"]["status"] == "Moved to Next Stage"
    assert store.emails["m1"]["summary_source"] == "pending"  # left for the AI step


def test_confirmation_naming_an_already_tracked_company_raises_no_review_item():
    store = FakeStore([app("APP-001", "Globex", platform="Indeed", date_applied="2026-11-22")])
    run(store, FakeSource([mail("m1", "zzz", "Indeed <indeedapply@indeed.com>", "Indeed Application: AI Engineer",
                                INDEED_SENT)]))
    assert store.review == [] and store.emails["m1"]["app_code"] == "APP-001" and len(store.apps) == 1


@pytest.mark.parametrize("platform,sender,subject,body", [
    ("LinkedIn", "LinkedIn <jobs-noreply@linkedin.com>", "Sam, your application was sent to Globex", "Your application was sent to Globex. AI Engineer, Dubai."),
    ("Indeed", "Indeed <indeedapply@indeed.com>", "Indeed Application: AI Engineer", "Your application has been submitted to Globex."),
])
def test_confirmation_two_weeks_after_applying_is_a_possible_duplicate(platform, sender, subject, body):
    """The same job, but too late to be the confirmation of APP-001: asked, neither linked nor added."""
    before = app("APP-001", "Globex", platform=platform, date_applied="2026-11-10")
    store = FakeStore([before])
    run(store, FakeSource([mail("m1", "zzz", sender, subject, body)]))
    assert store.apps == {"APP-001": before} and store.emails["m1"]["app_code"] is None
    (item,) = store.review
    assert item["type"] == "new_application" and item["payload"]["group"] == "duplicate" and "APP-001" in repr(item)


def test_unsure_platform_mail_with_no_match_waits_for_ai_instead_of_flooding_review():
    store = FakeStore([app("APP-001", "Globex")])
    run(store, FakeSource([mail("m1", "zzz", "LinkedIn <messages-noreply@linkedin.com>", "New message", "Hi, are you open to a chat?")]))
    assert store.review == [] and store.emails["m1"]["summary_source"] == "pending"
