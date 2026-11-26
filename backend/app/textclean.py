"""Make stored text presentable: invisible formatting characters and separator runs out, whitespace collapsed.

Summaries stored before this existed can contain zero-width / combining-joiner padding that some mailers add to
previews ("͏ ‌ ͏ ‌ ...") and rows of dashes. The database is never rewritten; text is tidied where it is shown.
"""
import re
import unicodedata

_SEPARATORS = re.compile(r"[-=_*~#]{3,}")
_EXTRA_INVISIBLE = {"͏", "­", "ᅟ", "ᅠ", "ㅤ", "ﾠ"}  # combining grapheme joiner, soft hyphen, fillers


def tidy(text: str | None) -> str | None:
    if text is None:
        return None
    t = "".join(c for c in text if c not in _EXTRA_INVISIBLE and unicodedata.category(c) != "Cf")
    t = _SEPARATORS.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip(" -–—·|")
    return t or None
