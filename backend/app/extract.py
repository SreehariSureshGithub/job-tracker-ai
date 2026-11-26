"""Paste a job URL or the posting text -> company, role, location, platform to prefill "Add application".

Order: structured data in the page (schema.org JobPosting JSON-LD), then title/meta patterns, then Gemini (when quota
allows) to fill what is still missing. Nothing is saved: the result only prefills the form you review.

Fetching a user-supplied URL from the server is the risky part (SSRF). `fetch_page`:
- http/https only, standard ports only, no credentials in the URL;
- the host must resolve ONLY to public addresses (no private, loopback, link-local, multicast, reserved or
  unspecified IPs), checked again for every redirect hop (redirects are followed manually, at most 3);
- 10 s timeout, 1.5 MB cap, HTML/text only.
Many boards (LinkedIn in particular) refuse server-side fetches or need a login; the caller then asks for the text.
"""
import ipaddress
import json
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

from .constants import PLATFORMS
from .mail_text import html_to_text
from .prompting import load_prompt, redact
from .demo.guard import forbid_in_demo

PURPOSE = "extract:v1"
MAX_BYTES = 1_500_000
TIMEOUT = 10
MAX_REDIRECTS = 3
MAX_TEXT_FOR_AI = 4000
FIELDS = ("company", "role", "location", "platform")
SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "company": {"type": "STRING", "nullable": True},
        "role": {"type": "STRING", "nullable": True},
        "location": {"type": "STRING", "nullable": True},
        "platform": {"type": "STRING", "enum": ["LinkedIn", "Indeed", "Bayt", "Naukrigulf", "Company Website", "Other"], "nullable": True},
    },
    "required": ["company", "role", "location", "platform"],
}


class ExtractError(Exception):
    pass


# ---- safe fetch ------------------------------------------------------------------------------------------------


def _resolve(host: str) -> list[str]:
    try:
        return list({ai[4][0] for ai in socket.getaddrinfo(host, None)})
    except socket.gaierror as e:
        raise ExtractError("That address could not be found.") from e


def is_public_ip(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified)


def check_url(url: str, resolve=_resolve) -> str:
    """Raise ExtractError unless `url` is an http(s) URL on a standard port whose host resolves only to public IPs."""
    u = urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ExtractError("Only http:// and https:// links can be read.")
    if u.username or u.password:
        raise ExtractError("Links with a username or password are not read.")
    if u.port not in (None, 80, 443):
        raise ExtractError("Only standard web ports are allowed.")
    ips = resolve(u.hostname)
    if not ips or not all(is_public_ip(ip) for ip in ips):
        raise ExtractError("That address is not a public website.")
    return u.geturl()


def fetch_page(url: str, *, session: Any = None, resolve=_resolve) -> tuple[str, str]:
    """(final URL, HTML or text). Every hop is checked by check_url."""
    forbid_in_demo("Fetching job links")
    s = session or requests.Session()
    for _ in range(MAX_REDIRECTS + 1):
        url = check_url(url, resolve)
        try:
            r = s.get(url, timeout=TIMEOUT, allow_redirects=False, stream=True,
                      headers={"User-Agent": "Mozilla/5.0 (job-tracker personal tool)", "Accept": "text/html,text/plain"})
        except requests.RequestException as e:
            raise ExtractError("The page could not be reached.") from e
        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
            url = urljoin(url, r.headers["Location"])
            continue
        if r.status_code != 200:
            raise ExtractError(f"The site answered {r.status_code}; paste the job text instead.")
        ctype = r.headers.get("Content-Type", "")
        if ctype and not ("html" in ctype or "text/plain" in ctype):
            raise ExtractError("That link is not a web page.")
        body = b""
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) > MAX_BYTES:
                break
        return url, body[:MAX_BYTES].decode(r.encoding or "utf-8", errors="replace")
    raise ExtractError("Too many redirects.")


# ---- extraction ------------------------------------------------------------------------------------------------


def platform_for(url: str | None) -> str | None:
    host = (urlparse(url).hostname or "").lower() if url else ""
    for key, name in (("linkedin.", "LinkedIn"), ("indeed.", "Indeed"), ("bayt.", "Bayt"), ("naukrigulf.", "Naukrigulf")):
        if key in host:
            return name
    return "Company Website" if host else None


def _jsonld_jobposting(html: str) -> dict[str, Any] | None:
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue
        for obj in data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []:
            if isinstance(obj, dict) and obj.get("@type") in ("JobPosting", ["JobPosting"]):
                return obj
    return None


def _location(jp: dict[str, Any]) -> str | None:
    if str(jp.get("jobLocationType", "")).upper() == "TELECOMMUTE":
        return "Remote"
    locs = jp.get("jobLocation") or []
    loc = locs[0] if isinstance(locs, list) and locs else locs
    addr = (loc or {}).get("address") if isinstance(loc, dict) else None
    if isinstance(addr, dict):
        country = addr.get("addressCountry")
        country = country.get("name") if isinstance(country, dict) else country
        parts = [addr.get("addressLocality"), country]
        return ", ".join(p for p in parts if p) or None
    return None


_TITLE_PATTERNS = [
    re.compile(r"^(?P<company>.+?) hiring (?P<role>.+?) in (?P<location>.+?) \| LinkedIn", re.I),
    re.compile(r"^(?P<role>.+?) - (?P<company>.+?) - (?P<location>.+?) \| Indeed", re.I),
    re.compile(r"^(?P<role>.+?) at (?P<company>.+?)(?: [-|] .*)?$", re.I),
]


def from_html(html: str, url: str | None) -> dict[str, Any]:
    """Fields found without AI (JSON-LD, then the page title)."""
    out: dict[str, Any] = {"platform": platform_for(url)}
    jp = _jsonld_jobposting(html)
    if jp:
        org = jp.get("hiringOrganization")
        out["company"] = (org.get("name") if isinstance(org, dict) else org) or None
        out["role"] = jp.get("title") or None
        out["location"] = _location(jp)
    m = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)', html, re.I) or re.search(
        r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    title = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
    for rx in _TITLE_PATTERNS:
        tm = rx.match(title)
        if tm:
            for k, v in tm.groupdict().items():
                out.setdefault(k, None)
                out[k] = out[k] or (v.strip() if v else None)
            break
    return out


def _parse_ai(text: str) -> dict[str, Any]:
    try:
        data = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip()))
    except json.JSONDecodeError as e:
        raise ValueError("not JSON") from e
    if not isinstance(data, dict):
        raise ValueError("not an object")
    out = {k: (str(data[k]).strip()[:200] or None) if data.get(k) not in (None, "", "null") else None for k in FIELDS}
    if out["platform"] and out["platform"] not in PLATFORMS:
        out["platform"] = None
    return out


def extract(*, url: str | None = None, text: str | None = None, ai=None, fetch=fetch_page) -> dict[str, Any]:
    """{'fields': {company, role, location, platform}, 'source': 'page'|'ai'|'page+ai'|'none', 'note': str|None}"""
    from .ai import ask_json

    if not (url or text):
        raise ExtractError("Paste a link or the job text.")
    note = None
    html = ""
    if url and not text:
        url, html = fetch(url)
        text = html_to_text(html)
    fields = {k: None for k in FIELDS}
    found = from_html(html, url) if html else {"platform": platform_for(url)}
    fields.update({k: v for k, v in found.items() if k in FIELDS and v})
    source = "page" if any(fields[k] for k in ("company", "role")) else "none"
    missing = [k for k in ("company", "role", "location") if not fields[k]]
    if missing and ai is not None and ai.available and text and text.strip():
        prompt = (load_prompt("extract", "v1").replace("{url}", url or "(pasted text)")
                  .replace("{text}", redact(re.sub(r"\s+", " ", text), [])[:MAX_TEXT_FOR_AI]))
        got = ask_json(ai, prompt, parse=_parse_ai, schema=SCHEMA, purpose=PURPOSE)
        if got:
            for k in FIELDS:
                if not fields[k] and got.get(k):
                    fields[k] = got[k]
            source = "ai" if source == "none" else "page+ai"
    elif missing and not (ai is not None and ai.available):
        note = "AI is unavailable right now, so only what the page states plainly was filled in."
    if not fields["platform"]:
        fields["platform"] = "Other"
    return {"fields": fields, "source": source, "note": note}
