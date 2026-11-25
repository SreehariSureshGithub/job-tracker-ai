"""Preview what a sync WOULD do, without writing anything.

Reads applications and sync state from Supabase and mail from Gmail (read-only), runs the real pipeline, and
records the writes it would make instead of making them.

    cd backend && python -m scripts.sync_dry_run [--replay] [--assume-cleaned]

--replay          ignore the emails already stored and the last-sync cursor: replay the whole mailbox from the
                  first-run start date, as a fresh database would see it (shows what the CURRENT rules would do).
--assume-cleaned  pretend the 19 wrongly appended thread IDs (scripts/cleanup_bad_thread_links.py) are already
                  removed, so a replay is not distorted by them. (No effect once the cleanup has been applied.)
"""
import sys
from collections import Counter

from app import gmail, sync
from app.config import get_settings
from app.db import get_client
from app.followups import follow_ups, sent_date
from app.matcher import domain_of, split_from
from scripts.cleanup_bad_thread_links import BAD_LINKS


class DryRunStore(sync.SupabaseStore):
    def __init__(self, client, *, replay: bool, assume_cleaned: bool):
        super().__init__(client)
        self.replay, self.assume_cleaned = replay, assume_cleaned
        self.would_update: list[tuple[str, dict, list[str], dict]] = []  # (code, changes, appended threads, before)
        self.would_email: list[dict] = []
        self.would_email_updates: list[tuple[str, dict]] = []
        self.would_review: list[tuple[str, str | None, dict]] = []
        self.apps: list[dict] = []
        self.orig_apps: dict[str, dict] = {}
        self._tick = 0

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

    def create_review_item(self, type_, *, app_code, gmail_message_id, payload, reason):
        self.would_review.append((type_, app_code, payload))
        return True

    def fetch_apps(self):
        apps = super().fetch_apps()
        if self.assume_cleaned:
            for a in apps:
                bad = set(BAD_LINKS.get(a["app_code"], []))
                a["gmail_thread_ids"] = [t for t in a["gmail_thread_ids"] if t not in bad]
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


def main() -> int:
    replay = "--replay" in sys.argv
    s = get_settings()
    client = get_client()
    service = gmail.gmail_service(gmail.get_credentials(client, s))
    store = DryRunStore(client, replay=replay, assume_cleaned="--assume-cleaned" in sys.argv)
    own = service.users().getProfile(userId="me").execute().get("emailAddress")
    summary = None
    for ev in sync.run_sync(store, gmail.GmailSource(service), own_address=own):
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
