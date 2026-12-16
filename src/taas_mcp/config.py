"""Environment-driven configuration for the taas-mcp server.

One running server == one Tread user (the token's owner). All identity and
account scoping happens server-side from the token; nothing here selects
*whose* data to access.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import httpx


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


_TRUTHY = {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    base_url: str
    token: str
    read_only: bool
    timeout: float

    @classmethod
    def from_env(cls) -> "Config":
        base_url = os.environ.get("TREAD_URL", "").strip().rstrip("/")
        token = os.environ.get("TREAD_MCP_TOKEN", "").strip()
        if not base_url:
            raise ConfigError("TREAD_URL is required (e.g. https://app.tread.fi)")
        try:
            url = httpx.URL(base_url)
        except httpx.InvalidURL as exc:
            raise ConfigError(f"TREAD_URL is not a valid URL: {exc}") from exc
        if url.scheme not in ("http", "https") or not url.host:
            raise ConfigError(
                "TREAD_URL must be an http(s) URL (e.g. https://app.tread.fi)"
            )
        if not token:
            raise ConfigError(
                "TREAD_MCP_TOKEN is required (generate one in the Tread web UI)"
            )
        read_only = os.environ.get("TREAD_READONLY", "").strip().lower() in _TRUTHY
        try:
            timeout = float(os.environ.get("TREAD_TIMEOUT", "30"))
        except ValueError as exc:
            raise ConfigError("TREAD_TIMEOUT must be a number (seconds)") from exc
        return cls(
            base_url=base_url,
            token=token,
            read_only=read_only,
            timeout=timeout,
        )
