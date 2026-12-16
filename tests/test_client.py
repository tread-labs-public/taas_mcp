import json

import httpx
import pytest
import respx

from taas_mcp.client import TreadClient, TreadError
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


@respx.mock
async def test_timeout_names_endpoint_and_timeout():
    respx.get("https://tread.test/api/mcp/tools").mock(side_effect=httpx.ReadTimeout(""))
    client = TreadClient(_cfg())
    try:
        with pytest.raises(TreadError) as exc_info:
            await client.list_tools()
    finally:
        await client.aclose()
    msg = str(exc_info.value)
    assert "GET /api/mcp/tools" in msg
    assert "timed out after 10s" in msg
    assert "https://tread.test" in msg


@respx.mock
async def test_connect_error_names_endpoint():
    respx.get("https://tread.test/api/mcp/guide").mock(
        side_effect=httpx.ConnectError("All connection attempts failed")
    )
    client = TreadClient(_cfg())
    try:
        with pytest.raises(TreadError) as exc_info:
            await client.get_guide()
    finally:
        await client.aclose()
    assert "GET /api/mcp/guide failed: All connection attempts failed" in str(exc_info.value)


UNKNOWN = "may or may not have been applied"


@respx.mock
async def test_write_transport_error_warns_outcome_unknown():
    route = respx.post("https://tread.test/api/mcp/dispatch").mock(
        side_effect=httpx.ReadTimeout("")
    )
    client = TreadClient(_cfg())
    try:
        with pytest.raises(TreadError) as first:
            await client.dispatch("place_order", {"pair": "ETH-USDT"}, is_write=True)
        assert route.call_count == 1  # never retried automatically
        with pytest.raises(TreadError):
            await client.dispatch("place_order", {"pair": "ETH-USDT"}, is_write=True)
        with pytest.raises(TreadError) as read_exc:
            await client.dispatch("get_balances", {}, is_write=False)
    finally:
        await client.aclose()
    assert UNKNOWN in str(first.value)
    assert UNKNOWN not in str(read_exc.value)
    # Each invocation is a new request with its own key: a retry is NOT deduped,
    # which is exactly why the warning above is needed.
    keys = [json.loads(c.request.content)["idempotency_key"] for c in route.calls[:2]]
    assert keys[0] != keys[1]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(502, text="Bad Gateway"),
        httpx.Response(504, text="Gateway Timeout"),
        httpx.Response(500, json={"detail": "server error"}),
        httpx.Response(307, json={"ok": True}, headers={"location": "/elsewhere"}),
        httpx.Response(200, text="<html>not json</html>"),
    ],
    ids=["502", "504", "500", "307", "200-non-json"],
)
@respx.mock
async def test_ambiguous_write_response_warns_outcome_unknown(response):
    route = respx.post("https://tread.test/api/mcp/dispatch").mock(return_value=response)
    client = TreadClient(_cfg())
    try:
        with pytest.raises(TreadError) as write_exc:
            await client.dispatch("place_order", {}, is_write=True)
        with pytest.raises(TreadError) as read_exc:
            await client.dispatch("get_balances", {}, is_write=False)
    finally:
        await client.aclose()
    assert UNKNOWN in str(write_exc.value)
    assert UNKNOWN not in str(read_exc.value)
    assert route.call_count == 2  # one POST per call


@pytest.mark.parametrize("status", [400, 401, 403, 409])
@respx.mock
async def test_rejected_write_has_no_unknown_outcome_warning(status):
    respx.post("https://tread.test/api/mcp/dispatch").mock(
        return_value=httpx.Response(status, json={"detail": "rejected"})
    )
    client = TreadClient(_cfg())
    try:
        with pytest.raises(TreadError) as exc_info:
            await client.dispatch("place_order", {}, is_write=True)
    finally:
        await client.aclose()
    assert f"({status})" in str(exc_info.value)
    assert UNKNOWN not in str(exc_info.value)


@respx.mock
async def test_transport_error_never_echoes_url_credentials():
    cfg = Config(
        base_url="https://user:s3cret@tread.test:8443", token="tok", read_only=False, timeout=10.0
    )
    respx.get("https://tread.test:8443/api/mcp/tools").mock(side_effect=httpx.ReadTimeout(""))
    client = TreadClient(cfg)
    try:
        with pytest.raises(TreadError) as exc_info:
            await client.list_tools()
    finally:
        await client.aclose()
    msg = str(exc_info.value)
    assert "(https://tread.test:8443)" in msg
    assert "s3cret" not in msg
    assert "user" not in msg


@pytest.mark.parametrize("size, truncated", [(500, False), (501, True)])
@respx.mock
async def test_error_body_truncated_at_limit(size, truncated):
    body = "x" * size
    respx.get("https://tread.test/api/mcp/tools").mock(
        return_value=httpx.Response(502, text=body)
    )
    client = TreadClient(_cfg())
    try:
        with pytest.raises(TreadError) as exc_info:
            await client.list_tools()
    finally:
        await client.aclose()
    prefix = "GET /api/mcp/tools failed (502): "
    expected = prefix + ("x" * 500 + f"... [{size} chars]" if truncated else body)
    assert str(exc_info.value) == expected


@respx.mock
async def test_redirect_is_not_treated_as_success():
    respx.get("https://tread.test/api/mcp/tools").mock(
        return_value=httpx.Response(307, json={"tools": []}, headers={"location": "/x"})
    )
    client = TreadClient(_cfg())
    try:
        with pytest.raises(TreadError, match=r"\(307\)"):
            await client.list_tools()
    finally:
        await client.aclose()


@respx.mock
async def test_non_json_success_raises_tread_error():
    respx.get("https://tread.test/api/mcp/tools").mock(
        return_value=httpx.Response(200, text="<html>login</html>")
    )
    client = TreadClient(_cfg())
    try:
        with pytest.raises(TreadError, match="non-JSON response"):
            await client.list_tools()
    finally:
        await client.aclose()
