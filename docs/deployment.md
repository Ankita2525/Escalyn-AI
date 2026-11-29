# Deployment readiness

**Status: not deployable publicly.** Nothing has been deployed. This document lists what blocks
a public deployment and how it would be done, so that the decision can be made with the facts.
Any external account, hosting or cost needs explicit approval first.

## 1. Check a configuration

```bash
make preflight
```
Runs `app/preflight.py` inside the api container with its real environment. Read-only; prints
PASS/FAIL per check and never a value. Exit code 1 if anything fails.

**Local result (2026-11-28, this Mac): 3 passed, 7 failed — expected.**

| Check | Local | Why it fails locally | What fixes it |
|---|---|---|---|
| ENV is production | FAIL | `ENV=development` | `ENV=production` (refuses dev sign-in, hash embeddings, the sandbox commerce service and placeholder secrets at start-up) |
| Real staff sign-in | FAIL | `AUTH_MODE=dev`: anyone can pick a seeded user | `AUTH_MODE=clerk` + Clerk settings. Backend verifier exists and is tested with local keys; **no Clerk web sign-in UI yet** |
| CORS origins are explicit HTTPS | FAIL | `http://localhost:3000` | the real HTTPS dashboard origin |
| CORS origins are not local | FAIL | points at this machine | as above |
| Secrets strong | PASS | | |
| Real language model | PASS | Groq configured | |
| Semantic embeddings | PASS | FastEmbed | |
| Sandbox test controls and API docs off | FAIL | sandbox inbox, failure injection, `/docs` mounted | removed automatically when `ENV=production` |
| Real (non-SANDBOX) commerce integration | FAIL (structural) | only the SANDBOX adapter exists | build a real adapter (e.g. Shopify) behind `CommerceAdapter` |
| Widget on a separate origin | FAIL (structural) | the widget is served by the dashboard's origin; no setting exists | serve `/widget` and `embed.js` from their own origin, then set its CSP and CORS separately |

The two structural checks cannot be made to pass by configuration: they need code. They are not
weakened to make the report green. A hardened configuration passes every other check (tested in
`backend/tests/test_preflight.py`).

## 2. Other blockers not covered by the preflight

- **Per-IP rate limits** do not exist; limits are per session, tenant and email.
- **Managers and admins can read one-time codes** in the sandbox inbox (demo only; removed in
  production with the sandbox routes).
- **Verification email**: codes go to the sandbox outbox; a real email provider is needed.
- **Resource limits**: the API and worker each load the FastEmbed model. One snapshot on this Mac
  (`docker stats`, 2026-11-28, mostly idle): api 122 MiB, worker 215 MiB. Peak use under load was
  not measured; small free container hosts may not fit it. Measure before choosing a host. One
  worker process.
- **Database**: the host must allow `CREATE EXTENSION vector` and creating the app, worker and
  sandbox roles; row-level security must not be bypassed by connecting as the owner.
- **Backups and restore**: dumps are taken before upgrades; a full restore has never been
  rehearsed.
- **Real-model evaluation** of the final code is still pending (`docs/phase6-mac-verification.md`
  §13, §15.6).

## 3. A deployment plan (requires approval at every external step)

1. Build the separate widget origin and the Clerk sign-in UI (code; no account needed for the
   code itself).
2. Choose hosts and confirm their current free-tier limits (database with pgvector, a container
   host for api + worker, a static/Node host for web). **Approval needed: accounts.**
3. Create production secrets on the host only; never in the repository or a ZIP.
4. Run `make preflight` against the production environment: only the commerce check may still
   fail, and only if the deployment stays a sandbox demo with commerce switched off
   (`COMMERCE_BASE_URL` empty → actions unavailable, answers still work).
5. Migrate, seed demo tenants, run the security suite against the deployed API, then a manual
   demo pass.
6. Monitoring and alerting for `unknown_outcome` actions and provider errors.

Until then, the supported way to show the project is the local stack, `docs/demo-script.md`, and
`make demo-screenshots`.
