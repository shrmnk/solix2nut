# Tailscale Serve: tailnet-only MCP exposure

This page documents how to expose the localhost MCP-over-HTTP endpoint
(`POST /mcp`, token-authenticated) to other devices on the same
Tailscale tailnet — and only the tailnet. Serve is **not** enabled by
this build, and nothing here configures the host: the operator runs
these commands at deploy time. The Serve URL and the API token are
operator-managed; no real hostname or token value appears anywhere in
this repo (placeholders only below).

> **Never use Tailscale Funnel for this endpoint.** Funnel publishes to
> the public internet. Serve is tailnet-only by design; that is the
> correct exposure for a token-authenticated read API. If an endpoint
> must be reachable from outside the tailnet, that is a separate
> decision with its own review — not this setup.

## Prerequisites

- solix2nut running on the host (Docker container or service install)
  with the API listening on localhost, e.g. `127.0.0.1:8080`, and
  `API_TOKEN` set. In Docker, publish the port on the host loopback
  only (`127.0.0.1:8080:8080`) so the API is not exposed on the LAN
  interface; Serve forwards to the loopback listener.
- Tailscale installed and connected on the host. Commands below were
  checked against the `tailscale serve --help` output on the deployment
  host (Tailscale **1.106.4**, flags `--https`, `--set-path`, `--bg`
  confirmed present). Serve itself was **not** enabled by the build —
  enabling it changes host config and is the operator's deploy-time
  step; the commands are documented here so the operator can run them
  and verify with `tailscale serve status`.

## Serve command

Serve the MCP path at a tailnet HTTPS port. Pick a port not already
served on the host (check `tailscale serve status` first — the host may
already serve other ports for other apps; do not reuse one).

```bash
# On the host where solix2nut runs. <port> is a free HTTPS port, e.g. 7443.
# The path mount maps https://<tailnet-hostname>:<port>/mcp to the local
# /mcp endpoint. Confirm the mapping with `tailscale serve status`
# after running this; if the printed mapping differs, use the printed
# one (Serve flag semantics vary by version — the status output is
# authoritative for the host's Tailscale version).
tailscale serve --bg --https <port> --set-path /mcp http://127.0.0.1:8080/mcp
```

Verify:

```bash
tailscale serve status
```

The status output lists the tailnet URL and what it proxies to. The
endpoint URL pattern is:

```text
https://<tailnet-hostname>:<port>/mcp
```

Replace `<tailnet-hostname>` with the host's tailnet hostname and
`<port>` with the port chosen above. Nothing about this URL is
committed; the operator (and the agent-side connector setup, which
lives outside this repo) holds the real values.

To remove the exposure later:

```bash
tailscale serve reset
```

Note: `reset` clears all Serve config on the node, including other
apps' serves. If other serves share the node, remove only this
mapping with `tailscale serve clear` scoped as documented in
`tailscale serve --help` for the installed version, or edit via
`tailscale serve get-config` / `set-config` instead of a blanket
reset.

## Smoke check (from another tailnet device)

401 without a token — no data leaks unauthenticated:

```bash
curl -s -o /dev/null -w "%{http_code}\n" -X POST \
  https://<tailnet-hostname>:<port>/mcp \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
# expect: 401
```

Tool list with the token — same tools as stdio:

```bash
curl -s -X POST https://<tailnet-hostname>:<port>/mcp \
  -H "Authorization: <redacted>" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
# expect: JSON-RPC result with get_latest_reading, query_readings, get_status
```

And the status tool at a glance:

```bash
curl -s -X POST https://<tailnet-hostname>:<port>/mcp \
  -H "Authorization: <redacted>" \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_status","arguments":{}}}'
```

These checks were verified in stub mode against the localhost endpoint
(the same handler serves both); the Serve hop itself is verified by the
operator at deploy time with the commands above, since enabling Serve
is a host-config change this build does not make.

## Security notes

- Token auth is enforced by solix2nut itself on every `/mcp` request,
  independent of Serve. Serve adds tailnet-only reachability; it does
  not replace the token.
- Serve terminates TLS with a tailnet certificate; traffic between the
  tailnet client and the host is encrypted by Tailscale. The
  loopback hop (Serve → `127.0.0.1:8080`) stays on the host.
- Do not publish the Serve URL or the token in docs, chat logs, or
  screenshots. Rotate `API_TOKEN` if it is ever exposed.
