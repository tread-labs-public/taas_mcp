# taas-mcp

A local [MCP](https://modelcontextprotocol.io) server that exposes Tread's
trading-data and order tools to a local LLM. It is a **thin, generic proxy**:
it holds no hardcoded tools — on startup it fetches the tool catalog from your
Tread backend and forwards each call there. All reasoning happens in your local
agent; Tread executes the individual tool calls.

> **Backend dependency.** This client talks to the Tread backend `mcp_api`
> endpoints (`GET /api/mcp/tools`, `POST /api/mcp/dispatch`, `GET /api/mcp/guide`),
> which must be deployed and the `MCP` feature flag enabled for your user.
> Design / PRD: Linear project _"MCP Server — Local-LLM Trading Data & Orders"_.

## What it exposes

Whatever the backend registry advertises — market data, balances, portfolio
analytics, order status, and trading (single, market-maker, delta-neutral, and
batch orders, plus cancel / pause / resume / set leverage). Because the catalog
is fetched live, adding or changing a tool on the backend needs no new release
here.

It also exposes the authoritative operating guide as the
`tread_operating_guide` prompt, fetched live from the backend — load it before
driving the tools.

## Configuration

| Var | Required | Description |
|-----|----------|-------------|
| `TREAD_URL` | yes | Base URL of the Tread server, e.g. `https://app.tread.fi` |
| `TREAD_TOKEN` | yes | Your API token (mint it in the Tread web UI) |
| `TREAD_READONLY` | no | `1` to hide all write/trading tools |
| `TREAD_TIMEOUT` | no | HTTP timeout in seconds (default 30) |

The token authenticates as you; every call is scoped to your account
server-side. One running server == one Tread user.

## Run

```bash
uv sync
uv run taas-mcp
```

The server speaks MCP over stdio, so it's normally launched by your MCP client
rather than run interactively.

### Claude Desktop / MCP client config

```json
{
  "mcpServers": {
    "tread": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/taas_mcp", "taas-mcp"],
      "env": {
        "TREAD_URL": "https://app.tread.fi",
        "TREAD_TOKEN": "your-token-here"
      }
    }
  }
}
```

For a read-only setup, add `"TREAD_READONLY": "1"` to `env`.

## Develop

```bash
uv sync
uv run pytest
```

## Safety

The local agent owns risk. Tread runs no server-side agent for these calls —
there is no automated margin management, invariant enforcement, or liveness
rescue behind them. See the `tread_operating_guide` prompt for the operating
contract.
