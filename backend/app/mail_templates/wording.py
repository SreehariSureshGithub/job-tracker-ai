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
# Signs that a mail says more than "we have it". Words we have no sentence for are not read as good or bad news: a mail
# that shows one is left undecided. Better the AI reads it than a rejection or a task passes as an acknowledgement.
_DECISION = re.compile(
    r"\b(decid(?:ed|ing)|decision|chose|chosen|choice|opted|settled|(?:been|has|have|now) appointed|appointed (?:a|an|another|to)|made an appointment|filled|selected|short[- ]?list(?:ed)?|"
    r"successful|unsuccessful|offer(?:ed)? (?:to|the)|given to|went (?:with|ahead|for)|gone with|"
    r"closed|cancell?ed|withdrawn|paused|on hold|no longer|someone|somebody|colleagues?|finalists?|"
    r"(?:another|other|a different|an (?:internal|external)) (?:candidate|applicant|person)s?|"
    r"not (?:a )?(?:match|fit)|not (?:to )?tak(?:e|ing) [^.!?]{0,30}?(?:further|forward))\b",
    re.I,
)
_SETBACK = re.compile(
    r"\b(sorry|we regret|unfortunately|however|instead)\b|"
    r"\byou(r)?\b[^.!?]{0,60}?\b(rejected|declined)\b|\b(rejected|declined)\b[^.!?]{0,60}?\byou(r)?\b|"
    r"\b(you|your (?:application|candidacy|profile))\b[^.!?()]{0,60}?(?:\bnot\b|n['\u2019]t\b)|"
    r"(?:\bnot\b|n['\u2019]t\b)[^.!?()]{0,60}?\b(you|your (?:application|candidacy|profile))\b",
    re.I,
)
# a paper of yours, and a need or a time for it
_PAPER = re.compile(
    r"(?=.*\b(forms?|questionnaires?|declarations?|documents?|paperwork|consent|certificates?|passport)\b)"
    r"(?=.*\b(need(?:ed|s)?|must|ask(?:ed)?|requir\w+|missing|incomplete|outstanding|until|by|within|before|complet\w+|submi\w+|"
    r"sign\w*|return\w*|send|provid\w+|attach\w*|upload\w*|fill\w*)\b)",
    re.I,
)
# what such words say when they say nothing about you: whole groups of people, promises, and things you may skip
_HARMLESS = re.compile(
    r"\b(short[- ]?listed|selected|successful|suitable|qualified) (candidates|applicants|individuals)\b|"
    r"\bonly [^.!?]{0,60}\b(contacted|notified)\b|\bwill be (filled|reviewed|considered|contacted)\b|"
    r"\b(no need|optional|nothing (else|more|further)|not take (us )?long)\b|\brank (among|against)\b|\byou (may|have (already )?(completed|submitted))\b",
    re.I,
)
# words that look like such a sign and are none; they are cut out, so the rest of the sentence still counts
_ASIDE = re.compile(
    r"\bcan(?:not|['\u2019]t) wait\b|\byou(?: have|['\u2019]ve)? (?:chose|chosen|decided|opted)\b|"
    r"\bsome(?:one|body)(?: from [^.!?,]{0,40}?)? will (?:be in touch|be in contact|contact|reach out|get back|review)\b",
    re.I,
)
# a setback that is only about how they answer mail
_HOW_THEY_ANSWER = re.compile(r"\b(reply|respond|response|feedback|monitored|volume|number of applications|hesitate)\b", re.I)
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


def unread(prose: str) -> bool:
    """A sentence about the outcome, the job, other people for it or something of yours to hand in, that nothing here
    explains. Conditional sentences ("if the position is closed ...") say nothing."""
    for sentence in sentences(message_part(prose)):
        sentence = _ASIDE.sub(" ", sentence)
        for rx, excuse in ((_DECISION, _HARMLESS), (_SETBACK, _HOW_THEY_ANSWER), (_PAPER, None)):
            m = rx.search(sentence)
            if m and not _CONDITION.search(sentence[: m.start() or len(sentence)]) and not _HARMLESS.search(sentence):
                if not (excuse and excuse.search(sentence)):
                    return True
    return False


def what_happened(prose: str) -> str | None:
    if says(prose, _REJECTED) or says(prose, TAKEN):
        return "rejected"
    for event, rx in (("reminder", _REMINDER), ("assessment", _ASSESSMENT), ("interview", _INTERVIEW), ("message", MUST_FILL)):
        if says(prose, rx):
            return event
    if unread(prose) or says(prose, _ASKS):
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
# A job title is told by its last word ("Senior Payroll Accountant"), not by any word in it ("Chef Works"). Titles
# with other last words get through: the sender check below is what protects real employers.
_TITLE = re.compile(
    r"^(head|director|vp|vice president) of\b|"
    r"\b(accountant|administrator|advis[eo]r|agent|analyst|architect|assistant|associate|auditor|buyer|cashier|chef|clerk|"
    r"consultant|controller|coordinator|designer|developer|director|driver|editor|electrician|engineer|executive|foreman|"
    r"graduate|intern|lead|manager|mechanic|nurse|officer|operator|pharmacist|planner|programmer|receptionist|recruiter|"
    r"representative|scientist|secretary|specialist|strategist|supervisor|surveyor|teacher|technician|trainee|writer)$",
    re.I,
)
# what follows a title's last word: a note in brackets, a level, a reference, a place
_AFTER_TITLE = re.compile(r"(\s*\([^()]*\)|\s*[,–—]\s.*|\s+-\s.*|\s+(in|at|for)\s.*|\s+(I{1,3}|IV|\w*\d\w*))+$")


# A sentence that ran on into the name: "Acme - we appreciate the time taken to apply".
RUN_ON = re.compile(r"\s+[-–—]\s+(?=(we|you|your|our|and|thank)\b)")


def tidy_name(name: str | None) -> str | None:
    """Without the emoji, flags and stray punctuation a subject line or a greeting leaves around a name. Something longer
    than any real name is a paragraph read by mistake: no name, not the start of it."""
    name = re.sub(r"^[^\w(\[]+|[^\w)\].+#]+$", "", RUN_ON.split(name or "")[0]).strip()
    return name if 0 < len(name) <= 120 else None


def company_name(name: str | None, sender: str = "") -> str | None:
    """What stands where a company is expected. A name the sender also carries is the company, whatever it says;
    otherwise a job title is no company ("thank you for applying to Senior Accountant"). No name beats a wrong one."""
    name = tidy_name(name)
    if not name or len(name.split()) > 12:
        return None
    squashed = re.sub(r"\W", "", name.lower())
    if len(squashed) > 2 and squashed in re.sub(r"\W", "", sender.lower()):
        return name
    return None if _TITLE.search(_AFTER_TITLE.sub("", name)) else name


def _company(match: re.Match, sentence: str, sender: str) -> str | None:
    name = match.group("company")
    if _ABBREVIATION.search(name) and sentence[match.end("company") :].startswith("."):
        name += "."
    return company_name(name, sender)


def role_and_company(prose: str, sender: str = "") -> tuple[str | None, str | None]:
    """From the sentences: the role and the company named after it, else the company a sentence names on its own."""
    role = company = None
    for s in sentences(prose):
        for rx in _ROLE:
            m = rx.search(s)
            if m and not _NOT_A_ROLE.search(m.group("role")):
                role = tidy_name(m.group("role"))
                after = _AT_AFTER_ROLE.search(s[m.end("role") :])
                company = _company(after, s[m.end("role") :], sender) if after else None
                break
        if role:
            break
    if not company:
        company = next((_company(m, s, sender) for s in sentences(prose) for rx in _COMPANY if (m := rx.search(s))), None)
    return role, company


def from_subject(subject: str, sender: str = "") -> tuple[str | None, str | None]:
    for rx in _SUBJECT:
        if m := rx.search(subject.strip()):
            return tidy_name(m.groupdict().get("role")), company_name(m.group("company"), sender)
    return None, None


# ---- one hiring-system mail ----------------------------------------------------------------------------------------

# where the message ends and the small print (or your own application, copied back to you) begins
_SMALL_PRINT = re.compile(
    r"privacy (notice|statement)$|^\*\* ?please note|^beware of scams|^recruiting powered by|^personal information$|^disclaimer\b", re.I
)


def message_part(prose: str) -> str:
    out = []
    for line in prose.split("\n"):
        if _SMALL_PRINT.search(line):
            break
        out.append(line)
    return "\n".join(out)


def read(mail: Mail, template: str, *, role: str | None = None, company: str | None = None) -> Extraction:
    """A hiring system's mail about one application. `role` / `company` are what the sender's own layout states
    elsewhere (a header, a signature), used when no sentence or subject says it."""
    prose = message_part(mail.prose)
    event = what_happened(prose)
    if event is None:
        return unknown(template)
    sender = f"{mail.name} {mail.address}"
    body_role, body_company = role_and_company(prose, sender)
    subject_role, subject_company = from_subject(mail.subject, sender)
    if body_company and subject_company and not same_name(body_company, subject_company):
        return unknown(template)  # two different employers: nothing may be written from this
    found = body_company or subject_company or company
    job = JobEvent(event, company=found, role=body_role or subject_role or role)
    return Extraction(template, complete=found is not None, jobs=[job])
