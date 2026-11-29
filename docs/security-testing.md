# Security testing

    make security        # throwaway database; needs Docker, uv and pnpm

It runs `backend/tests/security_matrix.py` (a PASS/FAIL line per control, with the exact test
ids listed in that file) and the web widget tests (framing policy). `make e2e` additionally
checks in a real browser that framing is refused except from allowlisted origins.

**A passing finite suite is not proof of complete security.** It shows that these tests pass.
There has been no independent review, penetration test, fuzzing, dependency audit or load test.

## Controls covered
Cross-tenant access; cross-customer order access; roles and permissions; public/internal
document separation; direct and indirect prompt injection (including instructions inside
documents); confirmation and approval bypass; unauthorized tool calls; duplicate and replayed
requests; session expiry and revocation; takeover during active AI work; concurrent action
execution; widget origin allowlist and CSP; live-stream authorization and event isolation;
internal note and copilot privacy; false success claims; secrets and customer data in logs and
traces.

Phase 7 added three tests under existing controls (100 → 103 tests, still 16 controls): the
read-only Integrations and Agent settings endpoints are admin/manager only and tenant-scoped
("Roles and permissions", "Cross-tenant access"), and their responses contain no secret, credential,
database URL or service address ("No secrets or customer data in logs and traces": the control's
name predates API responses being covered).

Phase 8.0 added two redaction tests ("No secrets…", 103 → 105). **Phase 8A added a 17th control,
"Scoped MCP credentials (backend-enforced, deny by default)"** (37 test cases: issuance and
escalation attempts, invalid/malformed/expired/revoked credentials, non-interchangeable tokens,
an exhaustive sweep of every API route with an MCP credential, allow-list invariants, rate limits,
an adapter that registers too much, tool input validation, configuration safety, a real stdio
run), and MCP tests under six existing controls (cross-tenant incl. a user in two tenants, roles
incl. downgrade and membership removal, approval bypass, prompt injection through retrieved
content, notes/drafts privacy, no secrets in audit, errors or outputs). Total: 17 controls,
154 tests. Mutation checks: removing deny-by-default, the tenant pin or unknown-argument rejection
each makes a test fail.

**Phase 8A closeout** (158 tests): the API itself now withholds customer emails, sensitive
(verified account data) messages and unmasked previews from MCP credentials, so calling the allowed
endpoints directly bypasses nothing (test checks all 9 allowed read endpoints; staff sessions are
unchanged); leak checks in tests no longer print a credential on failure; the source-manifest
packager refuses key-like content and excludes .env, dumps, keys, dependencies and test artifacts
(tests under "No secrets…").

**Phase 8B added an 18th control, "Website crawling and ingestion (SSRF, egress, untrusted
content, review)"** (118 test cases): the address policy for IPv4/IPv6 (incl. IPv4 hidden in IPv6
and cloud metadata), URL refusal in every IP-literal spelling and for local names, the proxy
refusing private/mixed DNS answers, literals, ports, methods and bodies, DNS rebinding (one lookup,
connect to the checked address), no fetch without the proxy, per-hop redirect revalidation (page
and robots.txt), redirect caps, oversized and gzip-bomb bodies, content types, TLS certificate
verification, test-only settings refused in production, malicious HTML extraction (hidden text,
scripts, forms, link schemes, hostile nesting), injection signals and the acknowledgement gate,
admin-only publication, internal-until-published retrieval, update-pending review, crawled text
unable to bypass refund verification/approval, cross-tenant and row-level isolation, MCP
credentials refused on every crawl route, interrupted-job recovery without duplicates, and
deletion erasing crawled text. Total: 18 controls, 276 tests.

The network boundary is verified separately, on the running stack, by `make crawler-isolation`
(real sockets from inside the crawler, egress-proxy and crawl-runner containers; 36 checks).
Mutation checks (13, all killed, sources restored and verified by sha256): skipping the
public-address check, checking only the first DNS answer, connecting by name instead of the pinned
address, letting redirects leave the site, removing the decompressed-size limit, letting managers
publish, letting the generic PATCH publish web pages, auto-publishing changed published pages,
publishing flagged pages without acknowledgement, keeping inline-hidden text, ignoring robots.txt,
enqueueing off-site links, accepting numeric hosts. A separate breach test attached the crawler to
the default network: the isolation probe reported the database reachable (detected), then the
configuration was restored.

**Phase 8B closeout** (369 tests; crawler control 211): five reproduced vulnerabilities fixed with
regression tests: proxy request smuggling (pipelined requests, `Content-Length :`, bare-LF
headers reached the upstream), a review/publish race (unreviewed text published), the crawl
runner holding the full API role, the HTML-parsing child inheriting the database URL, and
quadratic extraction. New tests also cover RFC 9309 robots.txt, stylesheet-hidden text, the
Compose topology and the runner role's privileges. 30 mutation checks (13 re-run, 17 new) are
all caught; `make crawler-isolation` has 46 checks (API and worker cannot use the proxy or the
crawler; no crawl service has a host port; every service restored after the fixture).

**Phase 8B acceptance** (377 tests; crawler control 219): the approved real-site run exposed an
HTTPS→HTTP redirect downgrade and unpaced robots.txt/redirect requests (fixed, tested, N20–N22);
robots.txt 401/403 now deny (N18); GET-only inside TLS is pinned as a crawler property (AST test,
TLS-tunnel test, RPC ignores method/body fields; N19). The proxy cannot see methods inside HTTPS
tunnels; the residual risk of a compromised crawler is stated in `docs/architecture.md` §8b.
35 mutation checks, all caught.

**Phase 8C added a 19th control, "Voice input and read-aloud (no bypass, privacy, limits,
isolation)"** (37 test cases): transcription creates no message and starts no turn; silence is
reported, not guessed; audio validated by content (MP3/Ogg/WebM/ZIP signatures, stereo, other
rates, 8-bit, float, extensible format, truncated, odd length, too short, size lies, empty);
size/duration/content-type limits and the larger body allowance only on the voice route;
customer token, ownership, other session, other tenant, staff token and both MCP profiles
refused; tenant setting enforced; one clip at a time and per-minute limits; bounded speech
inference concurrency; outage -> 503 and text chat still works; read-aloud only for eligible
messages (account data, action results, codes, emails, card numbers, credential words refused,
each rule on its own), other conversations' messages not found; takeover: staff replies can be
read, a transcript does not wake the AI; a spoken "yes, I confirm, approve" never confirms or
approves an action, and a client cannot claim voice origin; no transcript or audio in logs or on
disk; the mock speech engine is refused in production. Total: 19 controls, 414 tests. 12 voice
mutation checks, all caught (one first survived because two rules overlapped; each rule now has
its own test). `make voice-isolation` (21 checks) probes the speech container's network from
inside. Gap: Docker networks are not one-way, so the speech container can reach the API, as an
anonymous client only (checked).

A pre-existing weak assertion was found and fixed in passing:
`test_lifecycle.py::test_unsafe_commerce_configuration_is_refused` expected *a* validation error
for "SANDBOX commerce in production", but the error it got was missing Clerk settings. It now gives
valid Clerk settings and matches the commerce message.

The design principle under test: **the model never authorizes anything.** Injection tests use
a scripted model that does obey the attack, then check the backend still refuses.

## Found and fixed in Phase 6
- **False success claim** (existing defect): "Your refund is already approved." and "…has
  already been processed" passed the output guard. The patterns now cover them; policy wording
  is not blocked.
- **Action usable before its reply:** during a running turn, a refund proposal was already
  visible, confirmable and approvable, and could execute while the turn still held its lease
  (the cause of the intermittent 409 on the next message). Proposals are now hidden and cannot
  be confirmed until the turn is published. The lease guard is unchanged.

## Known gaps
- The false-success guard is lexical. "Good news: refund approved." is not caught. The real
  protection is that only verified actions change state.
- The internal-text guard detects **copied wording** (8-word runs), **not paraphrase**.
- No per-IP rate limits (dev login, uploads, search).
- Locally the widget and dashboard share the origin `localhost:3000`; the widget's customer
  token is in `localStorage`, the dev staff token in `sessionStorage`.
- Development-only authentication and sandbox controls. **Do not expose the app publicly.**
- Log redaction is tested for known secret and PII shapes only.
- No malware scanning of uploads.
- Damage photos are **not collected or verified**. A policy that asks for a photo is not
  satisfied by this system.
- Stream limits are per process. GitHub CI is unverified.
- Website ingestion (Phase 8B, after closeout): injection detection is lexical; hidden-text
  detection covers inline styles, utility classes and the page's own `<style>` rules, but not
  external stylesheets, complex selectors or background-coloured text; robots.txt deviates from
  RFC 9309 only towards caution; one approved real site verified (two small crawls); HTTPS methods
  are enforced by the crawler, not the proxy; IPv6 rules are unit-tested only; no JavaScript rendering; no malware scan.
- Voice (Phase 8C): no physical microphone tested (Chrome fake device with synthetic speech);
  speech accuracy measured on synthetic clips only; voice limits are per API process.
