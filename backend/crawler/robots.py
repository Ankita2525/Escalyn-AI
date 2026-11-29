"""robots.txt per RFC 9309 (Robots Exclusion Protocol), standard library only.

    rules = parse(text, product="EscalynCrawler")
    rules.allowed("/path?query")

Behaviour (RFC section in brackets):
- Groups start with one or more `user-agent` lines; rules follow. The crawler obeys the group(s)
  whose user-agent equals its product token, case-insensitively; matching groups are combined.
  Only if none matches, the `*` group(s). No group = everything allowed [2.2.1].
- `allow` / `disallow` paths may use `*` (any sequence) and a trailing `$` (end of the path)
  [2.2.3]. The MOST SPECIFIC match wins, i.e. the longest pattern in octets; on a tie between
  allow and disallow, allow wins [2.2.2]. An empty path is not a rule. `/robots.txt` is always
  allowed [2.2.2].
- Paths are compared after the same normalisation on both sides: percent-encoded unreserved
  characters are decoded, other percent escapes are upper-cased, and non-ASCII is UTF-8
  percent-encoded [2.2.2].
- Unknown or malformed lines are ignored; a UTF-8 BOM is ignored; at most 500 KiB is parsed
  [2.5]. `crawl-delay` (not in the RFC) is read for our group only.
- Fetch status handling lives in the crawl runner (`app/modules/crawl/runner.py`):
  2xx parse; 4xx = no rules [2.3.1.3] EXCEPT 401, 403 and 429; those, 5xx, timeouts, network
  errors, refused redirects and wrong content types = disallow everything [2.3.1.4] (fail closed).

Deliberate deviations, all toward caution: a robots.txt redirect is followed only within the
same host and the existing SSRF rules (RFC allows following redirects to other hosts; we treat
that as unreachable, i.e. disallow all); 401 and 403 (access denied) and 429 (rate limited) are
treated as disallow-all rather than "4xx = no rules".
"""

import re
from dataclasses import dataclass, field

MAX_BYTES = 500 * 1024
_UNRESERVED = re.compile(r"[A-Za-z0-9\-._~]")


def normalise(path: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(path):
        c = path[i]
        if c == "%" and i + 2 < len(path) and re.fullmatch(r"[0-9A-Fa-f]{2}", path[i + 1 : i + 3]):
            decoded = chr(int(path[i + 1 : i + 3], 16))
            out.append(
                decoded if _UNRESERVED.fullmatch(decoded) else "%" + path[i + 1 : i + 3].upper()
            )
            i += 3
            continue
        if ord(c) > 0x7E or ord(c) < 0x21:
            out.append("".join(f"%{b:02X}" for b in c.encode("utf-8")))
        else:
            out.append(c)
        i += 1
    return "".join(out)


@dataclass(frozen=True)
class Rule:
    allow: bool
    pattern: str  # normalised; may contain * and a trailing $
    regex: re.Pattern[str]

    @classmethod
    def make(cls, allow: bool, raw: str) -> "Rule":
        pattern = normalise(raw)
        anchored = pattern.endswith("$")
        body = pattern[:-1] if anchored else pattern
        regex = ".*".join(re.escape(part) for part in body.split("*"))
        return cls(allow, pattern, re.compile(regex + ("$" if anchored else ""), re.S))


@dataclass
class Rules:
    rules: list[Rule] = field(default_factory=list)
    crawl_delay: float | None = None

    def allowed(self, path_and_query: str) -> bool:
        path = normalise(path_and_query or "/")
        if path == "/robots.txt":
            return True
        best: Rule | None = None
        for rule in self.rules:
            if rule.regex.match(path):
                # Longest pattern wins; on equal length an allow beats a disallow.
                if (
                    best is None
                    or len(rule.pattern) > len(best.pattern)
                    or (len(rule.pattern) == len(best.pattern) and rule.allow and not best.allow)
                ):
                    best = rule
        return best is None or best.allow


class DisallowAll(Rules):
    """robots.txt could not be determined safely: nothing may be fetched."""

    def allowed(self, path_and_query: str) -> bool:
        return False


def parse(text: str, product: str) -> Rules:
    token = product.lower()
    groups: list[tuple[list[str], list[Rule], list[float]]] = []
    agents: list[str] = []
    rules: list[Rule] = []
    delays: list[float] = []
    in_rules = False
    for raw_line in text[:MAX_BYTES].lstrip("﻿").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if in_rules:  # a user-agent line after rules starts a new group
                groups.append((agents, rules, delays))
                agents, rules, delays, in_rules = [], [], [], False
            agents.append(value.split("/", 1)[0].strip().lower())
        elif key in ("allow", "disallow"):
            if not agents:
                continue  # rules before any user-agent belong to no group
            in_rules = True
            if value:  # an empty path is not a rule
                rules.append(Rule.make(key == "allow", value))
        elif key == "crawl-delay" and agents:
            in_rules = True
            try:
                delays.append(float(value))
            except ValueError:
                pass
    if agents:
        groups.append((agents, rules, delays))
    mine = [g for g in groups if token in g[0]]
    chosen = mine or [g for g in groups if "*" in g[0]]
    result = Rules(rules=[r for g in chosen for r in g[1]])
    found = [d for g in chosen for d in g[2] if d >= 0]
    result.crawl_delay = max(found) if found else None
    return result
