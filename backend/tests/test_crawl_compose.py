"""Phase 8B closeout: the Compose topology itself (static; complements make crawler-isolation,
which probes the running containers)."""

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
TEST_ONLY = ("CRAWL_TEST_HOSTS", "CRAWLER_TEST_HOSTS", "EGRESS_TEST_FIXTURE")


def compose(name: str = "docker-compose.yml") -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((ROOT / name).read_text())
    return data


def test_only_the_proxy_has_a_route_out_and_nothing_crawl_related_is_published() -> None:
    c = compose()
    nets, svc = c["networks"], c["services"]
    for internal in ("crawl_rpc", "crawl_egress", "crawl_data"):
        assert nets[internal] == {"internal": True}, internal
    assert svc["egress-proxy"]["networks"] == ["egress", "crawl_egress"]
    assert svc["crawler"]["networks"] == ["crawl_rpc", "crawl_egress"]
    assert svc["crawl-runner"]["networks"] == ["crawl_data", "crawl_rpc"]
    for name, service in svc.items():  # nobody else joins a crawl network or the egress one
        if name not in ("egress-proxy", "crawler", "crawl-runner", "db"):
            assert not set(service.get("networks", [])) & {"egress", "crawl_rpc", "crawl_egress",
                                                            "crawl_data"}, name  # fmt: skip
    assert svc["db"]["networks"] == ["default", "crawl_data"]
    for name in ("egress-proxy", "crawler", "crawl-runner"):
        assert "ports" not in svc[name], name


def test_no_credentials_reach_the_crawler_or_proxy_and_no_test_exception_is_default() -> None:
    svc = compose()["services"]
    for name in ("egress-proxy", "crawler"):
        env = svc[name].get("environment", {})
        assert not [k for k in env if any(w in k for w in ("DATABASE", "SECRET", "PASSWORD",
                                                           "KEY", "TOKEN"))], name  # fmt: skip
        assert "secrets" not in svc[name]
    runner = svc["crawl-runner"]["environment"]
    assert runner["CRAWL_DATABASE_URL"].startswith("postgresql+asyncpg://escalyn_crawl@")
    assert ":" not in runner["CRAWL_DATABASE_URL"].split("//", 1)[1].split("@")[0]  # no password
    assert "DATABASE_URL" not in runner and svc["crawl-runner"]["secrets"] == ["crawl_db_password"]
    text = (ROOT / "docker-compose.yml").read_text()
    for key in TEST_ONLY:
        assert key not in text, key
    overlay = (ROOT / "docker-compose.crawl-fixture.yml").read_text()
    assert all(key in overlay for key in TEST_ONLY)  # they live only in the opt-in overlay
