"""Export real mail to a private folder, so the sync can be replayed offline (app/folder_source.py). Read-only.

    cd backend && python -m scripts.export_mail --out <folder outside the repo> [--all]

Default scope: everything received and sent since 10 Nov 2026, plus older mail from job senders (app/mailers.py).
--all exports the whole mailbox. Gmail is only read; the database is only read (for the stored Gmail token).

Layout: <out>/dev, <out>/holdout (job mail, split by a hash of the message id), <out>/other (everything else), one
JSON file per message, plus index.csv, manifest.json and skipped.json (ids and reason of mail that is never written:
bank, payment, password-reset and account-security). One-time codes are masked before anything reaches the disk.
A second run fetches only what is in none of those. Only counts are printed.
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

from app.constants import DISPLAY_TZ
from app.gmail import GmailSource, RateLimited, ReconnectRequired, _header, _meta, get_credentials, gmail_service, message_body
from app.mail_text import clean_body, find_codes, html_to_text, redact_codes
from app.mailers import SHARED_MAILERS, is_shared_mailer
from app.matcher import GENERIC_MAIL_DOMAINS, addresses, domain_label, domain_of, split_from
from app.noise import is_noise
from app.outbound import looks_like_application

REPO = Path(__file__).resolve().parents[2]
SINCE = datetime(2026, 11, 10, tzinfo=ZoneInfo(DISPLAY_TZ))
SPLITS = ("dev", "holdout", "other")
HEADERS = ("From", "To", "Cc", "Subject", "Authentication-Results")
_CHUNK = 40  # written to disk before the next fetch, so an interrupted run loses little
_QUIET = "-in:chats -in:drafts -in:scheduled"


# ---- where it may write ------------------------------------------------------------------------------------------


def safe_out_folder(out: str) -> Path:
    """The export holds real mail, and the repository is public: refuse any folder inside it, however it is spelled
    (relative, "..", a symlink or junction, different case)."""
    path = Path(out).expanduser().resolve()
    repo = os.path.normcase(str(REPO))
    for p in (path, *path.parents):
        if os.path.normcase(str(p)) == repo or (p.exists() and os.path.samefile(p, REPO)):
            raise SystemExit("Refusing to export mail into the repository.")
    return path


def split_of(message_id: str) -> str:
    """About 70% dev, 30% holdout, the same on every machine and every run."""
    return "dev" if int(hashlib.sha256(message_id.encode()).hexdigest()[:8], 16) % 100 < 70 else "holdout"


# ---- what is never written ---------------------------------------------------------------------------------------

_JOB_BOARDS = ("linkedin.com", "indeed.com", "indeedemail.com", "bayt.com", "naukrigulf.com", "gulftalent.com",
               "glassdoor.com", "jobleads.com", "naukri.com")
_APPLICATION = re.compile(
    r"\b(your application|job application|applied|applying|interview\w*|candidate|candidacy|vacancy|position|"
    r"recruit\w*|resume|cv)\b",
    re.I,
)
_JOB_WORDS = re.compile(
    r"\b(appl(y|ied|ication|icant|ying)|candidate|candidacy|interview\w*|assessment|recruit\w*|talent|hiring|hire|"
    r"vacanc\w*|position|opening|jobs?|careers?|resume|résumé|cv|shortlist\w*|offer letter|your profile|screening|role|"
    r"opportunity|notice period|salary)\b",
    re.I,
)
_HIRING_SYSTEM = re.compile(
    r"\b(job application|your application|applicant|candidate|candidacy|careers?|recruit\w*|vacancy|interview|hiring|jobs?)\b",
    re.I,
)
_HIRING_LOCAL = re.compile(r"career|talent|recruit|hiring|^jobs?\b|^hr\b", re.I)
_PASSWORD = re.compile(
    r"\bpassword (reset|recovery)\b|\b(reset|recover|change) (your |my |the )?password\b|"
    r"\bpassword (was|has been) (changed|reset|updated)\b|\bforgot(ten)? (your )?password\b",
    re.I,
)
_CODE_MAIL = re.compile(
    r"\b(verification|security|one[- ]?time|confirmation|log[- ]?in|sign[- ]?in|access|authentication)[- ]+"
    r"(pass[- ]?)?(code|pin|password)\b|\botp\b|\bpass[- ]?code\b|\bis your\b.{0,40}\bcode\b|\byour code\b",
    re.I,
)
_SECURITY = re.compile(
    r"\bsecurity (alert|notice|notification)\b|\bnew (sign[- ]?in|log[- ]?in|device|login)\b|"
    r"\b(sign[- ]?in|log[- ]?in) (attempt|from a new|detected|alert|link)\b|\b(suspicious|unusual) (activity|sign[- ]?in|log[- ]?in)\b|"
    r"\b(verify|confirm) (your|this) (new )?(device|e-?mail( address)?|account|identity|sign[- ]?in)\b|"
    r"\b(two|2)[- ](step|factor)\b|\b2fa\b|\bmulti[- ]factor\b|\brecovery (e-?mail|phone)\b|"
    r"\baccount (was|has been|is) (locked|suspended|disabled|compromised|accessed)\b|\baccount recovery\b|"
    r"\bmagic link\b|\bverify your new device\b",
    re.I,
)
_BANKS = frozenset(
    "emiratesnbd adcb bankfab fab mashreq mashreqbank dib rakbank adib cbd hsbc citi citibank sc standardchartered "
    "barclays icicibank hdfcbank sbi axisbank kotak liv wio amex americanexpress".split()
)
_PAYERS = frozenset("paypal stripe paytm razorpay paddle wise revolut tabby tamara payby phonepe".split())
_BANK_TEXT = re.compile(
    r"\b(account statement|e-?statement|bank statement|credit card|debit card|card ending|card (transaction|statement)|"
    r"available (balance|limit)|(has been|was) (debited|credited)|transaction (alert|notification|of|was)|"
    r"(fund|money) transfer|beneficiary|IBAN|loan (statement|repayment|instal\w*))\b",
    re.I,
)
_PAYMENT = re.compile(
    r"\bpayment (receipt|confirmation|successful|received|failed|declined|due)\b|"
    r"\byour (payment|receipt|invoice|refund|subscription)\b|\breceipt (for|from)\b|\btax invoice\b|"
    r"\b(order|refund) (confirmation|receipt|issued|processed)\b|\byou (paid|sent a payment)\b|\bbilling statement\b",
    re.I,
)


def _is_board(domain: str) -> bool:
    return any(domain == b or domain.endswith("." + b) for b in _JOB_BOARDS)


def _hiring_system(from_header: str, head: str, body: str) -> bool:
    """An applicant tracking system, or an employer's own careers system. Job boards are not: their codes and
    security mails are about the user's account there."""
    _, addr = split_from(from_header)
    local, domain = addr.partition("@")[0], domain_of(addr)
    if _is_board(domain):
        return False
    if is_shared_mailer(domain):
        return True
    if domain in GENERIC_MAIL_DOMAINS:
        return False
    return bool(_HIRING_LOCAL.search(local) or "career" in domain or _HIRING_SYSTEM.search(f"{head}\n{body[:1500]}"))


def skip_reason(from_header: str, subject: str, snippet: str, body: str, *, to_header: str = "", sent: bool = False) -> str | None:
    """"password_reset" | "bank" | "payment" | "account_security", or None to keep the mail. `body` is cleaned text,
    used only to tell a hiring system's one-time code (job mail) from an account's."""
    head = f"{subject}\n{snippet}"
    if _PASSWORD.search(subject) or (_PASSWORD.search(snippet) and not _APPLICATION.search(subject)):
        return "password_reset"
    others = addresses(to_header) if sent else [split_from(from_header)[1]]
    domains = [domain_of(a) for a in others]
    platform = any(is_shared_mailer(d) for d in domains)
    labels = {domain_label(d) for d in domains if d}
    application = bool(_APPLICATION.search(head))
    bank_text = bool(_BANK_TEXT.search(head))
    if not platform:
        is_bank = any(label in _BANKS or "bank" in label for label in labels)
        if (is_bank and (bank_text or not application)) or (bank_text and not application):
            return "bank"
    if (labels & _PAYERS and not application) or (_PAYMENT.search(subject) and not _APPLICATION.search(subject)):
        return "payment"
    if sent:
        return None
    code_mail = bool(_CODE_MAIL.search(head))
    if (code_mail or _SECURITY.search(head)) and not _hiring_system(from_header, head, body):
        return "account_security"
    return None


# ---- job mail or not ---------------------------------------------------------------------------------------------

# about one of the owner's own applications, whoever sends it
_OWN_APPLICATION = re.compile(
    r"\b(your (job )?application|you(r|'ve| have)? applied|applied to|application (was |has been )?(sent|submitted|received|viewed)|"
    r"application (summary|update)|status of your job applications|indeed application|thank(s| you) for (applying|your (application|interest))|"
    r"interview(ing)?|candidacy)\b",
    re.I,
)
_PERSON_MESSAGE = re.compile(r"\bnew message from\b|\bmessaged you\b|\bsent you a (new )?message\b|\breplied to your\b", re.I)
# recommendations, social notifications and marketing: they say "job" a lot and are about nobody's application
_ALERT_SUBJECT = re.compile(
    r"\bjob (alerts?|matches|picks|recommendations?)\b|\btoday.s job\b|\bdaily job\b|\bmore jobs like\b|\bgreat fit\b|"
    r"\bmay be a fit\b|\byou may know\b|\bprofile views?\b|\bviewed your profile\b|\bappeared in \d+ search|\btop employers\b|"
    r"\b(is|are) hiring\b|\bhiring@|\bhired roles\b|\bactively recruiting\b|\bjobs for you\b|\brecommended\b|\bnew jobs?\b",
    re.I,
)
_ALERT_LOCAL = re.compile(
    r"^(job-?alerts?|jobs-listings|newsletters?|editors|updates-noreply|notifications-noreply|messages-noreply|invitations|"
    r"recommendedjobs|topemployers|webmaster|digest|marketing|promo|news|billing|security|groups|learning)"
)
_BOARD_APPLICATION_LOCAL = re.compile(r"^(jobs-noreply|indeedapply|inmail-hit-reply|hit-reply|messaging-digest-noreply)\b")


def is_job_mail(from_header: str, subject: str, snippet: str) -> bool:
    """Received mail. Sender list plus job words in subject / snippet; in doubt, job. Alerts and notifications are
    "other" unless their subject is about the owner's own application."""
    head = f"{subject}\n{snippet}"
    if _PERSON_MESSAGE.search(subject):
        return True
    _, addr = split_from(from_header)
    local, domain = addr.partition("@")[0], domain_of(addr)
    if _ALERT_LOCAL.match(local) or _ALERT_SUBJECT.search(subject) or is_noise(from_header, subject):
        return bool(_OWN_APPLICATION.search(subject))
    if _is_board(domain):  # a site's footer and preview text talk about applications whatever the mail is
        return bool(domain.endswith("indeedemail.com") or _BOARD_APPLICATION_LOCAL.match(local) or _OWN_APPLICATION.search(subject))
    if is_shared_mailer(domain) or _OWN_APPLICATION.search(head):
        return True
    return bool(_JOB_WORDS.search(head) or (domain not in GENERIC_MAIL_DOMAINS and _HIRING_LOCAL.search(local)))


def is_job_sent(to_header: str, subject: str, snippet: str, body: str, attachments: list[str]) -> bool:
    recipients = addresses(to_header)
    return bool(
        looks_like_application(subject, body, attachments)
        or _JOB_WORDS.search(f"{subject}\n{snippet}")
        or any(is_shared_mailer(domain_of(a)) or _HIRING_LOCAL.search(a.partition("@")[0]) for a in recipients)
    )


# ---- one message -------------------------------------------------------------------------------------------------


def mask_record(rec: dict) -> dict:
    """The record with every one-time code gone, wherever it was found: a code announced in the subject is also
    removed from the body, and the other way round."""
    subject, snippet, text, html = rec["headers"]["Subject"], rec["snippet"], rec["text"] or "", rec["html"] or ""
    bare = re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", html)
    views = [html_to_text(html), re.sub(r"<[^>]+>", " ", bare)]
    codes = set().union(*(find_codes(v) for v in (subject, snippet, text, *views)))
    codes |= set().union(*(find_codes(f"{subject}\n{v}") for v in (snippet, text, *views)))
    if not codes:
        return rec
    out = {**rec, "headers": {**rec["headers"], "Subject": redact_codes(subject, codes)},
           "snippet": redact_codes(snippet, codes)}
    if rec["text"] is not None:
        out["text"] = redact_codes(rec["text"], codes)
    if rec["html"] is not None:
        out["html"] = redact_codes(rec["html"], codes)
        shown = html_to_text(out["html"])
        # a code split over several elements (one digit per cell, say) survives in the markup: keep the text only
        if any(re.search(r"(?<!\w)" + r"\s*".join(map(re.escape, re.sub(r"[\s-]", "", c))) + r"(?!\w)", shown) for c in codes):
            out["html"] = f"<pre>{escape(redact_codes(shown, codes))}</pre>"
    return out


def has_job_evidence(rec: dict) -> bool:
    """Is this message job mail on its own (its thread aside)? Decided from the stored record, so every run applies
    the current rules to mail exported earlier."""
    h, subject, snippet = rec["headers"], rec["headers"]["Subject"], rec["snippet"]
    if "SENT" in rec["labels"]:
        to = ", ".join(v for v in (h["To"], h["Cc"]) if v)
        return is_job_sent(to, subject, snippet, clean_body(rec["text"], rec["html"]), rec["attachments"])
    head = f"{subject}\n{snippet}"
    # a one-time code or account check that was not skipped is a hiring system's: job mail whatever its wording
    return is_job_mail(h["From"], subject, snippet) or bool(_CODE_MAIL.search(head) or _SECURITY.search(head))


def record_from(msg: dict) -> tuple[str | None, dict | None]:
    """(skip reason, None) or (None, the masked record to write) for one full-format Gmail message."""
    meta, body = _meta(msg), message_body(msg)
    reason = skip_reason(meta.from_header, meta.subject, meta.snippet, clean_body(body.text, body.html),
                         to_header=meta.to_header, sent=meta.is_sent)
    if reason:
        return reason, None
    rec = mask_record({
        "id": meta.id,
        "thread_id": meta.thread_id,
        "date": meta.received_at.isoformat(),
        "labels": meta.labels,
        "headers": {name: _header(msg, name) for name in HEADERS},
        "snippet": meta.snippet,
        "text": body.text,
        "html": body.html,
        "attachments": body.attachments,
    })
    return None, {**rec, "job": has_job_evidence(rec)}


# ---- the folder --------------------------------------------------------------------------------------------------


def write_atomic(path: Path, text: str) -> None:
    """Never a half-written file: an interrupted run leaves the old one or none."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="")
    os.replace(tmp, path)


def _save(out: Path, rec: dict) -> str:
    split = split_of(rec["id"]) if rec["job"] else "other"
    write_atomic(out / split / f"{rec['id']}.json", json.dumps(rec, ensure_ascii=False, indent=1))
    return split


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _files(out: Path, split: str) -> list[Path]:
    return sorted((out / split).glob("*.json"))


def queries(everything: bool) -> list[str]:
    if everything:
        return [_QUIET]
    # Gmail's from: needs a domain; the substring entries of the list are spelled out as the domains they send from
    full = {"teamtailor": ("teamtailor.com", "teamtailor-mail.com"), "myworkday": ("myworkday.com",),
            "oraclecloud": ("oraclecloud.com",), "taleo": ("taleo.net",), "smartrecruiters": ("smartrecruiters.com",),
            "recruitee": ("recruitee.com",)}
    senders = [d for entry in SHARED_MAILERS for d in full.get(entry, (entry,))]
    since = int(SINCE.timestamp())
    return [f"after:{since} {_QUIET}", f"before:{since} from:({' OR '.join(senders)}) {_QUIET}"]


def sort_folder(out: Path) -> int:
    """Put every message where it belongs: job mail is what shows it itself, plus everything on the same thread (the
    reply to a sent application says nothing about jobs). Returns how many files moved."""
    found = []  # (path, thread id, own evidence)
    for split in SPLITS:
        for path in _files(out, split):
            rec = _read(path)
            found.append((path, rec["thread_id"], has_job_evidence(rec)))
    job_threads = {thread for _, thread, own in found if own}
    moved = 0
    for path, thread, _ in found:
        job = thread in job_threads
        target = out / (split_of(path.stem) if job else "other") / path.name
        if path == target or not path.exists():
            continue
        _save(out, {**_read(path), "job": job})  # written first: a crash here leaves a copy, never a hole
        path.unlink()
        moved += 1
    return moved


INDEX_COLUMNS = ("id", "thread_id", "date", "split", "direction", "sender", "subject", "job", "has_text", "has_html")


def write_index(out: Path) -> list[dict]:
    rows = []
    for split in SPLITS:
        for path in _files(out, split):
            r = _read(path)
            rows.append({
                "id": r["id"],
                "thread_id": r["thread_id"],
                "date": r["date"],
                "split": split,
                "direction": "out" if "SENT" in r["labels"] else "in",
                "sender": split_from(r["headers"]["From"])[1],
                "subject": "" if split == "holdout" else r["headers"]["Subject"],  # holdout content stays unseen
                "job": int(r["job"]),
                "has_text": int(bool((r["text"] or "").strip())),
                "has_html": int(bool((r["html"] or "").strip())),
            })
    rows.sort(key=lambda r: (r["date"], r["id"]))
    tmp = out / "index.csv.tmp"
    with tmp.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=INDEX_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, out / "index.csv")
    return rows


def export(source, out: Path, *, own_address: str, everything: bool = False, log=print) -> dict:
    """Fetch what the folder does not have yet. Returns counts only."""
    for split in SPLITS:
        (out / split).mkdir(parents=True, exist_ok=True)
    skipped_path = out / "skipped.json"
    skipped: dict[str, str] = _read(skipped_path) if skipped_path.exists() else {}
    have = {p.stem for s in SPLITS for p in _files(out, s)} | set(skipped)
    listed = list(dict.fromkeys(r.id for q in queries(everything) for r in source.list_refs(q)))
    todo = [i for i in listed if i not in have]
    log(f"listed {len(listed)}, already exported or skipped {len(listed) - len(todo)}, to fetch {len(todo)}")

    write_atomic(out / "manifest.json", json.dumps({
        "owner_address": own_address, "since": SINCE.isoformat(), "scope": "all" if everything else "default",
        "exported_at": datetime.now(timezone.utc).isoformat(),
    }, indent=1))

    counts: Counter = Counter()
    partial = False
    for k in range(0, len(todo), _CHUNK):
        chunk = todo[k : k + _CHUNK]
        try:
            raw = source.fetch_raw(chunk)
        except RateLimited as e:
            partial = True
            log(f"{e}. Stopping here; run again to continue.")
            break
        for mid in chunk:
            if mid not in raw:
                counts["gone"] += 1  # deleted between listing and fetching
                continue
            try:
                reason, rec = record_from(raw[mid])
                if reason:
                    skipped[mid] = reason
                else:
                    _save(out, rec)
                    counts["written"] += 1
            except Exception as e:  # one odd message must not stop the export; it is retried on the next run
                counts["errors"] += 1
                log(f"error on one message: {type(e).__name__}")
        write_atomic(skipped_path, json.dumps(skipped, indent=1, sort_keys=True))
        if (k // _CHUNK) % 10 == 9:
            log(f"  ... {k + len(chunk)} of {len(todo)}")

    counts["moved"] = sort_folder(out)
    rows = write_index(out)
    return {
        "listed": len(listed), "fetched": len(todo), "partial": partial, **counts,
        "splits": dict(Counter(r["split"] for r in rows)),
        "skipped": dict(Counter(skipped.values())),
        "rows": rows,
    }


# ---- what may be printed -----------------------------------------------------------------------------------------

_GENERIC_LOCAL = re.compile(
    r"^([a-z]+[-_.])*(no[-_]?reply|do[-_]?not[-_]?reply)$|^([a-z]+-)?hit-reply$|"
    r"^(jobs?|job-?alerts?|alerts?|info|careers?|applications?|notifications?|indeedapply|invitations|news|support|hello|"
    r"team|mailer|updates?|jobmessenger)$"
)


def sender_key(address: str) -> str:
    """A platform address is printed when its local part is a generic mailbox name (a tenant name is an employer);
    everything else only as a domain."""
    local, _, domain = address.partition("@")
    if not is_shared_mailer(domain):
        return domain or "(none)"
    short = ".".join(domain.split(".")[-2:])
    return f"{local if _GENERIC_LOCAL.match(local) else '*'}@{short}"


def sender_table(rows: list[dict]) -> list[tuple[str, int, int]]:
    """(sender, job messages, of which since 10 Nov) for job mail; sent mail is one line."""
    total, recent = Counter(), Counter()
    for r in rows:
        if r["split"] == "other":
            continue
        key = "(sent by you)" if r["direction"] == "out" else sender_key(r["sender"])
        total[key] += 1
        recent[key] += datetime.fromisoformat(r["date"]) >= SINCE
    return [(k, n, recent[k]) for k, n in total.most_common()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export mail to a private folder (read-only).")
    ap.add_argument("--out", required=True, help="folder outside the repository")
    ap.add_argument("--all", action="store_true", help="the whole mailbox")
    args = ap.parse_args(argv)
    out = safe_out_folder(args.out)  # before anything is read from Gmail

    from app.config import get_settings
    from app.db import get_client

    try:
        service = gmail_service(get_credentials(get_client(), get_settings()))
        own = service.users().getProfile(userId="me").execute().get("emailAddress", "")
        result = export(GmailSource(service), out, own_address=own, everything=args.all)
    except ReconnectRequired as e:
        print(f"Gmail access failed: {e}")
        return 2
    rows = result.pop("rows")
    print("\nCOUNTS", json.dumps(result))
    print("\nJOB MAIL BY SENDER (total, since 10 Nov)")
    for key, n, recent in sender_table(rows):
        print(f"  {n:5} {recent:5}  {key}")
    return 1 if result["partial"] or result.get("errors") else 0


if __name__ == "__main__":
    sys.exit(main())
