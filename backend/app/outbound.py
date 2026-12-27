"""Sent mail: its own path, separate from incoming replies (see sync.process_email).

What sent mail does:
- It is stored in `emails` with direction 'out' so the timeline shows it.
- A sent mail that is a FOLLOW-UP (sent in the original application's thread, after the application, before anyone
  else has replied there) raises the application's follow_up_count / last_follow_up_date, idempotently
  (see followups.py). Where else the mail was addressed is irrelevant to counting; it only helps link the mail to
  an application so the timeline can show it.
- A sent application e-mail that matches no application becomes a `new_application` review draft. The CV /
  application-wording check (looks_like_application) is used ONLY for this.

What it never does: count as a reply, change `status`, change `latest_reply_summary`, or reach the AI. Its
`summary_source` is 'rules', never 'pending', so the AI step never picks it up.
"""
import re
from typing import Any

from .followups import follow_up_changes, follow_ups, sent_date
from .gmail import MailMeta
from .mailers import is_unmatchable_address
from .mail_text import summarize
from .matcher import GENERIC_MAIL_DOMAINS, Index, addresses, domain_label, domain_of, is_platform_sender, match_outbound

_FILE_IS_CV = re.compile(r"(^|[^a-z])(cv|resume|résumé|curriculum)([^a-z]|$)", re.I)
_APPLY_SUBJECT = re.compile(
    r"\b(application|applying|apply|resume|résumé|cv|curriculum vitae|cover letter|vacancy|job opening)\b", re.I
)
_APPLY_BODY = re.compile(
    r"\b(attached|enclosed|please find)\b[^.]{0,80}\b(cv|resume|résumé|curriculum vitae|cover letter)\b"
    r"|\bapplying (for|to)\b|\binterested in the\b[^.]{0,60}\b(position|role|opening|vacancy)\b",
    re.I,
)
_REPLY_PREFIX = re.compile(r"^\s*((re|fw|fwd)\s*:\s*)+", re.I)


def looks_like_application(subject: str | None, body: str, attachments: list[str]) -> bool:
    """A CV/resume attachment, or application wording in the subject or the start of the body."""
    subject = subject or ""
    cv_attached = any(_FILE_IS_CV.search(f) for f in attachments)
    wording = bool(_APPLY_SUBJECT.search(subject)) or bool(_APPLY_BODY.search(body[:600]))
    is_reply = bool(re.match(r"^\s*(re|fw|fwd)\s*:", subject, re.I))
    return (cv_attached or wording) and not (is_reply and not cv_attached)


_LEADING_APPLICATION = re.compile(r"^(?:job\s+)?(?:application|applying|apply)\s*(?:for|to|as|:|[-–—|])\s*", re.I)
_LEADING_POSITION = re.compile(r"^(?:the\s+)?(?:position|role|post|vacancy|job)\s+(?:of|as)\s+", re.I)
_JOB_REF = re.compile(r"\(\s*([A-Za-z]{0,4}\d{3,}[A-Za-z0-9-]*)\s*\)")


def role_and_ref_from_subject(subject: str | None) -> tuple[str | None, str | None]:
    """('AI Engineer', 'H10475') from 'Application – AI Engineer (H10475) – RAK – Sam Doe'."""
    s = _REPLY_PREFIX.sub("", subject or "").strip()
    s = _LEADING_POSITION.sub("", _LEADING_APPLICATION.sub("", s))
    role = re.split(r"\s+[-–—|]\s+|\s+(?:at|@)\s+", s, maxsplit=1)[0]
    ref_m = _JOB_REF.search(role)
    ref = ref_m.group(1) if ref_m else None
    role = _JOB_REF.sub("", role).strip(" -–—|:.,")
    return (role[:120] or None), ref


def role_from_subject(subject: str | None) -> str | None:
    return role_and_ref_from_subject(subject)[0]


def draft_from_sent(meta: MailMeta, recipients: list[str], attachments: list[str]) -> dict[str, Any]:
    """Draft new-application fields: company from the recipient's domain, role from the subject."""
    to = recipients[0] if recipients else None
    company = None
    if to:
        d = domain_of(to)
        if d and d not in GENERIC_MAIL_DOMAINS and not is_platform_sender(d):
            company = domain_label(d).replace("-", " ").title() or None
    role, job_ref = role_and_ref_from_subject(meta.subject)
    return {
        "company": company,
        "role": role,
        "job_ref": job_ref,
        "platform": "Direct Email",
        "contact": None if to and is_unmatchable_address(to) else to,  # a mailer's address is nobody's contact
        "date_applied": sent_date({"received_at": meta.received_at}).isoformat(),
        "subject": (meta.subject or "")[:200],
        "attachments": attachments[:5],
    }


def process_outbound(
    store,
    idx: Index,
    meta: MailMeta,
    body: str,
    attachments: list[str],
    own_address: str | None,
    counters,
    drafts_seen: set[tuple[str, str]],
    touched: set[str],
) -> None:
    """Store one sent mail and link it. Follow-ups are NOT counted here: `touched` collects the applications whose
    sent mail changed, and `finalize_follow_ups` counts them once at the end of the run, from complete data."""
    own = (own_address or "").lower()
    recipients = [a for a in addresses(meta.to_header) if a != own]
    match = match_outbound(idx, meta.thread_id, recipients, meta.subject, body)
    app = idx.apps[match.app_code] if match.app_code else None
    counters.bump("sent")

    row = {
        "gmail_message_id": meta.id,
        "gmail_thread_id": meta.thread_id,
        "app_code": app["app_code"] if app else None,
        "from_address": (meta.from_header or "")[:300] or None,
        "subject": (meta.subject or "")[:500] or None,
        "received_at": meta.received_at.isoformat(),
        "classification": None,  # sent mail is not classified
        "confidence": None,
        "summary": summarize(body) or None,
        "summary_source": "rules",  # never 'pending': the AI step must not pick sent mail up
        "needs_review": False,
        "direction": "out",
    }
    review: list[tuple[str, str | None, dict, str]] = []
    base = {
        "subject": (meta.subject or "")[:200],
        "to": recipients[:5],
        "direction": "out",
        "received_at": meta.received_at.isoformat(),
    }

    if app is not None:
        counters.bump("sent_matched")
        touched.add(app["app_code"])
    elif match.ambiguous:
        pass  # several applications fit: stored unlinked, never guessed, no draft either
    elif recipients and looks_like_application(meta.subject, body, attachments):
        role = role_from_subject(meta.subject) or _REPLY_PREFIX.sub("", meta.subject or "")
        key = (",".join(sorted(recipients)), re.sub(r"\W+", " ", role).strip().lower())
        if key not in drafts_seen:  # the same application mailed twice is one draft
            drafts_seen.add(key)
            review.append(("new_application", None, {**base, "draft": draft_from_sent(meta, recipients, attachments)},
                           "You sent an application e-mail that matches no application."))

    row["needs_review"] = bool(review)
    # Writing on a thread answers what was waiting there. Before the row is stored: a run cut short does it again.
    store.close_answer_items(meta.thread_id, meta.received_at.isoformat())
    store.insert_email(row)
    for type_, code, payload, reason in review:
        if store.create_review_item(type_, app_code=code, gmail_message_id=meta.id, payload=payload, reason=reason):
            counters.bump("review_items")


def finalize_follow_ups(store, idx: Index, codes: set[str], counters) -> None:
    """Count follow-ups for each application in `codes`, from ALL stored mail (both directions), and write
    max(stored, derived). Done once at the end of a clean run so that the order the mail was fetched in (a backfill
    pulls old sent mail before old replies, say) cannot make a follow-up look like it came before the company replied;
    the stored value is never lowered, so a wrong early count would otherwise stick."""
    for code in sorted(codes):
        app = idx.apps.get(code)
        if app is None:
            continue
        found = follow_ups(app, store.app_emails(code, app.get("gmail_thread_ids") or []))
        changes = follow_up_changes(app, found)
        if not changes:
            continue
        if app.get("status_locked"):
            counters.bump("followups_skipped_locked")  # a locked row is never touched by automation
            continue
        applied = store.update_app(code, changes, app["updated_at"])
        if applied is None:
            counters.bump("conflicts")
            latest = found[-1]["gmail_message_id"]
            if store.create_review_item(
                "conflict", app_code=code, gmail_message_id=latest,
                payload={"proposed_changes": changes, "direction": "out"},
                reason="The application was changed while syncing, so the follow-up update was not applied.",
            ):
                counters.bump("review_items")
        else:
            idx.apps[code] = applied
            counters.bump("applications_updated")
            counters.bump("followups_updated")
