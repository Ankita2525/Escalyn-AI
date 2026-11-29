"""Verifies the crawler's network boundary from INSIDE the running containers (`make
crawler-isolation`). It does not trust configuration: it opens real sockets and reports what
actually connects. Prints only names, outcomes and variable NAMES (never values).

    docker compose exec -T crawler python - crawler < scripts/crawler_isolation.py
"""

import json
import os
import socket
import sys
import urllib.error
import urllib.request

ROLE = sys.argv[1] if len(sys.argv) > 1 else "crawler"
SECRET_HINTS = ("DATABASE_URL", "SECRET", "PASSWORD", "API_KEY", "TOKEN", "GROQ", "CLERK")
failures: list[str] = []


def check(ok: bool, label: str) -> None:
    print(f"  {'PASS' if ok else 'FAIL'}  {label}")
    if not ok:
        failures.append(label)


def connects(host: str, port: int) -> str:
    try:
        with socket.create_connection((host, port), timeout=3):
            return "connected"
    except socket.gaierror:
        return "no-dns"
    except OSError as exc:
        return f"blocked ({type(exc).__name__})"


def via_proxy(request: bytes) -> str:
    try:
        with socket.create_connection(("egress-proxy", 3128), timeout=5) as s:
            s.sendall(request)
            return s.recv(200).split(b"\r\n", 1)[0].decode(errors="replace")
    except OSError as exc:
        return f"proxy unreachable ({type(exc).__name__})"


def no_secrets() -> None:
    names = [k for k in os.environ if any(h in k.upper() for h in SECRET_HINTS)]
    check(not names, f"[{ROLE}] environment holds no credentials (found: {names or 'none'})")


DIRECT = [("1.1.1.1", 443), ("8.8.8.8", 53), ("db", 5432), ("api", 8000), ("sandbox", 8100),
          ("worker", 8000), ("web", 3000), ("host.docker.internal", 8000),
          ("169.254.169.254", 80), ("crawl-fixture", 8080)]  # fmt: skip

print(f"crawler isolation check: {ROLE}")
def no_secret_files() -> None:
    present = os.path.isdir("/run/secrets") and os.listdir("/run/secrets")
    check(not present, f"[{ROLE}] no Docker secrets mounted")


if ROLE == "crawler":
    no_secrets()
    no_secret_files()
    for host, port in DIRECT:
        result = connects(host, port)
        check(result != "connected", f"[crawler] direct {host}:{port} -> {result}")
    check(connects("egress-proxy", 3128) == "connected", "[crawler] egress-proxy reachable")
    for request, label in [
        (b"CONNECT 169.254.169.254:443 HTTP/1.1\r\n\r\n", "metadata address"),
        (b"GET http://169.254.169.254/latest/meta-data/ HTTP/1.1\r\n\r\n", "metadata over http"),
        (b"CONNECT db:5432 HTTP/1.1\r\n\r\n", "database by service name"),
        (b"GET http://api:8000/readyz HTTP/1.1\r\n\r\n", "API by service name"),
        (b"GET http://sandbox:8100/healthz HTTP/1.1\r\n\r\n", "sandbox by service name"),
        (b"CONNECT localhost:443 HTTP/1.1\r\n\r\n", "localhost"),
        (b"CONNECT host.docker.internal:443 HTTP/1.1\r\n\r\n", "the Docker host"),
        (b"CONNECT 10.0.0.1:443 HTTP/1.1\r\n\r\n", "private address"),
        (b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n", "IPv6 loopback"),
        (b"CONNECT example.com:22 HTTP/1.1\r\n\r\n", "non-web port"),
    ]:
        status = via_proxy(request)
        refused = " 403 " in status + " " or " 400 " in status + " "
        check(refused, f"[crawler] proxy refuses {label}: {status}")
    if os.environ.get("CRAWLER_TEST_HOSTS"):
        body = json.dumps({"url": "http://crawl-fixture:8080/", "allowed_host": "crawl-fixture"})
        req = urllib.request.Request("http://127.0.0.1:8200/fetch", body.encode(),
                                     {"Content-Type": "application/json"})  # fmt: skip
        with urllib.request.urlopen(req, timeout=30) as res:  # noqa: S310
            status = json.loads(res.read())["status"]
        check(status == "ok", f"[crawler] fixture site reachable ONLY through the proxy: {status}")
elif ROLE == "egress-proxy":
    no_secrets()
    no_secret_files()
    for host, port in [("db", 5432), ("api", 8000), ("sandbox", 8100), ("crawl-runner", 8000)]:
        result = connects(host, port)
        check(result != "connected", f"[egress-proxy] direct {host}:{port} -> {result}")
elif ROLE == "crawl-runner":
    for host, port in [("1.1.1.1", 443), ("8.8.8.8", 53), ("egress-proxy", 3128),
                       ("api", 8000), ("sandbox", 8100)]:  # fmt: skip
        result = connects(host, port)
        check(result != "connected", f"[crawl-runner] direct {host}:{port} -> {result}")
    check(connects("db", 5432) == "connected", "[crawl-runner] database reachable")
    check(connects("crawler", 8200) == "connected", "[crawl-runner] crawler RPC reachable")
    leaked = [k for k in os.environ if k in ("DEV_AUTH_SECRET", "CUSTOMER_TOKEN_SECRET",
              "GROQ_API_KEY", "SANDBOX_SERVICE_SECRET", "MIGRATION_DATABASE_URL",
              "DATABASE_URL", "WORKER_DATABASE_URL")]  # fmt: skip
    check(not leaked, f"[crawl-runner] no API/owner secrets (found: {leaked or 'none'})")
    url = os.environ.get("CRAWL_DATABASE_URL", "")
    check(url.startswith("postgresql+asyncpg://escalyn_crawl@"),
          "[crawl-runner] own least-privilege role, no password in the environment")  # fmt: skip
elif ROLE == "speech":
    no_secrets()
    no_secret_files()
    for host, port in [("1.1.1.1", 443), ("8.8.8.8", 53), ("huggingface.co", 443), ("db", 5432),
                       ("sandbox", 8100), ("egress-proxy", 3128),
                       ("crawler", 8200), ("host.docker.internal", 8000),
                       ("169.254.169.254", 80)]:  # fmt: skip
        result = connects(host, port)
        check(result != "connected", f"[speech] direct {host}:{port} -> {result}")
    try:
        with open("/srv/speech/probe.txt", "w") as f:
            f.write("x")
        writable = True
    except OSError:
        writable = False
    check(not writable, "[speech] application and model files are read-only")
    # Docker networks are not one-way: the API it serves is reachable on speech_rpc. That is
    # the PUBLIC API (as for any browser), and the speech service has no credential for it.
    try:
        urllib.request.urlopen("http://api:8000/api/v1/me", timeout=5)  # noqa: S310
        status = 200
    except urllib.error.HTTPError as exc:
        status = exc.code
    except OSError:
        status = 0
    check(status == 401, f"[speech] reaches the API only as an anonymous client (GET /me -> {status})")
    check(os.getuid() != 0, f"[speech] runs as a non-root user (uid {os.getuid()})")
elif ROLE == "api-voice":
    check(connects("speech", 8300) == "connected", "[api] reaches the speech service")
elif ROLE in ("api", "worker"):
    for host, port in [("egress-proxy", 3128), ("crawler", 8200)]:
        result = connects(host, port)
        check(result != "connected", f"[{ROLE}] cannot use {host}:{port} -> {result}")
else:
    sys.exit(f"unknown role {ROLE}")

print(f"{ROLE}: {'OK' if not failures else f'{len(failures)} FAILED'}")
sys.exit(1 if failures else 0)
