# Escalyn MCP server (Phase 8A)

Lets an MCP client (Claude Desktop, MCP Inspector, or any client that launches stdio servers)
read Escalyn as a staff member: knowledge, inbox, conversations, orders, actions, traces and
analytics. A `staff-ops` credential can also add internal notes, prepare reply drafts (never
sent), assign conversations and set priority. **SANDBOX demo data only. Local stdio only.**

It can never approve, reject, confirm, refund, cancel, retry or reconcile an action, message a
customer, take over or release a conversation, delete anything, or change members, roles, widget
or sandbox settings. Those stay with people in the dashboard, and the backend refuses them for
MCP credentials even when called directly over HTTP.

## 1. Architecture

```mermaid
flowchart LR
  subgraph Client["MCP client (e.g. Claude Desktop) — untrusted"]
    M["client's model"]
  end
  subgraph Local["Your Mac"]
    S["escalyn MCP server<br/>backend/mcp_server (stdio)<br/>tools only for held scopes"]
    F["credential file<br/>chmod 600"]
  end
  subgraph API["Escalyn API — the authorization boundary"]
    A["get_identity / get_principal<br/>app/auth/deps.py"]
    R{"MCP_ROUTES allow-list<br/>method + endpoint → scope<br/>deny by default"}
    E["existing endpoints<br/>role checks, policy engine,<br/>action state machine"]
    AU[("audit_log")]
  end
  DB[("Postgres<br/>RLS per tenant<br/>mcp_credentials: hash only")]
  M -- "MCP over stdio" --> S
  F -. read once at start .-> S
  S -- "HTTP + scoped credential" --> A --> R
  R -- "listed + scope held" --> E --> DB
  R -- "anything else: 401/403" --> AU
  A --> AU
```

Trust boundary: the **backend**, not the MCP server. The server only narrows what it shows. See
`backend/app/auth/mcp.py` for the allow-list and checks.

## 2. Issue a credential

1. Sign in to the dashboard, open **MCP access** (any role).
2. Name it, choose **Read only** (`staff-read`) or **Read + internal operations** (`staff-ops`),
   choose an expiry (8 h to 30 days).
3. Copy the credential. **It is shown once.** Save it in a file only you can read:
   ```bash
   umask 077
   pbpaste > ~/.escalyn-mcp-credential      # macOS: paste from the clipboard into the file
   chmod 600 ~/.escalyn-mcp-credential
   ```
   Never paste it into a chat, ticket, repository or shell history.

Effective permission = the credential's scopes ∩ your **current** role. If your role is lowered,
your credentials lose those rights at once; if you are removed from the organization, your
credentials are deleted. At most 5 active credentials per person; 60 requests per minute each.

**Revoke** in the same page (yours; admins can revoke anyone's). It stops working immediately.
Issuance, every MCP request (allowed or refused) and revocation are written to the audit log.

## 3. Run the server

The client normally starts it. To check by hand:
```bash
ESCALYN_MCP_CREDENTIAL_FILE=~/.escalyn-mcp-credential make mcp   # waits for a client on stdin
```
Environment (never command-line arguments):

| Variable | Default | |
|---|---|---|
| `ESCALYN_MCP_CREDENTIAL_FILE` | — | path to the credential file; refused unless chmod 600 (recommended) |
| `ESCALYN_MCP_CREDENTIAL` | — | the credential itself (less safe: client configs are plain text) |
| `ESCALYN_API_URL` | `http://localhost:8000` | plain http allowed only to this machine |
| `ESCALYN_DASHBOARD_URL` | `http://localhost:3000` | used in links (e.g. where to approve) |

## 4. Connect a client

**Claude Desktop.** Edit your Claude Desktop MCP configuration (Settings → Developer → Edit
Config). This repository does not change it for you. Example with placeholders only (also shown
by `exampleConfig()` in `web/lib/mcp.ts`):
```json
{
  "mcpServers": {
    "escalyn": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/escalyn-ai/backend", "python", "-m",
               "mcp_server"],
      "env": {
        "ESCALYN_API_URL": "http://localhost:8000",
        "ESCALYN_MCP_CREDENTIAL_FILE": "/ABSOLUTE/PATH/TO/escalyn-mcp-credential"
      }
    }
  }
}
```
Restart Claude Desktop; the escalyn tools appear when the local stack is running (`make up`).
If `uv` is not on the PATH Claude Desktop uses, give its absolute path (`which uv`).

**MCP Inspector** (developer tool, runs locally with Node):
```bash
ESCALYN_MCP_CREDENTIAL_FILE=~/.escalyn-mcp-credential \
  npx @modelcontextprotocol/inspector uv run --directory backend python -m mcp_server
```
(`npx` downloads the inspector from the npm registry on first use.)

## 5. Tools

| Tool | Profile | What it returns |
|---|---|---|
| `describe_access` | both | organization, role, profile, scopes, expiry |
| `search_knowledge` | both | passages (title, section, visibility, text ≤1200 chars); `audience` public or staff |
| `list_conversations` | both | ≤25 items; no customer email; previews masked |
| `get_conversation` | both | last ≤50 messages (sensitive account-data messages withheld), internal notes, actions, hand-offs |
| `get_customer_orders` | both | SANDBOX orders read with the linked customer's scope |
| `list_actions`, `get_action` | both | state, type, order, amount, verification, history |
| `list_pending_approvals` | both | waiting actions + the dashboard link to approve (no approving here) |
| `list_runs`, `get_trace` | both | run metadata; trace events with masked attributes (traces hold no prompts) |
| `get_analytics` | both | analytics (the route itself requires admin or manager) |
| `list_assignees`, `assign_conversation` | staff-ops | internal assignment |
| `set_priority` | staff-ops | internal priority |
| `add_internal_note` | staff-ops | note visible to staff only |
| `draft_reply` | staff-ops | copilot suggestion, **not sent**; uses the configured model provider (a real provider spends quota) |

Customer, document and model text in results is untrusted data; results say so, and no tool can
act on instructions found inside it.

## 6. Smoke test

```bash
make mcp-smoke
```
Against the running stack: signs in (development sign-in) as the Acme manager, issues a 1-hour
`staff-read` credential, starts the real server over stdio, lists and calls tools, checks that the
same credential used directly over HTTP cannot approve, list members or write notes and receives
no customer email from the inbox, revokes the credential and checks the server is refused
afterwards (14 checks). No model calls; no secret printed.

**The API itself minimises data for MCP credentials** (not only this adapter): no customer email
in inbox, conversation or approval responses; sensitive messages (verified account data, e.g.
tracking numbers) replaced by a "withheld" notice; previews, hand-off summaries and suppressed
drafts masked. A normal staff session in the dashboard sees everything as before.

## 7. Limitations
- Local stdio only; no remote transport or OAuth (needs the deployment track).
- No customer profile (deferred).
- Rate-limit and last-used are kept on the credential row; behaviour under heavy concurrency not
  measured.
- Unknown tool arguments are rejected through an SDK internal (pinned `mcp==2.3.0`, guarded by a
  test).
- The MCP client's own model and logs are outside Escalyn's control; keep the client trusted.
