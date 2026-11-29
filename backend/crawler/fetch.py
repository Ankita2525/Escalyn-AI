"""One bounded, validated fetch through the egress proxy (used by crawler.service)."""

import asyncio
import ssl
from dataclasses import dataclass, field
from urllib.parse import urljoin

import httpx

from crawler.urls import Target, UrlRefused, canonical

USER_AGENT = "EscalynCrawler/1.0 (sandbox demo; respects robots.txt)"
TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")
ROBOTS_TYPES = ("text/plain",)
REDIRECTS = {301, 302, 303, 307, 308}


@dataclass(frozen=True)
class Limits:
    max_bytes: int = 2_000_000  # after decompression
    timeout: float = 20
    max_redirects: int = 5
    redirect_delay: float = 1.0  # pacing: a redirect hop is a request to the site too


@dataclass
class Result:
    status: str  # ok | not_modified | refused | http_error | bad_type | too_large | error
    reason: str = ""
    url: str = ""  # the final, canonical URL
    http_status: int | None = None
    content_type: str = ""
    etag: str | None = None
    last_modified: str | None = None
    body: bytes = b""
    redirects: list[str] = field(default_factory=list)


async def fetch(
    url: str,
    *,
    proxy_url: str,
    allowed_host: str | None = None,
    accept: tuple[str, ...] = TEXT_TYPES,
    limits: Limits = Limits(),
    if_none_match: str | None = None,
    if_modified_since: str | None = None,
    test_hosts: frozenset[str] = frozenset(),
    verify: ssl.SSLContext | bool = True,
) -> Result:
    if not proxy_url:
        return Result("refused", "no egress proxy configured: refusing to fetch directly")
    try:
        target: Target = canonical(url, test_hosts=test_hosts)
    except UrlRefused as exc:
        return Result("refused", str(exc))
    if allowed_host and target.host != allowed_host:
        return Result("refused", "outside the allowed site", url=target.url)
    headers = {"User-Agent": USER_AGENT, "Accept": ", ".join(accept),
               "Accept-Encoding": "gzip, identity"}  # fmt: skip
    if if_none_match:
        headers["If-None-Match"] = if_none_match
    if if_modified_since:
        headers["If-Modified-Since"] = if_modified_since
    redirects: list[str] = []
    async with httpx.AsyncClient(
        proxy=proxy_url, trust_env=False, follow_redirects=False, verify=verify,
        timeout=httpx.Timeout(limits.timeout, connect=8), max_redirects=0,
        # One request per proxy connection (the proxy forwards exactly one).
        limits=httpx.Limits(max_keepalive_connections=0),
    ) as client:  # fmt: skip
        for _ in range(limits.max_redirects + 1):
            try:
                async with client.stream("GET", target.url, headers=headers) as response:
                    location = response.headers.get("location", "")
                    # Only real redirects (httpx also calls 304 a redirect: it is not one here).
                    if response.status_code in REDIRECTS and location:
                        try:
                            nxt = canonical(urljoin(target.url, location), test_hosts=test_hosts)
                        except UrlRefused as exc:
                            return Result("refused", f"redirect refused: {exc}", url=target.url)
                        if allowed_host and nxt.host != allowed_host:
                            return Result("refused", "redirect leaves the allowed site",
                                          url=target.url)  # fmt: skip
                        if target.scheme == "https" and nxt.scheme == "http":
                            # Plain HTTP could be altered in transit: never trade TLS away.
                            return Result("refused", "redirect downgrades HTTPS to HTTP",
                                          url=target.url)  # fmt: skip
                    else:
                        return await _read(response, target, accept, limits, redirects)
                redirects.append(nxt.url)
                target = nxt
                await asyncio.sleep(limits.redirect_delay)
            except httpx.ProxyError:
                return Result("refused", "the egress proxy refused this destination",
                              url=target.url)  # fmt: skip
            except httpx.ConnectError as exc:
                if "CERTIFICATE_VERIFY_FAILED" in str(exc) or "certificate" in str(exc).lower():
                    return Result("error", "TLS certificate verification failed", url=target.url)
                return Result("error", "could not connect", url=target.url)
            except httpx.TimeoutException:
                return Result("error", "timed out", url=target.url)
            except (httpx.HTTPError, ValueError):
                return Result("error", "transfer failed", url=target.url)
    return Result("refused", "too many redirects", url=target.url, redirects=redirects)


async def _read(
    response: httpx.Response, target: Target, accept: tuple[str, ...], limits: Limits,
    redirects: list[str],
) -> Result:  # fmt: skip
    base = Result("ok", url=target.url, http_status=response.status_code, redirects=redirects,
                  etag=response.headers.get("etag"),
                  last_modified=response.headers.get("last-modified"))  # fmt: skip
    if response.status_code == 304:
        base.status = "not_modified"
        return base
    if response.status_code >= 400:
        base.status, base.reason = "http_error", f"HTTP {response.status_code}"
        return base
    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
    base.content_type = content_type
    if content_type not in accept:
        base.status, base.reason = "bad_type", f"content type not allowed ({content_type or '?'})"
        return base
    declared = response.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limits.max_bytes:
        base.status, base.reason = "too_large", "response too large"
        return base
    body = bytearray()
    async for chunk in response.aiter_bytes():  # decoded: counts DEcompressed bytes
        body += chunk
        if len(body) > limits.max_bytes:
            base.status, base.reason = "too_large", "response too large after decompression"
            return base
    base.body = bytes(body)
    return base
