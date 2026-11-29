"""Egress-filtering forward proxy: the crawler's ONLY route out of its internal networks.

    python -m crawler.proxy          (listens on 0.0.0.0:3128 inside its container)

For every connection it:
  1. accepts only CONNECT host:443 (HTTPS, TLS stays end-to-end between crawler and site) or an
     absolute-form GET/HEAD http://host[:80]/... (plain HTTP);
  2. refuses IP literals in any notation, local or reserved names, and other ports;
  3. resolves the name ITSELF, once, and refuses if ANY returned address is not globally
     routable (IPv4 and IPv6, incl. mapped/6to4/Teredo/NAT64 forms, link-local, metadata);
  4. connects to that exact validated address (pinning: no second lookup, no DNS rebinding);
  5. caps bytes and time per connection, and concurrent connections.
Requests are parsed strictly (one request per connection, no bodies, no framing headers, no
bare CR/LF, no obs-fold, Host must match the authority). For plain HTTP exactly ONE rewritten
request with an allow-listed set of headers is sent upstream and nothing else the client sends
is forwarded. Responses are never cached. Nothing is logged except the
decision, the host and a reason (never paths with queries or headers).
"""

import asyncio
import ipaddress
import os
import re
import socket
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from crawler.netpolicy import IPAddress, is_public
from crawler.urls import UrlRefused, _host

Resolver = Callable[[str, int], Awaitable[list[IPAddress]]]
Connector = Callable[[str, int], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]
MAX_HEADER_BYTES = 16 * 1024
MAX_TUNNEL_BYTES = 12 * 1024 * 1024
MAX_SECONDS = 60
CONNECT_TIMEOUT = 8
ALLOWED = {"CONNECT": 443, "GET": 80, "HEAD": 80}
MAX_CONNECTIONS = 32
_REQUEST_LINE = re.compile(r"(GET|HEAD|CONNECT) ([\x21-\x7e]+) HTTP/1\.[01]")
_HEADER = re.compile(r"([!#$%&'*+.^_`|~0-9A-Za-z-]+):[ \t]*([\x20-\x7e\t]*?)[ \t]*")
# Framing and protocol-switching headers are refused outright (no bodies, no upgrades).
_FORBIDDEN = {"content-length", "transfer-encoding", "expect", "upgrade", "te", "trailer"}
# The only request headers forwarded upstream for plain HTTP (all set by crawler/fetch.py).
_FORWARD = {"user-agent", "accept", "accept-encoding", "accept-language", "if-none-match",
            "if-modified-since"}  # fmt: skip


def parse_head(head: bytes) -> tuple[str, str, list[tuple[str, str]]]:
    """Strict HTTP/1.1 request head. Raises Refused(400) for anything ambiguous."""
    text = head.decode("latin-1")
    if not text.endswith("\r\n\r\n"):
        raise Refused(400, "malformed request")
    lines = text[:-4].split("\r\n")
    if any("\r" in line or "\n" in line or "\x00" in line for line in lines):
        raise Refused(400, "bare CR or LF in request")
    match = _REQUEST_LINE.fullmatch(lines[0])
    if not match:
        raise Refused(405 if lines[0].split(" ")[0] not in ALLOWED else 400,
                      "method not allowed" if lines[0].split(" ")[0] not in ALLOWED
                      else "malformed request line")  # fmt: skip
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        h = _HEADER.fullmatch(line)
        if not h:  # also refuses obs-fold, empty names and whitespace before the colon
            raise Refused(400, "malformed header")
        headers.append((h.group(1).lower(), h.group(2)))
    names = [n for n, _ in headers]
    if _FORBIDDEN & set(names):
        raise Refused(400, "request bodies and framing headers are not allowed")
    if names.count("host") > 1:
        raise Refused(400, "duplicate Host header")
    return match.group(1), match.group(2), headers


async def system_resolver(host: str, port: int) -> list[IPAddress]:
    loop = asyncio.get_running_loop()
    infos = await asyncio.wait_for(
        loop.getaddrinfo(host, port, type=socket.SOCK_STREAM), timeout=CONNECT_TIMEOUT
    )
    return [ipaddress.ip_address(info[4][0]) for info in infos]


class Refused(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass
class EgressProxy:
    resolver: Resolver = system_resolver
    connector: Connector = asyncio.open_connection  # tests record the pinned address here
    # TEST ONLY: exact (host, port) pairs allowed despite non-public addresses, so tests and the
    # optional local fixture site can run offline. Empty in production (enforced in main()).
    fixture_allow: frozenset[tuple[str, int]] = frozenset()
    decisions: list[tuple[str, str, str]] = field(default_factory=list)
    max_connections: int = MAX_CONNECTIONS
    active: int = 0

    def _log(self, decision: str, host: str, reason: str) -> None:
        self.decisions.append((decision, host, reason))
        print(f"egress {decision} host={host} reason={reason}", file=sys.stderr, flush=True)

    async def resolve_and_check(self, host: str, port: int) -> IPAddress:
        try:
            name = _host(host, test_hosts=frozenset(h for h, _ in self.fixture_allow))
        except UrlRefused as exc:
            raise Refused(403, f"host refused: {exc}") from None
        try:
            addresses = await self.resolver(name, port)
        except (OSError, TimeoutError):
            raise Refused(502, "name did not resolve") from None
        if not addresses:
            raise Refused(502, "name did not resolve")
        if (name, port) in self.fixture_allow:
            return addresses[0]
        bad = [a for a in addresses if not is_public(a)]
        if bad:  # ALL addresses must be public, or a resolver could mix in a private one
            raise Refused(403, "destination address is not public")
        return addresses[0]  # pinned: we connect to exactly this address

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        host = "-"
        self.active += 1
        try:
            if self.active > self.max_connections:
                raise Refused(503, "too many connections")
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10)
            if len(head) > MAX_HEADER_BYTES:
                raise Refused(431, "headers too large")
            method, target, headers = parse_head(head)
            if method == "CONNECT":
                authority = target
            else:
                if not target.lower().startswith("http://"):
                    raise Refused(400, "absolute http:// URL required")
                authority = target[7:].split("/", 1)[0]
            if "@" in authority:
                raise Refused(403, "credentials in URL")
            if ":" in authority:
                host, _, port_text = authority.rpartition(":")
            else:
                host, port_text = authority, "" if method == "CONNECT" else "80"
            port = int(port_text) if re.fullmatch(r"[1-9][0-9]{0,4}", port_text) else -1
            if port != ALLOWED[method] and (host, port) not in self.fixture_allow:
                raise Refused(403, "port not allowed")
            given = [v for n, v in headers if n == "host"]
            if given and given[0].lower() not in (authority.lower(), host.lower()):
                raise Refused(400, "Host header does not match the request target")
            address = await self.resolve_and_check(host, port)
            try:
                up_reader, up_writer = await asyncio.wait_for(
                    self.connector(str(address), port), timeout=CONNECT_TIMEOUT
                )
            except (OSError, TimeoutError):
                raise Refused(502, "could not connect") from None
            self._log("allow", host, method)
            if method == "CONNECT":
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                await writer.drain()
                await self._pump(reader, writer, up_reader, up_writer)
            else:
                rest = target[7:]
                path = "/" + rest.split("/", 1)[1] if "/" in rest else "/"
                kept = "".join(
                    f"{'-'.join(w.capitalize() for w in n.split('-'))}: {v}\r\n"
                    for n, v in headers
                    if n in _FORWARD
                )
                up_writer.write(
                    f"{method} {path} HTTP/1.1\r\nHost: {authority}\r\nConnection: close\r\n"
                    f"{kept}\r\n".encode("latin-1")
                )
                await up_writer.drain()
                # One request per connection: nothing more from the client goes upstream.
                await self._pump(None, writer, up_reader, up_writer)
        except Refused as exc:
            self._log("deny", host, exc.reason)
            body = exc.reason.encode()
            status = (
                f"HTTP/1.1 {exc.status} Refused\r\nContent-Type: text/plain\r\n"
                f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
            )
            writer.write(status.encode() + body)
            try:
                await writer.drain()
            except OSError:
                pass
        except (ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError):
            self._log("deny", host, "malformed request")
        finally:
            self.active -= 1
            writer.close()

    async def _pump(
        self, reader: asyncio.StreamReader | None, writer: asyncio.StreamWriter,
        up_reader: asyncio.StreamReader, up_writer: asyncio.StreamWriter,
    ) -> None:  # fmt: skip
        budget = {"bytes": MAX_TUNNEL_BYTES}
        deadline = time.monotonic() + MAX_SECONDS

        async def copy(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
            try:
                while time.monotonic() < deadline:
                    chunk = await asyncio.wait_for(src.read(65536), timeout=MAX_SECONDS)
                    if not chunk:
                        break
                    budget["bytes"] -= len(chunk)
                    if budget["bytes"] < 0:
                        break  # cut the connection: the crawler reports a truncated response
                    dst.write(chunk)
                    await dst.drain()
            except (OSError, TimeoutError):
                pass
            finally:
                dst.close()

        if reader is None:  # plain HTTP: response only
            await copy(up_reader, writer)
            up_writer.close()
        else:
            await asyncio.gather(copy(reader, up_writer), copy(up_reader, writer))


async def serve(proxy: EgressProxy, host: str, port: int) -> asyncio.Server:
    return await asyncio.start_server(proxy.handle, host, port, limit=MAX_HEADER_BYTES)


def main() -> None:
    allow: set[tuple[str, int]] = set()
    raw = os.environ.get("EGRESS_TEST_FIXTURE", "").strip()  # e.g. crawl-fixture:8080
    if raw:
        if os.environ.get("ENV", "development") == "production":
            print("egress: EGRESS_TEST_FIXTURE is refused when ENV=production", file=sys.stderr)
            sys.exit(2)
        name, _, port = raw.rpartition(":")
        allow.add((name.lower(), int(port)))
        print(f"egress: TEST FIXTURE ALLOWED {name}:{port} (local testing only)", file=sys.stderr)

    async def run() -> None:
        server = await serve(EgressProxy(fixture_allow=frozenset(allow)), "0.0.0.0", 3128)  # noqa: S104
        async with server:
            await server.serve_forever()

    asyncio.run(run())


if __name__ == "__main__":
    main()
