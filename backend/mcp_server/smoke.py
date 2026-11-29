"""Reproducible MCP protocol smoke test against the RUNNING local stack (make mcp-smoke).

1. Signs in with development sign-in (local only) as the manager of the Acme SANDBOX tenant.
2. Issues a short-lived staff-read credential (1 h). The secret stays in this process: it is
   written only to a private temporary file (mode 600) for the server and deleted afterwards.
3. Starts the real MCP server (`python -m mcp_server`) over stdio and drives it with the MCP
   client: initialize, list tools, call read tools.
4. Proves the backend boundary: the same credential, used directly over HTTP, cannot approve,
   manage members or write notes.
5. Revokes the credential and checks that the server's next call is refused.

No chat turn, no model call (no provider quota). Nothing secret is printed.
"""

import asyncio
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

import httpx
from mcp import Client
from mcp.client.stdio import StdioServerParameters

API = os.environ.get("ESCALYN_API_URL", "http://localhost:8000")
BACKEND = str(Path(__file__).resolve().parent.parent)
EXPECTED_READ_TOOLS = {
    "describe_access", "search_knowledge", "list_conversations", "get_conversation",
    "get_customer_orders", "list_actions", "get_action", "list_pending_approvals", "list_runs",
    "get_trace", "get_analytics",
}  # fmt: skip
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}{': ' + detail if detail else ''}")


def text_of(result: Any) -> str:
    return str(getattr(result.content[0], "text", "")) if result.content else ""


async def tool(client: Client, name: str, args: dict[str, Any] | None = None) -> Any:
    result = await client.call_tool(name, args or {})
    if result.is_error:
        raise RuntimeError(text_of(result))
    return result.structured_content


async def main() -> int:
    async with httpx.AsyncClient(base_url=API, timeout=30) as h:
        login = await h.post("/api/v1/auth/dev/login", json={"email": "manager@acme.example"})
        if login.status_code != 200:
            print("Development sign-in is not available (is the stack running with AUTH_MODE=dev?)")
            return 2
        staff = {"Authorization": f"Bearer {login.json()['token']}"}
        me = (await h.get("/api/v1/me", headers=staff)).json()
        staff["X-Tenant-Id"] = next(
            m["tenant_id"] for m in me["memberships"] if m["tenant_slug"] == "acme"
        )
        issued = await h.post("/api/v1/mcp/credentials", headers=staff,
                              json={"name": "mcp-smoke (auto-revoked)", "profile": "staff-read",
                                    "expires_in_hours": 1})  # fmt: skip
        check("issue a staff-read credential", issued.status_code == 201,
              f"prefix {issued.json()['credential']['display_prefix']}…")  # fmt: skip
        secret, cred_id = issued.json()["secret"], issued.json()["credential"]["id"]
        mcp_auth = {"Authorization": f"Bearer {secret}"}
        with tempfile.TemporaryDirectory() as tmp:
            cred_file = Path(tmp) / "credential"
            cred_file.touch(mode=0o600)
            cred_file.write_text(secret)
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "mcp_server"],
                cwd=BACKEND,
                env={"PATH": os.environ.get("PATH", ""), "ESCALYN_API_URL": API,
                     "ESCALYN_MCP_CREDENTIAL_FILE": str(cred_file)},
            )  # fmt: skip
            try:
                async with Client(params) as client:
                    names = {t.name for t in (await client.list_tools()).tools}
                    check("initialize + list tools (stdio)", names == EXPECTED_READ_TOOLS,
                          f"{len(names)} tools")  # fmt: skip
                    access = await tool(client, "describe_access")
                    check("describe_access", access["profile"] == "staff-read",
                          f"{access['tenant_name']}, role {access['role']}")  # fmt: skip
                    convs = await tool(client, "list_conversations", {"view": "all", "limit": 5})
                    check("list_conversations", isinstance(convs["conversations"], list),
                          f"{len(convs['conversations'])} returned")  # fmt: skip
                    query = {"query": "return window", "audience": "public"}
                    found = await tool(client, "search_knowledge", query)
                    check(
                        "search_knowledge (public)",
                        "results" in found,
                        f"{len(found['results'])} passages, sufficient={found['sufficient']}",
                    )
                    approvals = await tool(client, "list_pending_approvals")
                    check("list_pending_approvals (read only)",
                          approvals["approve_or_reject_in"].endswith("/approvals"),
                          f"{len(approvals['approvals'])} pending")  # fmt: skip
                    analytics = await tool(client, "get_analytics", {"window": "7d"})
                    check("get_analytics (manager role)", "conversations" in analytics)
                    forbidden = [n for n in names if any(
                        w in n for w in ("approve", "confirm", "refund", "cancel", "send",
                                         "takeover", "release", "delete"))]  # fmt: skip
                    check("no prohibited tool is listed", not forbidden, ", ".join(forbidden))

                    # The backend boundary, bypassing the MCP server entirely.
                    for method, path, body, label in [
                        ("POST", f"/api/v1/actions/{cred_id}/approve", {"params_hash": "0" * 64},
                         "approve"),
                        ("GET", "/api/v1/members", None, "list members"),
                        ("POST", f"/api/v1/inbox/{cred_id}/notes", {"content": "x"},
                         "add note without notes:write"),
                    ]:  # fmt: skip
                        res = await h.request(method, path, headers=mcp_auth, json=body)
                        check(f"direct HTTP '{label}' refused", res.status_code == 403,
                              f"HTTP {res.status_code}")  # fmt: skip

                    # The API itself withholds customer contact details from MCP credentials.
                    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
                    as_staff = (await h.get("/api/v1/inbox?view=all", headers=staff)).text
                    as_mcp = (await h.get("/api/v1/inbox?view=all", headers=mcp_auth)).text
                    check("direct HTTP inbox: no customer emails for MCP",
                          not email.findall(as_mcp) and bool(email.findall(as_staff)),
                          f"{len(email.findall(as_staff))} visible to staff, "
                          f"{len(email.findall(as_mcp))} to MCP")  # fmt: skip

                    revoked = await h.post(f"/api/v1/mcp/credentials/{cred_id}/revoke",
                                           headers=staff)  # fmt: skip
                    check("revoke", revoked.status_code == 200)
                    after = await client.call_tool("list_conversations", {})
                    check("server refused after revoke", after.is_error and "401" in
                          text_of(after))  # fmt: skip
            finally:  # never leave a usable credential behind
                await h.post(f"/api/v1/mcp/credentials/{cred_id}/revoke", headers=staff)
    failed = [n for n, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
