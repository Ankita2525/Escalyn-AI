"""Per-tenant widget appearance and the websites allowed to frame it.

The origin list drives the widget page's `frame-ancestors` policy: it controls which web
pages a BROWSER will let embed the widget. It is not authentication. Anyone who knows the
public key can call the public API directly, which is why sessions, ownership,
verification and rate limits do not depend on it.
"""

import re
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

LOCAL_HOSTS = ("localhost", "127.0.0.1")
_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")


def normalize_origin(value: str) -> str:
    """Exactly scheme://host[:port]. No wildcards, paths or credentials: the value is
    written into a Content-Security-Policy header."""
    raw = value.strip().lower().removesuffix("/")
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise ValueError("Not a valid origin") from None
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not _HOST.match(host):
        raise ValueError("Use an origin like https://shop.example.com")
    if parts.scheme == "http" and host not in LOCAL_HOSTS:
        raise ValueError("Plain http is allowed only for localhost and 127.0.0.1")
    origin = f"{parts.scheme}://{host}" + (f":{port}" if port else "")
    if raw != origin:
        raise ValueError("An origin has no path, query, user name or wildcard")
    return origin


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class WidgetConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: Annotated[Text, Field(max_length=60)]
    # Unset default: Champagne Gold (was indigo). Saved tenant colours are never changed by this.
    brand_color: Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")] = "#d3b477"
    welcome_message: Annotated[Text, Field(max_length=300)] = "Hi! How can we help you today?"
    position: Literal["left", "right"] = "right"
    # Initials instead of an image: no third-party requests from the customer's browser.
    logo_text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=3)] = ""
    allowed_origins: list[str] = Field(default_factory=list, max_length=10)
    # Phase 8C: push-to-talk voice in the widget. Off unless an admin turns it on.
    voice_enabled: bool = False

    @field_validator("allowed_origins")
    @classmethod
    def _origins(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(normalize_origin(v) for v in value))


def config_for(name: str, settings: dict[str, Any] | None) -> WidgetConfig:
    """Stored settings, or safe defaults (embeddable nowhere)."""
    stored = (settings or {}).get("widget")
    if stored:
        try:
            return WidgetConfig.model_validate(stored)
        except ValueError:
            pass  # unreadable settings fail closed
    return WidgetConfig(display_name=name[:60] or "Support", logo_text=name[:1].upper())
