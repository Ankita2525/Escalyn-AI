"""Startup configuration. The credential comes from a private file or the environment, never
from a command-line argument (visible to other local users in the process list)."""

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

PREFIX = "esk_mcp_"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class ConfigError(Exception):
    """A startup problem; the message never contains the credential."""


@dataclass(frozen=True)
class Config:
    api_url: str
    credential: str = field(repr=False)
    dashboard_url: str = "http://localhost:3000"


def _read_file(path: str) -> str:
    p = Path(path).expanduser()
    try:
        info = p.stat()
    except OSError:
        raise ConfigError(f"Credential file not found: {p}") from None
    if not stat.S_ISREG(info.st_mode):
        raise ConfigError("The credential file must be a regular file")
    if info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ConfigError(f"The credential file is readable by others: run chmod 600 {p}")
    return p.read_text().strip()


def load(env: dict[str, str] | None = None) -> Config:
    env = dict(os.environ) if env is None else env
    file = env.get("ESCALYN_MCP_CREDENTIAL_FILE", "")
    secret = _read_file(file) if file else env.get("ESCALYN_MCP_CREDENTIAL", "").strip()
    if not secret:
        raise ConfigError(
            "No credential: set ESCALYN_MCP_CREDENTIAL_FILE (recommended) or "
            "ESCALYN_MCP_CREDENTIAL. Issue one in the dashboard under 'MCP access'."
        )
    if not secret.startswith(PREFIX):
        raise ConfigError("That is not an Escalyn MCP credential (expected prefix esk_mcp_)")
    api_url = env.get("ESCALYN_API_URL", "http://localhost:8000").rstrip("/")
    url = urlparse(api_url)
    if url.scheme not in ("http", "https") or not url.hostname:
        raise ConfigError("ESCALYN_API_URL must be an http(s) URL")
    if url.scheme == "http" and url.hostname not in LOCAL_HOSTS:
        raise ConfigError("Plain http is only allowed to this machine (localhost)")
    dashboard = env.get("ESCALYN_DASHBOARD_URL", "http://localhost:3000").rstrip("/")
    return Config(api_url=api_url, credential=secret, dashboard_url=dashboard)
