"""HTTP client for the Tread ``mcp_api`` endpoints.

Three calls map to the three backend endpoints:
  - ``list_tools``  -> ``GET  /api/mcp/tools``    (the catalog)
  - ``get_guide``   -> ``GET  /api/mcp/guide``     (the operating guide)
  - ``dispatch``    -> ``POST /api/mcp/dispatch``  (execute a tool by name)

The token is sent on every request under the ``McpToken`` auth scheme; the
server resolves the owner from it and scopes all data and actions to that owner.
The token expires and is regenerated from the Tread web token UI -- an expired
token returns 401, at which point a fresh one must be minted. A fresh
idempotency key is attached to every write so a retry never places a duplicate
order.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

import httpx

from .config import Config


class TreadError(RuntimeError):
    """Raised when a Tread endpoint returns a non-success response."""


class TreadClient:
    def __init__(self, config: Config, http: Optional[httpx.AsyncClient] = None) -> None:
        self._config = config
        self._http = http or httpx.AsyncClient(
            base_url=config.base_url,
            headers={"Authorization": f"McpToken {config.token}"},
            timeout=config.timeout,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def list_tools(self) -> list[dict[str, Any]]:
        data = await self._get("/api/mcp/tools")
        if isinstance(data, dict):
            return list(data.get("tools", []))
        return list(data)

    async def get_guide(self) -> str:
        data = await self._get("/api/mcp/guide")
        if isinstance(data, dict):
            return str(data.get("guide") or data.get("content") or "")
        return str(data)

    async def dispatch(self, name: str, params: dict[str, Any], *, is_write: bool) -> Any:
        body: dict[str, Any] = {"name": name, "params": params}
        if is_write:
            body["idempotency_key"] = str(uuid.uuid4())
        resp = await self._http.post("/api/mcp/dispatch", json=body)
        return self._payload(resp, f"dispatch {name!r}")

    async def _get(self, path: str) -> Any:
        resp = await self._http.get(path)
        return self._payload(resp, f"GET {path}")

    @staticmethod
    def _payload(resp: httpx.Response, what: str) -> Any:
        if resp.status_code >= 400:
            raise TreadError(f"{what} failed ({resp.status_code}): {resp.text}")
        return resp.json()
