import json

import httpx
import respx

from taas_mcp.client import TreadClient
from taas_mcp.config import Config


def _cfg() -> Config:
    return Config(base_url="https://tread.test", token="tok", read_only=False, timeout=10.0)


@respx.mock
async def test_dispatch_write_attaches_idempotency_key_and_auth():
    route = respx.post("https://tread.test/api/mcp/dispatch").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    client = TreadClient(_cfg())
    await client.dispatch("place_order", {"pair": "ETH-USDT"}, is_write=True)
    await client.aclose()

    request = route.calls.last.request
    body = json.loads(request.content)
    assert body["name"] == "place_order"
    assert body["params"] == {"pair": "ETH-USDT"}
    assert body.get("idempotency_key")
    assert request.headers["authorization"] == "McpToken tok"


@respx.mock
async def test_dispatch_read_has_no_idempotency_key():
    route = respx.post("https://tread.test/api/mcp/dispatch").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    client = TreadClient(_cfg())
    await client.dispatch("get_balances", {}, is_write=False)
    await client.aclose()

    body = json.loads(route.calls.last.request.content)
    assert "idempotency_key" not in body


@respx.mock
async def test_list_tools_unwraps_envelope():
    respx.get("https://tread.test/api/mcp/tools").mock(
        return_value=httpx.Response(
            200, json={"tools": [{"name": "get_balances", "capability": "READ"}]}
        )
    )
    client = TreadClient(_cfg())
    tools = await client.list_tools()
    await client.aclose()
    assert tools == [{"name": "get_balances", "capability": "READ"}]


@respx.mock
async def test_error_status_raises():
    respx.get("https://tread.test/api/mcp/guide").mock(
        return_value=httpx.Response(403, text="forbidden")
    )
    client = TreadClient(_cfg())
    try:
        raised = False
        try:
            await client.get_guide()
        except Exception as exc:  # noqa: BLE001
            raised = True
            assert "403" in str(exc)
        assert raised
    finally:
        await client.aclose()
