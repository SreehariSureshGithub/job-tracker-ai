"""Rules-first email classifier (spec section 7). Pure functions, no I/O.

Phrases are matched case-insensitively on WORD BOUNDARIES, so "test" never hits "latest" or "contest". Weak
single words ("interview", "test", "availability") carry a low weight on their own; phrases carry a high one.
The result is (classification, confidence). Confidence < 0.8, or two competing strong classes, means the rules are
not sure and the email should go to the AI fallback (step 6) - or wait as 'pending' when AI is unavailable.
"""
import re
from dataclasses import dataclass, field

from .mail_templates import is_known_sender
from .mail_templates.wording import MUST_FILL, TAKEN, all_understood
from .noise import is_advert, is_delivery_notice, is_noise_domain, is_noise_local, split_sender

CONFIDENT = 0.8  # at/above this, rules alone decide

MORE_THAN_THANKS = "more-than-thanks"  # a thank-you that also says something nobody here reads

# Classes whose emails are a real person (or at least employer) reacting to the application.
HUMAN_REPLY_CLASSES = frozenset({"Rejection", "Interview", "Assessment", "Recruiter Reply"})

# classification -> application status it implies (None = no status change)
STATUS_FOR_CLASS: dict[str, str | None] = {
    "Rejection": "Rejected",
    "Interview": "Interview Scheduled",
    "Assessment": "Moved to Next Stage",
    "Recruiter Reply": "Under Review",
    "Auto-ack": None,
    "Application Confirmation": None,
    "Irrelevant": None,
    "Unknown": None,
}


def _rx(phrase: str) -> re.Pattern[str]:
    """A phrase becomes a case-insensitive, word-bounded regex; spaces match any whitespace run.

    A phrase may contain regex syntax (e.g. "interview(s|ing)?"), so it is NOT escaped."""
    return re.compile(r"\b" + phrase.replace(" ", r"\s+") + r"\b", re.I)


_NOT = r"(?:will not|won'?t|are not|aren'?t|not)"  # "wont" without the apostrophe is common in real mail
_ADVANCE = r"(?:mov(?:e|ing)|proceed(?:ing)?|progress(?:ing)?|tak(?:e|ing)|go(?:ing)?)"

# (phrase, weight). >= CONFIDENT is a strong signal, below is weak. Apostrophes in the text are straightened first.
_RULES: dict[str, list[tuple[str, float]]] = {
    "Rejection": [
        ("not moving forward", 0.90),
        (r"will not (be )?(mov(e|ing)|proceed(ing)?) forward", 0.92),
        ("not selected", 0.90),
        ("did not select", 0.90),
        ("pursue other candidates", 0.92),
        ("regret to inform", 0.92),
        ("unfortunately", 0.65),  # on its own it is often boilerplate ("unfortunately we cannot reply to everyone")
        ("position has been filled", 0.90),
        (r"decided (that we will )?not to (move|proceed|continue|progress|pursue|take|shortlist)", 0.92),
        (rf"{_NOT} (be )?{_ADVANCE} (\w+ ){{0,3}}?(forward|further)", 0.92),
        (rf"({_NOT} be|aren'?t|are not) (progressing|proceeding)", 0.90),
        (rf"{_NOT} be(en)? able to (offer you|move (you |your application )?forward|(progress|proceed with) your application)", 0.90),
        (r"(you|your application)\b[^.!?]{0,40}?\b(unsuccessful|not (been )?successful)", 0.92),
        (r"(forward|ahead) with (other|another) (applicants?|candidates?|profiles?)", 0.92),
        (r"no longer (under|in) consideration", 0.92),
        (r"(role|vacancy) has (now |already )?been filled", 0.90),
        ("not be proceeding", 0.90),
        (r"no longer (being )?considered", 0.90),
        (r"unable to (offer|move forward|proceed)", 0.85),
    ],
    "Interview": [
        ("schedule a call", 0.85),
        (r"schedule (an |your |the )?interview", 0.92),
        (r"invite you to (an |a )?(interview|call|chat|meeting)", 0.92),
        ("calendly", 0.88),
        (r"book a (time|slot|call)", 0.85),
        ("interview invitation", 0.92),
        (r"(phone|video|initial|screening) (screen|call|interview)", 0.85),
        ("meet with", 0.60),
        ("your availability", 0.65),
        ("availability", 0.50),
        (r"interview(s|ing|ed)?", 0.55),
    ],
    "Assessment": [
        ("hackerrank", 0.92),
        ("codility", 0.92),
        ("hirevue", 0.92),
        ("online assessment", 0.92),
        (r"coding (challenge|test|assessment|exercise)", 0.92),
        (r"take-?home", 0.88),
        (r"technical (test|task|exercise|assessment)", 0.85),
        ("assignment", 0.60),
        ("assessment", 0.60),
        ("case study", 0.60),
        ("test", 0.50),
    ],
    "Auto-ack": [
        ("we have received your application", 0.92),
        ("we received your application", 0.92),
        ("we've received your application", 0.92),
        ("thank you for applying", 0.90),
        ("thanks for applying", 0.90),
        (r"application (has been )?received", 0.90),
        (r"your application (has been |was )?(successfully )?submitted", 0.88),
        ("thank you for your interest in", 0.82),
        # system mail about the application that is not a person replying (real cases the AI misread)
        (r"(candidate|applicant) (profile|portal|account)", 0.85),
        (r"set (up )?your password", 0.85),
        (r"activate (your )?(account|access|profile)", 0.85),
        ("match score", 0.85),
        (r"we will (review|be in touch|contact you)", 0.60),
    ],
    "Application Confirmation": [
        (r"your application was sent( to)?", 0.94),
        ("application submitted", 0.88),
        ("indeed application", 0.90),
        (r"you applied (to|for)", 0.85),
    ],
    "Irrelevant": [
        ("job alert", 0.88),
        (r"jobs? (you may|for you|picked for you|recommended)", 0.88),
        ("recommended jobs", 0.88),
        (r"new jobs? (in|for|matching|near)", 0.88),
        ("top job picks", 0.88),
        (r"weekly (digest|summary|roundup)", 0.85),
        ("newsletter", 0.85),
        (r"(people )?also viewed", 0.85),
        ("viewed your profile", 0.88),
        ("grow your network", 0.88),
        ("invitation to connect", 0.88),
        (r"people you may know", 0.88),
        ("i want to connect", 0.88),
        (r"verify your new device", 0.88),
        (r"(top )?\d* ?job matches", 0.88),
        (r"job.s expiring", 0.88),
        (r"apply now to", 0.85),
        (r"don.t forget to complete your application", 0.85),
        (r"your posts? got", 0.88),
        ("impressions", 0.80),
        ("recently posted", 0.85),
        (r"(is|are) hiring", 0.82),
        ("learning spotlight", 0.88),
        ("start your job search", 0.85),
        ("job shortlisted by you", 0.85),
        ("top employers", 0.85),
        ("your application was viewed", 0.85),
    ],
}

_COMPILED = {cls: [(_rx(p), w, p) for p, w in rules] for cls, rules in _RULES.items()}
# the two wordings the templates read too
_COMPILED["Rejection"].append((TAKEN, 0.92, "somebody else has the job"))
_COMPILED["Recruiter Reply"] = [(MUST_FILL, 0.92, "a form you must fill in")]

# Assessment vendors: mail from them is an assessment regardless of wording.
_ASSESSMENT_DOMAINS = ("hirevue", "hackerrank", "codility", "codesignal", "testgorilla", "mettl")
# A sentence containing one of these is hypothetical ("if you are shortlisted we will schedule an interview").
_CONDITIONAL = re.compile(r"\b(if|in case|in the event|unless|whether|should (you|we)|once)\b", re.I)
# a step that will come in a mail of its own is announced here, not asked for
_LATER = re.compile(
    r"(\bwill\b|'ll\b)[^.!?]*?\b(follow (separately|shortly|later|soon)|in due course|(in|by) (a )?(separate|another|follow[- ]?up|later) (e-?mail|message|mail)|"
    r"(another|a separate|a second|a follow[- ]?up) (e-?mail|message|mail|invitation))\b",
    re.I,
)
# An interview or a test is only news when somebody asks you to it: a mail that merely speaks of one decides nothing.
_INVITES = re.compile(
    r"\b(invit(e|es|ed|ing|ation)|you (are|have been)( \w+)? (short[- ]?listed|selected)|(would|'d) (like|love) (you )?to|calendly|"
    r"(please|kindly) (complete|take|do|sit|attend|book|schedule|choose|select|join|confirm|record|start|attempt|finish|use|pick|share|let)|"
    r"(can|could|would|are) you|your availability|let (us|me) know|(want|wish) to (meet|speak|interview|talk)|"
    r"look(ing)? forward to (meeting|speaking|seeing)|(is|has been) (scheduled|confirmed|booked|arranged)|"
    r"(complete|take) (the|this|your|our)|(complete|take|book|schedule|start|record|finish)\b[^.!?]{0,60}\b(by|before|within))\b",
    re.I,
)
# a step somebody may take, or that is still to come in a mail of its own
_MAYBE = re.compile(
    r"\b(may|might) (be |also |then )?(call|contact|invite|ask|reach|get|schedule|arrange|send|receive|e-?mail|phone)|"
    r"\bfollows? (in|by) (a |an )?(separate|another|follow[- ]?up|later)\b",
    re.I,
)
_ASKED_NOW = re.compile(
    r"\b(invit(e|ing) you|you are invited|we would like|your availability|please (complete|book|schedule|choose|select|share|confirm))\b", re.I
)
_DOWNGRADED = {"Rejection", "Interview", "Assessment", "Recruiter Reply"}
_CONDITIONAL_WEIGHT = 0.55
# an employer may sign off with its newsletter: that word alone does not hide a mail that speaks of your application
_OF_YOURS = re.compile(r"\b(your (job )?(application|candidacy)|you(['\u2019]ve| have)? applied|applying (to|for))\b", re.I)
_CONFIRMING_DOMAINS = ("linkedin.com", "indeed.com", "indeedapply.com")


# A request or a question put to you: whatever else the mail says, it waits for an answer.
_REQUEST = re.compile(
    r"\b(could|can|would|will) you (please |kindly )?(share|send|provide|confirm|tell|let|fill|complete|attach|reply|advise)\b|"
    r"\b(please|kindly) (share|send|provide|confirm|reply|respond|advise|fill|complete|attach|book|choose|select|answer|"
    r"let (us|me) know)\b|"
    r"\b(are|do|did|have|can|would|will|could) you\b[^.!?]{0,160}\?|"
    r"\b(what|when|how much|how soon)\b[^.!?]{0,100}\byour\b[^.!?]{0,100}\?|"
    r"\blet (us|me) know (your|when|if you|whether)\b",
    re.I,
)


# "For any updates, please reply to this e-mail" stands under every automated acknowledgement.
_STANDING_OFFER = re.compile(
    r"\bfor (any|more|further) (updates?|questions?|queries|enquiries|inquiries|concerns?|information|details|assistance|"
    r"help|clarifications?)\b",
    re.I,
)


def asking_sentence(text: str | None) -> str | None:
    """The first sentence that asks you to do or tell something, as written. "If you have questions, please let us
    know" asks nothing."""
    for sentence in re.split(r"(?<=[.!?])\s+|\n\s*\n", text or ""):
        m = _REQUEST.search(sentence)
        if m and not _CONDITIONAL.search(sentence[: m.start()]) and not _STANDING_OFFER.search(sentence):
            return sentence
    return None


def asks_something(text: str | None) -> bool:
    return asking_sentence(text) is not None


@dataclass
class Classification:
    classification: str
    confidence: float
    conflict: bool = False
    hits: list[str] = field(default_factory=list)

    @property
    def confident(self) -> bool:
        return self.confidence >= CONFIDENT and not self.conflict

    @property
    def status(self) -> str | None:
        return STATUS_FOR_CLASS.get(self.classification)

    @property
    def is_human_reply(self) -> bool:
        return self.classification in HUMAN_REPLY_CLASSES


def _announced(sentence: str) -> bool:
    """Conditional, possible or still to come: nothing is asked of you by this sentence."""
    return bool(_CONDITIONAL.search(sentence) or _MAYBE.search(sentence)
                or (_LATER.search(sentence) and not _ASKED_NOW.search(sentence)))


def _split(text: str) -> list[str]:
    text = text.replace("\u2019", "'").replace("\u2018", "'")
    return [x for x in re.split(r"(?<=[.!?])\s+|\n\s*\n", text) if x.strip()]


def invites(text: str | None) -> bool:
    return any(_INVITES.search(s) and not _announced(s) for s in _split(text or ""))


def _scan(text: str) -> dict[str, list[tuple[float, str]]]:
    """Rule hits per class. A hit inside a conditional sentence counts as a weak signal only; the same phrase
    stated plainly elsewhere keeps its full weight."""
    best: dict[tuple[str, str], float] = {}
    invited = invites(text)
    for sentence in _split(text):
        conditional = _announced(sentence)
        for cls, rules in _COMPILED.items():
            for rx, w, p in rules:
                if rx.search(sentence):
                    if conditional and rx is TAKEN:  # "if the position is filled ..." says nothing at all
                        continue
                    if (conditional and cls in _DOWNGRADED) or (not invited and cls in ("Interview", "Assessment")):
                        w = min(w, _CONDITIONAL_WEIGHT)
                    key = (cls, p)
                    best[key] = max(best.get(key, 0.0), w)
    found: dict[str, list[tuple[float, str]]] = {}
    for (cls, p), w in best.items():
        found.setdefault(cls, []).append((w, p))
    return {cls: sorted(h, reverse=True) for cls, h in found.items()}


# Weak signals that become a decision when two distinct ones agree (e.g. "unfortunately" + "regret").
_CORROBORATED = {"Rejection": (0.6, 0.82)}  # class -> (min weight of each hit, resulting score)


def _score(cls: str, hits: list[tuple[float, str]]) -> float:
    """Best hit, plus a small boost per extra strong hit (agreeing evidence), capped."""
    best = hits[0][0]
    if best >= CONFIDENT:
        extra = sum(1 for w, _ in hits[1:] if w >= CONFIDENT)
        return min(0.97, best + 0.03 * extra)
    need = _CORROBORATED.get(cls)
    if need and sum(1 for w, _ in hits if w >= need[0]) >= 2:
        return need[1]
    return best


def sender_domain(from_address: str | None) -> str:
    m = re.search(r"@([\w.-]+)", from_address or "")
    return m.group(1).lower() if m else ""


def classify(subject: str | None, body: str | None, from_address: str | None = None) -> Classification:
    if is_delivery_notice(from_address):  # whatever it quotes, the mail system is not answering the application
        return Classification("Irrelevant", 0.95, hits=["delivery-notice"])
    text = f"{subject or ''}\n\n{body or ''}"  # blank line: the subject is its own sentence
    # selling words drop a mail only when nobody is asked to anything and no hiring system sends it
    if is_advert(text) and not invites(text) and not is_known_sender(from_address):
        return Classification("Irrelevant", 0.9, hits=["advert"])
    found = _scan(text)
    domain = sender_domain(from_address)

    if any(d in domain for d in _ASSESSMENT_DOMAINS):
        found.setdefault("Assessment", []).insert(0, (0.92, f"sender:{domain}"))
    local, _ = split_sender(from_address)
    noise_sender = is_noise_domain(domain) or is_noise_local(local)
    if noise_sender:
        found.setdefault("Irrelevant", []).insert(0, (0.9, f"sender:{domain}"))

    scores = {cls: _score(cls, h) for cls, h in found.items()}
    strong = {c: s for c, s in scores.items() if s >= CONFIDENT}
    hits = [p for h in found.values() for _, p in h]

    # Noise senders (job-alert mailers) are irrelevant unless the text carries a strong employer signal.
    employer_strong = {c: s for c, s in strong.items() if c != "Irrelevant"}
    if not employer_strong and (noise_sender or "Irrelevant" in strong):
        newsletter = [p for w, p in found.get("Irrelevant", []) if w >= CONFIDENT] == ["newsletter"]
        yours = newsletter and _OF_YOURS.search(text) and not is_advert(text)
        if not noise_sender and (invites(text) or yours):  # "you are invited ..., see our newsletter": not to be dropped
            return Classification("Unknown", 0.5, hits=hits)
        return Classification("Irrelevant", max(strong.get("Irrelevant", 0), 0.9 if noise_sender else 0), hits=hits)

    if employer_strong:
        # Real replies outrank boilerplate acknowledgements that may sit underneath them. Rejection text usually
        # mentions the interview it follows, but only a STRONG rival class counts as a conflict.
        human = sorted(
            ((c, s) for c, s in employer_strong.items() if c in HUMAN_REPLY_CLASSES), key=lambda kv: kv[1], reverse=True
        )
        if human:
            top_cls, top_score = human[0]
            if len(human) > 1:
                return Classification(top_cls, 0.5, conflict=True, hits=hits)
            return Classification(top_cls, top_score, hits=hits)
        # Only boilerplate: LinkedIn/Indeed saying the application went out is a Confirmation, an ATS an Auto-ack.
        top_cls, top_score = max(employer_strong.items(), key=lambda kv: kv[1])
        on_board = any(domain == d or domain.endswith("." + d) for d in _CONFIRMING_DOMAINS)
        cls = "Application Confirmation" if (on_board or top_cls == "Application Confirmation") else "Auto-ack"
        # an employer's mail that thanks you and says something more nobody here reads is not just an acknowledgement
        if not on_board and not all_understood(text):
            return Classification("Unknown", 0.5, hits=[*hits, MORE_THAN_THANKS])
        return Classification(cls, top_score, hits=hits)

    # Only weak signals (or none).
    weak = {c: s for c, s in scores.items() if c != "Irrelevant"}
    if weak:
        cls, s = max(weak.items(), key=lambda kv: kv[1])
        return Classification(cls, s, hits=hits)
    return Classification("Unknown", 0.3, hits=hits)
