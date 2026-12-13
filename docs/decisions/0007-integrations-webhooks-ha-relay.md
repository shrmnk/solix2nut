# 0007 — Integrations: webhooks + HA Discovery + optional MQTT relay

- **Date:** 2026-12-13
- **Status:** Accepted

## Context

Operators want to be notified of station events, see the station in
Home Assistant, and feed local tooling — without the poller becoming a
control path and without each integration blocking or crashing the
core recording loop.

## Decision

Three outbound-only, opt-in integrations, all OFF by default, all
non-blocking, all sharing the one subscribe-only cloud subscription:

- **Webhooks:** outbound POSTs on station events (discharging started,
  AC input lost/restored, charging-state changes, SOC low-threshold
  crossing), HMAC-SHA256 signed, bounded retries, fire-and-forget.
  Events derive from recorded readings only.
- **Home Assistant MQTT Discovery:** retained discovery messages + state
  to a local broker (env-configured, nothing hardcoded), discovery
  only, no custom HA integration in v1.
- **Optional MQTT relay:** forwards decoded telemetry JSON to a local
  broker under its own topic prefix (telemetry + retained latest +
  opt-in raw cache payloads). Telemetry/status only; never control
  topics; never subscribes; topic-prefix isolation + loop prevention
  documented. Kept separate from HA Discovery topics/payloads.

## Alternatives considered

- A custom Home Assistant integration (rejected for v1: discovery
  covers auto-discovery without new integration code to maintain).
- A bidirectional MQTT bridge (rejected: would create a remote-control
  path and a loop risk; the relay is publish-only by design).
- Synchronous webhook delivery in the polling loop (rejected: a slow
  endpoint must never stall polling or writes).

## Consequences

- Zero configuration = all three fully off; the core poller is
  unaffected by any of them.
- Each integration fails by class-only logging and bounded queues;
  none can crash-loop the poller.
- The relay and HA outputs keep separate topics/payloads and are
  documented as distinct.
