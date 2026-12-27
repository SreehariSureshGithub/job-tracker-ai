"""Turn a raw email into clean text, and clean text into a short summary. Pure functions, no I/O.

Bodies are never stored: only the summary produced here is persisted.
"""
import re
import unicodedata
from html import unescape
from html.parser import HTMLParser

MAX_BODY_CHARS = 4000  # what the classifier looks at; Gemini (step 6) gets a further-trimmed slice
_INVISIBLE = {chr(0x034F), chr(0x00AD)}  # combining grapheme joiner, soft hyphen (category Cf covers the zero-width ones)

_BLOCK_TAGS = {"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table", "blockquote"}
_SKIP_TAGS = {"script", "style", "head", "title"}


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self._quote = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip += 1
        # Gmail wraps quoted history in <div class="gmail_quote"> / <blockquote>: drop it.
        if tag == "blockquote":
            self._quote += 1
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in _SKIP_TAGS and self._skip:
            self._skip -= 1
        if tag == "blockquote" and self._quote:
            self._quote -= 1
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip and not self._quote:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    p = _Text()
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


def clean_body(raw_text: str | None, raw_html: str | None) -> str:
    """Plain text preferred; the HTML is converted when the plain part is missing or is only a footer. Quotes,
    signatures and footers removed, whitespace collapsed."""
    text = raw_text or ""
    if not text.strip() or (raw_html and _only_small_print(text)):
        text = html_to_text(raw_html or "").strip() or text
    text = "".join(c for c in text if c not in _INVISIBLE and unicodedata.category(c) != "Cf")  # zero-width padding
    text = strip_quotes_and_signature(text)
    text = re.sub(r"https?://\S+", " ", text)  # tracking URLs are noise for classification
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
    r"|\botp\b|\bpass[- ]?code\b"
    r"|\b(?:your|this|the|following)\s+(?:(?!job\b|postal\b|zip\b|area\b|country\b|reference\b|promo\b|discount\b|"
    r"dress\b|source\b|error\b)\w+\s+)?code\b(?!\s+of)"
    r"|(?<!job )(?<!postal )(?<!zip )(?<!area )(?<!country )(?<!reference )(?<!ref )(?<!promo )(?<!discount )(?<!dress )"
    r"(?<!source )(?<!error )\bcode\s*(?::|\bis\b)",
    re.I,
)
_USE_CODE = re.compile(r"(?<![\w-])(\d{4,8}) to (?:confirm|verify) your (?:identity|e-?mail|account)\b", re.I)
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


def find_codes(text: str | None) -> set[str]:
    """The one-time codes in a piece of text, exactly as written there."""
    t = re.sub(r"https?://\S+", " ", text or "")
    found: set[str] = {m.group(1) for m in _USE_CODE.finditer(t)}  # "Use 482913 to confirm your identity"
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


def redact_codes(text: str, codes: set[str]) -> str:
    """Every occurrence of the given codes replaced, wherever it sits (also inside markup and links)."""
    for code in sorted(codes, key=len, reverse=True):
        text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])", CODE_MASK, text)
    return text


def mask_codes(text: str) -> str:
    """One-time codes -> ******."""
    return redact_codes(text, find_codes(text))
