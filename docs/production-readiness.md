# Production readiness: security and deployment limitations

Escalyn AI is an independent engineering portfolio project that runs **locally against a simulated store**. It is **not safe for unrestricted public deployment** as it stands. This page lists the limitations and what must change before it could be hosted. None of the changes below is implemented; the list is a set of requirements, not a claim that they are met.

An **independent engineering portfolio project that runs locally against a simulated store**. Not a product, not deployed, no customers, no production metrics.
**This build is not safe for unrestricted public deployment.** It uses passwordless development sign-in (refused only when `ENV=production`), has no per-IP abuse limits on some routes, serves the widget from the dashboard's origin and keeps session tokens in browser storage.


## What must change before any public hosting

| Area | Today | Required |
|---|---|---|
| Authentication | passwordless dev sign-in; Clerk verification exists but has no web sign-in UI and was tested only with locally generated keys | real identity provider, sign-in and recovery UI, MFA for staff, no dev routes in production images |
| Session security | staff token in `sessionStorage`, customer token in `localStorage` | HttpOnly, Secure, SameSite cookies or equivalent, rotation, CSRF strategy, shorter lifetimes |
| Origins | widget served from the dashboard origin | a dedicated widget origin with its own CSP and cookies; strict allowlists |
| Abuse prevention | turn, message and session quotas exist; no per-IP limits on dev login, uploads and search | per-IP and per-account limits, bot protection, request size and concurrency limits, cost guards on model calls |
| Secrets | `.env` and one Docker secret file | a secret manager, rotation, no secrets in compose files, least-privilege per service |
| Demo isolation | the demo reads verification codes from a staff inbox | run any public demo in an isolated environment with synthetic data, a read-only or reset-on-schedule database and no real model key beyond a spend cap |
| Transport and edge | plain HTTP on localhost | TLS, HSTS, a reverse proxy, security headers beyond the current CSP |
| Operations | no monitoring, backups, alerting or incident process | structured logging pipeline, metrics and alerts, tested backups and restore, retention policy |
| Assurance | self-written security suite (19 controls, 414 tests) | independent review, penetration test, dependency and container scanning, load test |
| Data protection | sandbox data only; no OCR or malware scanning of uploads | privacy policy and data-processing terms, upload scanning, deletion and export workflows |

`make preflight` lists configuration blockers; [deployment.md](deployment.md) carries the detail. These are requirements to meet before hosting, not a promise that they are met.


Related: [deployment.md](deployment.md) (configuration blockers, `make preflight`), [security-testing.md](security-testing.md) (what the self-written suite does and does not show), [system-architecture.md](system-architecture.md).
