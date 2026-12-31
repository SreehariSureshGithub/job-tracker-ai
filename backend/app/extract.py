"""Paste a job URL or the posting text -> company, role, location, platform to prefill "Add application".

Order: structured data in the page (schema.org JobPosting JSON-LD), then title/meta patterns, then Gemini (when quota
allows) to fill what is still missing. Nothing is saved: the result only prefills the form you review.

Fetching a user-supplied URL from the server is the risky part (SSRF). `fetch_page`:
- http/https only, standard ports only, no credentials in the URL;
- the host must resolve ONLY to globally routable addresses: no private, loopback, link-local, shared (100.64/10),
  multicast, reserved or unspecified IPs, including IPv4 hidden inside IPv6 (mapped, 6to4, Teredo, NAT64);
- the connection goes to the address that was checked (the name is not looked up a second time, so DNS rebinding
  cannot swap in an internal address), with the original name kept for TLS and the Host header;
- every redirect hop is checked again (followed manually, at most 3);
- 5 s to connect, 5 s per read, 15 s for the whole fetch, 1.5 MB after decompression, HTML/text only.
Many boards (LinkedIn in particular) refuse server-side fetches or need a login; the caller then asks for the text.
"""
import codecs
import ipaddress
import json
import re
import socket
import time
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import urljoin, urlparse

import urllib3

from .constants import PLATFORMS
from .mail_text import CODE_MASK, html_to_text, mask_codes
from .prompting import cut, fill, known_names, load_prompt, neutralise, redact
from .demo.guard import forbid_in_demo

PURPOSE = "extract:v1"
MAX_BYTES = 1_500_000
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 5
TOTAL_TIMEOUT = 15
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
    except (socket.gaierror, UnicodeError) as e:
        raise ExtractError("That address could not be found.") from e


_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def _embedded_v4(a: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """IPv4 addresses an IPv6 address can lead to: mapped, 6to4, Teredo (both ends) and NAT64."""
    out = [x for x in (a.ipv4_mapped, a.sixtofour) if x]
    if a.teredo:
        out.extend(a.teredo)
    if any(a in n for n in _NAT64):
        out.append(ipaddress.IPv4Address(int(a) & 0xFFFFFFFF))
    return out


def is_public_ip(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%", 1)[0])  # drop an IPv6 zone id ("fe80::1%eth0")
    except ValueError:
        return False
    candidates = [a, *(_embedded_v4(a) if isinstance(a, ipaddress.IPv6Address) else [])]
    return all(c.is_global and not c.is_multicast for c in candidates)


def check_url(url: str, resolve=_resolve) -> tuple[str, str]:
    """(normalised URL, the vetted IP to connect to). Raises ExtractError unless `url` is an http(s) URL on a standard
    port whose host resolves only to public addresses."""
    try:
        u = urlparse(url.strip())
    except ValueError as e:  # "http://[bad"
        raise ExtractError("That is not a web address.") from e
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ExtractError("Only http:// and https:// links can be read.")
    if u.username or u.password:
        raise ExtractError("Links with a username or password are not read.")
    try:
        port = u.port
    except ValueError as e:
        raise ExtractError("Only standard web ports are allowed.") from e
    if port not in (None, 80, 443):
        raise ExtractError("Only standard web ports are allowed.")
    ips = resolve(u.hostname)
    if not ips or not all(is_public_ip(ip) for ip in ips):
        raise ExtractError("That address is not a public website.")
    return u.geturl(), sorted(ips)[0]


def _open(url: str, ip: str, timeout: urllib3.Timeout) -> urllib3.BaseHTTPResponse:
    """One GET to `ip`, sending the URL's own host name for TLS (SNI + certificate check) and as the Host header."""
    u = urlparse(url)
    host = u.hostname or ""
    port = u.port or (443 if u.scheme == "https" else 80)
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    headers = {"Host": host if port in (80, 443) else f"{host}:{port}",
               "User-Agent": "Mozilla/5.0 (job-tracker personal tool)", "Accept": "text/html,text/plain",
               "Accept-Encoding": "gzip, deflate"}
    if u.scheme == "https":
        pool = urllib3.HTTPSConnectionPool(ip, port, server_hostname=host, assert_hostname=host, cert_reqs="CERT_REQUIRED",
                                           timeout=timeout, retries=False, maxsize=1)
    else:
        pool = urllib3.HTTPConnectionPool(ip, port, timeout=timeout, retries=False, maxsize=1)
    return pool.urlopen("GET", path, headers=headers, redirect=False, preload_content=False, retries=False)


def _charset(ctype: str) -> str:
    m = re.search(r"charset=([\w.-]+)", ctype or "", re.I)
    try:
        return codecs.lookup(m.group(1)).name if m else "utf-8"
    except LookupError:  # a made-up charset name
        return "utf-8"


def fetch_page(url: str, *, opener: Callable[..., Any] = _open, resolve=_resolve, clock=time.monotonic) -> tuple[str, str]:
    """(final URL, HTML or text). Every hop is checked by check_url and connected to the checked address."""
    forbid_in_demo("Fetching job links")
    deadline = clock() + TOTAL_TIMEOUT
    timeout = urllib3.Timeout(connect=CONNECT_TIMEOUT, read=READ_TIMEOUT)
    for _ in range(MAX_REDIRECTS + 1):
        url, ip = check_url(url, resolve)
        try:
            r = opener(url, ip, timeout)
        except (urllib3.exceptions.HTTPError, OSError) as e:
            raise ExtractError("The page could not be reached.") from e
        try:
            if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                try:
                    url = urljoin(url, r.headers["Location"])
                except ValueError as e:
                    raise ExtractError("The page could not be reached.") from e
                continue
            if r.status != 200:
                raise ExtractError(f"The site answered {r.status}; paste the job text instead.")
            ctype = r.headers.get("Content-Type", "")
            if ctype and not ("html" in ctype or "text/plain" in ctype):
                raise ExtractError("That link is not a web page.")
            body = b""
            try:
                for chunk in r.stream(65536, decode_content=True):
                    body += chunk
                    if len(body) > MAX_BYTES:
                        break
                    if clock() > deadline:
                        raise ExtractError("The page took too long to load; paste the job text instead.")
            except (urllib3.exceptions.HTTPError, OSError) as e:
                raise ExtractError("The page could not be read.") from e
            return url, body[:MAX_BYTES].decode(_charset(ctype), errors="replace")
        finally:
            if hasattr(r, "release_conn"):
                r.release_conn()
    raise ExtractError("Too many redirects.")


# ---- extraction ------------------------------------------------------------------------------------------------


def _host(url: str | None) -> str:
    try:
        return (urlparse(url).hostname or "").lower() if url else ""
    except ValueError:  # "http://[bad"
        return ""


def platform_for(url: str | None) -> str | None:
    host = _host(url)
    for key, name in (("linkedin.", "LinkedIn"), ("indeed.", "Indeed"), ("bayt.", "Bayt"), ("naukrigulf.", "Naukrigulf")):
        if key in host:
            return name
    return "Company Website" if host else None


class _Page(HTMLParser):
    """The title of a page and its structured data. Read tag by tag: a pattern looked for in a whole page of somebody
    else's making can take minutes, and holds up everybody meanwhile."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.og_title: str | None = None
        self.title: list[str] = []
        self.data: list[list[str]] = []
        self._in: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        got = dict(attrs)
        self._in = None
        if tag == "meta" and self.og_title is None and (got.get("property") or "").lower() == "og:title":
            self.og_title = got.get("content") or None
        elif tag == "title" and not self.title:
            self._in = self.title
        elif tag == "script" and (got.get("type") or "").lower() == "application/ld+json" and len(self.data) < 50:
            self._in = []
            self.data.append(self._in)

    def handle_endtag(self, tag):
        if tag in ("title", "script"):
            self._in = None

    def handle_data(self, data):
        if self._in is not None:
            self._in.append(data)


def _read_page(html: str) -> _Page:
    page = _Page()
    try:
        page.feed(html)
        page.close()
    except Exception:  # noqa: BLE001 - a broken page gives what was found so far
        pass
    return page


def _jsonld_jobposting(page: _Page) -> dict[str, Any] | None:
    for parts in page.data:
        try:
            data = json.loads("".join(parts).strip())
        except (ValueError, RecursionError):
            continue
        found = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for obj in found if isinstance(found, list) else []:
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


_MAX_TITLE = 300
_TITLE_PATTERNS = [
    re.compile(r"^(?P<company>.+?) hiring (?P<role>.+?) in (?P<location>.+?) \| LinkedIn", re.I),
    re.compile(r"^(?P<role>.+?) - (?P<company>.+?) - (?P<location>.+?) \| Indeed", re.I),
    re.compile(r"^(?P<role>.+?) at (?P<company>.+?)(?: [-|] .*)?$", re.I),
]


def from_html(html: str, url: str | None) -> dict[str, Any]:
    """Fields found without AI (JSON-LD, then the page title)."""
    out: dict[str, Any] = {"platform": platform_for(url)}
    page = _read_page(html)
    jp = _jsonld_jobposting(page)
    if jp:
        org = jp.get("hiringOrganization")
        out["company"] = (org.get("name") if isinstance(org, dict) else org) or None
        out["role"] = jp.get("title") or None
        out["location"] = _location(jp)
    title = " ".join((page.og_title or "".join(page.title))[:_MAX_TITLE].split())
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
    out = {k: None if v and CODE_MASK in v else v for k, v in out.items()}
    if out["platform"] and out["platform"] not in PLATFORMS:
        out["platform"] = None
    return out


def _site(url: str | None) -> str | None:
    """Of a link only the site is sent: the rest can carry a name, an address or a pass."""
    return _host(url) or None


def _for_ai(text: str, names: list[str]) -> str:
    text = cut(re.sub(r"\s+", " ", text), 3 * MAX_TEXT_FOR_AI)  # first: what follows takes time on a long text
    return redact(mask_codes(text), names)[:MAX_TEXT_FOR_AI]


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
        prompt = fill(load_prompt("extract", "v1"), {
            "url": neutralise(_site(url) or "(pasted text)"),
            "text": neutralise(_for_ai(text, known_names(getattr(ai, "own_names", []), None))),
        })
        got = ask_json(ai, prompt, parse=_parse_ai, schema=SCHEMA, purpose=PURPOSE)
        if got:
            for k in FIELDS:
                if not fields[k] and got.get(k):
                    fields[k] = got[k]
            source = "ai" if source == "none" else "page+ai"
    elif missing and not (ai is not None and ai.available):
        why = ("AI is unavailable right now" if ai is None or ai.configured
               else "Reading with AI needs a Gemini key (Settings, AI)")
        note = f"{why}, so only what the page states plainly was filled in."
    if not fields["platform"]:
        fields["platform"] = "Other"
    return {"fields": fields, "source": source, "note": note}
