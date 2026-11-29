"""Bounded real-world website ingestion smoke test (Phase 8B closeout). REQUIRES APPROVAL.

    make crawl-realworld-smoke URL=https://site.example/page CONFIRM=site.example
    make crawl-realworld-smoke URL=https://site.example/page CONFIRM=site.example DRY_RUN=1

Runs against the RUNNING stack in its NORMAL configuration (no fixture overlay, no test hosts):
the real crawl runner, isolated crawler and egress proxy, ordinary DNS and TLS. It:
  1. refuses unless CONFIRM equals the URL's host (a typo cannot crawl another site);
  2. creates a TEMPORARY tenant (so nothing from the site can reach the demo organizations),
     then starts ONE site crawl there: at most 3 pages, depth 1, robots.txt honoured,
     the runner's 1 s minimum per-request delay (robots Crawl-delay wins);
  3. waits for indexing by the existing worker, then checks: every page internal and
     unreviewed, provenance (source URL, retrieval time, HTTP status, hash), public retrieval
     finds nothing, staff retrieval cites the crawled document;
  4. crawls again: unchanged pages must not create new versions;
  5. deletes ONLY the documents this run created, through the API (audited), and prints the
     temporary tenant's slug for `make delete-tenant TENANT=<slug>`.
No model is called (only retrieval). Prints no secret. Standard library only (Python 3.9+).
"""

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

API = os.environ.get("API_URL", "http://localhost:8000") + "/api/v1"
MAX_PAGES = 3


def call(method, path, token=None, tenant=None, body=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if tenant:
        headers["X-Tenant-Id"] = tenant
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(API + path, data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=60) as res:  # noqa: S310 - local API only
            raw = res.read()
            return res.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"null")


def check(ok, label):
    print(("  PASS  " if ok else "  FAIL  ") + label)
    if not ok:
        raise SystemExit(1)


def main():
    url, confirm = os.environ.get("URL", ""), os.environ.get("CONFIRM", "")
    host = urlsplit(url).hostname or ""
    if not url.startswith("https://") or not host:
        raise SystemExit("Usage: make crawl-realworld-smoke URL=https://host/path CONFIRM=host")
    if confirm != host:
        raise SystemExit(f"Refused: CONFIRM must equal the approved host ({host!r}).")
    print(f"Real-world smoke: {url} (host {host}), at most {MAX_PAGES} pages, depth 1")
    if os.environ.get("DRY_RUN"):
        print("DRY RUN: nothing was requested.")
        return
    status, login = call("POST", "/auth/dev/login", body={"email": "admin@acme.example"})
    check(status == 200, "demo admin signed in (local dev auth)")
    token = login["token"]
    slug = "p8b-smoke-" + time.strftime("%Y%m%d%H%M%S")
    status, created = call("POST", "/tenants", token, body={"name": "Phase 8B smoke (temporary)",
                                                             "slug": slug})
    check(status == 201, f"temporary tenant {slug} created")
    tenant = created["id"]
    print(f"  info  temporary tenant: {slug} (remove with: make delete-tenant TENANT={slug})")
    created_docs = []
    try:
        status, job = call("POST", "/knowledge/crawls", token, tenant,
                           {"url": url, "mode": "site", "max_pages": MAX_PAGES, "max_depth": 1})
        check(status == 201, f"crawl accepted ({status})")
        job = wait(job["id"], token, tenant)
        print(f"  info  pages: {[(p['url'], p['outcome'], p['reason']) for p in job['pages']]}")
        check(job["status"] == "completed", f"crawl completed ({job['status']})")
        check(len(job["pages"]) <= MAX_PAGES, f"at most {MAX_PAGES} pages ({len(job['pages'])})")
        check(job["pages_new"] >= 1, f"at least one page ingested ({job['pages_new']})")
        ids = {p["web_page_id"] for p in job["pages"] if p["outcome"] == "new"}
        status, pages = call("GET", "/knowledge/web-pages", token, tenant)
        mine = [p for p in pages if p["id"] in ids]
        created_docs = [p["document_id"] for p in mine if p["document_id"]]
        for p in mine:
            check(urlsplit(p["url"]).hostname == host, f"same site only: {p['url']}")
            check(p["review_state"] == "unreviewed" and p["visibility"] == "internal",
                  "internal until reviewed")
            check(bool(p["retrieved_at"]) and p["http_status"] == 200, "provenance recorded")
        wait_indexed(created_docs, token, tenant)
        first = mine[0]
        for p in mine:
            status, d = call("GET", f"/knowledge/web-pages/{p['id']}", token, tenant)
            digest = hashlib.sha256(d["preview"].encode()).hexdigest()
            check(d["content_hash"] == digest and not d["preview_truncated"],
                  f"content hash matches the stored text ({digest[:12]}…, "
                  f"{len(d['preview'])} chars)")
            print(f"  info  {p['url']}: title {p['title']!r}, retrieved {p['retrieved_at']}, "
                  f"etag {d['etag']!r}, last-modified {d['last_modified']!r}, "
                  f"signals {d['injection_signals']}, "
                  f"hidden chars removed {d['hidden_text_removed']}")
        status, detail = call("GET", f"/knowledge/web-pages/{first['id']}", token, tenant)
        words = " ".join(detail["preview"].split()[:12]) or first["title"]
        for audience, expect in (("public", False), ("staff", True)):
            status, found = call("POST", "/knowledge/search", token, tenant,
                                 {"query": words, "audience": audience})
            hits = [r for r in found["results"] if r["document_id"] in created_docs]
            check(bool(hits) is expect, f"{audience} retrieval {'cites' if expect else 'hides'}"
                  " the crawled page")
            if expect:
                cites = [c for c in found["citations"] if c.get("document_id") in created_docs]
                check(bool(cites), "staff answer evidence carries a citation to the page")
                print(f"  info  citation: {cites[0]}" if cites else "")
        versions = {d: version_count(d, token, tenant) for d in created_docs}
        status, again = call("POST", "/knowledge/crawls", token, tenant,
                             {"url": url, "mode": "site", "max_pages": MAX_PAGES, "max_depth": 1})
        again = wait(again["id"], token, tenant)
        print(f"  info  re-crawl: {[(p['url'], p['outcome']) for p in again['pages']]}")
        check(again["pages_new"] == 0, f"re-crawl created no new page ({again['pages_new']})")
        check(again["pages_unchanged"] >= len(created_docs),
              f"re-crawl reported the pages unchanged ({again['pages_unchanged']})")
        check(all(version_count(d, token, tenant) == n for d, n in versions.items()),
              "unchanged pages were not indexed again")
        print("Real-world smoke: ALL CHECKS PASSED")
    finally:
        for doc in created_docs:
            status, _ = call("DELETE", f"/documents/{doc}", token, tenant)
            print(f"  cleanup  deleted test document ({status})")


def wait(job_id, token, tenant, seconds=300):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        status, job = call("GET", f"/knowledge/crawls/{job_id}", token, tenant)
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(3)
    raise SystemExit("crawl did not finish in time")


def wait_indexed(docs, token, tenant, seconds=300):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        statuses = [call("GET", f"/documents/{d}", token, tenant)[1]["searchable_version"]
                    for d in docs]
        if all(s is not None for s in statuses):
            return
        time.sleep(3)
    raise SystemExit("indexing did not finish in time")


def version_count(doc, token, tenant):
    return len(call("GET", f"/documents/{doc}", token, tenant)[1]["versions"])


if __name__ == "__main__":
    sys.exit(main())
