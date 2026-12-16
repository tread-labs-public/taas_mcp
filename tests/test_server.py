"""Handler tests: drive ``build_server`` through a real in-process MCP client.

``mcp.Client(server)`` speaks the full protocol to the lowlevel ``Server``, so
these exercise the same request/response path a stdio client would, with a
fake ``TreadClient`` standing in for the backend.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp.types.jsonrpc import INTERNAL_ERROR, INVALID_PARAMS

from taas_mcp import __version__
from taas_mcp.client import TreadError
from taas_mcp.config import Config
from taas_mcp.server import GUIDE_PROMPT_NAME, build_server

CATALOG = [
    {
        "name": "get_balances",
        "description": "Read balances",
        "capability": "READ",
        "parameters": {"type": "object", "properties": {"account": {"type": "string"}}},
    },
    {"name": "place_order", "description": "Place an order", "capability": "WRITE"},
    {"name": "get_broken", "description": "Always fails in-band", "capability": "READ"},
]


class FakeTreadClient:
    """Stands in for ``TreadClient``; records dispatches, can be told to fail."""

    def __init__(self, *, error: Optional[Exception] = None) -> None:
        self.error = error
        self.dispatched: list[tuple[str, dict[str, Any], bool]] = []

    async def list_tools(self) -> list[dict[str, Any]]:
        if self.error:
            raise self.error
        return CATALOG

    async def get_guide(self) -> str:
        if self.error:
            raise self.error
        return "# Guide\nAlways check balances first."

    async def dispatch(self, name: str, params: dict[str, Any], *, is_write: bool) -> Any:
        if self.error:
            raise self.error
        self.dispatched.append((name, params, is_write))
        if name == "get_broken":
            return {"ok": False, "error": "exchange unavailable"}
        return {"ok": True, "name": name, "params": params}

    async def aclose(self) -> None:
        pass


def _cfg(read_only: bool = False) -> Config:
    return Config(base_url="https://tread.test", token="tok", read_only=read_only, timeout=5.0)


def _client(fake: FakeTreadClient, *, read_only: bool = False) -> Client:
    return Client(build_server(_cfg(read_only), fake))  # type: ignore[arg-type]


def _text(result: Any) -> str:
    return result.content[0].text


EXPIRED = TreadError('GET /api/mcp/tools failed (401): {"detail": "token expired"}')


async def test_server_info_version():
    async with _client(FakeTreadClient()) as c:
        info = c.server_info
    assert info is not None
    assert info.name == "taas-mcp"
    assert info.version == __version__


async def test_list_tools_exposes_catalog():
    async with _client(FakeTreadClient()) as c:
        result = await c.list_tools()
    by_name = {t.name: t for t in result.tools}
    assert set(by_name) == {"get_balances", "place_order", "get_broken"}
    assert by_name["get_balances"].description == "Read balances"
    assert by_name["get_balances"].input_schema["properties"] == {"account": {"type": "string"}}
    # Entries with no schema get an empty object schema.
    assert by_name["place_order"].input_schema == {"type": "object", "properties": {}}


async def test_list_tools_read_only_hides_writes():
    async with _client(FakeTreadClient(), read_only=True) as c:
        result = await c.list_tools()
    assert {t.name for t in result.tools} == {"get_balances", "get_broken"}


async def test_list_tools_backend_error_surfaces_cause():
    async with _client(FakeTreadClient(error=EXPIRED)) as c:
        with pytest.raises(MCPError) as exc_info:
            await c.list_tools()
    assert exc_info.value.code == INTERNAL_ERROR
    assert "401" in exc_info.value.message
    assert "token expired" in exc_info.value.message


async def test_call_tool_success():
    fake = FakeTreadClient()
    async with _client(fake) as c:
        result = await c.call_tool("get_balances", {"account": "main"})
    assert not result.is_error
    assert json.loads(_text(result)) == {
        "ok": True,
        "name": "get_balances",
        "params": {"account": "main"},
    }
    assert fake.dispatched == [("get_balances", {"account": "main"}, False)]


async def test_call_tool_before_list_tools_loads_catalog():
    # No list_tools call first: call_tool must lazily fetch the catalog.
    fake = FakeTreadClient()
    async with _client(fake) as c:
        result = await c.call_tool("get_balances")
    assert not result.is_error
    assert fake.dispatched == [("get_balances", {}, False)]


async def test_call_write_tool_is_dispatched_as_write():
    # is_write=True is what makes TreadClient attach an idempotency key
    # (covered at the HTTP level in test_client.py).
    fake = FakeTreadClient()
    async with _client(fake) as c:
        result = await c.call_tool("place_order", {"pair": "ETH-USDT"})
    assert not result.is_error
    assert fake.dispatched == [("place_order", {"pair": "ETH-USDT"}, True)]


async def test_call_tool_ok_false_is_tool_error():
    async with _client(FakeTreadClient()) as c:
        result = await c.call_tool("get_broken")
    assert result.is_error
    assert _text(result) == "exchange unavailable"


async def test_call_unknown_tool_is_tool_error():
    fake = FakeTreadClient()
    async with _client(fake) as c:
        result = await c.call_tool("nope")
    assert result.is_error
    assert "unknown tool 'nope'" in _text(result)
    assert fake.dispatched == []


async def test_call_write_tool_in_read_only_mode_is_tool_error():
    fake = FakeTreadClient()
    async with _client(fake, read_only=True) as c:
        result = await c.call_tool("place_order", {"pair": "ETH-USDT"})
    assert result.is_error
    assert _text(result) == "tool 'place_order' is a write action; server is in read-only mode"
    assert fake.dispatched == []


async def test_call_tool_backend_401_message_reaches_model():
    async with _client(FakeTreadClient(error=EXPIRED)) as c:
        result = await c.call_tool("get_balances")
    assert result.is_error
    assert "401" in _text(result)
    assert "token expired" in _text(result)


async def test_list_prompts():
    async with _client(FakeTreadClient()) as c:
        result = await c.list_prompts()
    assert [p.name for p in result.prompts] == [GUIDE_PROMPT_NAME]
    assert result.prompts[0].description


async def test_get_prompt_returns_guide():
    async with _client(FakeTreadClient()) as c:
        result = await c.get_prompt(GUIDE_PROMPT_NAME)
    assert result.description == "Tread MCP operating guide"
    assert len(result.messages) == 1
    message = result.messages[0]
    assert message.role == "user"
    assert message.content.text == "# Guide\nAlways check balances first."


async def test_get_unknown_prompt_is_invalid_params():
    async with _client(FakeTreadClient()) as c:
        with pytest.raises(MCPError) as exc_info:
            await c.get_prompt("nope")
    assert exc_info.value.code == INVALID_PARAMS
    assert "nope" in exc_info.value.message


async def test_get_prompt_backend_error_surfaces_cause():
    async with _client(FakeTreadClient(error=EXPIRED)) as c:
        with pytest.raises(MCPError) as exc_info:
            await c.get_prompt(GUIDE_PROMPT_NAME)
    assert exc_info.value.code == INTERNAL_ERROR
    assert "token expired" in exc_info.value.message


async def test_unexpected_error_is_tool_error_and_logged(caplog):
    # A bug on our side (not a TreadError) still reaches the model as a tool
    # error, and its traceback is logged so it can be diagnosed.
    async with _client(FakeTreadClient(error=KeyError("boom"))) as c:
        with caplog.at_level(logging.ERROR, logger="taas_mcp.server"):
            result = await c.call_tool("get_balances")
    assert result.is_error
    assert "boom" in _text(result)
    records = [r for r in caplog.records if r.name == "taas_mcp.server"]
    assert records and records[0].exc_info is not None


async def test_backend_error_is_not_logged_as_unexpected(caplog):
    async with _client(FakeTreadClient(error=EXPIRED)) as c:
        with caplog.at_level(logging.ERROR, logger="taas_mcp.server"):
            result = await c.call_tool("get_balances")
    assert result.is_error
    assert not [r for r in caplog.records if r.name == "taas_mcp.server"]


async def test_hidden_write_denied_even_when_catalog_unavailable():
    fake = FakeTreadClient()
    async with _client(fake, read_only=True) as c:
        await c.list_tools()  # primes the catalog
        fake.error = EXPIRED  # backend now failing
        result = await c.call_tool("place_order", {"pair": "ETH-USDT"})
    assert result.is_error
    assert "read-only mode" in _text(result)
    assert fake.dispatched == []


async def test_malformed_catalog_entry_reported_and_logged(caplog):
    class JunkCatalog(FakeTreadClient):
        async def list_tools(self):
            return [{"name": "bad", "parameters": ["junk"]}]

    async with _client(JunkCatalog()) as c:
        with caplog.at_level(logging.ERROR, logger="taas_mcp.server"):
            with pytest.raises(MCPError) as exc_info:
                await c.list_tools()
    assert exc_info.value.code == INTERNAL_ERROR
    assert [r for r in caplog.records if r.name == "taas_mcp.server" and r.exc_info]
