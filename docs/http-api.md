# HTTP API

- [Authentication](#authentication)
- [Endpoints](#endpoints)
- [Example responses](#example-responses)
- [Control endpoints (gated, dangerous)](#control-endpoints-gated-dangerous)
- [Settings UI endpoints (gated)](#settings-ui-endpoints-gated)
- [`POST /restart`](#post-restart)

Read-only REST, stdlib only. Token auth on **every** endpoint, including
`/` and `/health`. The only write surfaces are the gated control
endpoints, the settings UI endpoints, and `POST /restart`, each
documented below. The root response is plain text; the settings page
is the only HTML in the app (see [settings-ui.md](settings-ui.md)).

Base URL: `http://<api-host>:<api-port>` (defaults `127.0.0.1:8080`).
The Docker image binds `0.0.0.0` inside the container (explicit,
container-scoped); bare installs default to localhost-only.

## Authentication

Every request must carry:

```http
Authorization: Bearer <API_TOKEN>
```

`API_TOKEN` is operator-managed, set via env, and never logged. Missing or
wrong token → `401 {"error": "unauthorized"}`. An empty `API_TOKEN` denies
every request.

## Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Plain-text liveness: `solix2nut ok` |
| `GET` | `/health` | Service status (see below) |
| `GET` | `/api/v1/latest` | Latest recorded reading |
| `GET` | `/api/v1/readings` | Time-range query |
| `POST` | `/mcp` | MCP over Streamable HTTP: JSON-RPC 2.0, same tools/shapes as stdio; token required; `GET /mcp` → 405 (see [mcp.md](mcp.md)) |
| `POST` | `/api/v1/actions/<action>` | Gated control endpoint — see below |
| `GET` | `/settings` | Settings UI page (HTML; gated by `SETTINGS_UI=true`) |
| `GET` | `/settings/status` | Presence-only settings status (JSON) |
| `POST` | `/settings` | Save credentials (encrypted store; gated) |
| `POST` | `/settings/disable` | Turn the settings UI off (confirm required) |
| `POST` | `/restart` | Restart the process (confirm required; gated by `SETTINGS_UI=true`) |

### `GET /api/v1/readings` parameters

| Parameter | Meaning | Default |
|---|---|---|
| `from` | ISO 8601 start (UTC, `Z` accepted) | 24 hours ago |
| `to` | ISO 8601 end | now |
| `window` | Aggregation window: seconds (`300`), or `5m`, `1h`, `2d` | (none: raw points) |

With `window` set, points are mean-aggregated server-side (Flux
`aggregateWindow`) and only numeric fields are returned. `to` must be
after `from`; otherwise `400`. An empty range returns `count: 0` and an
empty `points` array with `200` — never an error.

## Example responses

Examples below were produced against the fake InfluxDB backend in the
test suite (fixture reading: SOC 62%, AC in 0 W, AC out 150 W,
discharging). Shapes are the same shapes the MCP tools return.

### `GET /api/v1/latest`

```json
{
  "reading": {
    "timestamp": "2026-12-13T00:00:00Z",
    "soc_percent": 62.0,
    "ac_input_watts": 0.0,
    "ac_output_watts": 150.0,
    "charge_state": "discharging",
    "working_status": 1,
    "fields": {
      "soc_percent": 62.0,
      "ac_input_watts": 0.0,
      "ac_output_watts": 150.0,
      "charge_state": "discharging",
      "working_status": 1,
      "device_sn": "TESTSN0000",
      "station_model": "A1763"
    }
  }
}
```

`reading` is `null` when no reading has been recorded yet.

### `GET /api/v1/readings?from=...&to=...&window=5m`

```json
{
  "from": "2026-12-13T00:00:00Z",
  "to": "2026-12-13T02:00:00Z",
  "aggregate_window_seconds": 300,
  "count": 2,
  "points": [
    {
      "timestamp": "2026-12-13T00:00:00Z",
      "soc_percent": 60.0,
      "ac_input_watts": null,
      "ac_output_watts": 100.0,
      "charge_state": "unknown",
      "working_status": null,
      "fields": {"soc_percent": 60.0, "ac_output_watts": 100.0}
    }
  ]
}
```

(Second point omitted for brevity; `count` reflects all points.)

### `GET /health`

```json
{
  "service": "solix2nut",
  "poller_up": true,
  "credentials_configured": false,
  "influxdb_configured": true,
  "influxdb_reachable": true,
  "device_model": "A1763",
  "last_mqtt_message_age_seconds": null,
  "last_successful_write_age_seconds": null,
  "mqtt_connected": false,
  "buffered_points": 0,
  "dropped_points": 0,
  "write_failures": 0,
  "readings_received": 0,
  "readings_written": 0,
  "retention": {
    "configured_days": 45,
    "bucket_actual_days": 45.0,
    "bucket_infinite": false,
    "drift": false
  },
  "webhooks_enabled": false,
  "ha_mqtt_enabled": false,
  "relay_enabled": false,
  "nut_enabled": false,
  "nut_stale": false,
  "nut_last_write_age_seconds": null
}
```

`retention.bucket_actual_days` is `null` when it cannot be determined
(no token scope, unreachable bucket API); `drift` is then `null` too
unless the bucket is infinite, in which case `drift` is `true`. Ages are
`null` until the first message/write. Health state is derivable from
last-write age; no separate health measurement is written to InfluxDB
(see [architecture.md](architecture.md)).

## Control endpoints (gated, dangerous)

> **Dangerous.** `POST /api/v1/actions/<action>` sends a real command to
> the station. It works ONLY when the actions gate is on
> (`ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING=true`, exactly) AND the request
> is token-authenticated. With the gate off, every attempt is rejected
> (`403`) and audited. See [actions.md](actions.md) for the gate, the
> allowlist, and the audit log. The MCP server has no equivalent — it
> stays read-only in both modes.

Request body:

```json
{
  "params": {"watts": 800},
  "confirm": true
}
```

`confirm` is required for destructive actions (anything that cuts output
power). Responses: `200` with the executor result; `400` for invalid
params or missing confirmation; `403` when the gate is off; `503` when
the gate is on but no live action backend is configured in the process.

## Settings UI endpoints (gated)

Available only when `SETTINGS_UI=true` (exactly) in the `.env` file,
re-read on every request. With the gate off, authenticated requests
get `404`; unauthenticated requests get `401` first, as everywhere.
Full behaviour: [settings-ui.md](settings-ui.md). The settings routes
are never exposed via MCP.

- `GET /settings` → the single HTML settings page. Stored values are
  never rendered; fields show Set / Not set only.
- `GET /settings/status` → presence booleans per field, the
  `settings_ui_enabled` flag, `decryption_key_set`, `store_present`,
  `store_unreadable`, `plaintext_credentials_present`, and the
  restart-required hint. No values, ever.
- `POST /settings` → JSON body (or form-encoded) with any subset of
  the credential fields; blank fields keep their stored values.
  Saves the encrypted store, blanks plaintext credential fields in
  `.env`, ensures `DECRYPTION_KEY` exists. Response: `{"saved": true,
  "restart_required": true, "restart_hint": "...",
  "restart_endpoint": "/restart", "fields": {...presence...}}`.
  Form posts return the settings page with the restart notice and
  restart form instead.
- `POST /settings/disable` → body `{"confirm": true}` (or the page's
  confirmation checkbox). Writes `SETTINGS_UI=false` into `.env`;
  the next settings request `404`s. Credentials/store untouched.

## `POST /restart`

Restarts the solix2nut process. Gated by `SETTINGS_UI=true` — the
management surface, **not** the station-actions gate — and never
exposed via MCP. Request body:

```json
{
  "confirm": true,
  "reason": "credentials saved"
}
```

`confirm` (boolean `true`, or `"true"`/`"on"`/`"1"` form-encoded) is
required; missing confirmation → `400`. `reason` is optional, trimmed,
capped at 200 characters, control characters rejected (`400`).

Behaviour, in order: (1) best-effort `restarting` lifecycle event to
InfluxDB (`solix_event` measurement, `type=restart`) and to the MQTT
relay status topic — failures logged by class, never blocking;
(2) response `200 {"restarting": true, "reason": "<reason>"}`;
(3) the process exits so the supervisor / Docker restart policy /
systemd / launchd brings it back. A foreground run without a
supervisor just exits. A restarted process re-reads the `.env` file
fresh for `DECRYPTION_KEY`/store path and reads the encrypted store
fresh, so settings-UI saves take effect; hand-edited changes to
other `.env` variables still need a container recreate (see
[settings-ui.md](settings-ui.md)). With the gate off → `404`;
without a token → `401`.
