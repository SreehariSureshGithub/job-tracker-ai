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


# ---- an acknowledgement is a mail in which every sentence is understood ---------------------------------------------
# Bad news and requests come in words nobody has listed, so they are not looked for. What an ordinary acknowledgement
# says is listed instead; one other sentence about you, the job or the process, and the mail is left undecided.

# what a sentence may open with, before it says anything
_OPENING = re.compile(
    r"^(?:[^\w(]+|(?:also|and|so|again|once again|meanwhile|in the meantime|in addition|additionally|please note|please know|"
    r"important note|note|while you wait|for now)\b(?: that\b)?[,:]?\s*|(?:hi|hello|hey|dear)\b[^,!.:–—-]{0,40}[,:–—-]\s*|"
    r"(?:as|while|due to|because of|given|owing to|to keep|at any time|at [A-Z][\w&.-]*)\b[^,]{0,100},\s*)+",
    re.I,
)
# one that only speaks of what may happen, or the offer that stands under every automated mail
_IF = re.compile(
    r"^(if|should|unless|whether|once|in case|in the event|for (any|more|further) (updates?|questions?|queries|enquiries|information))\b", re.I
)
# a turn in the sentence: whatever it looked like, it goes on to say something else
_TURN = re.compile(r"\b(but|however|yet(?<!not yet)|although|though|instead|sorry|regret\w*|unfortunately)\b", re.I)
# a goodbye that sends you elsewhere is how many a "no" is said; only a plain closing wish says nothing
_FAREWELL = re.compile(
    r"\b(wish(es|ing)?|good luck|best of luck|all the best)\b[^.!?]{0,80}?"
    r"\b(job (search|hunt)|your (\w+ )?search|future|career|elsewhere|endeavou?rs?)\b",
    re.I,
)
# they cannot answer everybody: a note about them, with its own "unfortunately" and "but"
_TO_EVERYBODY = re.compile(
    r"^(?!.*\b(further|forward|proceed\w*|progressing|continu\w+|filled|closed|rejected|declined)\b)"
    r"(?=.*\b(every|everyone|each|all|individual(ly)?|volume|(high|large) number)\b)"
    r"(?=.*(\b(not|unable|cannot|impossible|difficult)\b|n['\u2019]t\b))"
    r"(?=.*\b(reply|respond|response|feedback|answer|contact|get (back )?(to|in touch)|update)\w*\b)",
    re.I,
)
_TEAM = r"(?:(?:our|the) (?:[\w&/+-]+ ){0,5}?(?:team|recruiters?|managers?|staff)|(?:a member|one) of (?:our|the) [\w& ]{0,40}?|someone(?: from [\w& ]{0,40}?)?|we|they)"
_WILL = r"(?: will|['\u2019]ll| shall)(?: (?:now|also|then|carefully|personally|soon|shortly|certainly|be sure to|do our best to))*"
_NOW = r"(?: is| are|['\u2019]re)(?: (?:now|currently|carefully|actively|already))*"
_HARMLESS = [
    re.compile(p, re.I)
    for p in (
        # greeting, closing, signature
        r"(hi|hello|hey|dear|greetings|good (morning|afternoon|evening|day))\b[^.!?]{0,60}[,!.:]?$",
        r"((kind|best|warm(est)?|many) )?(regards|wishes|thanks|sincerely|cheers)\b[^.!?]{0,60}[,!.]?$",
        r"(we )?wish(ing)? you\b|good luck\b|all the best\b",
        # thanks, and how pleased or understanding they are
        r"we can(not|['\u2019]t) wait to\b",
        r"(many )?thank(s| you)\b|we (would like to |want to )?thank you\b|we (really |genuinely |truly |sincerely )?(appreciate|value)\b",
        r"(we(['\u2019]re| are)|are) (very |truly |so )?(excited|delighted|thrilled|happy|glad|pleased|grateful) "
        r"(that you\b|you\b|to (know|hear|see|have received|review|receive)\b)",
        r"we know (how|that)\b|it['\u2019]s in good hands\b|yes, a human\b",
        # received
        r"we (have|['\u2019]ve)? ?(got )?your (application|resume|cv)\b|we got your (application|resume|cv)\b",
        r"you(['\u2019]ve| have) (already )?(completed|submitted)\b|you may complete the optional\b",
        r"((we|I) ?)?((have|['\u2019]ve) )?(just |now |successfully )?received\b(?![^.!?]*\bdecid)",
        r"we (wanted|are writing|'re writing) to (let you know|confirm)( that)? we (have )?received\b|this (message|e-?mail) (is )?(to )?confirm",
        r"(your )?(job )?(application|resume|cv)( (for|to) [^!?]{0,200}?)?( (has been|have been|was|is))?( successfully)? (received|submitted|sent)\b",
        r"you(['\u2019]ve| have) (successfully )?(applied|submitted|created (an )?account)\b|this application has (overwritten|replaced)\b",
        # being reviewed
        rf"{_TEAM}({_WILL}|{_NOW}) (be )?(review|read|consider|evaluat|assess|process|screen|go(ing)? through|look(ing)? (at|through|into))",
        r"will (now |also |carefully )?(review|read|consider|evaluat|assess|process|screen|select (the )?(top|best|most))",
        rf"{_TEAM}{_NOW} in the process of (reviewing|evaluating|screening|considering)\b",
        rf"{_TEAM}{_NOW} (engaging in|taking|accepting|receiving)\b",
        r"(our|the) [\w ]{0,30}?team reviews\b",
        r"we (give|treat|consider|review|read) (each|every|all)( \w+)? applications?\b",
        r"(every|each|all) applications? (is|are|will be)( \w+ly)? (reviewed|evaluated|considered|read|assessed)\b",
        r"(your )?(application|profile|resume|cv) (is|will be)( \w+ly)? (under review|being (reviewed|considered)|reviewed)\b",
        r"the next step (is|will be) (a |an )?(review\b|for [^.!?]{0,60}?\bto review\b)",
        r"(the|our) ([\w-]+ )?process (can|may|might|will|usually|typically)? ?(take|takes|last|lasts)\b",
        r"(here['\u2019]s )?what(['\u2019]s| happens)? (next|now)\b|what can you do\b|looking for more\b|here(['\u2019]s| is) a copy of your application\b",
        # who will be in touch, and when
        rf"(?:{_TEAM}|the (recruiter|employer|hiring manager)[\w ]{{0,30}}?) (may|might)( be)?( also)? (call|contact|invit|reach|get in touch|e-?mail|arrang|schedul)",
        r"[^.!?]{0,100}?\b(will|shall|['\u2019]ll)\b[^.!?]{0,60}?\b(separately|(in|by) (a )?(separate|another|later) (e-?mail|message|mail)|in due course)\b",
        r"(we|[\w ]{0,30}?team)(['\u2019]ll| will) (share|send|provide)( you)? (an )?updates?\b|we will not take long\b|will not take long\b",
        r"(we )?(won['\u2019]t|will not|cannot|can['\u2019]t|are (not|unable))( be)?( able)?( to)? (share|provide|give|offer)( any| individual| detailed)? feedback\b",
        rf"(?:{_TEAM}|the recruiter)({_WILL}) (be in (touch|contact)|contact|reach|get (back|in touch)|let you know|notify|inform|update|"
        r"keep you (updated|informed|posted)|call|e-?mail|begin (arranging|reviewing|contacting|conducting|scheduling)|"
        r"select (the )?(top|best|most))\b",
        r"will (be in (touch|contact)|contact you|reach out|get back to you|let you know|keep you (updated|informed|posted))\b",
        r"you(['\u2019]ll| will| can| should)( expect to)? (also )?(hear|receive|get|be (contacted|notified|informed|updated)|see a breakdown)\b",
        r"(only )?(short[- ]?listed|selected|successful|suitable|qualified) (candidates|applicants|individuals)\b[^.!?]{0,40}?\b(contact|notif|invit|hear|receive|get)",
        r"only [^.!?]{0,60}?\b(will be |are )?(contacted|notified)\b",
        r"[^.!?]{0,60}?\bfollows? (in|by) (a |an )?(separate|another|follow[- ]?up|later) (e-?mail|message|mail)\b",
        r"((we )?(are )?)?look(ing)? forward to (reviewing|being in (touch|contact)|connecting|hearing)\b",
        # if you like: nothing waits for it
        r"(please )?(feel free to|you (can|may|might|are welcome to)|we (welcome|invite|encourage) you to|we['\u2019]d love (for )?you to|"
        r"be sure to|don['\u2019]t forget to)?( also| already)? ?((continue )?brows(e|ing)|check(?! your (e-?mail|inbox))|view|track|follow(?! the)|learn|read|"
        r"visit|explore|update your (application|profile)|manage|apply (for|to) (other|more|another)|keep an eye|take a look|give us a follow|"
        r"connect with us|reach out|contact us|try|dive into|see (our|more))\b",
        r"(see|check ?out) how you rank\b|see (what|how|which)\b|here (are|is) (some |a few )?[\w ]{0,30}?tips\b|"
        r"(or )?(connect with|follow) us\b|to (stay|keep) [^.!?]{0,160}?\b(check out|visit|follow)\b|"
        r"(please )?(check|monitor) your (e-?mail|inbox|spam)( folder)?( regularly)? for (further |any )?(updates?|news)\b|"
        r"(a career|working) (at|with) [\w& ]{1,40}?\bis about\b|today our company\b|curious\b|for (more|further) (information|details)\b[^!?]{0,120}?\b(visit|see|check|read)\b",
        r"you (can|may)( also)? log ?(back )?in(to)?\b(?![^.!?]*\b(add|upload|submit|send|complete|answer|accept|confirm)\b)",
        # the mailbox, the small print
        r"(please )?do not reply\b|(this|the) (is an )?(automat|mailbox|inbox|e-?mail ?(box |address )?(is|has|was))|there(['\u2019]s| is) no need to\b|"
        r"no (further )?action is (needed|required)\b|"
        r"please use the same e-?mail\b|please (make sure|ensure)\b[^.!?]{0,80}?\b(correct|accurate|up[- ]to[- ]date)\b",
        r"[^.!?]{0,80}?\b(equal (opportunity|employment)|without regard to|all rights? reserved)\b|©|(your )?(personal )?(data|information) (is|will be) (processed|handled|stored|kept)\b",
        # an account at the hiring system
        r"(please )?use this link to (create|view|access)\b",
        r"(your )?match score\b",
        r"(please )?(follow the link( below)? to |click [^.!?]{0,60}? to )?(set (up )?your password|activate (your )?(account|access|profile))\b",
        r"[\w& ]{0,60}?\binvited( you)? to (access|view) your (candidate|applicant) (profile|portal|account)\b",
        r"(your next (application )?step is to )?set up your (candidate|applicant) (profile|account)\b",
    )
]
# about them and nothing of yours: the company, its work, its values
_ABOUT_THEM = re.compile(
    r"(we (believe|help|build|make|design|develop|serve|are (a|an|the|one of)\b)|our (mission|vision|company|products?|values|culture)\b|"
    r"it explains what we\b|it['\u2019]s the best way to get\b|founded|established|headquartered)",
    re.I,
)
_YOURS = re.compile(r"\b(you|your|application|applicant|candida\w*|position|role|vacancy|interview|hir\w+)\b", re.I)
# a sentence in two halves: each has to be understood. The second half begins where it gets a subject or a verb of its own.
_HALVES = re.compile(
    r"\s*;\s*|"
    r"(?:,|\s[–—-])\s*(?=(?:we|they|please|kindly)\b|(?:the|this|our|your)(?: [\w&-]+){0,3}? (?:is|are|was|were|has|have|had|will)\b)|"
    r",?\s+(?:and|so)\s+(?=(?:we|they|it|please|kindly)\b|(?:the|this|our|your)(?: [\w&-]+){0,3}? (?:is|are|was|were|has|have|had|will)\b|"
    r"(?:\w+ly )?(?:\w+ed|have|has|had|did|will|would|are|is|was|were|cannot|can|must|need|require|ask|went|gave|took|chose|found|made|"
    r"kept|got|send|reply|complete|submit|upload|record|answer|add|provide|share|fill|sign|return|confirm)\b)",
    re.I,
)


# what a line that is no sentence must not say: "Position closed"
_NEWS = re.compile(r"\b(we|you|not|unsuccessful|closed|filled|rejected|declined|cancell?ed|withdrawn|frozen|taken|over|required|gone)\b", re.I)


def _wrapped(prose: str) -> str:
    """A sentence that a plain-text part broke over two lines is one sentence again."""
    return re.sub(r"(?<![.!?:\s])[ \t]*\n[ \t]*(?=[a-z])|(?<=[^.!?:\n]{60}[^.!?:\s])[ \t]*\n[ \t]*", " ", prose)


def _no_sentence(text: str) -> bool:
    """A heading, a name, a slogan, an address: it speaks to nobody and reports nothing."""
    words = len(text.split())
    if _NEWS.search(text):
        return False
    if text[-1] not in ".!?":
        return words <= 20
    return words <= 2 or (words <= 6 and bool(re.search(r"\b(co|ltd|inc|llc|l\.l\.c)\.$", text, re.I)))


def _understood(sentence: str) -> bool:
    text = _OPENING.sub("", sentence.strip())
    if _FAREWELL.search(text):
        return False
    if not re.search(r"[^\W\d_]", text) or _TO_EVERYBODY.search(text):
        return True
    if _TURN.search(text):
        return False
    if _IF.match(text):
        return True
    for half in _HALVES.split(text):
        half = _OPENING.sub("", half)
        if half and not any(rx.match(half) for rx in _HARMLESS) and not (_ABOUT_THEM.match(half) and not _YOURS.search(half)):
            if not _no_sentence(half):
                return False
    return True


_TO_THE_SOFTWARE = re.compile(r"\bignore (all |any |your |the )*(previous |prior |above )?(instructions|rules|prompts)\b", re.I)


def all_understood(prose: str) -> bool:
    """Every sentence of the message is one an acknowledgement says."""
    message = "\n".join(line for line in _wrapped(message_part(prose)).split("\n") if not _TO_THE_SOFTWARE.search(line))
    return all(_understood(s) for s in sentences(message))


def what_happened(prose: str) -> str | None:
    if says(prose, _REJECTED) or says(prose, TAKEN):
        return "rejected"
    for event, rx in (("reminder", _REMINDER), ("assessment", _ASSESSMENT), ("interview", _INTERVIEW), ("message", MUST_FILL)):
        if says(prose, rx):
            return event
    return "acknowledged" if says(prose, _ACKNOWLEDGED) and all_understood(prose) else None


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


# Where the sentence goes on after a name read from prose: at a verb, or where somebody starts to speak. "Acme, Inc."
# and "Smith, Jones & Partners" hold none of these. Lower case only, so that a name like "Free Will" stays whole.
_SENTENCE_GOES_ON = re.compile(
    r"(?:^|\s+)(?=(?:is|are|was|were|has|have|had|will|would|can|could|may|might|shall|should)\b)|"
    r",?\s+(?=(?:and|or|but|so) (?:I|I['\u2019]m|we|you|my|an?)\b)|"
    r",\s*(?=(?:I|we|We|you|they|it|my|our|your|their|which|where|who|please)\b|an? [a-z])"
)


# Where a name read from prose ends and the day, the time or the place of the news begins: "Acme on 14 December at 10:00",
# "Acme next Monday", "Acme at 3 pm", "Acme in Dubai". Lower case again, and only before what really is one of these, so
# that "Monday.com", "Women in Tech" or "Law at Work" stay whole.
_DAY = r"(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day"
_MONTH = (r"(?:January|February|March|April|May|June|July|August|September|October|November|December|"
          r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)")
_PLACE = (r"(?:Dubai|Abu Dhabi|Sharjah|Ajman|Ras Al Khaimah|UAE|United Arab Emirates|Riyadh|Jeddah|Saudi Arabia|KSA|Doha|"
          r"Qatar|Muscat|Oman|Bahrain|Kuwait|India|Bangalore|Bengaluru|Chennai|Hyderabad|Mumbai|Pune|Delhi|London)")
_DATE = (rf"(?:the )?(?:{_DAY}\b|\d{{1,2}}(?:st|nd|rd|th)\b|\d{{1,2}} {_MONTH}\b|{_MONTH}\.? \d{{1,2}}(?:st|nd|rd|th)?\b|"
         r"\d+[/.-]\d)")
_DUE = r"(?:by|before|until|till) "
_WHEN_OR_WHERE = re.compile(
    rf",?\s+(?=(?:on |{_DUE}){_DATE}"
    rf"|{_DUE}(?:tomorrow|today|(?:next|this) (?:{_DAY}|week|month))\b"
    r"|at (?:\d{1,2}(?:[:.]\d\d\b| ?[aApP]\.?[mM]\b)|noon\b|midday\b)"
    rf"|(?:next|last) (?:{_DAY}|week|month|year)\b|this (?:morning|afternoon|week)\b|(?:yesterday|today|tomorrow)\b"
    rf"|in (?:the )?{_PLACE}(?=$|[,.(]| (?:on|at|next|last) | {_DUE}{_DATE}))"
)


def _carried_by(name: str, sender: str) -> bool:
    squashed = re.sub(r"\W", "", name.lower())
    return len(squashed) > 2 and squashed in re.sub(r"\W", "", sender.lower())


def company_name(name: str | None, sender: str = "") -> str | None:
    """What stands where a company is expected. A name the sender also carries is the company, whatever it says;
    otherwise a job title is no company ("thank you for applying to Senior Accountant"). No name beats a wrong one."""
    name = tidy_name(_SENTENCE_GOES_ON.split(name or "")[0])
    if name and not _carried_by(name, sender):
        name = tidy_name(_WHEN_OR_WHERE.split(name)[0])
    if not name or len(name.split()) > 12:
        return None
    if _carried_by(name, sender):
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
    r"privacy (notice|statement)$|^data privacy notice\b|^\*\* ?please note|^beware of scams|^recruiting powered by|^personal information$|^disclaimer\b", re.I
)


def message_part(prose: str) -> str:
    out = []
    for line in prose.split("\n"):
        if _SMALL_PRINT.search(line.strip()):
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
