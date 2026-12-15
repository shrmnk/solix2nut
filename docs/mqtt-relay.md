# MQTT relay (opt-in, OFF by default)

An optional relay that forwards decoded telemetry/state readings to a
local MQTT broker. It shares the poller's ONE subscribe-only cloud
subscription — it never opens a second Anker session and never introduces
any realtime-trigger/status-request publish. Its input is the same
decoded readings the poller records.

This is distinct from [Home Assistant MQTT Discovery](home-assistant.md):
discovery publishes HA discovery/state payloads under the HA discovery
prefix; the relay forwards decoded telemetry JSON under its own prefix.
The two outputs keep separate topics and payloads and are never merged.

- [Topics](#topics)
- [Payloads](#payloads)
- [Loop prevention and read-only direction](#loop-prevention-and-read-only-direction)
- [Delivery guarantees](#delivery-guarantees)
- [Broker setup](#broker-setup)

## Topics

Topic prefix and node id come from env (`RELAY_TOPIC_PREFIX`, default
`anker`; `RELAY_NODE_ID`, default `anker_solix_c1000`). No broker is
hardcoded.

```text
anker/anker_solix_c1000/telemetry   one message per emitted reading (not retained)
anker/anker_solix_c1000/latest      same payload (retained — only this topic retains)
anker/anker_solix_c1000/raw         decoded-cache payload, only when RELAY_RAW_ENABLED=true (not retained)
anker/anker_solix_c1000/status      lifecycle payloads: online on startup, restarting before a restart (not retained)
```

Retained-message choice: only the `latest` topic retains, so a new
subscriber sees the latest reading without a retained history on the
per-reading stream.

## Payloads

Telemetry/latest payload — the same mapped fields the poller records,
plus timestamp and model:

```json
{
  "soc_percent": 62.0,
  "ac_input_watts": 0.0,
  "ac_output_watts": 150.0,
  "charge_state": "discharging",
  "working_status": 1,
  "device_model": "A1763",
  "timestamp": "2026-12-13T00:00:00Z"
}
```

Raw payload (only when `RELAY_RAW_ENABLED=true`, default off) is the
decoded cache dict as received, before field mapping — Anker's wire
field names, documented as such:

```json
{"battery_soc": 62, "ac_input_power": 0, "ac_output_power": 150}
```

Status payload (lifecycle events — see [settings-ui.md](settings-ui.md)
and ADR 0015). Published on startup (`online`) and before a
`POST /restart` (`restarting`), best-effort, never blocking. No
secrets, only mode/presence flags:

```json
{
  "event": "restarting",
  "timestamp": "2026-12-14T04:20:00Z",
  "version": "0.1.0",
  "read_only": true,
  "actions_enabled": false,
  "reason": "credentials saved"
}
```

The `online` payload is the same shape without `reason`. Status
messages are never re-queued on failure and never retained, so a
subscriber sees them only while connected — the matching
`solix_event` rows in InfluxDB are the durable record.

## Loop prevention and read-only direction

- The relay **only publishes**. It never subscribes to anything — not to
  its own output topics, not to any command/control topic.
- It **never** forwards, subscribes to, or publishes anything on
  command/control topics. Telemetry/status only, read direction only.
  The relay must not become a remote-control path: there is no code path
  that publishes to a control topic, in either mode.
- The local broker **must not bridge** the relay topic prefix back into
  any cloud topic. The cloud topics belong to Anker's cloud; the relay
  prefix is local-only. A bridge from the local prefix back toward the
  cloud would create a loop and a control path — do not configure one.
- Topic-prefix isolation: all relay publishes stay under the configured
  prefix; nothing is published outside it.

## Delivery guarantees

- QoS 1 (at-least-once) by default (`RELAY_QOS`); duplicates are
  possible on reconnect and subscribers must tolerate them.
- Worker thread + bounded queue (`RELAY_QUEUE_MAX`, default 100):
  on overflow the oldest queued message is dropped (counted), so memory
  never grows without bound.
- Reconnect with capped exponential backoff on broker loss.
- Broker outages never stall polling or InfluxDB writes: relay failures
  are logged by class only, and publishing never blocks the poller.
- No broker configured = relay fully off (zero publishes).

## Broker setup

Point `RELAY_MQTT_BROKER_URL` at a local broker (for example a Mosquitto
instance on the LAN). Credentials, if the broker needs them, go in
`RELAY_MQTT_USERNAME` / `RELAY_MQTT_PASSWORD` — never in the URL.
Nothing about any particular broker (host, port, credentials) is
hardcoded in this repo. Subscribers (dashboards, automations, loggers)
subscribe to the topics above read-only; they must not publish control
messages expecting the relay to forward them — it will not.
