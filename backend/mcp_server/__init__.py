"""Escalyn MCP server (Phase 8A): a thin, local (stdio) adapter over Escalyn's HTTP API.

It holds only a scoped MCP credential. Every permission is decided by the Escalyn backend
(app/auth/mcp.py); this package can only narrow what is shown, never widen what is allowed.
"""
