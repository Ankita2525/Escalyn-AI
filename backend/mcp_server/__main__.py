"""Start the Escalyn MCP server on stdio:   uv run python -m mcp_server

Configuration (environment only; see docs/mcp.md):
  ESCALYN_MCP_CREDENTIAL_FILE  path to a file (chmod 600) holding the credential (recommended)
  ESCALYN_MCP_CREDENTIAL       or the credential itself
  ESCALYN_API_URL              default http://localhost:8000 (plain http only to this machine)
  ESCALYN_DASHBOARD_URL        default http://localhost:3000 (links in results)
stdout carries the MCP protocol; every message for people goes to stderr.
"""

import asyncio
import logging
import sys
from typing import Any

from mcp_server.api import ApiError, EscalynApi
from mcp_server.config import ConfigError, load
from mcp_server.server import build_server, describe


async def _whoami(api_url: str, credential: str) -> dict[str, Any]:
    probe = EscalynApi(api_url, credential)
    try:
        access: dict[str, Any] = await probe.call("GET", "/mcp/whoami")
        return access
    finally:
        await probe.close()


def main() -> int:
    # MCP clients keep the server's stderr in their logs: do not log request URLs (they can
    # hold search text). Errors still surface as tool errors.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        config = load()
        access = asyncio.run(_whoami(config.api_url, config.credential))
    except (ConfigError, ApiError) as exc:
        print(f"escalyn-mcp: {exc}", file=sys.stderr)
        return 2
    server = build_server(EscalynApi(config.api_url, config.credential), access,
                          config.dashboard_url)  # fmt: skip
    print(describe(access, server), file=sys.stderr)
    server.run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
