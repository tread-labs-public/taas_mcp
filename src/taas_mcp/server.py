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
from typing import Any, Optional

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from .client import TreadClient
from .config import Config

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
    rejected before a backend round-trip).
    """

    def __init__(self) -> None:
        self._by_name: dict[str, dict[str, Any]] = {}

    def load(self, entries: list[dict[str, Any]], *, read_only: bool) -> list[dict[str, Any]]:
        self._by_name = {}
        visible: list[dict[str, Any]] = []
        for entry in entries:
            name = entry.get("name")
            if not name:
                continue
            if read_only and _is_write(entry):
                continue
            self._by_name[name] = entry
            visible.append(entry)
        return visible

    def known(self, name: str) -> bool:
        return name in self._by_name

    def is_write(self, name: str) -> bool:
        return _is_write(self._by_name.get(name, {}))


def build_server(config: Config, client: TreadClient) -> Server:
    server: Server = Server("taas-mcp")
    catalog = ToolCatalog()

    async def _refresh() -> list[dict[str, Any]]:
        entries = await client.list_tools()
        return catalog.load(entries, read_only=config.read_only)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        visible = await _refresh()
        return [
            types.Tool(
                name=e["name"],
                description=e.get("description", ""),
                inputSchema=_input_schema(e),
            )
            for e in visible
        ]

    @server.call_tool()
    async def call_tool(
        name: str, arguments: Optional[dict[str, Any]]
    ) -> list[types.TextContent]:
        if not catalog.known(name):
            # Lazily (re)load in case call_tool arrives before list_tools, or
            # the catalog changed server-side since the last listing.
            await _refresh()
        if not catalog.known(name):
            raise ValueError(f"unknown tool {name!r}")
        if config.read_only and catalog.is_write(name):
            raise ValueError(
                f"tool {name!r} is a write action; server is in read-only mode"
            )
        result = await client.dispatch(
            name, arguments or {}, is_write=catalog.is_write(name)
        )
        # A tool-level failure comes back as HTTP 200 ``{"ok": false, "error":
        # ...}`` (an in-band result, not an HTTP error), so the client did NOT
        # raise. Surface it to the model as an MCP tool error (isError=True) so a
        # failed read is never mistaken for a successful one.
        if isinstance(result, dict) and result.get("ok") is False:
            raise RuntimeError(str(result.get("error") or "tool call failed"))
        return [
            types.TextContent(
                type="text", text=json.dumps(result, indent=2, default=str)
            )
        ]

    @server.list_prompts()
    async def list_prompts() -> list[types.Prompt]:
        return [
            types.Prompt(
                name=GUIDE_PROMPT_NAME,
                description=(
                    "Authoritative, server-sourced guide on how to operate the "
                    "Tread MCP tools (workflow, idempotency, and risk ownership)."
                ),
            )
        ]

    @server.get_prompt()
    async def get_prompt(
        name: str, arguments: Optional[dict[str, str]] = None
    ) -> types.GetPromptResult:
        if name != GUIDE_PROMPT_NAME:
            raise ValueError(f"unknown prompt {name!r}")
        guide = await client.get_guide()
        return types.GetPromptResult(
            description="Tread MCP operating guide",
            messages=[
                types.PromptMessage(
                    role="user",
                    content=types.TextContent(type="text", text=guide),
                )
            ],
        )

    return server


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
