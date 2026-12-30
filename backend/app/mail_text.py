"""Turn a raw email into clean text, and clean text into a short summary. Pure functions, no I/O.

Bodies are never stored: only the summary produced here is persisted.
"""
import re
import unicodedata
from html import unescape
from html.parser import HTMLParser

from . import code_words

MAX_BODY_CHARS = 4000  # what the classifier looks at; Gemini (step 6) gets a further-trimmed slice
_INVISIBLE = {chr(0x034F), chr(0x00AD)}  # combining grapheme joiner, soft hyphen (category Cf covers the zero-width ones)

_BLOCK_TAGS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table", "blockquote"}
_SKIP_TAGS = {"script", "style", "head", "title"}


# ---- what a reader of the HTML actually sees -----------------------------------------------------------------------
_VOID_TAGS = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_CELL_OR_PARAGRAPH = frozenset({"p", "td", "th"})
_ZERO = re.compile(r"0+(\.0+)?(px|pt|em|rem|%)?")
_FAR_OFF = re.compile(r"-\d{3,}(\.\d+)?(px|pt|em)?")


def _style(attrs: dict) -> dict[str, str]:
    out = {}
    for declaration in (attrs.get("style") or "").lower().split(";"):
        name, _, value = declaration.partition(":")
        out[name.strip()] = value.replace("!important", "").strip()
    return out


def _removed(attrs: dict, style: dict[str, str]) -> bool:
    """The element and everything in it is not shown, whatever its children say."""
    clipped = "hidden" in style.get("overflow", "") and any(_ZERO.fullmatch(style.get(x, "")) for x in ("max-height", "height"))
    off_page = style.get("position") in ("absolute", "fixed") and any(_FAR_OFF.fullmatch(style.get(x, "")) for x in ("left", "top"))
    return ("hidden" in attrs or clipped or off_page or style.get("display") == "none"
            or bool(_ZERO.fullmatch(style.get("opacity", ""))) or bool(_FAR_OFF.fullmatch(style.get("text-indent", ""))))


class Visibility:
    """Follows the open elements of an HTML mail and says whether text here is shown. A sender can put any sentence into
    hidden text, so it is never read. A size of nothing and `visibility` can be undone by an element inside: layouts set
    a size of 0 on a table cell to close gaps and give the text in it its own size."""

    def __init__(self) -> None:
        self._open: list[tuple[str, bool, bool, bool]] = []  # (tag, removed, no size, invisible), children included

    def reset(self) -> None:
        self._open = []

    @property
    def shown(self) -> bool:
        return not self._open or not any(self._open[-1][1:])

    def start(self, tag: str, attrs, removed: bool = False) -> None:
        # a paragraph or cell that was never closed ends where the next one starts
        if tag in ("td", "th", "tr", "p", "div", "table") and self._open and self._open[-1][0] in _CELL_OR_PARAGRAPH:
            if tag in ("td", "th", "tr") or self._open[-1][0] == "p":
                self._open.pop()
        if tag in _VOID_TAGS:
            return
        a = dict(attrs)
        style = _style(a)
        _, gone, small, unseen = self._open[-1] if self._open else ("", False, False, False)
        if size := style.get("font-size"):
            small = bool(_ZERO.fullmatch(size))
        if seen := style.get("visibility"):
            unseen = seen in ("hidden", "collapse")
        self._open.append((tag, gone or removed or _removed(a, style), small, unseen))

    def end(self, tag: str) -> None:
        if any(t == tag for t, *_ in self._open):  # a stray end tag closes nothing
            while self._open.pop()[0] != tag:
                pass


class _Text(HTMLParser):
    def __init__(self, visible_only: bool) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self._quote = 0
        self._seen = Visibility() if visible_only else None

    def handle_starttag(self, tag, attrs):
        if self._seen:
            if tag == "body":
                self._seen.reset()
            self._seen.start(tag, attrs)
        if tag in _SKIP_TAGS:
            self._skip += 1
        # Gmail wraps quoted history in <div class="gmail_quote"> / <blockquote>: drop it.
        if tag == "blockquote":
            self._quote += 1
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self._seen:
            self._seen.end(tag)
        if tag in _SKIP_TAGS and self._skip:
            self._skip -= 1
        if tag == "blockquote" and self._quote:
            self._quote -= 1
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip and not self._quote and (not self._seen or self._seen.shown):
            self.parts.append(data)


def html_to_text(html: str, *, visible_only: bool = False) -> str:
    """`visible_only` for reading a mail; everything for finding what has to be masked in it."""
    p = _Text(visible_only)
    try:
        p.feed(html)
        p.close()
    except Exception:  # malformed markup: fall back to a crude tag strip
        return unescape(re.sub(r"<[^>]+>", " ", html))
    return "".join(p.parts)


# "On Tue, 3 Nov 2026 at 10:00, Name <a@b.c> wrote:" (possibly wrapped over two lines) and friends.
_QUOTE_HEADERS = [
    re.compile(r"^\s*On .{0,200}?wrote:\s*$", re.I | re.S),
    re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}", re.I),
    re.compile(r"^\s*-{2,}\s*Forwarded message\s*-{2,}", re.I),
    re.compile(r"^\s*From:\s.+", re.I),  # Outlook-style header block starts a quoted section
    re.compile(r"^\s*_{5,}\s*$"),
]
_SIGNATURE_START = [
    re.compile(r"^--\s*$"),
    re.compile(r"^\s*Sent from my (iPhone|iPad|Android|Galaxy|Samsung|mobile)", re.I),
    re.compile(r"^\s*Get Outlook for", re.I),
]
_FOOTER_HINT = re.compile(
    r"(unsubscribe|manage (your )?(email )?(preferences|notifications)|you are receiving this|"
    r"this email was sent to|privacy policy|view (this )?email in (your )?browser)",
    re.I,
)


def strip_quotes_and_signature(text: str) -> str:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    for i, line in enumerate(lines):
        if line.lstrip().startswith(">"):
            continue
        if any(rx.match(line) for rx in _SIGNATURE_START):
            break
        # an "On ... wrote:" header can wrap onto the next line
        joined = line + " " + (lines[i + 1] if i + 1 < len(lines) else "")
        is_on_header = line.lstrip().startswith("On ") and (
            _QUOTE_HEADERS[0].match(line.strip()) or _QUOTE_HEADERS[0].match(joined.strip())
        )
        if any(rx.match(line) for rx in _QUOTE_HEADERS[1:]) or is_on_header:
            break
        if _FOOTER_HINT.search(line) and len(out) > 2:
            break
        out.append(line)
    return "\n".join(out)


_SMALL_PRINT = re.compile(
    r"unsubscribe|you are receiving|this (e-?mail|message) was (sent|intended)|learn why we included|privacy (policy|notice)|"
    r"manage (your )?(e-?mail )?(preferences|notifications)|view (this )?e-?mail in (your )?browser|all rights reserved|©",
    re.I,
)


def _only_small_print(text: str) -> bool:
    """A plain part that holds no message: nothing, or a heading and a footer, the message being in the HTML part only.
    A person's mail, however short, has a sentence of its own or no footer."""
    lines = [re.sub(r"https?://\S+", " ", x).strip() for x in strip_quotes_and_signature(text).split("\n")]
    own = [x for x in lines if re.search(r"[^\W_]", x) and not _SMALL_PRINT.search(x)]
    if not own:
        return True
    had_footer = any(_SMALL_PRINT.search(x) for x in lines)
    return had_footer and len(" ".join(own)) < 200 and not any(re.search(r"[.!?](\s|$)", x) for x in own)


# A link, with or without "http": its path carries tracking tokens. Without "http" it takes a path to be one ("www.x.y/..."),
# and without "www" a number in the path too, so that "Node.js/React" and "ASP.NET/C#" stay words.
_PATH_END = r"(?:\S*[^\s.,;:!?)\]>\"'])?"
_BARE_LINK = re.compile(
    rf"(?<![\w@./-])(?:www\.[\w.-]+\.[a-z]{{2,}}/{_PATH_END}|"
    rf"(?:[\w-]+\.)+(?:com|net|org|io|ly|ae|co|in|me|app|link|example)/(?=\S*\d){_PATH_END})"
)
LINK = re.compile(rf"https?://\S*[^\s.,;:!?)\]>\"']|{_BARE_LINK.pattern}")


def clean_body(raw_text: str | None, raw_html: str | None) -> str:
    """Plain text preferred; the HTML is converted when the plain part is missing or is only a footer. Quotes,
    signatures and footers removed, whitespace collapsed."""
    text = raw_text or ""
    if not text.strip() or (raw_html and _only_small_print(text)):
        text = html_to_text(raw_html or "", visible_only=True).strip() or text
    text = "".join(c for c in text if c not in _INVISIBLE and unicodedata.category(c) != "Cf")  # zero-width padding
    text = strip_quotes_and_signature(text)
    text = re.sub(r"https?://\S+", " ", text)  # tracking URLs are noise for classification
    text = _BARE_LINK.sub(" ", text)
    text = re.sub(r"^[ \t]*[-=_*~#]{3,}[ \t]*$", "", text, flags=re.M)  # separator lines ("-------", "=====")
    text = re.sub(r"[-=_*~]{3,}", " ", text)  # separator runs glued to text
    text = re.sub(r"[ \t ​]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text).strip()
    return text[:MAX_BODY_CHARS]


_GREETING = re.compile(r"^(hi|hello|dear|hey|good (morning|afternoon|evening)|greetings)\b[^.!?]{0,60}[,:]?\s*$", re.I)
_BOILERPLATE = re.compile(
    r"^(please do not reply|this is an automated|do not reply to this|powered by|©|copyright)", re.I
)


def summarize(clean: str, max_sentences: int = 2, max_chars: int = 280) -> str:
    """First 1-2 meaningful sentences of the cleaned body."""
    sentences: list[str] = []
    for para in re.split(r"\n+", clean):
        para = para.strip()
        if not para or _GREETING.match(para) or _BOILERPLATE.match(para):
            continue
        for s in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", para):
            s = s.strip()
            if len(s) < 15 or sum(c.isalpha() for c in s) < 8 or _GREETING.match(s) or _BOILERPLATE.match(s):
                continue
            sentences.append(s)
            if len(sentences) >= max_sentences:
                break
        if len(sentences) >= max_sentences:
            break
    out = " ".join(sentences)
    if len(out) > max_chars:
        out = out[: max_chars - 1].rsplit(" ", 1)[0] + "…"
    return out


# ---- one-time codes --------------------------------------------------------------------------------------------
# A code is only looked for near words that announce one, so job references, years, salaries and phone numbers in
# ordinary mail stay readable.

CODE_MASK = "******"
_CODE_CUE = re.compile(
    r"\b(?:verification|security|confirmation|authentication|authori[sz]ation|access|log[- ]?in|sign[- ]?in|one[- ]?time|"
    r"temporary)[- ]+(?:pass[- ]?code|code|password|pin|token)\b"
    r"|\botp\b|\bpass[- ]?code\b|\byour pin\b"
    r"|\b(?:your|interview|meeting|entry)\s+(?:\w+\s+)?pin\b(?![ -]?code)"
    r"|\b(?:your|this|the|following)\s+(?:(?!pin\b|job\b|postal\b|zip\b|area\b|country\b|reference\b|promo\b|discount\b|"
    r"dress\b|source\b|error\b)\w+\s+)?code\b(?!\s+of)"
    r"|(?<!job )(?<!postal )(?<!zip )(?<!area )(?<!country )(?<!reference )(?<!ref )(?<!promo )(?<!discount )(?<!dress )"
    r"(?<!source )(?<!error )(?<!pin )\bcode\s*(?::|\bis\b)",
    re.I,
)
_USE_CODE = re.compile(r"(?<![\w-])(\d{4,8}) to (?:confirm|verify) your (?:identity|e-?mail|account)\b", re.I)
# "Enter 123456 on the sign-in page", "Use 123456 to log in": no word says "code"
_SIGN_IN_WITH = re.compile(
    r"\b(?:enter|use|type|input)\s+(?!(?:19|20)\d\d\b)(\d{4,8})\s+(?:[\w-]+\s+){0,5}?"
    r"(?:(?:log|sign)[- ]?(?:in|on)\b|(?:confirm|verify|prove|continue)\b)", re.I
)
# "Type these characters to prove your identity", and the code alone on a line further down
_PROVE_IT = re.compile(
    r"\b(?:prove|confirm|verify) (?:your identity|(?:that )?it(?: i|'|\u2019)s (?:really )?you)\b|"
    r"\b(?:type|enter|use|copy) (?:these|this|the following|the) (?:characters|digits|number|code)\b", re.I
)
_BARE_CODE_LINE = re.compile(
    r"^[ \t]*(\d{4,8}|\d{3}[ -]\d{3}|(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{5,10})[ \t\r]*$", re.M
)
# the words of a mail that lets you in somewhere, as opposed to one that happens to hold a code
_LETS_YOU_IN = re.compile(
    r"\b(?:log|sign)(?:ging|ing)?[- ]?(?:in|on)\b|\b(?:your identity|it(?: i|'|\u2019)s (?:really )?you|one[- ]?time|pass[- ]?code|otp)\b|"
    r"\b(?:verification|security|access|confirmation|authentication|log[- ]?in|sign[- ]?in)[- ](?:code|password|pin|token)\b|"
    r"\b(?:your|the|this) code\b|\byour (?:\w+ )?pin\b", re.I
)
_CODE_BEFORE, _CODE_AFTER = 70, 250  # how far from the announcing words a code can sit
_CODE_GIVEN = re.compile(r"\b(?:code|otp|pin|password)\s*(?:is|:)\s*$", re.I)  # "your code is <here>"
_DIGIT_CODE = re.compile(
    r"(?<![\w.,+#/$-])(?<!\d )(?:\d{3}[ -]\d{3}|\d{4,8}|(?:\d[ \t\n]+){3,7}\d)(?![\w/]|[.,-]\d| \d)"
)
_MIXED_CODE = re.compile(r"(?<![\w.@#/$-])[A-Za-z0-9]{6,10}(?![\w@/-]|\.\w)")
_LETTER_CODE_LINE = re.compile(r"^[ \t]*([A-Za-z]{6,10})[ \t]*$", re.M)  # "kTqRzWmB" alone on its line
_NOT_A_CODE_BEFORE = re.compile(
    r"(?:\b(?:job|req|requisition|ref|reference|vacancy|ticket|order|id|no|number)\s*[.:#]?|\b(?:AED|USD|INR|SAR)|"
    r"(?<=\s)[-\u2013\u2014|]|\()\s*$",  # "Analyst - 4821", "Analyst (4821)": the number in a job title
    re.I,
)
_NOT_A_CODE_AFTER = re.compile(r"\s*(?:AED|USD|INR|SAR)\b", re.I)


# A short mail about getting in, with a code standing on its own: after "is" or a colon, or alone on a line.
_GETTING_IN = re.compile(
    r"\b(log(ging)?[- ]?in|sign(ing)?[- ]?in|password|passcode|device|verify|verification|identity|one[- ]time|otp|access|"
    r"let (it|you) in|valid for|works once|expires in)\b", re.I
)
_SHORT_MAIL = 800
_ALONE = r"(\d{4,8}|\d{2,4}(?:[ -]\d{2,4}){1,3}|[A-Z0-9]{2,6}(?:-[A-Z0-9]{2,6}){1,3}|(?=[A-Z]*\d)(?=\d*[A-Z])[A-Z0-9]{5,10})"
_STANDING_ALONE = re.compile(
    rf"(?:^|(?::|\b(?:is|code|key|number|pin|password|enter|use|(?:key|type|punch) in))[ \t]+){_ALONE}(?=[ \t]*[.!]?[ \t\r]*(?:$|[A-Z]))",
    re.M,
)
_ABOUT_A_RECORD = re.compile(  # the number of something, not a code: "reference 55812", "candidate number: 88123"
    r"\b(job|req|requisition|ref|reference|vacancy|ticket|order)\b[^.!?\n]{0,20}$|"
    r"\b(application|employee|candidate|phone|mobile|tel)\b( (number|no\.?|id))?( is)?[\s:#.]*$|"
    r"\b(pin ?code|post(al)? ?code|zip( code)?)\b( is)?[\s:#.-]*$", re.I  # part of an address
)
# What is named right before the value: "Password: <it>", "OTP <it>", "confirm your identity: <it>"
_ANNOUNCES = (
    r"(?:(?:verification|security|confirmation|authentication|authori[sz]ation|access|log[- ]?in|sign[- ]?in|one[- ]?time|"
    r"temporary)[- ]+(?:pass[- ]?code|code|password|pin|token)|pass[- ]?word|pass[- ]?code|otp|(?:confirm|verify) your identity)"
)
_ANNOUNCED = re.compile(rf"\b{_ANNOUNCES}\b[ \t]*(?:\bis\b[ \t]*:?|:|=)[ \t\r\n]*(\S{{4,64}})", re.I)
_PREFIXED = (  # "G-482913": the shape of a requisition number too, so only where it is named as the code
    re.compile(rf"\b{_ANNOUNCES}\b[ \t]*(?:\bis\b|:|=)?[ \t\r\n]*((?-i:[A-Z]{{1,3}})-\d{{4,8}})(?![\w-])", re.I),
    re.compile(r"(?<![\w-])([A-Z]{1,3}-\d{4,8}) is your (?:(?!reference\b|job\b|application\b|ticket\b|order\b)[\w-]+ ){0,3}?"
               r"(?:code|otp|pin|password)\b"),
)
_CAPITALS_NOT_A_CODE = frozenset(
    "ABOVE ATTACHED BELOW CHANGED CONFIDENTIAL ENCLOSED EXPIRED HIDDEN IMPORTANT INVALID PASSWORD PENDING PROTECTED "
    "REQUIRED UNCHANGED UPDATED WARNING".split()
)


def _announced_secrets(text: str) -> set[str]:
    """Passwords and codes that do not look like numbers: taken only from right behind the words that name them, and only
    if they could not be an ordinary word ("Password: reset it here" says nothing secret)."""
    found = set()
    for m in _ANNOUNCED.finditer(text):
        value = m.group(1).strip("\"'()[]*<>.,;:!?")
        if len(value) < 4 or "://" in value or value.startswith("www.") or re.search(r"@[\w-]+\.", value):
            continue
        letters, digits = re.search(r"[A-Za-z]", value), re.search(r"\d", value)
        if digits and letters:
            secret = not re.fullmatch(r"\d+[- ]?(?:st|nd|rd|th|h|hrs?|hours?|mins?|minutes?|days?|digits?|characters?)", value)
        elif digits:
            secret = value.isdigit() and len(value) <= 10 and not re.fullmatch(r"(19|20)\d\d", value)
        else:
            alone = not text[m.end(1) :].split("\n", 1)[0].strip(" \t\r.,;:!)")
            secret = bool(
                re.search(r"[!#$%^&*+~]", value)
                or re.search(r"[a-z][A-Z]", value)  # "kTqRzW"
                or (alone and re.fullmatch(r"[A-Z]{6,12}", value) and value not in _CAPITALS_NOT_A_CODE)
            )
        if secret:
            found.add(value)
    return found


def _lone_codes(text: str) -> set[str]:
    if len(text) > _SHORT_MAIL or not _GETTING_IN.search(text):
        return set()
    return {
        m.group(1) for m in _STANDING_ALONE.finditer(text)
        if 4 <= sum(c.isalnum() for c in m.group(1)) <= 10 and sum(c.isdigit() for c in m.group(1)) >= 2
        and not re.fullmatch(r"(19|20)\d\d", m.group(1)) and not _ABOUT_A_RECORD.search(text[: m.start(1)])
    }


def _right_after(text: str, word: "re.Match[str]") -> str:
    """The rest of the sentence behind a word for a code, as far as one stands there."""
    return re.split(r"[!?;\n\u3002\u0964]|\.(?=\s)", text[word.end() : word.end() + 60])[0]


def _codes_elsewhere(text: str, cue: "re.Pattern[str]" = code_words.LIKELY) -> set[str]:
    """Codes announced in another language."""
    found = set()
    if not text.isupper():
        for word in code_words.SURE.finditer(text):  # "Ihr Best\u00e4tigungscode ist KTQRWM", "... to 2031"
            behind = _right_after(text, word)
            if m := code_words.CAPITALS.search(behind):
                found.add(m.group())
            if (m := re.search(r"(?<!\d)(?:19|20)\d\d(?!\d)", behind)) and not code_words.NOT_A_CODE.search(behind[: m.start()]):
                found.add(m.group())
    for word in cue.finditer(text):
        lo, hi = max(0, word.start() - _CODE_BEFORE), min(len(text), word.end() + _CODE_AFTER)
        for pattern in (code_words.NUMBER, code_words.MIXED):
            for m in pattern.finditer(text, lo, hi):
                lead = text[max(0, m.start() - 40) : m.start()]
                year = re.fullmatch(r"(19|20)\d\d", m.group()) and not re.search(r"[:：]\s*$", lead)
                if not year and sum(c.isalnum() for c in m.group()) >= 4 and not code_words.NOT_A_CODE.search(lead):
                    found.add(m.group())
    return found


def find_codes(text: str | None) -> set[str]:
    """The one-time codes in a piece of text, exactly as written there."""
    t = re.sub(r"https?://\S+", " ", text or "")
    found: set[str] = {m.group(1) for rx in (_USE_CODE, _SIGN_IN_WITH, *_PREFIXED) for m in rx.finditer(t)}
    found |= _lone_codes(t) | _announced_secrets(t) | _codes_elsewhere(t)
    if prove := _PROVE_IT.search(t):
        found.update(c for c in _BARE_CODE_LINE.findall(t, prove.start()) if not re.fullmatch(r"(19|20)\d\d", c))
    for cue in _CODE_CUE.finditer(t):
        lo, hi = max(0, cue.start() - _CODE_BEFORE), min(len(t), cue.end() + _CODE_AFTER)
        for m in _DIGIT_CODE.finditer(t, lo, hi):
            code, lead = m.group(), t[max(0, m.start() - 30) : m.start()]
            if _NOT_A_CODE_BEFORE.search(lead) or _NOT_A_CODE_AFTER.match(t, m.end()):
                continue
            if re.fullmatch(r"(19|20)\d\d", code) and not _CODE_GIVEN.search(lead):
                continue  # a year
            found.add(code)
        for m in _MIXED_CODE.finditer(t, lo, hi):
            code = m.group()
            if re.search(r"\d", code) and re.search(r"[A-Za-z]", code) and not re.fullmatch(r"\d+(st|nd|rd|th)", code):
                found.add(code)
        for m in _LETTER_CODE_LINE.finditer(t, cue.end(), hi):
            word = m.group(1)
            if sum(c.isupper() for c in word[1:]) >= 2 and not word.isupper():
                found.add(word)
    return found


def delivers_a_code(text: str) -> bool:
    """A code to get in somewhere with. Whether the mail is about something else as well is the caller's question."""
    if len(text) <= _SHORT_MAIL and not code_words.ABOUT_A_JOB.search(text) and _codes_elsewhere(text, code_words.SURE):
        return True
    lets_you_in = _LETS_YOU_IN.search(text) or _SIGN_IN_WITH.search(text) or _GETTING_IN.search(text)
    return bool(lets_you_in) and bool(find_codes(text))


def redact_codes(text: str, codes: set[str]) -> str:
    """Every occurrence of the given codes replaced, wherever it sits (also inside markup and links)."""
    for code in sorted(codes, key=len, reverse=True):
        text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])", CODE_MASK, text)
    return text


def mask_codes(text: str) -> str:
    """One-time codes -> ******."""
    return redact_codes(text, find_codes(text))
