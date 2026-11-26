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


def clean_body(raw_text: str | None, raw_html: str | None) -> str:
    """Plain text preferred; HTML is converted. Quotes, signatures and footers removed, whitespace collapsed."""
    text = raw_text if raw_text and raw_text.strip() else html_to_text(raw_html or "")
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
