"""taas-mcp: a thin, generic MCP proxy over Tread's ``mcp_api`` endpoints.

The server holds no hardcoded tool definitions. On demand it fetches the tool
catalog from the Tread backend (``GET /api/mcp/tools``), exposes each entry as
an MCP tool, and forwards every call to ``POST /api/mcp/dispatch``. The
authoritative operating guide is exposed as the ``tread_operating_guide``
prompt, fetched live from ``GET /api/mcp/guide``. Because the catalog is
fetched live, adding or changing a tool on the backend needs no release here.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

import mcp.types as types
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.shared.exceptions import MCPError
from mcp.types.jsonrpc import INTERNAL_ERROR, INVALID_PARAMS

from . import __version__
from .client import TreadClient, TreadError
from .config import Config

logger = logging.getLogger(__name__)

GUIDE_PROMPT_NAME = "tread_operating_guide"
_WRITE = "WRITE"


def _is_write(entry: dict[str, Any]) -> bool:
    return str(entry.get("capability", "")).upper() == _WRITE


def _input_schema(entry: dict[str, Any]) -> dict[str, Any]:
    return (
        entry.get("parameters")
        or entry.get("inputSchema")
        or {"type": "object", "properties": {}}
    )


class ToolCatalog:
    """In-memory view of the catalog fetched from Tread.

    Tracks which tools are writes (so the proxy attaches an idempotency key and
    can honor read-only mode) and which names are known (so unknown names are
    rejected before a backend round-trip). In read-only mode write tools are
    hidden, but their names are remembered so a call to one is reported as
    blocked by read-only mode rather than as an unknown tool.
    """

    def __init__(self) -> None:
        self._by_name: dict[str, dict[str, Any]] = {}
        self._hidden_writes: set[str] = set()

    def load(self, entries: list[dict[str, Any]], *, read_only: bool) -> list[dict[str, Any]]:
        by_name: dict[str, dict[str, Any]] = {}
        hidden_writes: set[str] = set()
        visible: list[dict[str, Any]] = []
        for entry in entries:
            name = entry.get("name")
            if not name:
                continue
            if read_only and _is_write(entry):
                hidden_writes.add(name)
                continue
            by_name[name] = entry
            visible.append(entry)
        self._by_name = by_name
        self._hidden_writes = hidden_writes
        return visible

    def known(self, name: str) -> bool:
        return name in self._by_name

    def hidden_write(self, name: str) -> bool:
        """True if ``name`` is a write tool hidden by read-only mode."""
        return name in self._hidden_writes

    def is_write(self, name: str) -> bool:
        return _is_write(self._by_name.get(name, {}))


def _describe(exc: Exception) -> str:
    """The message to relay for a failure; logs a traceback for our own bugs.

    A ``TreadError`` is an expected backend failure (bad token, network error)
    whose message is already complete. Anything else is unexpected, so its
    traceback goes to stderr where the MCP client's server log shows it.
    """
    if not isinstance(exc, TreadError):
        logger.exception("unexpected error handling request")
    return str(exc) or type(exc).__name__


def _tool_error(message: str) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=message)],
        is_error=True,
    )


def build_server(config: Config, client: TreadClient) -> Server:
    catalog = ToolCatalog()

    async def _refresh() -> list[dict[str, Any]]:
        entries = await client.list_tools()
        return catalog.load(entries, read_only=config.read_only)

    async def list_tools(
        ctx: ServerRequestContext, params: Optional[types.PaginatedRequestParams]
    ) -> types.ListToolsResult:
        try:
            visible = await _refresh()
            # Built inside the try: a malformed catalog entry fails validation
            # here, and must be reported (and logged) like any other failure.
            tools = [
                types.Tool(
                    name=e["name"],
                    description=e.get("description", ""),
                    input_schema=_input_schema(e),
                )
                for e in visible
            ]
        except Exception as exc:
            # Surface the real cause (e.g. an expired token's 401) instead of
            # the SDK's generic "Internal server error".
            raise MCPError(code=INTERNAL_ERROR, message=_describe(exc)) from exc
        return types.ListToolsResult(tools=tools)

    async def call_tool(
        ctx: ServerRequestContext, params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        # mcp 2.x no longer turns a raised exception into an isError result (it
        # becomes an opaque JSON-RPC "Internal server error"), so every failure
        # is caught here and *returned* as a tool error the model can read.
        name = params.name
        read_only_denial = _tool_error(
            f"tool {name!r} is a write action; server is in read-only mode"
        )
        try:
            # Checked before any refresh too, so a known-blocked write is
            # denied even while the catalog endpoint is unavailable.
            if catalog.hidden_write(name):
                return read_only_denial
            if not catalog.known(name):
                # Lazily (re)load in case call_tool arrives before list_tools,
                # or the catalog changed server-side since the last listing.
                await _refresh()
            if catalog.hidden_write(name):
                return read_only_denial
            if not catalog.known(name):
                return _tool_error(f"unknown tool {name!r}")
            result = await client.dispatch(
                name, params.arguments or {}, is_write=catalog.is_write(name)
            )
        except Exception as exc:
            return _tool_error(_describe(exc))
        # A tool-level failure comes back as HTTP 200 ``{"ok": false, "error":
        # ...}`` (an in-band result, not an HTTP error), so the client did NOT
        # raise. Surface it to the model as an MCP tool error (isError=True) so
        # a failed read is never mistaken for a successful one.
        if isinstance(result, dict) and result.get("ok") is False:
            return _tool_error(str(result.get("error") or "tool call failed"))
        return types.CallToolResult(
            content=[
                types.TextContent(
                    type="text", text=json.dumps(result, indent=2, default=str)
                )
            ]
        )

    async def list_prompts(
        ctx: ServerRequestContext, params: Optional[types.PaginatedRequestParams]
    ) -> types.ListPromptsResult:
        return types.ListPromptsResult(
            prompts=[
                types.Prompt(
                    name=GUIDE_PROMPT_NAME,
                    description=(
                        "Authoritative, server-sourced guide on how to operate the "
                        "Tread MCP tools (workflow, idempotency, and risk ownership)."
                    ),
                )
            ]
        )

    async def get_prompt(
        ctx: ServerRequestContext, params: types.GetPromptRequestParams
    ) -> types.GetPromptResult:
        if params.name != GUIDE_PROMPT_NAME:
            raise MCPError(
                code=INVALID_PARAMS, message=f"unknown prompt {params.name!r}"
            )
        try:
            guide = await client.get_guide()
        except Exception as exc:
            raise MCPError(code=INTERNAL_ERROR, message=_describe(exc)) from exc
        return types.GetPromptResult(
            description="Tread MCP operating guide",
            messages=[
                types.PromptMessage(
                    role="user",
                    content=types.TextContent(type="text", text=guide),
                )
            ],
        )

    return Server(
        "taas-mcp",
        version=__version__,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
        on_list_prompts=list_prompts,
        on_get_prompt=get_prompt,
    )


async def run() -> None:
    config = Config.from_env()
    client = TreadClient(config)
    server = build_server(config, client)
    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream,
                write_stream,
                server.create_initialization_options(),
            )
    finally:
        await client.aclose()
