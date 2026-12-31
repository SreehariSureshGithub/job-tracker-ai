"""The last look before a mail goes to Gemini: whatever could be a one-time code is masked, in any language.

mail_text finds codes by the words around them, and no list of words is complete. Here no word is needed: a number or a
mix of letters and digits that stands on its own is masked, unless it is plainly a year, a date, a time, an amount of
money, or the number of a job. So are capitals that cannot be read as a word. Losing another number costs nothing: what kind of mail it is does not depend on it.
"""
import re
import unicodedata

from . import code_words
from .mail_text import CODE_MASK

_FREE = r"(?<![A-Za-z\d])"  # letters of other alphabets may touch a number: Chinese puts no space around it
_BETWEEN = r"(?:[^\w.,:/]{1,3}|_)"  # between the parts of a code: spaces and dashes of every kind, dots in the middle, bars
_SPACED = re.compile(  # "482 913", "482 - 913", "66 20 18", "4 8 2 9 1 3" also over several lines
    rf"(?<![A-Za-z\d])(?<!\d[.,:/+-])(?<![\d.,] )"
    rf"(?:\d{{1,3}}(?:{_BETWEEN}\d{{1,3}}){{1,9}}|\d(?:\s{{1,9}}\d){{3,9}}|\d(?:, ?\d){{3,9}})(?![A-Za-z\d]|[.,:/-]\d| ?\d)")
_NUMBER = re.compile(rf"{_FREE}(?<!\d[.,:/-])(?<![A-Za-z]-)\d+(?:[-\u2013./:,]\d+)*(?![A-Za-z\d])")
_MIXED = re.compile(rf"{_FREE}(?<![A-Za-z\d]-)(?=[A-Za-z-]*\d)(?=[\d-]*[A-Za-z])[A-Za-z\d]+(?:-[A-Za-z\d]+)*(?![A-Za-z\d])")

_CAPITALS = re.compile(rf"{_FREE}(?<!-)[A-Z]{{4,10}}(?:-[A-Z]{{2,10}}){{0,3}}(?![A-Za-z\d-])")
_AN_HOUR = re.compile(r"[\s,]{0,3}(?:(?:at|um|à|a las|alle|om|o|kl\.?)\s)?\d{1,2}[:.h]\d\d")
_YEAR = r"(?:19|20)\d\d"
_YEARS = re.compile(rf"{_YEAR}(?:[-\u2013/](?:{_YEAR}|\d\d))?")
_DATE = re.compile(r"(\d{4})[-./](\d{1,2})(?:[-./](\d{1,2}))?|(\d{1,2})[-./](\d{1,2})(?:[-./](?:\d{4}|\d{2}))?|(\d{1,2})[-./](\d{4})")
_TIME = r"(?:[01]?\d|2[0-4])[:.][0-5]\d(?::[0-5]\d)?"
_TIMES = re.compile(rf"{_TIME}(?:[-\u2013]{_TIME})?")
_CURRENCY = (r"(?:[$€£¥₹₺₽₩₪]|\b(?:AED|USD|INR|SAR|EUR|GBP|CHF|PLN|TRY|BRL|QAR|KWD|OMR|BHD|EGP|JPY|CNY|KRW|SEK|NOK|DKK|Rs|"
             r"euros?|dollars?|lpa|zł|TL|درهم|ريال|руб|元|円)(?![A-Za-z]))")
_PAID_BEFORE = re.compile(rf"(?:{_CURRENCY}|\b(?:salary|ctc|gehalt|salaire|salario|sal[áa]rio|stipendio|maaş))\W{{0,3}}(?:(?:is|of|von|de)\s)?"
                          rf"(?:[\d., \u00a0]{{1,12}}(?:-|\u2013|to|bis|à|a)\s?)?$", re.I)
_PAID_AFTER = re.compile(rf"\s?(?:k\b)?\s?(?:(?:-|\u2013|to|bis|à|a)\s?[\d., \u00a0]{{1,12}}\s?)?{_CURRENCY}", re.I)
_JOB_BEFORE = re.compile(  # "Job ID", "Requisition number:", "Stellen-ID", "Réf."; never a bare "#", and not "reference code"
    r"\b(?:job|req|requisition|vacancy|posting|ref|reference|stellen?|referenz|kennziffer|réf|référence|offre|referencia|referência|"
    r"vaga|vacante|riferimento|vacature|oferta|ilan|вакансия|職位|职位|求人)[- ]?(?:id|no|nr|number|nummer|numero|número|ref|番号|编号)?"
    r"\.?\s*[:#-]?\s*$", re.I)
_JOB_NUMBER = re.compile(r"(?:JR|REQ|REF|JOB)-?\d{4,}(?:-\d+)?", re.I)
_MEASURE = re.compile(r"\d{1,3}(?:st|nd|rd|th|am|pm|h|hrs?|hours?|mins?|minutes?|days?|years?|yrs?|k|km|kg|gb|mb|tb|x|lpa|[+])|\d{1,2}h\d{2}", re.I)
_STANDARD = re.compile(r"(?:ISO|IEC|SOC|PCI|RFC|CSC|SAP)-?\d{1,5}[A-Z]?|S?4HANA|[A-Z]{2}-\d{3}")  # "ISO27001", "AZ-900"
_ALTERNATING = re.compile(r"(?:[A-Za-z]\d){2,}|(?:\d[A-Za-z]){2,}")  # "A7K9"
_NAMED = re.compile(r"[A-Za-z]?[a-z]{3,}(?:\d{1,2}|365|20\d\d)")  # "Office365", "Windows11"


def _is_date(m: "re.Match[str] | None") -> bool:
    if not m:
        return False
    if m[1]:
        return 1900 <= int(m[1]) <= 2100 and 1 <= int(m[2]) <= 12 and (not m[3] or 1 <= int(m[3]) <= 31)
    if m[6]:
        return 1 <= int(m[6]) <= 12 and 1900 <= int(m[7]) <= 2100
    a, b = int(m[4]), int(m[5])
    return 1 <= min(a, b) <= 12 and 1 <= max(a, b) <= 31


def _known(m: "re.Match[str]") -> bool:
    """An amount or the number of a job: said by what stands beside it."""
    before = m.string[max(0, m.start() - 40) : m.start()]
    return bool(_PAID_BEFORE.search(before) or _PAID_AFTER.match(m.string, m.end()) or _JOB_BEFORE.search(before))


_ENGLISH = re.compile(r"\b(?:(?:verification|security|one[- ]time|log[- ]?in|sign[- ]?in|access|confirmation|authentication|activation)"
                      r"[ -](?:pass)?(?:code|pin|password)|passcode|OTP)\b", re.I)


def _announced(m: "re.Match[str]") -> bool:
    """Right behind a word for such a code ("... lautet 2031") nothing is taken for a year, a day or a name."""
    text = m.string
    for words in (code_words.SURE, _ENGLISH):
        behind = [w.end() for w in words.finditer(text, max(0, m.start() - 110), m.start())]
        if behind and code_words.announces(text, behind[-1], *m.span()):
            return True
        if any(code_words.turned(text, m.end(), w.start()) for w in words.finditer(text, m.end(), m.end() + 80)):
            return True
    return False


def _number(m: "re.Match[str]") -> str:
    text = m.group()
    if sum(c.isdigit() for c in text) < 4:
        return text
    if _announced(m) and not (_is_date(_DATE.fullmatch(text)) and _AN_HOUR.match(m.string, m.end())):
        return CODE_MASK
    if _YEARS.fullmatch(text) or _TIMES.fullmatch(text) or _is_date(_DATE.fullmatch(text)):
        return text
    return text if _known(m) else CODE_MASK


def _spaced(m: "re.Match[str]") -> str:
    text = m.group()
    if not 4 <= sum(c.isdigit() for c in text) <= 12 or _known(m):
        return text
    if not _announced(m) and re.search(r"[-\u2010-\u2015]", text):
        parts = [int(p) for p in re.findall(r"\d+", text)]
        days = len(parts) == 2 and parts[0] < parts[1] and (parts[1] <= 31 or not parts[0] % 10 and not parts[1] % 10)
        if days or _is_date(_DATE.fullmatch(re.sub(r"\D+", "-", text))):
            return text  # "15 - 16 January", "100 - 200 people", "11-12-2026"
    return CODE_MASK


def _mixed(m: "re.Match[str]") -> str:
    text = m.group()
    if sum(c.isalnum() for c in text) < 4 or _known(m) or _is_date(_DATE.fullmatch(text.split("T")[0])) or any(
            kept.fullmatch(text) for kept in (_MEASURE, _NAMED, _JOB_NUMBER, _STANDARD)):
        return text
    if _announced(m) or _ALTERNATING.fullmatch(text):
        return CODE_MASK
    if len(re.findall(r"\d", text)) == 1 and re.search(r"[a-z]{2}", text):  # "1Password", "B2B-Sales", "3D-Designer"
        return text
    return CODE_MASK if sum(c.isalnum() for c in text) >= 5 else text


def _capitals(m: "re.Match[str]") -> str:
    """"KTQRWM" and "XKTQ-MBRW": capitals nobody can read out are no word. "KTAREM" only behind a word for a code."""
    unreadable = re.fullmatch(r"[^\W\d_AEIOUY]{6,}|(?=.{9})[^\W\d_AEIOUY]+(?:-[^\W\d_AEIOUY]+)+", m.group())
    return CODE_MASK if unreadable or (_announced(m) and not m.string.isupper()) else m.group()


def _plain(c: str) -> str:
    """Without what nobody sees (it may stand inside a code), and digits in circles as digits."""
    kind = unicodedata.category(c)
    return "" if kind == "Cf" else str(unicodedata.digit(c)) if kind == "No" and unicodedata.digit(c, None) is not None else c


def mask_numbers(text: str) -> str:
    text = "".join(map(_plain, text))
    for pattern, said in ((_SPACED, _spaced), (_MIXED, _mixed), (_NUMBER, _number), (_CAPITALS, _capitals)):
        text = pattern.sub(said, text)
    return text
