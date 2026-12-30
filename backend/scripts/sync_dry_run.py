"""Preview what a sync WOULD do, without writing anything.

Reads the owner's applications and sync state from Supabase and his mail from Gmail (read-only), runs the real
pipeline, and records the writes it would make instead of making them. The Supabase client it holds can only select, and the AI is
never called.

    cd backend && python -m scripts.sync_dry_run [--replay] [--assume-cleaned] [--mail-dir FOLDER [--include-holdout]]

--replay          ignore the emails already stored and the last-sync cursor: replay the whole mailbox from the
                  first-run start date, as a fresh database would see it (shows what the CURRENT rules would do), and
                  print the repair preview: what the mail says is wrong in the tracker (scripts/repair_preview.py).
--mail-dir        read the mail from an export (scripts/export_mail.py) instead of Gmail: no Gmail call at all.
--include-holdout also read the export's holdout folder. It is kept for the final test.
--assume-cleaned  pretend the 19 wrongly appended thread IDs (scripts/cleanup_bad_thread_links.py) are already
                  removed, so a replay is not distorted by them. (No effect once the cleanup has been applied.)
"""
import sys
from collections import Counter

from app import emails_repo, gmail, people, sync, zone
from app.config import get_settings
from app.db import owner_db
from app.folder_source import FolderSource
from app.followups import follow_ups
from app.matcher import split_from
from scripts import repair_preview
from scripts.cleanup_bad_thread_links import BAD_LINKS


class ReadOnly:
    """The Supabase client with writing taken away: a table can be selected from and nothing else."""

    def __init__(self, client):
        self._client = client

    @property
    def user_id(self):  # whose data this is, when the client is one person's
        return getattr(self._client, "user_id", None)

    def table(self, name):
        return _ReadOnlyTable(self._client.table(name))


class _ReadOnlyTable:
    def __init__(self, table):
        self._table = table

    def select(self, *args, **kwargs):
        return self._table.select(*args, **kwargs)


class Recording:
    """A mail source that remembers what was opened, so that the repair preview reads it without fetching it again."""

    def __init__(self, source):
        self.source, self.opened = source, {}

    def __getattr__(self, name):
        return getattr(self.source, name)

    def fetch_full(self, ids):
        out = self.source.fetch_full(ids)
        self.opened.update(out)
        return out


class Replayed:
    """The mail an earlier pass opened, served again: no call to Gmail or the export."""

    def __init__(self, opened: dict):
        self.opened = opened

    def profile_history_id(self):
        return None

    def list_refs(self, query):  # newest first, like Gmail
        newest = sorted(self.opened.values(), key=lambda it: it[0].received_at, reverse=True)
        return [gmail.MailRef(meta.id, meta.thread_id) for meta, _ in newest]

    def metadata(self, ids):
        return {i: self.opened[i][0] for i in ids if i in self.opened}

    def fetch_full(self, ids):
        return {i: self.opened[i] for i in ids if i in self.opened}


def _own_address(opened: dict) -> str | None:
    return next((split_from(meta.from_header)[1] for meta, _ in opened.values() if meta.is_sent), None)


class DryRunStore(sync.SupabaseStore):
    def __init__(self, client, *, replay: bool, assume_cleaned: bool):
        super().__init__(ReadOnly(client))  # a write that is not overridden below cannot reach the database
        self.replay, self.assume_cleaned = replay, assume_cleaned
        self.corrected: dict[str, dict] = {}  # {app_code: {column: value}} the repair preview applies to its copy
        self._forget()

    def _forget(self) -> None:
        """Nothing planned yet."""
        self.would_update: list[tuple[str, dict, list[str], dict]] = []  # (code, changes, appended threads, before)
        self.would_email: list[dict] = []
        self.would_email_updates: list[tuple[str, dict]] = []
        self.would_review: list[tuple[str, str | None, dict]] = []
        self.planned_items: list[dict] = []  # the same, as open items the run can find and close again
        self.would_close: list[tuple[int, str]] = []  # (item id, status); planned items have negative ids
        self.would_insert: list[dict] = []  # applications, under made-up codes NEW-1, NEW-2, ...
        self.apps: list[dict] = []
        self.orig_apps: dict[str, dict] = {}
        self._tick = 0

    def replay_corrected(self, opened: dict, corrected: dict[str, dict]) -> list[dict]:
        """The replay once more, on the applications as they will be once corrected, from the mail already opened.
        Returns the run's warnings."""
        self.corrected = corrected
        self._forget()
        return [e for e in sync.run_sync(self, Replayed(opened), own_address=_own_address(opened))
                if e["type"] in ("warning", "error")]

    def schema_ready(self):  # a preview does not need the column
        return True

    def get_state(self, key):
        if self.replay and key == sync.KEY_LAST_SYNC:
            return None
        return super().get_state(key)

    def set_state(self, key, value):  # never persisted
        pass

    def existing_email_ids(self, ids):
        return set() if self.replay else super().existing_email_ids(ids)

    def app_emails(self, app_code, thread_ids):
        stored = []
        if not self.replay:
            try:
                stored = super().app_emails(app_code, thread_ids)
            except Exception:  # column not there yet: the preview only needs the in-memory rows
                stored = []
        mine = [e for e in self.would_email if e["app_code"] == app_code or e["gmail_thread_id"] in thread_ids]
        return [*stored, *mine]

    def insert_email(self, row):
        self.would_email.append(row)
        return True

    def update_email(self, message_id, fields):  # NEVER write in a preview (the real store would)
        self.would_email_updates.append((message_id, fields))
        for row in self.would_email:
            if row["gmail_message_id"] == message_id:
                row.update(fields)

    def pending_emails(self, limit):
        return [] if self.replay else super().pending_emails(limit)

    def count_pending(self):
        planned = sum(1 for e in self.would_email if e.get("summary_source") == "pending")
        return planned if self.replay else planned + super().count_pending()

    def items_about(self, message_id):
        stored = [] if self.replay else super().items_about(message_id)
        changed = {i["id"] for i in self.planned_items}
        return [*(i for i in stored if i["id"] not in changed),
                *(i for i in self.planned_items if message_id in emails_repo.item_message_ids(i))]

    def open_review_items(self):
        stored = [] if self.replay else super().open_review_items()
        changed = {i["id"] for i in self.planned_items}
        return self._still_open([*(i for i in stored if i["id"] not in changed), *self.planned_items])

    def update_review_item(self, item_id, fields):  # NEVER write in a preview
        if any(i == item_id for i, _ in self.would_close):
            return False
        item = next((i for i in self.planned_items if i["id"] == item_id), None)
        if item is None:  # a stored item: what it would become is remembered, the row is not touched
            item = next(i for i in super().open_review_items() if i["id"] == item_id)
            self.planned_items.append(item)
        item.update(fields)
        return True

    def thread_apps(self, thread_id):
        stored = [] if self.replay else super().thread_apps(thread_id)
        mine = [e["app_code"] for e in self.would_email if e["gmail_thread_id"] == thread_id and e["app_code"]]
        return sorted({*stored, *mine})

    def status_actor(self, app_code):
        return "app" if app_code.startswith("NEW-") else super().status_actor(app_code)

    def stored_links(self):
        """Which stored e-mail is linked to which application, for the repair preview."""
        return emails_repo.linked_emails(self.c)

    def create_review_item(self, type_, *, app_code, gmail_message_id, payload, reason):
        self.would_review.append((type_, app_code, payload))
        self.planned_items.append({"id": -len(self.would_review), "type": type_, "app_code": app_code,
                                   "gmail_message_id": gmail_message_id, "payload": payload, "reason": reason, "status": "open"})
        return True

    def insert_app(self, data):
        self._tick += 1
        row = {"status": "Waiting for Reply", "gmail_thread_ids": [], "contact": None, "follow_up_count": 0,
               "last_follow_up_date": None, "status_locked": False, **data,
               "app_code": f"NEW-{len(self.would_insert) + 1}", "updated_by": "app", "updated_at": f"dry-{self._tick}"}
        self.would_insert.append(row)
        self.apps = [*self.apps, row]
        self.orig_apps[row["app_code"]] = dict(row)
        return row

    def _still_open(self, items: list[dict]) -> list[dict]:
        closed = {i for i, _ in self.would_close}
        return [i for i in items if i["id"] not in closed]

    def open_new_applications(self):
        stored = [] if self.replay else super().open_new_applications()
        changed = {i["id"] for i in self.planned_items}
        return self._still_open([*(i for i in stored if i["id"] not in changed),
                                 *(i for i in self.planned_items if i["type"] == "new_application")])

    def close_review_item(self, item_id, status):
        if any(i == item_id for i, _ in self.would_close):
            return False
        self.would_close.append((item_id, status))
        return True

    def close_answer_items(self, thread_id, before_iso):
        stored = [] if self.replay else emails_repo.open_answer_items(self.c, thread_id, before_iso)
        mails = {e["gmail_message_id"]: e for e in self.would_email}
        planned = [i for i in self.planned_items if emails_repo.answered_by(i, mails, thread_id, before_iso)]
        found = {i["id"]: i for i in [*stored, *planned]}
        return sum(self.close_review_item(i["id"], "approved") for i in self._still_open(list(found.values())))

    def all_pending(self):
        stored = [] if self.replay else super().all_pending()
        changed = {message_id: fields for message_id, fields in self.would_email_updates}
        stored = [r for r in stored if changed.get(r["gmail_message_id"], {}).get("summary_source", "pending") == "pending"]
        return [*stored, *(e for e in self.would_email if e.get("summary_source") == "pending" and e.get("direction") != "out")]

    def is_pending(self, message_id):
        planned = next((e for e in self.would_email if e["gmail_message_id"] == message_id), None)
        if planned:
            return planned.get("summary_source") == "pending"
        return not self.replay and super().is_pending(message_id)

    def close_read_item(self, item):  # NEVER write in a preview
        self.close_review_item(item["id"], "dismissed")

    def unfinished_emails(self, limit):
        return [] if self.replay else super().unfinished_emails(limit)

    def fetch_apps(self):
        apps = super().fetch_apps()
        if self.assume_cleaned:
            for a in apps:
                bad = set(BAD_LINKS.get(a["app_code"], []))
                a["gmail_thread_ids"] = [t for t in a["gmail_thread_ids"] if t not in bad]
        apps = [{**a, **self.corrected.get(a["app_code"], {})} for a in apps]
        self.apps = apps
        self.orig_apps = {a["app_code"]: dict(a) for a in apps}
        return apps

    def update_app(self, app_code, changes, expected_updated_at):
        cur = next(a for a in self.apps if a["app_code"] == app_code)
        appended = [t for t in changes.get("gmail_thread_ids", []) if t not in cur["gmail_thread_ids"]]
        self.would_update.append((app_code, changes, appended, dict(cur)))
        self._tick += 1
        row = {**cur, **changes, "updated_by": "app", "updated_at": f"dry-{self._tick}"}  # later mail sees earlier writes
        self.apps = [row if a["app_code"] == app_code else a for a in self.apps]
        return row


def _option(name: str) -> str | None:
    if name not in sys.argv:
        return None
    at = sys.argv.index(name)
    if at + 1 >= len(sys.argv) or sys.argv[at + 1].startswith("--"):
        raise SystemExit(f"{name} needs a value")
    return sys.argv[at + 1]


def _source(client, settings) -> tuple[object, str]:
    """(the mail source, the address the mail belongs to)."""
    folder = _option("--mail-dir")
    if folder:
        source = FolderSource(folder, include_holdout="--include-holdout" in sys.argv)
        return source, source.own_address
    if "--include-holdout" in sys.argv:
        raise SystemExit("--include-holdout only means something with --mail-dir")
    service = gmail.gmail_service(gmail.get_credentials(client, settings))
    return gmail.GmailSource(service), service.users().getProfile(userId="me").execute().get("emailAddress")


def main() -> int:
    sys.stdout.reconfigure(errors="replace")  # a console that cannot print a name prints "?" rather than stopping
    replay = "--replay" in sys.argv
    s = get_settings()
    client = ReadOnly(owner_db())
    zone.use(people.owner().time_zone)  # the replay's dates are the owner's
    source, own = _source(client, s)
    source = Recording(source)
    store = DryRunStore(client, replay=replay, assume_cleaned="--assume-cleaned" in sys.argv)
    summary = None
    for ev in sync.run_sync(store, source, own_address=own):
        if ev["type"] in ("start", "listed", "warning", "error"):
            print(ev)
        if ev["type"] == "done":
            summary = ev["summary"]
    rows = store.would_email
    incoming = [e for e in rows if e.get("direction") == "in"]
    out = [e for e in rows if e.get("direction") == "out"]
    print("\nSUMMARY", summary)
    print("incoming:", len(incoming), dict(Counter(e["classification"] for e in incoming)))
    print("incoming linked to an application:", sum(1 for e in incoming if e["app_code"]), "| Irrelevant linked:",
          sum(1 for e in incoming if e["app_code"] and e["classification"] == "Irrelevant"))
    print("sent mail planned this run:", len(out), "(the one-time backfill is", "needed" if store.get_state(sync.KEY_SENT_BACKFILL) is None else "already done", ")")
    print("sent:", len(out), "| matched to an application:", sum(1 for e in out if e["app_code"]),
          "| summary_source:", dict(Counter(e["summary_source"] for e in out)), "| classification set:",
          sum(1 for e in out if e["classification"]))
    print("review items:", dict(Counter(t for t, _, _ in store.would_review)))
    print("pending backlog rows that would be closed as junk without AI:", len(store.would_email_updates))

    # ---- 7. follow-up values that would change, existing vs new -------------------------------------------------
    first_before: dict[str, dict] = {}
    last_after: dict[str, dict] = {}
    for code, ch, _, before in store.would_update:
        if "follow_up_count" in ch or "last_follow_up_date" in ch:
            first_before.setdefault(code, before)
            last_after[code] = ch
    final = {a["app_code"]: a for a in store.apps}
    print(f"\nFOLLOW-UP VALUES THAT WOULD CHANGE: {len(first_before)} applications")
    for code in sorted(first_before):
        b, a = store.orig_apps[code], final[code]
        print(f"  {code}  {b['company'][:34]:34}  count {b['follow_up_count']} -> {a['follow_up_count']}"
              f"   last {b['last_follow_up_date']} -> {a['last_follow_up_date']}")

    # How the sent mail compares with what is already recorded, for EVERY application with either.
    cmp = Counter()
    lower, only_stored = [], []
    for code, a in store.orig_apps.items():
        found = follow_ups(a, store.app_emails(code, a["gmail_thread_ids"]))  # stored + planned
        n, stored = len(found), int(a.get("follow_up_count") or 0)
        if n == 0 and stored == 0:
            continue
        key = "equal" if n == stored else "higher (would update)" if n > stored else "lower (left as is)"
        if n == 0:
            key = "kept (nothing in the original thread)"
        cmp[key] += 1
        if key.startswith("lower"):
            lower.append((code, a["company"], stored, n))
        if key.startswith("kept"):
            only_stored.append((code, a["company"], stored))
    print("\nDERIVED FROM SENT MAIL vs RECORDED follow_up_count:", dict(cmp))
    for code, co, stored, n in lower:
        print(f"  lower   {code}  {co[:34]:34}  recorded {stored}, sent mail shows {n}  (left as is)")
    for code, co, stored in only_stored:
        print(f"  no mail {code}  {co[:34]:34}  recorded {stored}, original thread shows 0 (left as is)")

    # ---- 3. new-application drafts from sent mail ----------------------------------------------------------------
    drafts = [(p, e) for t, _, p in store.would_review if t == "new_application" and p.get("direction") == "out"
              for e in [None]]
    print(f"\nNEW-APPLICATION DRAFTS FROM SENT MAIL: {len(drafts)}")
    for p, _ in drafts:
        d = p["draft"]
        print(f"  {d['date_applied']}  company={d['company']!r}  role={d['role']!r}  to={d['contact']}  attachments={d['attachments']}")
        print(f"      subject: {d['subject'][:80]}")
    amb = [p for t, _, p in store.would_review if t == "unmatched_email" and p.get("direction") == "out"]
    print(f"\nSENT MAIL THAT FITS SEVERAL APPLICATIONS (follow-up not counted): {len(amb)}")
    for p in amb:
        print(f"  {p['received_at'][:10]}  candidates={p['candidates']}  subject: {p['subject'][:60]}")
    print("\nPLANNED THREAD-ID APPENDS:", sum(len(ts) for _, _, ts, _ in store.would_update))
    print("PLANNED STATUS CHANGES:", sum(1 for _, ch, _, _ in store.would_update if "status" in ch))
    print("APPLICATIONS THAT WOULD BE ADDED:", len(store.would_insert))
    if replay:
        repair_preview.report(store, store.stored_links(), source.opened)
    return 0


if __name__ == "__main__":
    sys.exit(main())
