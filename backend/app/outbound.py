"""Sent mail: its own path, separate from incoming replies (see sync.process_email).

What sent mail does:
- It is stored in `emails` with direction 'out' so the timeline shows it. Of an invited person's mail that has nothing to
  do with an application, only that it was sent, and when.
- A sent mail that is a FOLLOW-UP (sent in the original application's thread, after the application, before anyone
  else has replied there) raises the application's follow_up_count / last_follow_up_date, idempotently
  (see followups.py). Where else the mail was addressed is irrelevant to counting; it only helps link the mail to
  an application so the timeline can show it.
- A sent application e-mail that matches no application is added when everything about it is certain: a CV attached,
  an employer's own domain and a role stated in the subject. Anything less becomes a `new_application` review draft.
  The CV / application-wording check (looks_like_application) is used ONLY for this.

What it never does: count as a reply, change `status`, change `latest_reply_summary`, or reach the AI. Its
`summary_source` is 'rules', never 'pending', so the AI step never picks it up.
"""
import re
from datetime import date
from typing import Any

from . import folding
from .followups import follow_up_changes, follow_ups, is_forward, sent_date
from .gmail import MailMeta
from .mailers import is_unmatchable_address
from .mail_text import mask_codes, summarize
from .matcher import (
    DIFFERENT, GENERIC_MAIL_DOMAINS, Index, JobMatch, addresses, app_requisitions, compare_company, compare_role,
    domain_label, domain_of, index_app, is_platform_sender, match_job, match_outbound, other_number, requisitions,
)

_FILE_IS_CV = re.compile(r"(^|[^a-z])(cv|resume|résumé|curriculum)([^a-z]|$)", re.I)
_APPLY_SUBJECT = re.compile(
    r"\b(application|applying|apply|resume|résumé|cv|curriculum vitae|cover letter|vacancy|job opening)\b", re.I
)
_APPLY_BODY = re.compile(
    r"\b(attached|enclosed|please find)\b[^.]{0,80}\b(cv|resume|résumé|curriculum vitae|cover letter)\b"
    r"|\bapplying (for|to)\b|\binterested in the\b[^.]{0,60}\b(position|role|opening|vacancy)\b",
    re.I,
)
# What a mail that applies says besides having a CV attached, and what one that only shows it to somebody says.
_SAYS_APPLYING = re.compile(
    r"\b(application|applying|apply|candidacy|cover letter|vacancy|job opening|position|role|hiring (manager|team)|"
    r"dear (sir|madam|recruit\w*))\b",
    re.I,
)
_RECRUITING_BOX = re.compile(r"^(jobs?|careers?|hr|recruit|talent|hiring|apply|applications?|resumes?|cvs?|vacanc)", re.I)
_ASKS_AN_OPINION = re.compile(
    r"\bwhat do you think\b|\byour (thoughts|feedback|advice|opinion|comments)\b|"
    r"\b(review|check|proof-?read|look (at|over|through)) (my|the|this) ([\w-]+ ){0,3}(cv|resume|résumé|cover letter)\b",
    re.I,
)
_REPLY_PREFIX = re.compile(r"^\s*((re|fw|fwd)\s*:\s*)+", re.I)


_JOB_NOUN = re.compile(
    r"\b(engineer|developer|analyst|scientist|manager|specialist|consultant|designer|intern|internship|trainee|lead|architect|"
    r"accountant|officer|assistant|executive|administrator|coordinator|associate|director|researcher|technician|programmer|"
    r"representative|advisor|adviser|supervisor|head|expert|strategist|writer|editor|teacher|instructor|operator|controller|"
    r"auditor|recruiter|planner|buyer)\b",
    re.I,
)
_CITY = r"(Dubai|Abu Dhabi|Sharjah|Ajman|Ras Al Khaimah|Riyadh|Jeddah|Doha|Muscat)"
_CITY_IN_SUBJECT = re.compile(rf"\b{_CITY}\b", re.I)
_CITY_OF_THE_ROLE = re.compile(
    rf"\b(?:position|role|opening|vacancy|job)\b[^.\n]{{0,60}}?\b(?:in|based in)\s+{_CITY}\b", re.I
)
_AT_COMPANY = re.compile(r"\s(?:at|@)\s+([A-Z][^-–—|,()]{1,60})")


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


def stated_role(subject: str | None) -> str | None:
    """The role in the subject, only when it reads like a job title ("My CV" does not name one)."""
    role = role_from_subject(subject)
    return role if role and _JOB_NOUN.search(role) else None


_BARE_NUMBER = re.compile(r"^(\d{3,})\b|\s[-–—]\s+(\d{3,})\b|\b(\d{3,})$")


def numbers_looked_up(idx: Index, subject: str | None) -> frozenset[str]:
    """An unmarked number standing at the start or the end of a sent subject, or after a dash, when an application has
    that number: a look-up, not a claim, so a number nothing has is nothing."""
    s = _LEADING_APPLICATION.sub("", _REPLY_PREFIX.sub("", subject or "").strip()).strip(" .")
    written = {n for found in _BARE_NUMBER.findall(s) for n in found if n}
    return frozenset(written & {n for a in idx.apps.values() for n in app_requisitions(a)}) if written else frozenset()


def _location(subject: str | None, body: str) -> str | None:
    m = _CITY_IN_SUBJECT.search(subject or "") or _CITY_OF_THE_ROLE.search(body[:600])
    return m.group(1) if m else None


def draft_from_sent(meta: MailMeta, recipients: list[str], attachments: list[str], body: str = "") -> dict[str, Any]:
    """Draft new-application fields: company from the recipient's domain, role from the subject."""
    to = recipients[0] if recipients else None
    company = None
    if to:
        d = domain_of(to)
        if d and d not in GENERIC_MAIL_DOMAINS and not is_platform_sender(d):
            company = domain_label(d).replace("-", " ").title() or None
    if m := _AT_COMPANY.search(_REPLY_PREFIX.sub("", meta.subject or "")):
        stated = m.group(1).strip()
        if company is None or compare_company(stated, company) == DIFFERENT:  # an agency, or a free mailbox
            company = stated
    role, job_ref = role_and_ref_from_subject(meta.subject)
    return {
        "company": company,
        "role": role,
        "job_ref": job_ref,
        "location": _location(meta.subject, body),
        "platform": "Direct Email",
        "contact": None if to and is_unmatchable_address(to) else to,  # a mailer's address is nobody's contact
        "date_applied": sent_date({"received_at": meta.received_at}).isoformat(),
        "subject": (meta.subject or "")[:200],
        "attachments": attachments[:5],
    }


def _employer_domain_company(recipients: list[str]) -> str | None:
    d = domain_of(recipients[0]) if recipients else ""
    if not d or d in GENERIC_MAIL_DOMAINS or is_platform_sender(d):
        return None
    return domain_label(d).replace("-", " ").title() or None


def _one_per_employer(recipients: list[str]) -> list[list[str]]:
    """The recipients of one application, split when they are at different employers: one CV to two companies is two."""
    by_company: dict[str, list[str]] = {}
    for address in recipients:
        if company := _employer_domain_company([address]):
            by_company.setdefault(company, []).append(address)
    return list(by_company.values()) if len(by_company) > 1 else [recipients]


def _applies(meta: MailMeta, recipients: list[str], body: str) -> bool:
    """Is it plainly an application, rather than a CV shown to somebody? Needed before one is added by itself."""
    said = f"{meta.subject or ''}\n{body[:600]}"
    if _ASKS_AN_OPINION.search(said):
        return False
    return bool(_SAYS_APPLYING.search(said) or _APPLY_BODY.search(body[:600])
                or any(_RECRUITING_BOX.match(a.split("@")[0]) for a in recipients))


def _add_from_sent(store, idx: Index, meta: MailMeta, draft: dict[str, Any]) -> dict[str, Any]:
    values = {k: v for k, v in draft.items() if k not in ("subject", "attachments") and v is not None}
    values.update(status="Waiting for Reply", last_update_date=draft["date_applied"], gmail_thread_ids=[meta.thread_id])
    row = store.insert_app(values)
    index_app(idx, row)
    return row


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
    away: list[dict[str, Any]] | None = None,
    invited: bool = False,
) -> None:
    """Store one sent mail and link it, adding the application it sends when that is certain. Follow-ups are NOT counted
    here: `touched` collects the applications whose sent mail changed, and `finalize_follow_ups` counts them once at the
    end of the run, from complete data."""
    own = (own_address or "").lower()
    recipients = [a for a in addresses(meta.to_header) if a != own]
    match = match_outbound(idx, meta.thread_id, recipients, meta.subject, body)
    app = idx.apps[match.app_code] if match.app_code else None
    counters.bump("sent")
    cv = any(_FILE_IS_CV.search(f) for f in attachments)
    role = stated_role(meta.subject)
    # A CV for another role, sent to someone you already deal with, is another application, not a follow-up. So is mail
    # stating another requisition number, whatever it is tied to by.
    refs = requisitions(role_and_ref_from_subject(meta.subject)[1], subject=meta.subject) | numbers_looked_up(idx, meta.subject)
    another = app is not None and (other_number(refs, app) or (
        match.method != "thread" and cv and role is not None and not _REPLY_PREFIX.match(meta.subject or "")
        and compare_role(role, app.get("role")) == DIFFERENT))
    if another:
        app = None

    review: list[tuple[str, str | None, dict, str]] = []
    base = {
        "subject": mask_codes(meta.subject or "")[:200],
        "to": recipients[:5],
        "direction": "out",
        "received_at": meta.received_at.isoformat(),
        "thread_id": meta.thread_id,
    }
    added = None

    if app is None and (another or not match.ambiguous) and recipients and looks_like_application(meta.subject, body, attachments):
        title = role_from_subject(meta.subject) or _REPLY_PREFIX.sub("", meta.subject or "")
        key = (",".join(sorted(recipients)), re.sub(r"\W+", " ", title).strip().lower())
        if key not in drafts_seen:  # the same application mailed twice is one draft
            drafts_seen.add(key)
            employers = _one_per_employer(recipients)
            for to in employers:
                draft = draft_from_sent(meta, to, attachments, body)
                certain = bool(len(employers) == 1 and cv and role and draft["company"] and _applies(meta, to, body)
                               and draft["company"] == _employer_domain_company(to))
                # A requisition number is evidence on its own: it is looked up even when the rest is not certain.
                found = match_job(idx, draft["company"], role, "Direct Email", event="applied", refs=refs,
                                  applied_on=date.fromisoformat(draft["date_applied"])) if certain or refs else JobMatch("new")
                asked = folding.open_question(store, idx, {**base, "draft": draft}) if found.outcome == "new" else None
                if found.outcome == "attach" and certain:
                    app = idx.apps[found.app_code]
                elif certain and found.outcome == "new" and not asked:
                    app = added = _add_from_sent(store, idx, meta, draft)
                    counters.bump("created")
                else:
                    similar = found.app_code or next(iter(found.candidates), None) or asked
                    review.append(("new_application", None,
                                   {**base, "to": to[:5], "group": "duplicate" if similar else "other", "event": "applied",
                                    "draft": draft, "similar_app_code": similar, "candidates": found.candidates,
                                    **({"again": True} if found.outcome == "duplicate" and not found.why else {})},
                                   "You sent an application e-mail that matches no application."))

    if app is not None:
        counters.bump("sent_matched")
        touched.add(app["app_code"])

    summary = mask_codes(summarize(body))
    row = {
        "gmail_message_id": meta.id,
        "gmail_thread_id": meta.thread_id,
        "app_code": app["app_code"] if app else None,
        "from_address": (meta.from_header or "")[:300] or None,
        "subject": mask_codes(meta.subject or "")[:500] or None,
        "received_at": meta.received_at.isoformat(),
        "classification": None,  # sent mail is not classified
        "confidence": None,
        "summary": summary or None,
        "summary_source": "rules",  # never 'pending': the AI step must not pick sent mail up
        "needs_review": bool(review),
        "direction": "out",
    }
    if invited and app is None and not review:
        # Nothing to do with an application: that it was sent, and when, is all that is kept of an invited person's mail
        # ("Fwd:" because forwarding is never a follow-up, should the conversation become one about a job).
        row.update(subject="Fwd:" if is_forward(meta.subject) else None, summary=None)
    # Writing on a thread answers what was waiting there. Before the row is stored: a run cut short does it again.
    store.close_answer_items(meta.thread_id, meta.received_at.isoformat())
    store.insert_email(row)
    for n, (type_, code, payload, reason) in enumerate(review):
        mid: str | None = meta.id
        if len(review) > 1:  # as for an incoming e-mail naming several jobs: only the last item carries the id
            payload.update(source_message_id=meta.id, source_thread_id=meta.thread_id)
            mid = meta.id if n == len(review) - 1 else None
        if store.create_review_item(type_, app_code=code, gmail_message_id=mid, payload=payload, reason=reason):
            counters.bump("review_items")
    if added is not None and away is not None:
        away.append({
            "gmail_message_id": meta.id, "app_code": added["app_code"], "company": added["company"], "role": added["role"],
            "subject": row["subject"], "classification": "Application Confirmation",
            "summary": f"Application sent to {added['company']} for {added['role']}.", "action_needed": None,
            "status_from": None, "status_to": None, "received_at": row["received_at"], "needs_review": False,
            "new_application": True,
        })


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
