# Architecture

- [Data flow](#data-flow)
- [Subscribe-only MQTT](#subscribe-only-mqtt)
- [Sampling](#sampling)
- [InfluxDB schema](#influxdb-schema)
- [Shared read path](#shared-read-path)
- [Poller state and health](#poller-state-and-health)
- [Degradation and outages](#degradation-and-outages)
- [Code layout](#code-layout)

## Data flow

```mermaid
flowchart LR
    Cloud["Anker cloud<br/>MQTT + HTTPS API"] -->|"subscribe-only<br/>decoded readings"| Poller
    Poller["solix2nut<br/>normalise, sample,<br/>buffer"] -->|"line protocol<br/>v2 API"| Influx["InfluxDB 2"]
    Influx --> API["HTTP API"]
    Influx --> MCP["MCP server"]
    Poller -->|"opt-in"| NUT["NUT .dev file"]
    Poller -->|"opt-in"| Relay["Local MQTT relay"]
    Poller -->|"opt-in"| HA["HA Discovery"]
    Poller -->|"opt-in"| Webhooks["Webhooks"]
```

One process runs the poller + HTTP API (`solix2nut run`). The MCP
server is a separate stdio invocation (`solix2nut mcp`) that reads the
same InfluxDB through the same query functions.

## Subscribe-only MQTT

The poller uses `anker-solix-api` (pinned `v3.9.2`, git tag -- no PyPI
package exists) to log in with the owner account and enumerate
sites/devices (reads only). The adapter (`anker_client.py`) imports
`AnkerSolixApi` from `anker_solix_api.api` and the device factory from
`anker_solix_api.mqtt_factory`: the package top level exports neither
class, and a 0.1.0 build that imported from the top level silently
never subscribed (fixed in ADR 0017; see
[0017](decisions/0017-anker-adapter-v392-surface.md)). It starts the
MQTT session with no custom message callback, so the library's
default extraction decodes messages into the device cache; it
registers an update callback that reads `device.get_status()` on
each new-values update, and subscribes the session to the station's
`dt/<app>/<pn>/<sn>/#` topic. It never calls the publish /
status-request / command paths and never calls any `set_*` method.
The ONE publish it sends is the gated realtime trigger of
[ADR 0018](decisions/0018-gated-realtime-trigger.md), from a single
choke point, on a fixed interval while subscribed. Connecting and
subscribing alone sends no control command.

Without an active realtime trigger, the poller sees only the slower
unsolicited messages the device already emits (plus whatever the Anker app
itself triggers). That cadence -- silent for over an hour on the live
0.4.0 deployment -- is why ADR 0018 authorises re-sending the trigger
every `SOLIX_TRIGGER_INTERVAL_SECONDS` (default 240s, 0 disables).
Staleness handling for the NUT output is defined against the last *decoded*
reading for exactly this reason (see [nut.md](nut.md)).

Auth facts (verified from the library's own source at v3.9.2): plain
email/password + country code; password encrypted in transit; token
cached and reused, re-authenticated near expiry; no MFA field exists in
the login payload. The MQTT endpoint address comes from the cloud
`get_user_mqtt_info` call and is never hard-coded. See
[security.md](security.md) for the plaintext authcache warning.

## Sampling

Record on change, at most one row per minute (`POLLER_MIN_INTERVAL_SECONDS`,
default 60). Changes inside the interval coalesce: the latest reading is
kept pending and emitted when the interval elapses. A heartbeat
(`POLLER_HEARTBEAT_SECONDS`, default 900) emits the latest reading even
when nothing changed, so last-write age stays meaningful. Timestamps are
UTC in storage; display in Asia/Singapore (or the viewer's zone) at read
time — the stored values carry no zone conversion.

## InfluxDB schema

One measurement, `solix_reading`.

| Tag | Meaning |
|---|---|
| `device_sn` | Device serial, from env (never committed) |
| `station_model` | Station model, default `A1763` |

Fields (all decoded MQTT fields; canonical aliases first):

| Field | Meaning |
|---|---|
| `soc_percent` | State of charge, % (`battery_soc`) |
| `main_battery_soc_percent` | Main battery SOC, % |
| `ac_input_watts` | AC input power, W (`ac_input_power`) |
| `ac_output_watts` | AC output power, W (`ac_output_power`) |
| `dc_input_watts` / `dc_output_watts` | DC in/out, W (DC input total is solar + car combined, not split) |
| `charge_state` | String from `working_status`: `idle`, `discharging`, `charging`, `sleep`, `shutdown`, `ota_update`, `unknown` |
| `working_status` | Raw status code (0 idle / 1 discharge / 2 charge / 3 sleep / 4 shutdown / 5 OTA) |
| `temperature_c` | Single temperature sensor, °C |
| `battery_soh` | State of health |
| `remaining_time_hours` | Remaining time, hours (raw value x 0.1, per the field map) |
| `rssi_dbm` | Wi-Fi signal, dBm (`raw/2 - 100`) |
| `battery_soc`, `ac_input_power`, `ac_output_power`, … | Raw mapped fields under their MQTT-derived names |
| Settings, USB/DC ports, expansion battery, tariff/backup, clock/display, versions | Stored under MQTT-derived names when present; unknown scalar fields pass through under sanitised names |

Not present in the stream, and never invented: per-cell voltages,
cumulative kWh, separate solar vs car input, AC input voltage, a fourth
USB-C port. Expansion-battery fields follow the library's C2000 Gen 2
pattern and are unconfirmed on a real A1763.

Retention: dedicated bucket, default 45 days, created as a setup step.
The poller never mutates retention at runtime. Downsampling for long
ranges is done at read time (mean aggregation in the range query); there
are no InfluxDB tasks or continuous queries in v1.

A second measurement, `solix_event`, carries lifecycle events only:
tag `type=online|restart`, string fields `event`/`reason`/`version`,
boolean mode fields (`read_only`, `actions_enabled`). It is written
best-effort on startup and before a `POST /restart`, never blocks
either, and never carries secrets. See [settings-ui.md](settings-ui.md)
and ADR 0015 in [decisions/](decisions/README.md).

## Shared read path

`src/solix2nut/queries.py` is the ONE read path: `latest_reading()`,
`range_readings()`, and `service_status()`. The HTTP API and the MCP
server both call these functions and return the same shapes. No query
logic is duplicated.

## Poller state and health

Poller state (last MQTT message age, last write age, buffer/dropped
counts) is kept in memory and exposed by the health endpoint only. It is
deliberately NOT written as a second InfluxDB measurement: health rows
would create data even when the station is silent, and last-write age is
already derivable from the real measurement. A restart is visible as a
gap in last-write age, with a `solix_event` lifecycle row (and a relay
status message) explaining it — see the schema section above.

## Degradation and outages

- **InfluxDB unreachable:** emitted points go to a bounded in-memory
  buffer (default 1000). Past the bound, the oldest point is dropped,
  counted, and logged as a gap. The poller never crash-loops and never
  invents data. The buffer is in-memory only: a restart loses buffered
  points, visible as a gap.
- **Power outage, mini down:** if the Mac mini / InfluxDB is down, writes
  fail and buffer/drop as above. If the whitebox itself loses power, the
  poller stops too; nothing is written, and on restore it resumes from
  live readings with no backfill — the gap remains visible in last-write
  age. The station keeps powering its loads from its own battery
  regardless; this software never controls that.
- **Anker cloud unreachable / station offline:** no readings arrive, no
  rows are written, and the NUT writer marks data stale (see
  [nut.md](nut.md)). Webhook/HA/relay outputs simply go quiet; none of
  them stall polling.
- **No credentials:** the daemon starts, logs that it is waiting for
  credentials, and writes nothing — no fake data, no crash-loop.

## Code layout

```text
src/solix2nut/
  cli.py          entry points: run / api / mcp / action / service / verify-nut
  config.py       env-only configuration + validation
  credential_store.py  Fernet credential store + .env file maintenance
  settings_ui.py  one gated settings page (no JS, no external resources)
  lifecycle.py    online/restarting announcements (InfluxDB + relay status)
  anker_client.py subscribe-only cloud client (read-only by construction)
  field_map.py    A1763 MQTT field mapping + canonical aliases
  sampling.py     on-change + interval-cap sampling
  store.py        InfluxDB 2 HTTP client (line protocol + Flux, stdlib)
  queries.py      the one shared read path (API + MCP)
  api_server.py   read-only HTTP API (+ gated control endpoints)
  mcp_server.py   stdio MCP server (read-only, always)
  poller.py       normalise -> sample -> outputs -> store + buffering
  events.py       event detection from recorded readings
  webhooks.py     outbound HMAC-signed webhooks
  ha.py           Home Assistant MQTT Discovery
  relay.py        optional local MQTT telemetry relay
  nut.py          NUT dummy-ups .dev file writer + staleness
  verify_nut.py   sandbox dummy-ups/upsd verification
  actions.py      gated actions: single choke point, allowlist, audit
  service.py      hb-service-style daemon installer (systemd/launchd/Unraid)
tests/            unittest suite, all against fakes
```
