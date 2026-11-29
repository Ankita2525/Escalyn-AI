"""Phase 7: the read-only Integrations and Agent settings views.

Every figure must come from real configuration, a real health call or this organization's own
records; nothing may be assumed, and no secret may ever appear in a response."""

# ruff: noqa: F811  (pytest fixtures imported from another test module)
import socket
from typing import Any

from httpx import AsyncClient

from app.config import Settings
from tests.agent_helpers import agents
from tests.phase4_helpers import CANCEL, confirm, propose, say, staff, verified_chat
from tests.test_agents import kb  # noqa: F401 - fixture: indexes the Phase 2 corpus in acme
from tests.test_knowledge import worker, worker_engine  # noqa: F401 - fixtures

PATHS = ("/api/v1/integrations", "/api/v1/agent-settings")


async def get(c: AsyncClient, path: str, headers: dict[str, str]) -> Any:
    res = await c.get(path, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
    return port  # nothing listens here once the socket is closed


async def test_only_admins_and_managers_of_the_tenant_can_read(client: AsyncClient) -> None:
    from tests.helpers import customer  # a customer (widget) token

    shopper = await customer(client)
    operator = await staff(client, "operator")
    acme, globex = await staff(client, "admin"), await staff(client, "admin", "globex")
    forged = {**globex, "X-Tenant-Id": acme["X-Tenant-Id"]}
    for path in PATHS:
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers=shopper)).status_code == 401
        assert (await client.get(path, headers=operator)).status_code == 403
        assert (await client.get(path, headers=forged)).status_code == 403
        assert (await client.get(path, headers=await staff(client, "manager"))).is_success
        assert (await client.get(path, headers=acme)).is_success
        for method in ("PUT", "PATCH", "POST", "DELETE"):  # read-only: no write route exists
            assert (await client.request(method, path, headers=acme)).status_code == 405


async def test_commerce_health_is_a_real_call_with_real_failures(sandbox_server: str) -> None:
    async with agents() as c:
        body = await get(c, PATHS[0], await staff(c, "admin"))
    health = body["commerce"]["health"]
    assert body["commerce"]["configured"] is True
    assert health["status"] == "ok" and health["sandbox"] is True
    assert isinstance(health["latency_ms"], int) and health["detail"] is None

    cases = [
        ({"commerce_base_url": f"http://127.0.0.1:{closed_port()}"}, "unreachable",
         "connection_failed"),
        ({"commerce_base_url": f"{sandbox_server}/no-such-prefix"}, "unhealthy", "http_404"),
        ({"commerce_base_url": ""}, "not_configured", None),
    ]  # fmt: skip
    for override, status, detail in cases:
        async with agents(**override) as c:
            body = await get(c, PATHS[0], await staff(c, "admin"))
        assert body["commerce"]["health"]["status"] == status, override
        assert body["commerce"]["health"]["detail"] == detail
        assert body["commerce"]["configured"] is bool(override["commerce_base_url"])


async def test_activity_comes_from_this_tenants_records_only() -> None:
    async with agents() as c:
        admin = await staff(c, "admin")
        empty = await get(c, PATHS[0], admin)
        assert empty["commerce"]["actions_24h"] == {} and empty["model"]["calls_24h"] == []
        assert empty["model"]["last_call_at"] is None

        headers, cid = await verified_chat(c)
        await say(c, headers, cid, "Where is my order #A-1003?")
        action = await propose(c, headers, cid, CANCEL)
        assert (await confirm(c, headers, action)).status_code == 200

        body = await get(c, PATHS[0], admin)
        globex = await get(c, PATHS[0], await staff(c, "admin", "globex"))
    assert body["commerce"]["actions_24h"] == {"succeeded": 1}
    assert body["commerce"]["lookups_24h"].get("ok", 0) >= 1
    calls = body["model"]["calls_24h"]
    assert calls and all(r["provider"] == "mock" and r["simulated"] is True for r in calls)
    assert sum(r["calls"] for r in calls if r["status"] == "ok") >= 2
    assert body["model"]["last_call_at"] is not None
    assert globex["commerce"]["actions_24h"] == {} and globex["model"]["calls_24h"] == []


async def test_index_model_is_compared_with_the_configured_model(
    client: AsyncClient, kb: dict[str, str]
) -> None:
    acme = await get(client, PATHS[0], kb)
    emb = acme["embeddings"]
    assert emb["provider"] == "hash" and emb["semantic"] is False
    assert emb["indexed_documents"] == 2 and emb["chunks"] > 0
    assert emb["index_models"] == {"hash-deterministic-simulation": emb["chunks"]}
    assert emb["index_matches_config"] is True
    other = (await get(client, PATHS[0], await staff(client, "admin", "globex")))["embeddings"]
    assert (other["indexed_documents"], other["chunks"], other["index_matches_config"]) == (
        0, 0, None,
    )  # fmt: skip

    # Configured for a different model than the one the index was built with: say so.
    async with agents(embedding_provider="fastembed", embedding_model="other/model") as c:
        mismatch = (await get(c, PATHS[0], kb))["embeddings"]
    assert mismatch["model"] == "other/model" and mismatch["index_matches_config"] is False


async def test_model_status_never_claims_a_live_check() -> None:
    async with agents(llm_provider="groq", llm_model="test-model", groq_api_key="g" * 40) as c:
        body = (await get(c, PATHS[0], await staff(c, "manager")))["model"]
    assert body["provider"] == "groq" and body["simulated"] is False
    assert body["credential_configured"] is True and body["live_check"] is False
    assert body["role_models"]["knowledge"] == "test-model"
    async with agents() as c:
        mock = (await get(c, PATHS[0], await staff(c, "admin")))["model"]
    assert mock["simulated"] is True and mock["credential_configured"] is False


async def test_agent_settings_show_the_effective_values() -> None:
    async with agents(
        refund_approval_threshold_cents=12_345, agent_mode="single", llm_model_verifier="v-model"
    ) as c:
        body = await get(c, PATHS[1], await staff(c, "manager"))
    assert body["editable"] is False and "environment" in body["source"]
    values = {i["key"]: i["value"] for g in body["groups"] for i in g["items"]}
    assert values["REFUND_APPROVAL_THRESHOLD_CENTS"] == 12_345
    assert values["AGENT_MODE"] == "single"
    assert values["LLM_MODEL_VERIFIER"] == "v-model"
    defaults = Settings()
    assert values["REFUND_MAX_CENTS"] == defaults.refund_max_cents
    assert values["VERIFICATION_STARTS_PER_EMAIL"] == defaults.verification_starts_per_email
    assert values["EVIDENCE_MIN_SIMILARITY"] == 0.35  # hash provider default, not invented
    assert [g["id"] for g in body["groups"]] == [
        "runtime", "budgets", "retrieval", "policy", "verification", "limits",
    ]  # fmt: skip


async def test_no_secret_credential_or_address_is_ever_returned(sandbox_server: str) -> None:
    secrets = {
        "groq_api_key": "gsk_SENTINEL_" + "k" * 40,
        "sandbox_service_secret": "SENTINEL-sandbox-" + "s" * 32,
    }
    async with agents(llm_provider="groq", llm_model="test-model", **secrets) as c:
        settings = Settings(llm_provider="groq", llm_model="test-model", **secrets)
        admin = await staff(c, "admin")
        bodies = [(await c.get(p, headers=admin)).text for p in PATHS]
    forbidden = [
        *secrets.values(),
        settings.customer_token_secret.get_secret_value(),
        settings.dev_auth_secret.get_secret_value(),
        settings.database_url,
        settings.database_url.split("@")[0],  # user:password part on its own
        settings.commerce_base_url,
        settings.groq_base_url,
        sandbox_server,
    ]
    for body in bodies:
        for value in forbidden:
            assert value and value not in body
        assert "postgresql" not in body and "SENTINEL" not in body
