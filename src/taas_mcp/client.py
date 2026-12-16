"""HTTP client for the Tread ``mcp_api`` endpoints.

Three calls map to the three backend endpoints:
  - ``list_tools``  -> ``GET  /api/mcp/tools``    (the catalog)
  - ``get_guide``   -> ``GET  /api/mcp/guide``     (the operating guide)
  - ``dispatch``    -> ``POST /api/mcp/dispatch``  (execute a tool by name)

The token is sent on every request under the ``McpToken`` auth scheme; the
server resolves the owner from it and scopes all data and actions to that owner.
The token expires and is regenerated from the Tread web token UI -- an expired
token returns 401, at which point a fresh one must be minted.

Every write carries a fresh idempotency key, generated per invocation: it lets
the backend dedupe a resend of the *same* request, but a second tool call is a
new request with a new key. So when a write's outcome is unknown (the request
may have reached Tread before the failure) the error says so, and the caller
must check current state before retrying rather than retry blindly.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

import httpx

from .config import Config


class TreadError(RuntimeError):
    """Raised when a Tread endpoint fails: an error status or a network error."""


# Error bodies are relayed to the model; a proxy's HTML error page must not be
# dumped into its context whole.
_MAX_ERROR_BODY = 500

_UNKNOWN_OUTCOME = (
    " -- the write may or may not have been applied; "
    "check current state before retrying"
)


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
        what = f"dispatch {name!r}"
        try:
            resp = await self._http.post("/api/mcp/dispatch", json=body)
        except httpx.HTTPError as exc:
            err = self._transport_error(what, exc)
            if is_write:
                err = TreadError(f"{err}{_UNKNOWN_OUTCOME}")
            raise err from exc
        try:
            return self._payload(resp, what)
        except TreadError as err:
            # A 4xx is a definitive rejection. Anything else -- a 5xx from a
            # gateway that may have forwarded the POST, a 3xx, or a success
            # status with an unreadable body -- leaves the outcome unknown.
            if is_write and not resp.is_client_error:
                raise TreadError(f"{err}{_UNKNOWN_OUTCOME}") from err
            raise

    async def _get(self, path: str) -> Any:
        what = f"GET {path}"
        try:
            resp = await self._http.get(path)
        except httpx.HTTPError as exc:
            raise self._transport_error(what, exc) from exc
        return self._payload(resp, what)

    def _transport_error(self, what: str, exc: httpx.HTTPError) -> TreadError:
        if isinstance(exc, httpx.TimeoutException):
            detail = f"timed out after {self._config.timeout:g}s"
        else:
            detail = str(exc) or type(exc).__name__
        return TreadError(f"{what} failed: {detail} ({self._origin()})")

    def _origin(self) -> str:
        """``scheme://host[:port]`` of TREAD_URL: never any userinfo in it."""
        url = httpx.URL(self._config.base_url)
        return f"{url.scheme}://{url.host}" + (f":{url.port}" if url.port else "")

    @staticmethod
    def _payload(resp: httpx.Response, what: str) -> Any:
        # Only a 2xx is a result. httpx does not follow redirects, so a 3xx
        # (even one with a JSON body) means the request was not handled.
        if not resp.is_success:
            body = resp.text
            if len(body) > _MAX_ERROR_BODY:
                body = body[:_MAX_ERROR_BODY] + f"... [{len(resp.text)} chars]"
            raise TreadError(f"{what} failed ({resp.status_code}): {body}")
        try:
            return resp.json()
        except ValueError as exc:
            raise TreadError(
                f"{what} returned a non-JSON response ({resp.status_code})"
            ) from exc
