"""Production preflight: would this configuration be safe to expose publicly?

    make preflight          (runs inside the api container, with its real environment)

Read-only. Prints check names, PASS/FAIL and reasons; never a secret, URL or other value.
Exit code 1 if anything fails. In the local sandbox setup most checks fail BY DESIGN: the
point is to show exactly what blocks a public deployment, not to be made green. Some checks
can only pass after code that does not exist yet (a real commerce adapter, a separate widget
origin); they say so.
"""

import sys
from dataclasses import dataclass
from urllib.parse import urlparse

from app.config import Settings

PLACEHOLDERS = ("change-me", "changeme", "example", "secret", "password", "test-")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}  # noqa: S104 - compared, not bound


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    reason: str


def _strong(value: str) -> bool:
    return len(value) >= 32 and not any(p in value.lower() for p in PLACEHOLDERS)


def _origins(value: str) -> list[str]:
    return [o.strip() for o in value.split(",") if o.strip()]


def checks(s: Settings) -> list[Check]:
    origins = _origins(s.cors_origins)
    secrets = {
        "CUSTOMER_TOKEN_SECRET": s.customer_token_secret.get_secret_value(),
        "SANDBOX_SERVICE_SECRET": s.sandbox_service_secret.get_secret_value(),
    }
    if s.auth_mode == "dev":
        secrets["DEV_AUTH_SECRET"] = s.dev_auth_secret.get_secret_value()
    weak = sorted(k for k, v in secrets.items() if not _strong(v))
    production = s.env == "production"
    return [
        Check("ENV is production", production,
              "ENV=production" if production else "ENV is not production"),
        Check("Real staff sign-in (not development sign-in)", s.auth_mode == "clerk",
              "AUTH_MODE=clerk" if s.auth_mode == "clerk"
              else "AUTH_MODE=dev: anyone can sign in as a seeded user"),
        Check("CORS origins are explicit HTTPS origins",
              bool(origins) and all(urlparse(o).scheme == "https" and o != "*" for o in origins),
              "all HTTPS" if origins and all(o.startswith("https://") for o in origins)
              else "CORS_ORIGINS is empty, a wildcard, or not HTTPS"),
        Check("CORS origins are not local",
              bool(origins) and all(urlparse(o).hostname not in LOCAL_HOSTS for o in origins),
              "no local host" if origins and all(
                  urlparse(o).hostname not in LOCAL_HOSTS for o in origins)
              else "CORS_ORIGINS points at this machine"),
        Check("Secrets are long and not placeholders", not weak,
              "all strong" if not weak else f"weak or placeholder: {', '.join(weak)}"),
        Check("A real language model is configured",
              s.llm_provider != "mock" and bool(s.llm_model),
              "LLM_PROVIDER is a real provider" if s.llm_provider != "mock"
              else "LLM_PROVIDER=mock is a rule-based simulation"),
        Check("Semantic embeddings", s.embedding_provider == "fastembed",
              "EMBEDDING_PROVIDER=fastembed" if s.embedding_provider == "fastembed"
              else "EMBEDDING_PROVIDER=hash is not semantic"),
        Check("Sandbox test controls and API docs are switched off", production,
              "removed when ENV=production" if production
              else "the sandbox inbox, failure injection and /docs are mounted"),
        # Structural: cannot pass through configuration alone.
        Check("A real (non-SANDBOX) commerce integration", False,
              "only the SANDBOX commerce adapter exists in the code; a real integration "
              "(for example Shopify) must be built first"),
        Check("Widget served from a separate origin", False,
              "the widget is served from the dashboard's own origin and no setting exists to "
              "separate them; required before public hosting (docs/production-readiness.md)"),
    ]  # fmt: skip


def main() -> int:
    results = checks(Settings())
    for c in results:
        print(f"  {'PASS' if c.passed else 'FAIL'}  {c.name}: {c.reason}")
    failed = sum(not c.passed for c in results)
    print(f"\n{len(results) - failed} passed, {failed} failed.")
    if failed:
        print("NOT ready for public deployment. See docs/deployment.md.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
