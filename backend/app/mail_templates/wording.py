"""The sentences hiring systems use, shared by their templates: what happened, at which company, for which role.

A name is only taken from the sentence, subject or header that states it, never from text elsewhere. What happened is
only read from whole sentences known to say it; anything else is left unknown, and the mail goes to the rules and AI.
"""
import re
from collections.abc import Iterator

from .base import Extraction, JobEvent, Mail, same_name, unknown

# ---- what happened -----------------------------------------------------------------------------------------------

_REJECTED = re.compile(
    r"\b(will not|won['’]?t|not)\s+((to|be)\s+)?(mov(e|ing)|proceed(ing)?|progress(ing)?)\b|"
    r"\b(mov(e|ing) forward|move ahead|moving ahead|proceed(ing)?) with (other|another) (candidate|applicant)s?\b|"
    r"\bpursue other (candidate|applicant)s\b|\bunable to offer you\b|\bposition has (now )?been filled\b|"
    r"\bnot (been )?(successful|selected|shortlisted)\b|\bregret to inform you\b[^.!?]*\b(not|unable)\b",
    re.I,
)
_REMINDER = re.compile(r"\breminder\b.*\b(interview|assessment|test)\b.*\b(pending|incomplete|not yet)\b", re.I)
_ASSESSMENT = re.compile(
    r"\byou(['’]re| are| have been)? invited to (complete|take|record) [^.!?]{0,40}?\b(video interview|assessment|test|challenge)\b|"
    r"\b(please|kindly) complete (the|this|your) [^.!?]{0,30}?\b(video interview|assessment|test|challenge)\b",
    re.I,
)
_INTERVIEW = re.compile(
    r"\b(we would|we['’]d) (like|love) to (invite you (to|for) (an? )?interview|schedule (an? )?(interview|call)\b)|"
    r"\b(we are|we['’]re) (pleased|happy|excited) to invite you (to|for) (an? )?interview\b",
    re.I,
)
# a request or a question: the mail wants something from you, so it is not "just an acknowledgement"
_ASKS = re.compile(
    r"\b(could|can|would|will) you (please |kindly )?(share|send|provide|confirm|tell|fill|complete|attach)\b|"
    r"\b(please|kindly) (share|send|provide|confirm|reply with|fill (in|out)|complete|attach|book|choose|select)\b|"
    r"\b(what is|what['’]s|when can|are you|do you|could you|can you)\b[^.!?]*\?",
    re.I,
)
_ACKNOWLEDGED = re.compile(
    r"\bthank(s| you)( so much)? for (successfully )?(applying|submitting (your|the|an) application|your (job )?application|"
    r"taking the time to apply|your time to apply|your interest in (employment|joining|working)\b)|"
    r"\bwe(['’]ve| have)? received your (job )?(application|resume|cv)\b|"
    r"\byour (job )?application (for [^\n]{1,160}? )?(was|has been) (successfully )?(submitted|received)\b",
    re.I,
)
# somebody else has the job, or nobody can get it any more
_OTHER = r"(?:someone else|somebody else|(?:another|a different|an alternative) (?:candidate|applicant|person|individual)|other (?:candidate|applicant)s?)"
TAKEN = re.compile(
    rf"\b(?:chos(?:e|en)|select(?:ed)?|identified|appoint(?:ed)?|hir(?:e|ed|ing)|prefer(?:red)?|picked|offer(?:ed)?|gave|given|awarded|"
    rf"(?:go|going|gone|went) (?:with|to)|pursu(?:e|ing))\b(?:(?!\byou\b)[^.!?]){{0,40}}?\b{_OTHER}\b|"
    rf"\b{_OTHER} (?:has|have|was|were) (?:now )?(?:been )?(?:chosen|selected|identified|appointed|hired|offered|accepted)\b|"
    r"\b(?:identified|selected|chosen|found) (?:an? )?(?:candidate|applicant|person)s? (?:whose|who|with)\b[^.!?]{0,80}?"
    r"\b(?:closer|better|more (?:closely|relevant|suited|suitable)|stronger)\b|"
    r"\b(?:our|the) (?:preferred|chosen|successful|selected) (?:candidate|applicant) (?:has )?accepted\b|"
    r"\b(?:position|role|job|vacancy|opening|post) (?:is|was|has|have) (?:now |already |since )?(?:been )?(?:now |since )?filled\b|"
    r"\b(?:we|they) (?:have )?(?:now |already )?filled (?:the|this) (?:position|role|vacancy|opening|post)\b",
    re.I,
)
# something you have to hand in before the application goes on
MUST_FILL = re.compile(
    r"\b(?:you (?:must|need to|have to|will need to|are required to)|(?:applicants|candidates) (?:are required to|must|need to)|"
    r"until you)\b[^.!?]{0,60}?\b(?:fill (?:in|out)|complete|submit|sign|upload|return)\b[^.!?]{0,80}?\b(?:form|questionnaire|declaration)\b",
    re.I,
)
# the job itself is gone: bad news, though no decision about you
CLOSED = re.compile(
    r"\bno longer (hiring|recruiting|looking to fill)\b|"
    r"\b(position|role|vacancy|job|opening) (has (now )?been|have been|was|is now) (closed|cancelled|canceled|withdrawn)\b|"
    r"\b(we have|we['\u2019]ve|we) (now )?(closed|cancelled|canceled|withdrawn) (the|this) (position|role|vacancy|job|opening)\b",
    re.I,
)
# bad news in words we do not know well enough to call it: never to be taken for a plain acknowledgement
_DOUBT = re.compile(
    r"\b(unfortunately|we regret)\b(?![^.!?]*\b(respond|reply|feedback)\b)|\bunsuccessful\b|\bdecided not\b|\b(other|another) (candidate|applicant)s?\b|"
    r"\bsomeone else\b|\bnot (to )?tak(e|ing) your application (any )?(further|forward)\b|\bnot a (match|fit)\b",
    re.I,
)
_CONDITION = re.compile(r"\b(if|should|unless|whether|in case|in the event|once)\b", re.I)


# a full stop that ends no sentence: "Sr. Engineer", and "Req. 48213" or "No. 7" before a number
_NOT_AFTER_ABBREVIATION = r"(?<!(?i:\bReq\.))(?<!(?i:\bRef\.))(?<!(?i:\bNo\.))(?<!(?i:\bNr\.))"
_GAP = rf"(?<=[.!?])(?<!\b[SJ]r\.)(?:{_NOT_AFTER_ABBREVIATION}\s+|\s+(?!#?[A-Z]{{0,4}}-?\d))"
# "at Acme.We have": HTML that joins two sentences without a space. "St.Gallen", "L.L.C", "Palmo.co" and "Copper.Net" are one name.
_GLUED = (
    r"(?<=[A-Za-z0-9)]{2}\.)(?<!\bSt\.)(?<!\bMt\.)(?<!\bFt\.)(?<!\bDr\.)(?<!\bMr\.)(?<!\bMs\.)"
    r"(?!(?:Js|Net|Com|Io|Ai|Co|Org)\b)(?=[A-Z][a-z'\u2019])"
    r"|(?<=L\.L\.C\.)(?=[A-Z][a-z])"
)


def sentences(prose: str) -> Iterator[str]:
    for paragraph in prose.split("\n"):
        yield from (s for s in re.split(f"{_GAP}|{_GLUED}", paragraph) if s)


def says(prose: str, rx: re.Pattern) -> bool:
    """A sentence that states it. "If you are not selected, ..." states nothing."""
    return any((m := rx.search(s)) and not _CONDITION.search(s[: m.start()]) for s in sentences(prose))


def what_happened(prose: str) -> str | None:
    if says(prose, _REJECTED) or says(prose, TAKEN):
        return "rejected"
    if says(prose, _DOUBT) or says(prose, CLOSED):
        return None
    for event, rx in (("reminder", _REMINDER), ("assessment", _ASSESSMENT), ("interview", _INTERVIEW), ("message", MUST_FILL)):
        if says(prose, rx):
            return event
    if says(prose, _ASKS):
        return None
    return "acknowledged" if says(prose, _ACKNOWLEDGED) else None


# ---- which role, which company ------------------------------------------------------------------------------------

_NOT_ABBREVIATED = r"(?<!(?i:\bReq))(?<!(?i:\bRef))(?<!(?i:\bNo))(?<!(?i:\bNr))"
_STOP = rf"(?<!\bSr)(?<!\bJr){_NOT_ABBREVIATED}[.!?](?=\s|$)"
_NOUN = r"(?:position|role|job|opening|vacancy)"
_ROLE = [
    re.compile(p)
    for p in (
        rf"(?i:\b(?:apply|applying|application|interest) (?:for|to|in) (?:the |our )?(?:position|role) of )(?P<role>.+?)(?= (?:at|with) |{_STOP}|$)",
        r"(?i:\b(?:apply|applying|application) (?:for|to) (?:the |our )?(?:position|role) )(?!of\b)(?P<role>[A-Z0-9].*?)(?= (?:at|with) )",
        rf"(?i:\b(?:for|to|in) (?:the|our) )(?P<role>[A-Z0-9].*?) {_NOUN}(?= (?:at|with|here|and|has|was|is)\b|[.!?,]|$)",
        rf"(?i:\bjob: )(?P<role>.+?)(?=, and we|, we|{_STOP}|$)",
        rf"(?i:\b(?:invested|put) (?:in|into) applying for )(?P<role>[A-Z0-9].*?)(?={_STOP}|$)",
        r"(?i:\breview your application for (?:the )?)(?P<role>[A-Z0-9].*?)(?= shortly\b)",
        rf"(?i:\bjob application for (?!the\b))(?P<role>[A-Z0-9].*?)(?={_STOP}|$)",
    )
]
_NOT_A_ROLE = re.compile(r"^(same|position|role|this|that|the|your|our|a|an)\b", re.I)

_END = rf"(?={_NOT_ABBREVIATED}[.!?]+(?:\s+(?!(?:Ltd|LLC|Inc|FZ|FZE|FZCO|Limited|L\.L\.C)\b)|$)| and (?:for|we|your|our)\b|$)"
_NOT_A_NAME = r"(?!(?:the|our|this|that|these|a|an|your|us|opportunities|joining|employment|working)\b)"
_AT_AFTER_ROLE = re.compile(rf"^(?: {_NOUN})?(?: here)? (?:at|with) {_NOT_A_NAME}(?P<company>.+?){_END}")
_COMPANY = [
    re.compile(p)
    for p in (
        rf"(?i:\b(?:applying|apply) (?:to|at|for opportunities at) ){_NOT_A_NAME}(?P<company>.+?){_END}",
        rf"(?i:\binterest in (?:joining|working (?:at|with|for)|employment (?:at|with)|a career (?:at|with)) )(?P<company>.+?){_END}",
        rf"(?i:\binterest in ){_NOT_A_NAME}(?P<company>[A-Z0-9].*?)(?= and for taking)",
        rf"(?i:\bthank you for your interest in ){_NOT_A_NAME}(?P<company>[A-Z0-9].*?){_END}",
        rf"(?i:\bcareer (?:at|with) ){_NOT_A_NAME}(?P<company>[A-Z0-9].*?){_END}",
    )
]
_SUBJECT = [
    re.compile(p, re.I)
    for p in (
        r"^thank(?:s| you) for applying to (?P<company>.+?)!*$",
        r"^thank you for your interest in (?!the\b)(?P<company>.+?)!*$",
        r"^(?P<company>.+?) application update for ",
        r"^update re: your application to (?P<company>.+)$",
        r"^(?P<company>.+?) - we have received your application\b",
        r"^your application status at (?P<company>.+)$",
        r"^your application [–-] (?P<role>.+), (?P<company>[^,]+)$",
        r"^you are invited to interview with (?P<company>.+)$",
    )
]
_ABBREVIATION = re.compile(r"\b(Co|Inc|Ltd|Pvt|L\.L\.C)$")
_TITLE = re.compile(
    r"^(head of|director of|vp|vice president|chief|senior|junior|sr\.?|jr\.?|trainee|intern|lead|principal|assistant|associate|graduate)\b|"
    r"\b(accountant|administrator|advis[eo]r|agent|analyst|architect|assistant|associate|auditor|buyer|cashier|chef|clerk|consultant|"
    r"controller|coordinator|designer|developer|director|driver|editor|electrician|engineer|executive|foreman|intern|manager|mechanic|"
    r"nurse|officer|operator|pharmacist|planner|programmer|receptionist|recruiter|representative|scientist|secretary|specialist|"
    r"strategist|supervisor|surveyor|teacher|technician|trainee|writer)\b",
    re.I,
)
_FIRM = re.compile(
    r"\b(ltd|llc|l\.l\.c|inc|limited|gmbh|fze|fzco|plc|corp|company|group|holdings?|consult(ing|ancy)|solutions|services|bank|"
    r"university|studios?|labs?|technologies)\b",
    re.I,
)


# A sentence that ran on into the name: "Acme - we appreciate the time taken to apply".
RUN_ON = re.compile(r"\s+[-–—]\s+(?=(we|you|your|our|and|thank)\b)")


def tidy_name(name: str | None) -> str | None:
    """Without the emoji, flags and stray punctuation a subject line or a greeting leaves around a name. Something longer
    than any real name is a paragraph read by mistake: no name, not the start of it."""
    name = re.sub(r"^[^\w(\[]+|[^\w)\].+#]+$", "", RUN_ON.split(name or "")[0]).strip()
    return name if 0 < len(name) <= 120 else None


def company_name(name: str | None) -> str | None:
    """What stands where a company is expected, unless it is a job title: "thank you for applying to Senior Accountant".
    No name is better than a wrong one."""
    name = tidy_name(name)
    if name and (len(name.split()) > 12 or (_TITLE.search(name) and not _FIRM.search(name))):
        return None
    return name


def _company(match: re.Match, sentence: str) -> str | None:
    name = match.group("company")
    if _ABBREVIATION.search(name) and sentence[match.end("company") :].startswith("."):
        name += "."
    return company_name(name)


def role_and_company(prose: str) -> tuple[str | None, str | None]:
    """From the sentences: the role and the company named after it, else the company a sentence names on its own."""
    role = company = None
    for s in sentences(prose):
        for rx in _ROLE:
            m = rx.search(s)
            if m and not _NOT_A_ROLE.search(m.group("role")):
                role = tidy_name(m.group("role"))
                after = _AT_AFTER_ROLE.search(s[m.end("role") :])
                company = _company(after, s[m.end("role") :]) if after else None
                break
        if role:
            break
    if not company:
        company = next((_company(m, s) for s in sentences(prose) for rx in _COMPANY if (m := rx.search(s))), None)
    return role, company


def from_subject(subject: str) -> tuple[str | None, str | None]:
    for rx in _SUBJECT:
        if m := rx.search(subject.strip()):
            return tidy_name(m.groupdict().get("role")), company_name(m.group("company"))
    return None, None


# ---- one hiring-system mail ----------------------------------------------------------------------------------------

# where the message ends and the small print (or your own application, copied back to you) begins
_SMALL_PRINT = re.compile(
    r"privacy (notice|statement)$|^\*\* ?please note|^beware of scams|^recruiting powered by|^personal information$|^disclaimer\b", re.I
)


def message_of(mail: Mail) -> str:
    out = []
    for line in mail.prose.split("\n"):
        if _SMALL_PRINT.search(line):
            break
        out.append(line)
    return "\n".join(out)


def read(mail: Mail, template: str, *, role: str | None = None, company: str | None = None) -> Extraction:
    """A hiring system's mail about one application. `role` / `company` are what the sender's own layout states
    elsewhere (a header, a signature), used when no sentence or subject says it."""
    prose = message_of(mail)
    event = what_happened(prose)
    if event is None:
        return unknown(template)
    body_role, body_company = role_and_company(prose)
    subject_role, subject_company = from_subject(mail.subject)
    if body_company and subject_company and not same_name(body_company, subject_company):
        return unknown(template)  # two different employers: nothing may be written from this
    found = body_company or subject_company or company
    job = JobEvent(event, company=found, role=body_role or subject_role or role)
    return Extraction(template, complete=found is not None, jobs=[job])
