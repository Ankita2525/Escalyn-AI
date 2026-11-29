"""URL canonicalisation and the URL-level rules (first line of defence; the proxy is the
boundary). Fails closed: anything unusual is refused rather than repaired."""

import posixpath
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

MAX_URL_LENGTH = 2048
ALLOWED_PORTS = {"http": 80, "https": 443}
TRACKING_PARAMS = re.compile(r"^(utm_[a-z]+|gclid|fbclid|mc_eid|mc_cid|_hsenc|_hsmi|ref)$", re.I)
# A hostname that a resolver could read as an IP address in any notation (decimal, octal,
# hex, short forms such as 127.1) or that only exists inside a network.
_NUMERIC_HOST = re.compile(r"^[0-9a-fx.:\[\]]+$", re.I)
_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home", ".corp", ".intranet",
                   ".test", ".invalid", ".example", ".onion", ".arpa")  # fmt: skip


class UrlRefused(ValueError):
    """Carries a short, safe reason (never echoes credentials from the URL)."""


@dataclass(frozen=True)
class Target:
    url: str  # canonical
    scheme: str
    host: str  # IDNA (ASCII), lower case
    port: int

    @property
    def origin(self) -> str:
        default = ALLOWED_PORTS[self.scheme] == self.port
        return f"{self.scheme}://{self.host}" + ("" if default else f":{self.port}")


def _host(raw: str, *, test_hosts: frozenset[str]) -> str:
    host = raw.strip().rstrip(".").lower()
    if not host:
        raise UrlRefused("missing host")
    if host in test_hosts:  # explicit, test-only fixture names; never set in production
        return host
    if _NUMERIC_HOST.match(host) or host.startswith("["):
        raise UrlRefused("IP addresses are not allowed; use a domain name")
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except UnicodeError:
        raise UrlRefused("invalid host name") from None
    labels = ascii_host.split(".")
    if len(labels) < 2 or not all(_LABEL.match(label) for label in labels):
        raise UrlRefused("invalid or single-label host name")
    if ascii_host == "localhost" or ascii_host.endswith(_LOCAL_SUFFIXES):
        raise UrlRefused("local or reserved host names are not allowed")
    if labels[-1].isdigit():
        raise UrlRefused("invalid top-level domain")
    return ascii_host


def canonical(url: str, *, test_hosts: frozenset[str] = frozenset()) -> Target:
    if len(url) > MAX_URL_LENGTH:
        raise UrlRefused("URL too long")
    if any(ord(c) < 0x21 for c in url) or "\\" in url:
        raise UrlRefused("URL contains control characters, spaces or backslashes")
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_PORTS:
        raise UrlRefused("only http and https URLs are allowed")
    if parts.username or parts.password or "@" in parts.netloc:
        raise UrlRefused("URLs with credentials are not allowed")
    try:
        port = parts.port or ALLOWED_PORTS[scheme]
    except ValueError:
        raise UrlRefused("invalid port") from None
    if port != ALLOWED_PORTS[scheme] and (parts.hostname or "") not in test_hosts:
        raise UrlRefused("only the standard ports 80 (http) and 443 (https) are allowed")
    host = _host(parts.hostname or "", test_hosts=test_hosts)
    path = posixpath.normpath(unquote(parts.path or "/")) if parts.path not in ("", "/") else "/"
    if parts.path.endswith("/") and path != "/":
        path += "/"
    path = quote(path, safe="/-._~!$&'()*+,;=:@%")
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                             if not TRACKING_PARAMS.match(k)))  # fmt: skip
    default = ALLOWED_PORTS[scheme] == port
    netloc = host if default else f"{host}:{port}"
    return Target(urlunsplit((scheme, netloc, path, query, "")), scheme, host, port)


def same_site(a: Target, b: Target) -> bool:
    """Bounded crawls stay on the start URL's exact host (scheme may upgrade to https)."""
    return a.host == b.host and (a.port == b.port or b.scheme == "https")
