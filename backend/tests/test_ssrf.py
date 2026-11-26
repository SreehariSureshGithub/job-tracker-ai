"""Job-link fetching must never reach anything but a public website (SSRF): internal and private addresses, localhost,
cloud metadata services, IPv4 hidden in IPv6, redirects to any of those, non-web schemes and ports, DNS rebinding,
slow or oversized responses. No test opens a network connection: the resolver and the connection are faked, except
for the gzip test, which runs urllib3's real decoder on an in-memory body."""
import gzip
import io

import pytest
import urllib3

from app import extract

PUBLIC = "93.184.216.34"


def public(_host):
    return [PUBLIC]


# ---- addresses -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "127.8.8.8", "::1", "0.0.0.0", "::",  # loopback, unspecified
    "10.0.0.5", "172.16.3.4", "192.168.1.1", "fd00:ec2::254", "fc00::1",  # private / unique local
    "169.254.169.254", "169.254.170.2", "fe80::1", "fe80::1%eth0",  # link-local: AWS/GCP/Azure metadata, ECS task metadata
    "100.100.100.200", "100.64.0.1",  # shared address space (Alibaba Cloud metadata lives here)
    "192.0.0.192", "198.18.0.1", "240.0.0.1", "255.255.255.255", "224.0.0.1", "ff02::1",  # special, reserved, multicast
    "::ffff:127.0.0.1", "::ffff:169.254.169.254",  # IPv4-mapped IPv6
    "2002:a9fe:a9fe::1", "2002:7f00:1::1",  # 6to4 wrapping 169.254.169.254 / 127.0.0.1
    "64:ff9b::a9fe:a9fe", "64:ff9b::7f00:1",  # NAT64 wrapping 169.254.169.254 / 127.0.0.1
    "2001:0:4136:e378:8000:63bf:3fff:fdd2",  # Teredo
    "not-an-ip",
])
def test_internal_and_special_addresses_are_not_public(ip):
    assert extract.is_public_ip(ip) is False


@pytest.mark.parametrize("ip", [PUBLIC, "8.8.8.8", "2606:2800:220:1:248:1893:25c8:1946"])
def test_ordinary_public_addresses_are_allowed(ip):
    assert extract.is_public_ip(ip) is True


@pytest.mark.parametrize("url,ips", [
    ("http://127.0.0.1/admin", ["127.0.0.1"]),
    ("http://localhost:80/", ["127.0.0.1", "::1"]),
    ("http://internal.example/", ["10.0.0.5"]),
    ("http://169.254.169.254/latest/meta-data/", ["169.254.169.254"]),
    ("http://metadata.google.internal/computeMetadata/v1/", ["169.254.169.254"]),
    ("http://[::1]/", ["::1"]),
    ("http://[::ffff:169.254.169.254]/", ["::ffff:169.254.169.254"]),
    ("http://mapped.example/", ["::ffff:192.168.1.1"]),
    ("http://mixed.example/", [PUBLIC, "192.168.0.10"]),  # one internal answer is enough to refuse
    ("http://empty.example/", []),
])
def test_urls_that_resolve_to_internal_addresses_are_refused(url, ips):
    with pytest.raises(extract.ExtractError):
        extract.check_url(url, resolve=lambda h: ips)


@pytest.mark.parametrize("url", ["http://2130706433/", "http://0x7f000001/", "http://0177.0.0.1/", "http://127.1/"])
def test_numeric_spellings_of_localhost_are_refused(url):
    """Decimal, hex, octal and short forms all mean 127.0.0.1 (or do not resolve at all): never fetched."""
    with pytest.raises(extract.ExtractError):
        extract.check_url(url)  # the real resolver: numeric hosts need no DNS


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://x.example/a", "gopher://x.example:70/_GET", "dict://x.example:11211/stat",
    "ldap://x.example/", "data:text/html,hi", "javascript:alert(1)", "//x.example/no-scheme",
    "http://user:pw@x.example/", "http://x.example:6379/", "http://x.example:8080/", "https://x.example:99999/",
])
def test_only_plain_web_urls_on_standard_ports_are_allowed(url):
    with pytest.raises(extract.ExtractError):
        extract.check_url(url, resolve=public)


def test_a_public_url_is_allowed_and_the_checked_address_is_returned():
    assert extract.check_url("https://careers.globex.example/jobs/1", resolve=public) == ("https://careers.globex.example/jobs/1", PUBLIC)


# ---- fetching ---------------------------------------------------------------------------------------------------------


class Resp:
    def __init__(self, status=200, body=b"<title>Role at Globex</title>", headers=None, chunks=None, on_chunk=None):
        self.status = status
        self.headers = {"Content-Type": "text/html; charset=utf-8", **(headers or {})}
        self._chunks = chunks if chunks is not None else [body]
        self.on_chunk = on_chunk
        self.released = False

    def stream(self, n, decode_content=True):
        for c in self._chunks:
            if self.on_chunk:
                self.on_chunk()
            yield c

    def release_conn(self):
        self.released = True


class Opener:
    """Records which IP each request was sent to (and for which URL), and answers with the given responses."""

    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, url, ip, timeout):
        self.calls.append((url, ip))
        return self.responses.pop(0)


def test_the_connection_goes_to_the_address_that_was_checked():
    op = Opener(Resp())
    url, html = extract.fetch_page("https://jobs.example/1", opener=op, resolve=public)
    assert op.calls == [("https://jobs.example/1", PUBLIC)] and "Globex" in html


def test_dns_rebinding_cannot_swap_in_an_internal_address():
    """The name resolves to a public address when checked, then to 127.0.0.1. The fetch is sent to the address that was
    checked; the name is never looked up again for the connection."""
    answers = iter([[PUBLIC], ["127.0.0.1"], ["127.0.0.1"]])
    lookups = []

    def rebinding(host):
        lookups.append(host)
        return next(answers)

    op = Opener(Resp())
    extract.fetch_page("http://rebind.example/job", opener=op, resolve=rebinding)
    assert lookups == ["rebind.example"] and op.calls[0][1] == PUBLIC


def test_a_rebinding_name_is_caught_again_on_a_redirect():
    answers = iter([[PUBLIC], ["10.0.0.1"]])
    op = Opener(Resp(302, headers={"Location": "/next"}))
    with pytest.raises(extract.ExtractError, match="not a public website"):
        extract.fetch_page("http://rebind.example/job", opener=op, resolve=lambda h: next(answers))
    assert len(op.calls) == 1


@pytest.mark.parametrize("location", [
    "http://169.254.169.254/latest/meta-data/", "http://localhost/", "http://[::1]/", "http://internal.example/",
    "file:///etc/passwd", "gopher://x.example/", "http://jobs.example:22/",
])
def test_a_redirect_to_an_internal_address_or_another_scheme_is_refused(location):
    ips = {"jobs.example": [PUBLIC], "internal.example": ["10.0.0.1"], "localhost": ["127.0.0.1"],
           "169.254.169.254": ["169.254.169.254"], "::1": ["::1"], "x.example": [PUBLIC]}
    op = Opener(Resp(302, headers={"Location": location}))
    with pytest.raises(extract.ExtractError):
        extract.fetch_page("https://jobs.example/1", opener=op, resolve=lambda h: ips[h])
    assert len(op.calls) == 1  # the redirect target was never contacted


def test_redirects_are_followed_a_few_times_then_refused():
    op = Opener(*[Resp(302, headers={"Location": "/next"}) for _ in range(10)])
    with pytest.raises(extract.ExtractError, match="Too many"):
        extract.fetch_page("https://jobs.example/1", opener=op, resolve=public)
    assert len(op.calls) == extract.MAX_REDIRECTS + 1


def test_non_html_and_error_answers_are_refused():
    with pytest.raises(extract.ExtractError, match="not a web page"):
        extract.fetch_page("https://jobs.example/cv.pdf", opener=Opener(Resp(headers={"Content-Type": "application/pdf"})), resolve=public)
    with pytest.raises(extract.ExtractError, match="999"):
        extract.fetch_page("https://www.linkedin.com/jobs/view/1", opener=Opener(Resp(999)), resolve=public)


def test_an_unreachable_site_is_a_clean_error():
    def boom(url, ip, timeout):
        raise urllib3.exceptions.NewConnectionError(None, "refused")

    with pytest.raises(extract.ExtractError, match="could not be reached"):
        extract.fetch_page("https://jobs.example/1", opener=boom, resolve=public)


def test_the_response_is_capped_at_the_size_limit():
    endless = Resp(chunks=(b"x" * 65536 for _ in range(10_000)))
    _, html = extract.fetch_page("https://jobs.example/1", opener=Opener(endless), resolve=public)
    assert len(html) == extract.MAX_BYTES and endless.released


def test_a_gzip_bomb_is_capped_after_decompression():
    """About 5 KB on the wire that expands to 50 MB: urllib3's real decoder, stopped at the cap."""
    bomb = gzip.compress(b"\0" * 50_000_000)
    assert len(bomb) < 100_000

    def opener(url, ip, timeout):
        return urllib3.HTTPResponse(body=io.BytesIO(bomb), headers={"Content-Type": "text/html", "Content-Encoding": "gzip"},
                                    status=200, preload_content=False, decode_content=True)

    _, html = extract.fetch_page("https://jobs.example/1", opener=opener, resolve=public)
    assert len(html) == extract.MAX_BYTES


def test_a_slow_drip_is_stopped_by_the_total_deadline():
    t = [0.0]

    def tick():
        t[0] += 2.0  # each chunk arrives 2 s after the last (each read is under the per-read timeout)

    slow = Resp(chunks=(b"x" for _ in range(1000)), on_chunk=tick)
    with pytest.raises(extract.ExtractError, match="too long"):
        extract.fetch_page("https://jobs.example/1", opener=Opener(slow), resolve=public, clock=lambda: t[0])
    assert t[0] <= extract.TOTAL_TIMEOUT + 2.0


def test_the_real_connection_keeps_the_host_name_for_tls_and_the_host_header(monkeypatch):
    """_open connects to the IP but verifies the certificate for, and sends Host as, the original name."""
    seen = {}

    class Pool:
        def __init__(self, host, port, **kw):
            seen.update(host=host, port=port, **kw)

        def urlopen(self, method, path, headers=None, **kw):
            seen.update(method=method, path=path, headers=headers, **kw)
            return Resp()

    monkeypatch.setattr(urllib3, "HTTPSConnectionPool", Pool)
    extract._open("https://jobs.example/view?id=7", PUBLIC, urllib3.Timeout(connect=5, read=5))
    assert seen["host"] == PUBLIC and seen["port"] == 443 and seen["path"] == "/view?id=7"
    assert seen["server_hostname"] == "jobs.example" and seen["assert_hostname"] == "jobs.example"
    assert seen["cert_reqs"] == "CERT_REQUIRED" and seen["headers"]["Host"] == "jobs.example"
    assert seen["redirect"] is False and seen["retries"] is False
