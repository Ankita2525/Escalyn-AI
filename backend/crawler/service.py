"""Internal fetch RPC for the crawl runner (reachable only on the internal crawl_rpc network).

    uvicorn crawler.service:app --host 0.0.0.0 --port 8200

Holds no credentials. Requires CRAWLER_PROXY_URL; without it every fetch is refused."""

import base64
import os

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from crawler.fetch import ROBOTS_TYPES, TEXT_TYPES, Limits, fetch

MAX_BYTES = 2_000_000


def _test_hosts() -> frozenset[str]:
    raw = os.environ.get("CRAWLER_TEST_HOSTS", "")
    if raw and os.environ.get("ENV", "development") == "production":
        raise SystemExit("CRAWLER_TEST_HOSTS is refused when ENV=production")
    return frozenset(h.strip().lower() for h in raw.split(",") if h.strip())


TEST_HOSTS = _test_hosts()


async def do_fetch(request: Request) -> JSONResponse:
    body = await request.json()
    if not isinstance(body, dict) or not isinstance(body.get("url"), str):
        return JSONResponse({"status": "refused", "reason": "bad request"}, status_code=400)
    robots = body.get("kind") == "robots"
    result = await fetch(
        body["url"], proxy_url=os.environ.get("CRAWLER_PROXY_URL", ""),
        allowed_host=body.get("allowed_host") or None,
        accept=ROBOTS_TYPES if robots else TEXT_TYPES,
        limits=Limits(max_bytes=min(int(body.get("max_bytes") or MAX_BYTES), MAX_BYTES)),
        if_none_match=body.get("if_none_match"), if_modified_since=body.get("if_modified_since"),
        test_hosts=TEST_HOSTS,
    )  # fmt: skip
    return JSONResponse({
        "status": result.status, "reason": result.reason, "url": result.url,
        "http_status": result.http_status, "content_type": result.content_type,
        "etag": result.etag, "last_modified": result.last_modified,
        "redirects": result.redirects, "body": base64.b64encode(result.body).decode(),
    })  # fmt: skip


async def health(_: Request) -> JSONResponse:
    return JSONResponse({"status": "ok", "proxy": bool(os.environ.get("CRAWLER_PROXY_URL"))})


app = Starlette(routes=[Route("/fetch", do_fetch, methods=["POST"]),
                        Route("/healthz", health)])  # fmt: skip
