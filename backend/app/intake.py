"""What one e-mail says, before any matching: template, then bounce, then rules. Pure functions, no I/O.

The AI is not asked here. `needs_ai` says the rules are not sure, and only the sync decides whether to spend a call.
Everything returned in `text` has one-time codes masked, so nothing downstream (storage, summary, AI) sees one.
"""
import re
from dataclasses import dataclass, replace
from datetime import date, datetime

from .classifier import MORE_THAN_THANKS, Classification, asks_something, classify
from .mail_templates import JobEvent, body_text, extract, is_known_sender
from .mail_templates.base import same_name
from .mail_templates.wording import MUST_FILL, RUN_ON, company_name, from_subject, role_and_company, says, tidy_name
from .mail_text import MAX_BODY_CHARS, clean_body, delivers_a_code, mask_codes
from .matcher import domain_of, split_from
from .noise import is_bounce, looks_job_related
from .senders import is_no_reply

EVENT_CLASS = {
    "applied": "Application Confirmation", "acknowledged": "Auto-ack", "rejected": "Rejection", "assessment": "Assessment",
    "reminder": "Assessment", "interview": "Interview", "message": "Recruiter Reply", "viewed": "Irrelevant",
}
CLASS_EVENT = {
    "Application Confirmation": "applied", "Auto-ack": "acknowledged", "Rejection": "rejected", "Assessment": "assessment",
    "Interview": "interview", "Recruiter Reply": "message",
}
CONFIRMING_EVENTS = ("applied", "acknowledged")
ACTION_EVENTS = ("assessment", "reminder", "interview", "message")  # something waits for you
BOARDS = (("linkedin.com", "LinkedIn"), ("indeed", "Indeed"), ("naukrigulf.com", "Naukrigulf"), ("bayt.com", "Bayt"))
_TEMPLATE_CONFIDENCE = 0.97
_SENT_TO = re.compile(r"\bapplication was sent to\s+(.+?)\s*(?:[-–|!.]|$)", re.I)
_INDEED_SUBJECT = re.compile(r"\bindeed application:\s*(.+)$", re.I)
# Proving who you are to a hiring system (a code, a link): not an answer about any application.
_PROVE_YOURSELF = re.compile(
    r"\b(verify|confirm) your (identity|e-?mail( address)?|(candidate )?account)\b|"
    r"\b(verification|one[- ]time|security) (code|passcode|pin)\b",
    re.I,
)
# an invitation from somebody unknown is only one when it says what it is about
_YOUR_APPLICATION = re.compile(
    r"\byour (job )?(application|candidacy)\b|\byou(['\u2019]ve| have)? applied\b|\b(position|role|vacancy) (of|at|with)\b|"
    r"\b(?-i:[A-Z])[\w/+-]* (position|role|vacancy)\b",
    re.I,
)
# the writer's own side asking for you: "we would like to schedule an interview with you"
_WITH_YOU = re.compile(
    r"\b(we|i)\b[^.!?]{0,60}?\b(?<!mock )(?<!practice )((interview|meet|speak|talk)( with| to)? you|invite you (to|for) (an? )?(interview|assessment))\b",
    re.I,
)
_HIRING = re.compile(r"\b(interview|role|position|vacancy|job opening|application|candidacy|applied)\b", re.I)
# keeping your data, not a job: whatever it asks, it is no message about an application
_HOUSEKEEPING = re.compile(
    r"\b(consent|gdpr|data (protection|privacy|retention)|communication preferences|"
    r"(keep|retain|store|hold) your (data|details|information|profile|cv))\b",
    re.I,
)
# a meeting link comes with a passcode of its own
_MEETING = re.compile(r"\b(meeting|zoom|microsoft teams|webex|google meet|dial[- ]?in|conference id)\b", re.I)
_NOT_A_NAME = {"us", "our team", "the team", "you", "them", "this", "that", "me"}  # "submitted to us"


@dataclass
class Reading:
    source: str  # "template" | "rules"
    template: str | None
    complete: bool  # only for a complete template: nobody else may lead to a write
    jobs: list[JobEvent]  # rules: at most one, with a company / role only where the wording states it
    deadline: date | None
    classification: Classification
    text: str  # what the rules read; the AI and the summary get this too
    bounce: bool = False
    ignore: bool = False  # a one-time code or a digest: no summary, never the AI, touches nothing
    action_needed: bool = False
    needs_ai: bool = False
    asks: bool = False  # a question or request about an application, from an address somebody reads


def platform_of(from_header: str | None) -> str:
    """Where you applied, as far as the sender says it: a job board, the employer's hiring system, or unknown."""
    domain = domain_of(split_from(from_header)[1])
    board = next((name for part, name in BOARDS if part in domain), None)
    return board or ("Company Website" if is_known_sender(from_header) else "Other")


def stated_name(value: str | None) -> str | None:
    """A company or role as stated, without what followed it. A pronoun names nobody."""
    if not value:
        return None
    name = RUN_ON.split(value)[0].strip()
    return None if name.lower() in _NOT_A_NAME else name or None


def _checked(job: JobEvent) -> JobEvent:
    return replace(job, company=stated_name(job.company), role=stated_name(job.role))


def _is_code_mail(subject: str, body: str) -> bool:
    """A mail that exists to give you a code to get in with, whatever its layout and whoever sends it. A rejection,
    invitation or test that quotes a passcode is still that."""
    if not delivers_a_code(f"{subject}\n\n{body}") or _MEETING.search(body):
        return False
    said = classify(subject, body)
    return not (said.confident and said.classification in ("Rejection", "Interview", "Assessment"))


def _about_an_application(subject: str, body: str, sender: str) -> bool:
    """The mail says which application, role or employer it is about, or its writer asks to see you."""
    said = f"{subject}\n{body}"
    asked_for = _WITH_YOU.search(said) and _HIRING.search(said)  # not "we want to speak with you about a visa package"
    return bool(_YOUR_APPLICATION.search(said) or asked_for) or any(_stated_names(subject, body, sender))


def _stated_names(subject: str, text: str, sender: str = "") -> tuple[str | None, str | None]:
    """(role, company) where a sentence or the subject states them. Two different employers mean neither."""
    role, company = role_and_company(text, sender)
    subject_role, subject_company = from_subject(subject, sender)
    if m := _SENT_TO.search(subject):
        subject_company = subject_company or company_name(m.group(1), sender)
    if m := _INDEED_SUBJECT.search(subject):
        subject_role = subject_role or tidy_name(m.group(1))
    role, subject_role = stated_name(role), stated_name(subject_role)
    company, subject_company = stated_name(company), stated_name(subject_company)
    if company and subject_company and not same_name(company, subject_company):
        return role or subject_role, None
    return role or subject_role, company or subject_company


def read_mail(
    from_header: str | None,
    subject: str | None,
    text: str | None,
    html: str | None,
    *,
    received_at: datetime | None = None,
    on_tracked_thread: bool = False,
) -> Reading:
    known = is_known_sender(from_header)
    found = extract(from_header, subject, text, html, received_at=received_at) if known else None
    said = body_text(text, html) if known else clean_body(text, html)
    ignored = found is not None and found.complete and not found.jobs  # a template that knows its own code mails
    if not ignored and _is_code_mail(subject or "", said):
        cls = Classification("Irrelevant", 0.95, hits=["code"])
        return Reading("rules", None, False, [], None, cls, "", ignore=True)
    body = mask_codes(said)[:MAX_BODY_CHARS]
    subject = mask_codes(subject or "")

    if found is not None and found.complete:
        if not found.jobs:
            cls = Classification("Irrelevant", _TEMPLATE_CONFIDENCE, hits=[found.template])
            return Reading("template", found.template, True, [], None, cls, "", ignore=True)
        jobs = [_checked(j) for j in found.jobs]
        event = jobs[0].event
        cls = Classification(EVENT_CLASS[event], _TEMPLATE_CONFIDENCE, hits=[found.template])
        return Reading("template", found.template, True, jobs, found.deadline, cls, body,
                       action_needed=event in ACTION_EVENTS)

    name = found.template if found else None
    if is_bounce(from_header, subject, body):
        return Reading("rules", name, False, [], None, Classification("Irrelevant", 0.95, hits=["bounce"]), body, bounce=True)

    cls = classify(subject, body, from_header)
    if _PROVE_YOURSELF.search(subject) and not (cls.confident and cls.classification in ("Rejection", "Interview", "Assessment")):
        cls = Classification("Irrelevant", 0.95, hits=["verification"])
        return Reading("rules", name, False, [], None, cls, "", ignore=True)
    if on_tracked_thread and "advert" in cls.hits:  # never dropped in a conversation about an application
        cls = Classification("Unknown", 0.5, hits=cls.hits)
    if (cls.classification in ("Interview", "Assessment") and not known and not on_tracked_thread
            and not _about_an_application(subject, body, from_header or "")):
        cls = Classification("Unknown", 0.5, hits=cls.hits)  # an advert speaks of interviews too
    sure = cls.confident  # a question found below does not settle what the e-mail is: the AI may still say
    asks = (not is_no_reply(split_from(from_header)[1]) and cls.classification != "Irrelevant" and asks_something(body)
            and (on_tracked_thread or looks_job_related(subject, body)))
    if asks and not cls.confident and _HOUSEKEEPING.search(body):
        asks = False
    if asks and on_tracked_thread and MORE_THAN_THANKS in cls.hits:  # in your conversation, the question is what it says
        sure = True
    if asks and not (cls.confident and cls.classification in ("Rejection", "Interview", "Assessment")):
        cls = Classification("Recruiter Reply", 0.85, hits=[*cls.hits, "question"])
    jobs = [_checked(j) for j in found.jobs] if found else []
    if jobs and not cls.confident and cls.classification == "Unknown":
        cls = Classification(EVENT_CLASS[jobs[0].event], 0.6, hits=[name or "partial"])
    if not jobs and cls.classification in CLASS_EVENT:
        role, company = _stated_names(subject, body, from_header or "")
        if role or company:
            jobs = [JobEvent(CLASS_EVENT[cls.classification], company=company, role=role)]
    return Reading(
        "rules", name, False, jobs, found.deadline if found else None, cls, body, asks=asks,
        action_needed=asks or cls.classification in ("Interview", "Assessment")
        or (cls.classification == "Recruiter Reply" and says(body, MUST_FILL)),
        needs_ai=not sure and cls.classification != "Irrelevant",
    )
