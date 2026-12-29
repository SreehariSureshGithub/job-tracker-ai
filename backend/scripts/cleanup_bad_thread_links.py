"""One-off cleanup of the wrong links made by the FIRST real sync (before the Irrelevant/noise fixes).

That sync appended 19 thread IDs to applications because job-alert / marketing / different-role emails were
company-matched. This script removes exactly those 19 IDs and nulls `emails.app_code` on the emails in those threads.
Nothing else is touched.

    python -m scripts.cleanup_bad_thread_links            # PLAN only: prints what would change, writes nothing
    python -m scripts.cleanup_bad_thread_links --apply    # performs it (updated_by='app' via applications_repo)

Safety checks (any failure aborts before writing anything):
- every ID to remove is currently on that application;
- removing them leaves EXACTLY the list the application had before the sync wrote to it (read back from the
  trigger-maintained activity_log: the `from` value of the first 'app' change to gmail_thread_ids).
"""
import sys
from typing import Any

from app import applications_repo
from app.db import owner_db

# app_code -> thread IDs the first sync wrongly appended (from activity_log rows 174-192).
BAD_LINKS: dict[str, list[str]] = {
    "APP-049": ["1a1ee0139b831a22", "1a21215a627c1e02"],
    "APP-055": ["1a1de04761fbcd68"],
    "APP-056": ["1a1c9179febc5e4a", "1a1ce3dfc79d6858"],
    "APP-074": ["1a1d3d23929f5313"],
    "APP-110": ["1a1cc1a1cb32ca04", "1a1d1dceefbe713c", "1a1d62e853546592", "1a1db71f4c9d29a0", "1a1eb2aece8bc536"],
    "APP-116": ["1a1e3454660b3276", "1a1efdfb0f0d6a4a", "1a1f514f20e02dda", "1a2119e8268eb75b"],
    "APP-122": ["1a1fc9734616ab89"],
    "APP-156": ["1a1f7a609db337ef"],
    "APP-162": ["1a201bd922938a35"],
    "APP-165": ["1a20c7823d255ebb"],
}
EXPECTED_TOTAL = 19
# Before the first real sync (the last human/Claude edit was at 13:12; the sync's first write was 17:31).
SYNC_STARTED_AFTER = "2026-11-25T13:13:00+00:00"


class Abort(Exception):
    pass


def original_thread_ids(client, code: str) -> list[str]:
    """The application's thread list before the sync first changed it, per activity_log."""
    res = (
        client.table("activity_log")
        .select("id,changes")
        .eq("app_code", code)
        .eq("actor", "app")
        .eq("action", "updated")
        .gte("created_at", SYNC_STARTED_AFTER)
        .order("id")
        .execute()
    )
    for r in res.data:
        ch = (r["changes"] or {}).get("gmail_thread_ids")
        if ch is not None:
            return ch["from"]
    raise Abort(f"{code}: no activity_log entry for a gmail_thread_ids change by 'app' to compare against")


def plan(client) -> list[dict[str, Any]]:
    if sum(len(v) for v in BAD_LINKS.values()) != EXPECTED_TOTAL:
        raise Abort("BAD_LINKS does not contain exactly 19 thread IDs")
    steps = []
    for code, bad in BAD_LINKS.items():
        row = applications_repo.get_application(client, code)
        if row is None:
            raise Abort(f"{code} not found")
        current = list(row["gmail_thread_ids"])
        absent = [t for t in bad if t not in current]
        if absent:
            raise Abort(f"{code}: these IDs are not on the application any more: {absent}")
        new = [t for t in current if t not in bad]
        original = original_thread_ids(client, code)
        if new != original:
            raise Abort(f"{code}: result {new} != the pre-sync list {original}; refusing to guess")
        emails = (
            client.table("emails")
            .select("gmail_message_id,classification,gmail_thread_id")
            .in_("gmail_thread_id", bad)
            .eq("app_code", code)
            .execute()
            .data
        )
        steps.append({"code": code, "row": row, "bad": bad, "new": new, "emails": emails})
    return steps


def show(steps: list[dict[str, Any]]) -> None:
    n_ids = sum(len(s["bad"]) for s in steps)
    n_mail = sum(len(s["emails"]) for s in steps)
    print(f"Remove {n_ids} thread IDs from {len(steps)} applications; null app_code on {n_mail} emails.\n")
    for s in steps:
        print(f"{s['code']}  (updated_by now '{s['row']['updated_by']}', {len(s['row']['gmail_thread_ids'])} -> {len(s['new'])} threads)")
        for t in s["bad"]:
            mails = [e for e in s["emails"] if e["gmail_thread_id"] == t]
            kinds = ", ".join(sorted({e["classification"] for e in mails})) or "no stored email"
            print(f"    - {t}   ({len(mails)} email{'s' if len(mails) != 1 else ''}: {kinds})")


def apply(client, steps: list[dict[str, Any]]) -> None:
    for s in steps:
        code = s["code"]
        out = applications_repo.update_application(
            client, code, {"gmail_thread_ids": s["new"]}, expected_updated_at=s["row"]["updated_at"], actor="app"
        )
        if out is None:
            raise Abort(f"{code} changed while cleaning up (nothing further was written); re-run to re-plan")
        ids = [e["gmail_message_id"] for e in s["emails"]]
        if ids:
            client.table("emails").update({"app_code": None}).in_("gmail_message_id", ids).eq("app_code", code).execute()
        print(f"  done {code}: {len(s['bad'])} ids removed, {len(ids)} emails unlinked")


def main() -> int:
    client = owner_db()  # the codes in BAD_LINKS are the owner's: nobody else's row is read or changed
    try:
        steps = plan(client)
    except Abort as e:
        print(f"ABORTED, nothing written: {e}")
        return 1
    show(steps)
    if "--apply" not in sys.argv:
        print("\nPLAN ONLY. Nothing was written. Re-run with --apply to perform it.")
        return 0
    print("\nApplying...")
    try:
        apply(client, steps)
    except Abort as e:
        print(f"ABORTED: {e}")
        return 1
    print("\nFinished.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
