# solix2nut

The NUT bridge for Anker — with API and MCP support.

Anker SOLIX power stations speak cloud MQTT. Servers speak NUT. Nothing
connects them — this bridge does. It subscribes read-only to an Anker
SOLIX C1000 Gen 2 station's cloud MQTT stream, records readings in
InfluxDB 2, and serves them through a read-only HTTP API and an MCP
server. Optionally, it also maintains a NUT `dummy-ups` definition file so
`upsd`/`upsmon` can see the station as a UPS.

> **Status, honestly stated.** The poller, API, MCP server, webhooks, Home
> Assistant discovery, MQTT relay, NUT file writer, daemon installer, and
> Compose definition are built and tested against fake backends
> (stub-verified). Live verification against a real Anker account and a
> real InfluxDB bucket is **owed** — it needs credentials placed by the
> operator (see [Setup](#setup)). Nothing in this repo has ever talked to
> the real Anker cloud. No shutdown is performed by this software in any
> mode; see [What it does NOT do](#what-it-does-not-do).

## Contents

- [Architecture](#architecture)
- [Quickstart](#quickstart)
- [Setup](#setup)
- [Install as a service](#install-as-a-service)
- [Configuration summary](#configuration-summary)
- [Settings UI (opt-in)](#settings-ui-opt-in)
- [Surfaces](#surfaces)
- [What it does NOT do](#what-it-does-not-do)
- [Docs](#docs)

## Architecture

```mermaid
flowchart LR
    Cloud["Anker cloud MQTT<br/>(subscribe-only)"] --> Poller["solix2nut<br/>subscribe + sample<br/>on-change, max 1/min"]
    Poller --> Influx["InfluxDB 2<br/>bucket, 45-day retention"]
    Influx --> API["HTTP API<br/>read-only, token auth"]
    Influx --> MCP["MCP server<br/>stdio + Streamable HTTP,<br/>read-only"]
    Poller --> NUT["NUT dummy-ups .dev file<br/>(opt-in)"]
    Poller --> Relay["Local MQTT broker<br/>telemetry relay (opt-in)"]
    Poller --> HA["Home Assistant<br/>MQTT Discovery (opt-in)"]
    Poller --> Webhooks["Webhooks<br/>HMAC-signed (opt-in)"]
    NUT --> Upsd["upsd / upsmon<br/>(operator-configured)"]
```

Full detail: [docs/architecture.md](docs/architecture.md).

## Quickstart

```bash
git clone https://github.com/shrmnk/solix2nut.git
cd solix2nut
cp .env.example .env
# Fill in .env yourself (chmod 600 .env). See docs/configuration.md.
python3 -m venv .venv && . .venv/bin/activate
pip install .
solix2nut run
```

With no credentials in `.env`, the daemon starts, logs that it is waiting
for credentials, and writes nothing. With credentials + InfluxDB
configured, it subscribes and records. Check recording with:

```bash
curl -H "Authorization: Bearer $API_TOKEN" \
  http://127.0.0.1:8080/api/v1/latest
```

Docker Compose (reference definition; InfluxDB is not a compose service).
The published image is `ghcr.io/shrmnk/solix2nut:latest` (also tagged
`0.1.0`); `docker compose up` builds locally and tags it the same name:

```bash
docker compose up -d
docker compose down
```

Or run the published image directly:

```bash
docker run -d --name solix2nut --restart unless-stopped \
  --env-file .env -p 127.0.0.1:8080:8080 \
  -v "$PWD/data:/app/data" ghcr.io/shrmnk/solix2nut:latest
```

See [docs/docker-compose.md](docs/docker-compose.md). On Unraid, deploy
via the Docker tab / Community Applications template instead — see
[deploy/unraid/README.md](deploy/unraid/README.md).

## Setup

1. Create the InfluxDB bucket with a 45-day retention policy and a token
   with read/write access to that bucket only. Exact commands are in
   [docs/configuration.md](docs/configuration.md#influxdb-bucket-and-token).
   This step is performed by the operator; the poller never creates buckets
   or changes retention at runtime.
2. Copy `.env.example` to `.env` (`chmod 600`) and fill in the Anker
   owner-account credentials, the device serial, and the InfluxDB settings.
   Use the **owner** account: shared/member accounts receive no device
   data. See [docs/security.md](docs/security.md) for secret handling,
   including the library's plaintext auth-token cache. Alternatively,
   enter the credentials through the opt-in settings UI (next section)
   — it stores them encrypted; see [docs/settings-ui.md](docs/settings-ui.md).
3. Start the daemon (`solix2nut run`, a service install, or Compose).
4. Verify with the API `/health` endpoint: it reports poller status, last
   MQTT/write ages, InfluxDB reachability, and configured vs bucket-actual
   retention, so retention drift is visible.

## Install as a service

One command, modelled on Homebridge's `hb-service`:

```bash
solix2nut install
solix2nut status
solix2nut logs
solix2nut uninstall
```

systemd on Linux, launchd on macOS. Unraid is detected and refused with
the Docker steps instead (Unraid is not systemd). Full detail, including
`update` and dry-run rendering: [docs/daemon-install.md](docs/daemon-install.md).

## Configuration summary

Everything is configured through environment variables (see `.env.example`;
all values empty). The complete table — every variable, required/optional,
default, and example shape — lives in
[docs/configuration.md](docs/configuration.md). Headlines:

| Area | Key variables | Default |
|---|---|---|
| Anker account | `ANKER_EMAIL`, `ANKER_PASSWORD`, `ANKER_COUNTRY`, `ANKER_DEVICE_SN` | (unset = waiting mode) |
| InfluxDB | `INFLUXDB_URL`, `INFLUXDB_TOKEN`, `INFLUXDB_ORG`, `INFLUXDB_BUCKET` | (unset = no writes) |
| Retention | `INFLUXDB_RETENTION_DAYS` | `45` |
| Sampling | `POLLER_MIN_INTERVAL_SECONDS`, `POLLER_HEARTBEAT_SECONDS` | `60`, `900` |
| API | `API_HOST`, `API_PORT`, `API_TOKEN` | `127.0.0.1`, `8080`, (unset = all requests denied) |
| Actions gate | `ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING` | (unset = read-only) |
| Settings UI | `SETTINGS_UI` | `false` (off; exact `true` only) |
| Encrypted store | `DECRYPTION_KEY`, `CREDENTIALS_STORE_FILE` | (key generated on first settings save) |

## Settings UI (opt-in)

One dead-simple page (`GET /settings`, token auth) for entering the
Anker + InfluxDB credentials in a browser instead of editing `.env`.
It is off by default — enable with `SETTINGS_UI=true` in `.env` and
restart — stores credentials encrypted at rest, and should be turned
off again as soon as the credentials are saved (the page warns you
and offers the off-switch once all three Anker fields are set).
Full detail, including the key-in-`.env` trade-off and the restart
flow: [docs/settings-ui.md](docs/settings-ui.md). Keep it localhost
or tailnet-only; never expose it publicly.

## Surfaces

- **Poller** → InfluxDB 2 (line protocol, UTC timestamps). Schema and
  sampling rule: [docs/architecture.md](docs/architecture.md).
- **HTTP API** (read-only + gated control endpoints):
  [docs/http-api.md](docs/http-api.md).
- **MCP server** (stdio + Streamable HTTP, read-only, same shapes as the
  API; tailnet exposure via Tailscale Serve documented separately):
  [docs/mcp.md](docs/mcp.md), [docs/tailscale-serve.md](docs/tailscale-serve.md).
- **NUT dummy-ups output** (opt-in): [docs/nut.md](docs/nut.md).
- **MQTT relay** (opt-in, telemetry-only): [docs/mqtt-relay.md](docs/mqtt-relay.md).
- **Webhooks** (opt-in, HMAC-signed): [docs/webhooks.md](docs/webhooks.md).
- **Home Assistant MQTT Discovery** (opt-in): [docs/home-assistant.md](docs/home-assistant.md).
- **Gated actions** (opt-in, default read-only): [docs/actions.md](docs/actions.md).
- **Settings UI** (opt-in, off by default; one page, encrypted
  credential store, turn off after saving): [docs/settings-ui.md](docs/settings-ui.md).

## What it does NOT do

- **No control commands in the default mode.** The poller subscribes and
  records only. It never sends control commands to the station, and it
  never uses the library's status-request publish. ONE exception,
  authorised in [ADR 0018](docs/decisions/0018-gated-realtime-trigger.md):
  the poller re-sends the library's realtime-trigger publish on a fixed
  interval (default 240s, `SOLIX_TRIGGER_INTERVAL_SECONDS=0` disables)
  because the station otherwise publishes almost nothing unless the
  Anker app is open. The trigger changes no setting; it only asks the
  station to keep publishing realtime data. Actions exist only behind
  the explicit gate in [docs/actions.md](docs/actions.md),
  and the MCP server never exposes them.
- **No shutdown.** There is no shutdown/powerdown logic in this build.
  When NUT output mode is on, NUT/`upsmon` owns shutdown; the daemon's
  direct-shutdown path stays disabled, and config validation refuses to
  arm both. Enabling NUT shutdown on Unraid is a separate,
  destructive-config step needing explicit go-ahead at deploy time.
- **No frontend, except one gated page.** No web UI, dashboard, or chart page. The API root is a
  plain-text response. The exceptions are the one marketing page under `site/` (collateral,
  not an app UI) and the single opt-in settings page (`SETTINGS_UI=true`,
  token auth, localhost/tailnet-only) for entering credentials.
- **No invented data.** Only fields the MQTT stream decodes are recorded.
  AC input voltage, per-cell voltages, cumulative kWh, and separate solar
  vs car input are not in the stream and are never fabricated.
- **Load attribution.** Station AC output watts are everything plugged
  into the station — the sum of all connected loads — never one device
  alone. Energy/cost figures derived from it must be labelled measured
  vs estimated.

## Docs

| Page | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Data flow, schema, sampling, degradation |
| [docs/configuration.md](docs/configuration.md) | Complete env-var table, bucket/token setup |
| [docs/http-api.md](docs/http-api.md) | Endpoints, auth, example responses |
| [docs/mcp.md](docs/mcp.md) | MCP tools, stdio + Streamable HTTP, auth |
| [docs/tailscale-serve.md](docs/tailscale-serve.md) | Tailnet-only MCP exposure via Tailscale Serve |
| [docs/nut.md](docs/nut.md) | dummy-ups mapping, staleness, upsd setup steps |
| [docs/mqtt-relay.md](docs/mqtt-relay.md) | Relay topics, payloads, loop prevention |
| [docs/webhooks.md](docs/webhooks.md) | Events, signing, retries |
| [docs/home-assistant.md](docs/home-assistant.md) | Discovery payloads, HA prerequisite |
| [docs/actions.md](docs/actions.md) | Gate semantics, allowlist, audit log |
| [docs/settings-ui.md](docs/settings-ui.md) | Settings page, encrypted store, restart flow |
| [docs/daemon-install.md](docs/daemon-install.md) | install/uninstall/start/stop/logs/update |
| [docs/docker-compose.md](docs/docker-compose.md) | Compose deploy, Unraid note |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Common failures, how to check recording |
| [docs/security.md](docs/security.md) | Secret handling, threat notes |
| [docs/contributing.md](docs/contributing.md) | Running tests, code layout |
| [docs/decisions/README.md](docs/decisions/README.md) | Architecture Decision Records |

## License

MIT — see [LICENSE](LICENSE).
