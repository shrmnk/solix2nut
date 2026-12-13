# MCP server

One MCP implementation, two transports, identical tools and shapes.
The server is read-only on both transports, in both modes. Tools return
the **same shapes** as the HTTP API from the one shared read path
(`queries.py`).

- [Transports](#transports)
- [Tools](#tools)
- [Status at a glance](#status-at-a-glance)
- [Auth](#auth)
- [Example session (stdio)](#example-session-stdio)
- [Tailnet exposure](#tailnet-exposure)

## Transports

### stdio (primary for local agents)

Stdio JSON-RPC 2.0 server (stdlib only), for agents that can spawn a
local process:

```bash
solix2nut mcp
```

It reads requests as one JSON object per line on stdin and writes one
JSON response per line on stdout. It needs the same InfluxDB env as the
poller (`INFLUXDB_URL`, `INFLUXDB_TOKEN`, `INFLUXDB_ORG`,
`INFLUXDB_BUCKET`, `ANKER_DEVICE_SN`).

### Streamable HTTP (for agents that cannot do stdio)

`POST /mcp` on the same HTTP API server, JSON-RPC 2.0 in the request
body, JSON-RPC response in the body (no SSE stream; one request, one
response). It uses the same handler, so the tool list and shapes are
identical to stdio — asserted in `tests/test_mcp_http.py`. `GET /mcp`
is rejected with 405 (POST only). The endpoint binds to the API bind
address, which defaults to **localhost-only** (`127.0.0.1`); see
[configuration.md](configuration.md) and
[tailscale-serve.md](tailscale-serve.md) for tailnet exposure. Token
auth is required on every request (401 without it), exactly like every
other API endpoint.

```bash
curl -s -X POST http://127.0.0.1:8080/mcp \
  -H "Authorization: <redacted>" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

## Tools

| Tool | Arguments | Returns |
|---|---|---|
| `get_latest_reading` | — | Same shape as `GET /api/v1/latest` |
| `query_readings` | `from`, `to` (ISO 8601), `window_seconds` (integer, optional) | Same shape as `GET /api/v1/readings` |
| `get_status` | — | Same shape as `GET /health` |

There are no other tools. In particular, there are **no action tools** —
the MCP server stays read-only in both modes, including when the actions
gate is on. This is asserted in tests in both modes.

## Status at a glance

`get_status` is the one call an agent needs to answer "is it working and
what is the station doing": latest reading plus its age, poller health
(last successful cloud message age, InfluxDB reachability), retention
configured vs bucket-actual (drift visible), and the mode states for
webhooks, Home Assistant, MQTT relay, NUT output, and the actions
mode flag (`disabled (read-only)` unless the gate is exactly `true`).

## Auth

- **stdio** does not itself enforce the API bearer token: stdio is a
  local, per-process channel spawned by the agent, not a network
  listener. Do not expose the MCP process over a network socket
  yourself; spawn it locally only.
- **Streamable HTTP** requires the bearer token on every request (401
  without it, or with a wrong token). The token is the same
  operator-managed `API_TOKEN` as the HTTP API, set via env, never
  logged or committed. An empty `API_TOKEN` denies every request.
- Never expose MCP over HTTP beyond localhost without the token, and
  never via a public funnel — see
  [tailscale-serve.md](tailscale-serve.md) for the tailnet-only path.

## Example session (stdio)

```json
{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
{"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
{"jsonrpc": "2.0", "id": 3, "method": "tools/call",
 "params": {"name": "get_latest_reading", "arguments": {}}}
```

The smoke test (`tests/test_mcp.py`) runs exactly this sequence against
the fake InfluxDB backend: initialize, list, and one call per tool.
`tests/test_mcp_http.py` covers the HTTP transport against the same
fake backend (401 without token, 405 for GET, identical tool lists and
shapes, localhost-bind default).

## Example tool result

`get_latest_reading` returns a text content block whose text is the JSON
of the API shape:

```json
{
  "content": [
    {"type": "text", "text": "{\"reading\": {\"timestamp\": \"2026-12-13T00:00:00Z\", \"soc_percent\": 62.0, \"ac_input_watts\": 0.0, \"ac_output_watts\": 150.0, \"charge_state\": \"discharging\"}}"}
  ]
}
```

## Tailnet exposure

For reaching MCP from another tailnet device (e.g. an agent on a
different machine), expose the localhost MCP endpoint with Tailscale
Serve — tailnet-only, token still required. Exact commands and the
smoke check are in [tailscale-serve.md](tailscale-serve.md). The
agent-side connector setup (on the agent's own side) is not part of
this repo.
