"""Phase 8B: SSRF, DNS rebinding, redirects, size and TLS limits for the crawler and its egress
proxy. Everything is local and deterministic: fake DNS, 127.0.0.1 fixture servers, no internet."""

import asyncio
import ipaddress
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from crawler.fetch import ROBOTS_TYPES, Limits, fetch
from crawler.netpolicy import IPAddress, is_public
from crawler.proxy import EgressProxy, serve
from crawler.urls import UrlRefused, canonical
from tests.crawl_fixtures import gzip_bomb, html, redirect, site

ip = ipaddress.ip_address


# ---- address policy -----------------------------------------------------------------------
@pytest.mark.parametrize(
    ("address", "public"),
    [
        ("93.184.216.34", True), ("1.1.1.1", True), ("2606:4700:4700::1111", True),
        ("127.0.0.1", False), ("127.255.255.254", False), ("10.1.2.3", False),
        ("172.16.0.1", False), ("172.31.255.255", False), ("192.168.1.1", False),
        ("169.254.169.254", False), ("100.64.0.1", False), ("0.0.0.0", False),
        ("224.0.0.1", False), ("255.255.255.255", False), ("198.18.0.1", False),
        ("192.0.2.1", False), ("::1", False), ("::", False), ("fe80::1", False),
        ("fc00::1", False), ("fd12:3456::1", False), ("ff02::1", False),
        ("::ffff:127.0.0.1", False), ("::ffff:169.254.169.254", False),
        ("::ffff:93.184.216.34", False),  # IPv4 through an IPv6 disguise: always refused
        ("::127.0.0.1", False), ("64:ff9b::a9fe:a9fe", False), ("2002:7f00:1::1", False),
        ("2001:0:4136:e378:8000:63bf:3fff:fdd2", False), ("2001:db8::1", False),
        ("fd00:ec2::254", False),  # AWS IMDS over IPv6
    ],
)  # fmt: skip
def test_only_globally_routable_unicast_is_public(address: str, public: bool) -> None:
    assert is_public(ip(address)) is public


# ---- URL canonicalisation and refusal -------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/", "http://2130706433/", "http://0177.0.0.1/", "http://0x7f000001/",
        "http://0x7f.0.0.1/", "http://127.1/", "http://[::1]/", "http://[::ffff:127.0.0.1]/",
        "http://169.254.169.254/latest/meta-data/", "http://localhost/", "http://LOCALHOST./",
        "http://intranet/", "http://db/", "http://metadata.google.internal/",
        "http://printer.local/", "http://foo.localhost/", "file:///etc/passwd",
        "gopher://example.com/", "ftp://example.com/", "javascript:alert(1)",
        "http://user:pass@example.com/", "http://example.com:22/", "https://example.com:8443/",
        "http://example.com\\@evil.com/", "http://exa mple.com/", "http://example.com/\x00",
        "data:text/html,<script>", "http://" + "a" * 2050 + ".com/", "http:///path",
    ],
)  # fmt: skip
def test_dangerous_urls_are_refused(url: str) -> None:
    with pytest.raises(UrlRefused):
        canonical(url)


def test_canonical_form_is_stable() -> None:
    t = canonical("HTTPS://Docs.Example.COM:443/a/./b/../c?utm_source=x&b=2&a=1#frag")
    assert t.url == "https://docs.example.com/a/c?a=1&b=2"
    assert canonical("http://example.com").url == "http://example.com/"
    assert canonical("https://bücher.de/").host == "xn--bcher-kva.de"


# ---- the proxy ------------------------------------------------------------------------------
class Dns:
    def __init__(self, answers: dict[str, list[str] | list[list[str]]]) -> None:
        self.answers, self.calls = answers, 0

    async def __call__(self, host: str, port: int) -> list[IPAddress]:
        self.calls += 1
        answer = self.answers.get(host, [])
        if answer and isinstance(answer[0], list):  # changes between lookups (rebinding)
            answer = answer[min(self.calls - 1, len(answer) - 1)]  # type: ignore[assignment]
        return [ip(a) for a in answer]  # type: ignore[arg-type]


@asynccontextmanager
async def proxy(
    dns: Dns, allow: frozenset[tuple[str, int]] = frozenset(), **kw: Any
) -> AsyncIterator[str]:
    p = EgressProxy(resolver=dns, fixture_allow=allow, **kw)
    server = await serve(p, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.close()
        await server.wait_closed()


async def raw(proxy_url: str, request: bytes) -> bytes:
    host, port = proxy_url[7:].split(":")
    reader, writer = await asyncio.open_connection(host, int(port))
    writer.write(request)
    await writer.drain()
    data = await asyncio.wait_for(reader.read(4096), timeout=5)
    writer.close()
    return data


@pytest.mark.parametrize(
    "answer",
    [["127.0.0.1"], ["10.0.0.5"], ["169.254.169.254"], ["::1"], ["::ffff:127.0.0.1"],
     ["fd00::1"], ["fe80::1"], ["93.184.216.34", "127.0.0.1"], ["0.0.0.0"]],
)  # fmt: skip
async def test_proxy_refuses_names_that_resolve_anywhere_private(answer: list[str]) -> None:
    async with proxy(Dns({"attacker.example.com": answer})) as url:
        for request in (b"CONNECT attacker.example.com:443 HTTP/1.1\r\n\r\n",
                        b"GET http://attacker.example.com/ HTTP/1.1\r\n\r\n"):  # fmt: skip
            reply = await raw(url, request)
            assert reply.startswith(b"HTTP/1.1 403"), (answer, reply[:60])


@pytest.mark.parametrize(
    "request_bytes",
    [b"CONNECT 127.0.0.1:443 HTTP/1.1\r\n\r\n", b"CONNECT 2130706433:443 HTTP/1.1\r\n\r\n",
     b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n", b"CONNECT example.com:22 HTTP/1.1\r\n\r\n",
     b"CONNECT example.com:8080 HTTP/1.1\r\n\r\n", b"GET http://169.254.169.254/ HTTP/1.1\r\n\r\n",
     b"GET http://localhost/ HTTP/1.1\r\n\r\n", b"GET http://user@example.com/ HTTP/1.1\r\n\r\n",
     b"GET /relative HTTP/1.1\r\nHost: example.com\r\n\r\n",
     b"POST http://example.com/ HTTP/1.1\r\nContent-Length: 1\r\n\r\nx",
     b"GET http://example.com/ HTTP/1.1\r\nContent-Length: 5\r\n\r\nhello",
     b"PUT http://example.com/ HTTP/1.1\r\n\r\n"],
)  # fmt: skip
async def test_proxy_refuses_literals_ports_methods_and_bodies(request_bytes: bytes) -> None:
    dns = Dns({"example.com": ["93.184.216.34"]})
    async with proxy(dns) as url:
        reply = await raw(url, request_bytes)
    assert reply.split(b" ")[1] in {b"400", b"403", b"405"}, reply[:60]


async def test_dns_rebinding_cannot_swap_the_address_after_the_check() -> None:
    """First lookup: a public address. Any later lookup: private. The proxy looks up ONCE per
    connection and connects to exactly the address it checked."""
    connected: list[str] = []

    async def connector(host: str, port: int) -> Any:
        connected.append(host)
        raise OSError("test connector: no network")

    dns = Dns({"rebind.example.com": [["93.184.216.34"], ["127.0.0.1"]]})
    async with proxy(dns, connector=connector) as url:
        first = await raw(url, b"CONNECT rebind.example.com:443 HTTP/1.1\r\n\r\n")
        assert dns.calls == 1 and connected == ["93.184.216.34"]  # the validated address
        assert first.startswith(b"HTTP/1.1 502")  # our test connector refused, not a private hop
        second = await raw(url, b"CONNECT rebind.example.com:443 HTTP/1.1\r\n\r\n")
    assert second.startswith(b"HTTP/1.1 403") and connected == ["93.184.216.34"]
    assert "127.0.0.1" not in connected


# ---- the fetcher through the proxy ---------------------------------------------------------
FIX = "site.fixture"


@asynccontextmanager
async def fixture_site(
    routes: dict[str, Any], *, tls: bool = False
) -> AsyncIterator[tuple[str, str, int]]:
    with site(routes, tls=tls) as port:
        dns = Dns({FIX: ["127.0.0.1"], "evil.example.com": ["127.0.0.1"]})
        async with proxy(dns, frozenset({(FIX, port)})) as proxy_url:
            yield proxy_url, f"{'https' if tls else 'http'}://{FIX}:{port}", port


async def get(proxy_url: str, url: str, **kw: Any) -> Any:
    return await fetch(url, proxy_url=proxy_url, test_hosts=frozenset({FIX}), **kw)


async def test_a_normal_page_is_fetched_through_the_proxy() -> None:
    async with fixture_site({"/": html("<p>Hello</p>", etag='"v1"')}) as (proxy_url, base, _):
        result = await get(proxy_url, base + "/")
    assert result.status == "ok" and b"Hello" in result.body and result.etag == '"v1"'


async def test_without_a_proxy_nothing_is_fetched() -> None:
    result = await fetch("https://example.com/", proxy_url="")
    assert result.status == "refused" and "proxy" in result.reason


@pytest.mark.parametrize(
    ("location", "reason"),
    [
        ("http://127.0.0.1/", "redirect refused"),
        ("http://169.254.169.254/latest/", "redirect refused"),
        ("http://localhost/admin", "redirect refused"),
        ("file:///etc/passwd", "redirect refused"),
        ("http://evil.example.com/", "leaves the allowed site"),
        ("http://[::1]/", "redirect refused"),
    ],
)  # fmt: skip
async def test_every_redirect_hop_is_revalidated(location: str, reason: str) -> None:
    async with fixture_site({"/": redirect(location)}) as (proxy_url, base, _):
        page = await get(proxy_url, base + "/", allowed_host=FIX)
        robots = await get(proxy_url, base + "/", allowed_host=FIX, accept=ROBOTS_TYPES)
    for result in (page, robots):  # robots.txt follows the same rules
        assert result.status == "refused" and reason in result.reason


async def test_redirect_chains_are_capped() -> None:
    routes = {f"/r{i}": redirect(f"/r{i + 1}") for i in range(10)}
    async with fixture_site(routes) as (proxy_url, base, _):
        result = await get(proxy_url, base + "/r0", limits=Limits(max_redirects=5))
    assert result.status == "refused" and "too many redirects" in result.reason


async def test_oversized_and_compressed_bodies_are_cut_off() -> None:
    big = 200, {"Content-Type": "text/html"}, b"x" * 300_000
    declared = 200, {"Content-Type": "text/html", "Content-Length": "999999999"}, b"x"
    async with fixture_site({"/big": big, "/declared": declared,
                             "/bomb": gzip_bomb(50_000_000)}) as (proxy_url, base, _):  # fmt: skip
        limits = Limits(max_bytes=100_000)
        results = [await get(proxy_url, base + p, limits=limits) for p in ("/big", "/bomb")]
        declared_result = await get(proxy_url, base + "/declared", limits=limits)
    for result in [*results, declared_result]:
        assert result.status == "too_large" and result.body == b""


async def test_only_text_content_types_are_accepted() -> None:
    routes = {"/bin": (200, {"Content-Type": "application/octet-stream"}, b"\x00\x01"),
              "/img": (200, {"Content-Type": "image/png"}, b"\x89PNG"),
              "/pdf": (200, {"Content-Type": "application/pdf"}, b"%PDF")}  # fmt: skip
    async with fixture_site(routes) as (proxy_url, base, _):
        for path in routes:
            assert (await get(proxy_url, base + path)).status == "bad_type", path


async def test_tls_certificates_are_verified() -> None:
    async with fixture_site({"/": html("secret")}, tls=True) as (proxy_url, base, _):
        result = await get(proxy_url, base + "/")
    assert result.status == "error" and "certificate" in result.reason.lower()
    assert result.body == b""


async def test_conditional_requests_report_not_modified() -> None:
    def conditional(handler: Any) -> tuple[int, dict[str, str], bytes]:
        if handler.headers.get("If-None-Match") == '"v1"':
            return 304, {"ETag": '"v1"'}, b""
        return html("<p>v1</p>", etag='"v1"')

    async with fixture_site({"/": conditional}) as (proxy_url, base, _):
        result = await get(proxy_url, base + "/", if_none_match='"v1"')
    assert result.status == "not_modified"


def test_test_only_settings_are_refused_in_production() -> None:
    import os
    import subprocess
    import sys

    env = {**os.environ, "ENV": "production", "CRAWLER_TEST_HOSTS": "site.fixture"}
    service = subprocess.run([sys.executable, "-c", "import crawler.service"], env=env,  # noqa: S603
                             capture_output=True, text=True, timeout=60)  # fmt: skip
    assert service.returncode != 0 and "refused when ENV=production" in service.stderr
    env = {**os.environ, "ENV": "production", "EGRESS_TEST_FIXTURE": "crawl-fixture:8080"}
    proxy_run = subprocess.run([sys.executable, "-m", "crawler.proxy"], env=env,  # noqa: S603
                               capture_output=True, text=True, timeout=60)  # fmt: skip
    assert proxy_run.returncode == 2 and "refused when ENV=production" in proxy_run.stderr


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1/", "http://2130706433/", "http://0177.0.0.1/", "http://0x7f000001/",
     "http://127.1/", "http://[::1]/", "http://[::ffff:169.254.169.254]/", "http://1.2.3.4/"],
)  # fmt: skip
def test_ip_literals_are_refused_as_such(url: str) -> None:
    """Refused by the dedicated rule, not only by a later one (so it cannot silently go)."""
    with pytest.raises(UrlRefused, match="IP addresses are not allowed"):
        canonical(url)


# ---- request smuggling and framing (Phase 8B closeout) -------------------------------------
@asynccontextmanager
async def raw_upstream() -> AsyncIterator[tuple[int, list[bytes]]]:
    """A TCP server that records every byte the proxy sends it."""
    got: list[bytes] = []

    async def record(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        data = b""
        try:
            while chunk := await asyncio.wait_for(r.read(4096), 1):
                data += chunk
        except TimeoutError:
            pass
        got.append(data)
        w.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        w.close()

    server = await asyncio.start_server(record, "127.0.0.1", 0)
    try:
        yield server.sockets[0].getsockname()[1], got
    finally:
        server.close()


async def test_plain_http_forwards_exactly_one_clean_request() -> None:
    async with raw_upstream() as (port, got):
        async with proxy(Dns({FIX: ["127.0.0.1"]}), frozenset({(FIX, port)})) as url:
            reply = await raw(url, (
                f"GET http://{FIX}:{port}/a HTTP/1.1\r\nHost: {FIX}:{port}\r\n"
                "User-Agent: t\r\nCookie: s=1\r\nAuthorization: Basic eA==\r\n"
                "X-Forwarded-For: 10.0.0.1\r\nProxy-Authorization: x\r\n\r\n"
                "POST /smuggled HTTP/1.1\r\nHost: internal\r\nContent-Length: 4\r\n\r\nDATA"
            ).encode())  # fmt: skip
            await asyncio.sleep(1.2)
    assert reply.startswith(b"HTTP/1.1 200")
    [sent] = got
    assert sent.count(b"HTTP/1.1") == 1 and b"POST" not in sent and b"DATA" not in sent
    for header in (b"Cookie", b"Authorization", b"X-Forwarded-For", b"Proxy-"):
        assert header not in sent
    assert sent.startswith(f"GET /a HTTP/1.1\r\nHost: {FIX}:{port}\r\n".encode())


@pytest.mark.parametrize(
    ("request_bytes", "status"),
    [
        (b"GET http://{H}/ HTTP/1.1\r\nContent-Length : 4\r\n\r\nDATA", b"400"),
        (b"GET http://{H}/ HTTP/1.1\r\nX-A: 1\nTransfer-Encoding: chunked\r\n\r\n", b"400"),
        (b"GET http://{H}/ HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n", b"400"),
        (b"GET http://{H}/ HTTP/1.1\r\nX-A: 1\r\n folded\r\n\r\n", b"400"),
        (b"GET http://{H}/ HTTP/1.1\r\nExpect: 100-continue\r\n\r\n", b"400"),
        (b"GET http://{H}/ HTTP/1.1\r\nUpgrade: h2c\r\n\r\n", b"400"),
        (b"GET http://{H}/ HTTP/1.1\r\nHost: {H}\r\nHost: evil.example.com\r\n\r\n", b"400"),
        (b"GET http://{H}/ HTTP/1.1\r\nHost: evil.example.com\r\n\r\n", b"400"),
        (b"CONNECT {H}:443 HTTP/1.1\r\nHost: evil.example.com\r\n\r\n", b"400"),
        (b"GET http://{H}/ HTTP/2.0\r\n\r\n", b"400"),
        (b"GET  http://{H}/ HTTP/1.1\r\n\r\n", b"400"),
        (b"get http://{H}/ HTTP/1.1\r\n\r\n", b"405"),
        (b"GET http://{H}/\x00 HTTP/1.1\r\n\r\n", b"400"),
        (b"GET http://{H}:0080/ HTTP/1.1\r\n\r\n", b"403"),
        (b"GET http://{H}:99999999999/ HTTP/1.1\r\n\r\n", b"403"),
        (b"GET http://{H}?@evil.example.com/ HTTP/1.1\r\n\r\n", b"403"),
    ],
)  # fmt: skip
async def test_ambiguous_or_smuggling_requests_are_refused(
    request_bytes: bytes, status: bytes
) -> None:
    connected: list[str] = []

    async def connector(host: str, port: int) -> Any:
        connected.append(host)
        raise OSError("must not connect")

    dns = Dns({"example.com": ["93.184.216.34"]})
    async with proxy(dns, connector=connector) as url:
        reply = await raw(url, request_bytes.replace(b"{H}", b"example.com"))
    assert reply.split(b" ")[1] == status, reply[:80]
    assert connected == []


async def test_concurrent_connections_are_capped() -> None:
    async with proxy(Dns({}), max_connections=2) as url:
        host, port = url[7:].split(":")
        idle = [await asyncio.open_connection(host, int(port)) for _ in range(2)]
        await asyncio.sleep(0.1)
        reply = await raw(url, b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
        for _, w in idle:
            w.close()
    assert reply.startswith(b"HTTP/1.1 503")


# ---- what enforces GET-only inside HTTPS (Phase 8B acceptance) ------------------------------
# For HTTPS the proxy only sees `CONNECT host:443`; the method travels inside TLS, which the
# proxy cannot read. GET-only is therefore a property of the crawler's own code, pinned here.
def test_the_crawler_has_exactly_one_outbound_call_and_it_is_get() -> None:
    import ast
    from pathlib import Path

    calls = []
    for name in ("fetch.py", "service.py", "robots.py", "urls.py", "netpolicy.py"):
        tree = ast.parse((Path(__file__).parents[1] / "crawler" / name).read_text())
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and (
                    node.func.attr
                    in {
                        "stream",
                        "request",
                        "send",
                        "post",
                        "put",
                        "patch",
                        "delete",
                        "head",
                        "options",
                    }  # fmt: skip
                )
            ):
                method = node.args[0].value if node.args and isinstance(
                    node.args[0], ast.Constant) else None  # fmt: skip
                calls.append((name, node.func.attr, method))
    assert calls == [("fetch.py", "stream", "GET")]


async def test_inside_the_tls_tunnel_only_get_reaches_the_site() -> None:
    methods: list[str] = []
    async with fixture_site({"__methods__": methods, "/": html("<p>TLS page</p>")},
                            tls=True) as (proxy_url, base, _):  # fmt: skip
        # Test-only: accept the fixture's self-signed certificate to see inside the tunnel.
        result = await get(proxy_url, base + "/", verify=False)
    assert result.status == "ok" and methods == ["GET"]


async def test_the_rpc_cannot_choose_a_method_or_send_a_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from crawler import service

    methods: list[str] = []
    with site({"__methods__": methods, "/form": html("<p>form page</p>")}) as port:
        dns = Dns({FIX: ["127.0.0.1"]})
        async with proxy(dns, frozenset({(FIX, port)})) as proxy_url:
            monkeypatch.setenv("CRAWLER_PROXY_URL", proxy_url)
            transport = httpx.ASGITransport(app=service.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://crawler") as c:
                res = await c.post("/fetch", json={
                    "url": f"http://{FIX}:{port}/form", "method": "POST", "data": "a=1",
                    "body": "x", "headers": {"Cookie": "s=1"}})  # fmt: skip
    assert res.json()["status"] == "ok" and methods == ["GET"]


async def test_an_https_page_never_redirects_to_plain_http() -> None:
    """Seen on the approved real site: https://…/author/X redirected to http://…/author/X/."""
    routes: dict[str, Any] = {}
    with site(routes, tls=True) as tls_port:
        routes["/"] = redirect(f"http://{FIX}:{tls_port}/plain")
        dns = Dns({FIX: ["127.0.0.1"]})
        async with proxy(dns, frozenset({(FIX, tls_port)})) as proxy_url:
            result = await get(proxy_url, f"https://{FIX}:{tls_port}/", verify=False)
    assert result.status == "refused" and "downgrades HTTPS to HTTP" in result.reason


async def test_redirect_hops_are_paced() -> None:
    import time

    routes = {"/r0": redirect("/r1"), "/r1": redirect("/r2"), "/r2": html("<p>end</p>")}
    async with fixture_site(routes) as (proxy_url, base, _):
        started = time.monotonic()
        result = await get(proxy_url, base + "/r0", limits=Limits(redirect_delay=0.4))
        elapsed = time.monotonic() - started
    assert result.status == "ok" and len(result.redirects) == 2 and elapsed >= 0.8
