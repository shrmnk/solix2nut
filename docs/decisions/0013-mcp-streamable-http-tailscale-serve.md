# 0013 — MCP over Streamable HTTP + tailnet-only exposure via Tailscale Serve

- **Date:** 2026-12-13
- **Status:** Accepted

## Context

The MCP server's stdio transport serves agents that can spawn a local
process, but the operator's own agent runs on a different machine and
needs to read station stats over the tailnet. A second, divergent MCP
implementation would drift from stdio; an unauthenticated network MCP
endpoint would be a read hole into the station's data.

## Decision

- Implement MCP over Streamable HTTP as a second transport over the
  ONE existing handler (`POST /mcp` on the API server): same tools, same
  shapes, no SSE stream (one request, one JSON-RPC response). `GET /mcp`
  is rejected (405, POST only).
- The HTTP transport binds to the API bind address, which defaults to
  localhost-only (`127.0.0.1`); `0.0.0.0` requires an explicit `API_HOST`
  decision (the Docker image sets it, scoped to the container).
- Token auth is required on every MCP-over-HTTP request (same bearer
  token mechanism as the API; 401 without it). stdio keeps no token
  enforcement (local per-process channel).
- MCP stays read-only on both transports in both modes: no action tools
  exist anywhere in the MCP surface.
- `get_status` is the at-a-glance tool: latest reading + age, poller
  health, retention configured vs actual, and the relay/webhook/NUT/
  actions mode states.
- Tailnet exposure is documented as Tailscale Serve (tailnet-only),
  with the exact `tailscale serve` commands verified against the CLI on
  the deployment host (Tailscale 1.106.4; `--https`/`--set-path`/`--bg`
  flags confirmed). Serve is an operator deploy-time step, never
  enabled by the build. Funnel (public internet) is explicitly warned
  against for this endpoint. The Serve URL and token are
  operator-managed; placeholders only in docs. The agent-side connector
  setup is outside this repo.

## Alternatives considered

- **stdio only + SSH port-forwarding:** rejected as the primary remote
  path — fragile for an agent that needs a stable URL; Serve is the
  host's existing tailnet mechanism.
- **A separate MCP HTTP server process:** rejected — two servers over
  the same store would duplicate the read path; one handler, two
  transports, keeps the shapes identical by construction.
- **Unauthenticated MCP over HTTP on localhost + Serve:** rejected —
  Serve does not replace the token; defence in depth keeps the token
  check in the app.

## Consequences

- Tests assert 401-without-token on `/mcp`, the 405 for GET, identical
  tool lists/shapes across transports, and the localhost-bind default.
- Docs carry the Serve commands + smoke checks (401 without token, tool
  list with token) and the Funnel warning. The Serve hop itself is
  verified by the operator at deploy time, since enabling Serve changes
  host config.
- The `API_HOST` default change (from `0.0.0.0` to `127.0.0.1`) is a
  behaviour change for bare installs: an operator who relied on LAN
  reachability must set `API_HOST` explicitly. The Docker image is
  unaffected (it sets `0.0.0.0` explicitly).
