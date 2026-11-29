"""Phase 8B closeout: robots.txt per RFC 9309 (crawler/robots.py) and fail-closed fetch handling."""

# ruff: noqa: F811  (pytest fixtures imported from another test module)
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from crawler import robots
from crawler.fetch import ROBOTS_TYPES, Limits
from tests.crawl_fixtures import html, redirect
from tests.test_crawl import Web, crawl, job, staff, web  # noqa: F401
from tests.test_crawler_net import fixture_site, get

UA = "EscalynCrawler"


def allowed(text: str, path: str) -> bool:
    return robots.parse(text, product=UA).allowed(path)


@pytest.mark.parametrize(
    ("rules", "path", "expected"),
    [
        # wildcards and end-of-path anchors (RFC 9309 2.2.3)
        ("Disallow: /*.pdf$", "/files/a.pdf", False),
        ("Disallow: /*.pdf$", "/files/a.pdf?x=1", True),
        ("Disallow: /*.pdf", "/files/a.pdf?x=1", False),
        ("Disallow: /private*/", "/private-area/x", False),
        ("Disallow: /*?session=", "/a?session=1", False),
        ("Disallow: /*?session=", "/a?id=1", True),
        ("Disallow: /$", "/", False),
        ("Disallow: /$", "/page", True),
        ("Disallow: /a$b", "/a$b", False),  # $ is only special at the end
        ("Disallow: /**/x", "/q/r/x", False),
        # longest match wins; allow beats disallow on a tie (2.2.2)
        ("Disallow: /docs\nAllow: /docs/public", "/docs/public/a", True),
        ("Allow: /docs\nDisallow: /docs/private", "/docs/private/a", False),
        ("Disallow: /page\nAllow: /page", "/page", True),
        ("Disallow: /*.html\nAllow: /a.html", "/a.html", True),
        ("Allow: /$\nDisallow: /", "/", True),
        ("Allow: /$\nDisallow: /", "/x", False),
        # percent-encoding: both sides normalised the same way (2.2.2)
        ("Disallow: /%7Ejoe", "/~joe/index", False),
        ("Disallow: /~joe", "/%7ejoe/index", False),
        ("Disallow: /a%2Fb", "/a/b", True),  # an encoded slash is not a slash
        ("Disallow: /a%2fb", "/a%2Fb", False),
        ("Disallow: /café", "/caf%C3%A9", False),
        ("Disallow: /caf%C3%A9", "/café", False),
        # empty and malformed rules
        ("Disallow:", "/anything", True),
        ("Disallow: \nAllow:", "/anything", True),
        ("Disalow: /typo\nnonsense line\n: /x", "/typo", True),
        ("Disallow: /x # comment", "/x", False),
        # /robots.txt itself is always allowed
        ("Disallow: /", "/robots.txt", True),
        ("Disallow: /", "/", False),
    ],
)  # fmt: skip
def test_rule_matching(rules: str, path: str, expected: bool) -> None:
    assert allowed(f"User-agent: *\n{rules}\n", path) is expected


def test_user_agent_group_selection() -> None:
    text = (
        "﻿User-agent: *\nDisallow: /\n\n"
        "User-agent: OtherBot\nAllow: /\n\n"
        "user-agent: escalyncrawler/2.0\nDisallow: /secret\n"
        "User-agent: EscalynCrawler\nDisallow: /also\nCrawl-delay: 3\n"
    )
    rules = robots.parse(text, product=UA)
    # Our groups are used (case-insensitive, version ignored, combined); "*" is not.
    assert rules.allowed("/page") and not rules.allowed("/secret") and not rules.allowed("/also")
    assert rules.crawl_delay == 3
    # Without a group of ours, the "*" group applies.
    assert not robots.parse(text, product="SomeoneElse").allowed("/page")
    # Consecutive user-agent lines share one group; rules before any user-agent are ignored.
    shared = "Disallow: /orphan\nUser-agent: a\nUser-agent: EscalynCrawler\nDisallow: /x\n"
    assert not allowed(shared, "/x") and allowed(shared, "/orphan")
    # No group at all: everything allowed.
    assert allowed("", "/x") and allowed("# only a comment\n", "/x")


def test_huge_robots_files_are_bounded() -> None:
    text = "User-agent: *\n" + "Disallow: /x\n" * 100_000 + "Disallow: /late\n"
    assert not allowed(text, "/x") and allowed(text, "/late")  # past 500 KiB: not read


def test_disallow_all_refuses_everything() -> None:
    assert not robots.DisallowAll().allowed("/") and not robots.DisallowAll().allowed("/robots.txt")


# ---- fetch status handling through the real runner path ------------------------------------
def _slow(handler: Any) -> tuple[int, dict[str, str], bytes]:
    import time

    time.sleep(3)
    return 200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n"


@pytest.mark.parametrize(
    ("robots_reply", "fetchable"),
    [
        ((404, {"Content-Type": "text/plain"}, b"nope"), True),  # unavailable: no rules
        ((403, {"Content-Type": "text/plain"}, b"nope"), False),  # deviation: access denied
        ((401, {"WWW-Authenticate": "Basic"}, b""), False),  # deviation: access denied
        ((400, {}, b""), True),
        ((410, {}, b""), True),
        ((429, {"Retry-After": "60"}, b""), False),  # deviation: treated as unreachable
        ((500, {}, b""), False),  # unreachable: disallow all
        ((503, {}, b""), False),
        ((200, {"Content-Type": "text/html"}, b"<html>robots</html>"), False),  # wrong type
        (redirect("/robots-real.txt"), True),  # same-host redirect: followed
        (redirect("http://169.254.169.254/robots.txt"), False),  # SSRF: refused -> disallow
        (redirect("http://other.fixture/robots.txt"), False),  # other host: deviation, disallow
        (redirect("/loop"), False),  # redirect loop: disallow
    ],
)  # fmt: skip
async def test_robots_fetch_outcomes(
    client: AsyncClient, web: Web, owner: AsyncEngine, robots_reply: Any, fetchable: bool
) -> None:
    web.routes["/robots.txt"] = robots_reply
    web.routes["/robots-real.txt"] = (200, {"Content-Type": "text/plain"}, b"User-agent: *\n")
    web.routes["/loop"] = redirect("/loop")
    web.routes["/page"] = html("<p>Our support team answers every message within one day.</p>")
    created = await crawl(client, await staff(client), web.base + "/page")
    assert await web.runner.run_once()
    [page] = (await job(client, await staff(client), created["id"]))["pages"]
    assert (page["outcome"] == "new") is fetchable, page
    if not fetchable:
        assert page["outcome"] == "robots" and "robots.txt unavailable" in page["reason"]
    assert ("/page" in [p for p, _ in web.log]) is fetchable  # never requested when refused


async def test_unreachable_and_timed_out_robots_fail_closed(client: AsyncClient, web: Web) -> None:
    original = web.runner.fetcher

    async def unreachable(payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("kind") == "robots":
            return {"status": "error", "reason": "timed out", "http_status": None}
        return await original(payload)

    web.routes["/page"] = html("<p>Our support team answers every message within one day.</p>")
    web.runner.fetcher = unreachable
    created = await crawl(client, await staff(client), web.base + "/page")
    assert await web.runner.run_once()
    [page] = (await job(client, await staff(client), created["id"]))["pages"]
    assert page["outcome"] == "robots" and "timed out" in page["reason"]
    assert "/page" not in [p for p, _ in web.log]


async def test_a_slow_robots_txt_times_out_in_the_fetcher() -> None:
    async with fixture_site({"/robots.txt": _slow}) as (proxy_url, base, _):
        result = await get(proxy_url, base + "/robots.txt", accept=ROBOTS_TYPES,
                           limits=Limits(timeout=1))  # fmt: skip
    assert result.status == "error" and "timed out" in result.reason.lower()


async def test_wildcard_rules_are_honoured_in_a_site_crawl(client: AsyncClient, web: Web) -> None:
    rules = b"User-agent: *\nDisallow: /*?print=\nDisallow: /*.htm$\nAllow: /docs/*.htm$\n"
    web.routes["/robots.txt"] = (200, {"Content-Type": "text/plain"}, rules)
    text = "<p>Opening hours are nine to five on weekdays for all stores.</p>"
    links = '<a href="/a?print=1">p</a><a href="/old.htm">o</a><a href="/docs/new.htm">n</a>'
    web.routes["/"] = html(text + links)
    web.routes["/docs/new.htm"] = html("<p>Delivery is free for every order above fifty.</p>")
    created = await crawl(client, await staff(client), web.base + "/", mode="site", max_depth=1)
    assert await web.runner.run_once()
    pages = {p["url"].removeprefix(web.base): p["outcome"]
             for p in (await job(client, await staff(client), created["id"]))["pages"]}  # fmt: skip
    assert pages == {"/": "new", "/a?print=1": "robots", "/old.htm": "robots",
                     "/docs/new.htm": "new"}  # fmt: skip
    fetched = [p for p, _ in web.log]
    assert "/a?print=1" not in fetched and "/old.htm" not in fetched
