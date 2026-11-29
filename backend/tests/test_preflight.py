"""Phase 7: the production preflight must fail unsafe configurations, name what is wrong
without printing any value, and never be green while structural blockers remain."""

from typing import Any

import pytest

from app import preflight
from app.config import Settings

STRUCTURAL = {"A real (non-SANDBOX) commerce integration", "Widget served from a separate origin"}
STRONG = "Zq7vR2xK" * 5  # 40 characters, no placeholder words


def production_like(**override: Any) -> Settings:
    values: dict[str, Any] = {
        "env": "production", "auth_mode": "clerk", "clerk_issuer": "https://clerk.example.org",
        "clerk_jwks_url": "https://clerk.example.org/jwks", "clerk_authorized_parties":
        "https://app.escalyn.dev", "cors_origins": "https://app.escalyn.dev",
        "llm_provider": "groq", "llm_model": "some-model", "groq_api_key": STRONG,
        "customer_token_secret": STRONG, "sandbox_service_secret": STRONG,
        "embedding_provider": "fastembed",
        "commerce_base_url": "",  # Settings itself refuses the SANDBOX service in production
        "crawl_test_hosts": "",  # likewise the crawler's test-fixture host names
    }  # fmt: skip
    return Settings(**{**values, **override})


def failing(settings: Settings) -> set[str]:
    return {c.name for c in preflight.checks(settings) if not c.passed}


def test_a_hardened_configuration_fails_only_the_structural_blockers() -> None:
    assert failing(production_like()) == STRUCTURAL


def test_the_local_sandbox_setup_fails_where_it_should() -> None:
    local = Settings(env="development", auth_mode="dev", cors_origins="http://localhost:3000",
                     llm_provider="mock", embedding_provider="hash")  # fmt: skip
    assert failing(local) >= {
        "ENV is production",
        "Real staff sign-in (not development sign-in)",
        "CORS origins are explicit HTTPS origins",
        "CORS origins are not local",
        "A real language model is configured",
        "Semantic embeddings",
        "Sandbox test controls and API docs are switched off",
        *STRUCTURAL,
    }


@pytest.mark.parametrize(
    "origins", ["*", "http://app.escalyn.dev", "https://localhost:3000", "", "https://a.dev,*"]
)
def test_unsafe_cors_origins_fail(origins: str) -> None:
    assert failing(production_like(cors_origins=origins)) & {
        "CORS origins are explicit HTTPS origins", "CORS origins are not local",
    }  # fmt: skip


def test_weak_secrets_are_named_never_shown() -> None:
    weak = "change-me-" + "x" * 30
    result = {c.name: c for c in preflight.checks(
        Settings(env="development", customer_token_secret=weak, sandbox_service_secret=STRONG)
    )}["Secrets are long and not placeholders"]  # fmt: skip
    assert not result.passed and "CUSTOMER_TOKEN_SECRET" in result.reason
    assert weak not in result.reason and "SANDBOX_SERVICE_SECRET" not in result.reason


def test_output_holds_no_values_and_exit_code_reflects_failures(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert preflight.main() == 1  # the test environment is a local sandbox setup
    out = capsys.readouterr().out
    s = Settings()
    for value in (
        s.customer_token_secret.get_secret_value(), s.dev_auth_secret.get_secret_value(),
        s.sandbox_service_secret.get_secret_value(), s.database_url, s.commerce_base_url,
    ):  # fmt: skip
        assert value and value not in out
    assert "NOT ready for public deployment" in out
    assert out.count("PASS") + out.count("FAIL") == len(preflight.checks(s))


def test_crawl_test_hosts_are_refused_in_production() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="CRAWL_TEST_HOSTS is refused"):
        production_like(crawl_test_hosts="site.fixture")
