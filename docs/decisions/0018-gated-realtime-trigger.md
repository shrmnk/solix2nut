# 0018 — Gated realtime trigger (partial exception to subscribe-only)

- **Status:** Accepted
- **Date:** 2026-12-14
- **Supersedes (partially):** [0005](0005-read-only-v1.md) (subscribe-only
  cadence), [0017](0017-anker-adapter-v392-surface.md) (unsolicited
  messages only)

## Context

The 0.4.0 deployment (head `71606ee`) subscribed successfully to the
C1000 Gen 2 cloud MQTT stream and then logged nothing for over an hour:
no errors, no readings. A read-only code investigation established two
facts:

1. The poller logs nothing at INFO on a successful reading or write,
   so log silence cannot distinguish a working stream from an idle one.
   The `/health` counters (`readings_received`, `readings_written`,
   message/write ages) are the discriminator.
2. The silence was real, not just quiet logging. The library
   maintainer's documentation states that most messages "are not
   published regularly, but only while the real time trigger is active
   for the device", that "[t]he realtime trigger is only active while
   you have open the app, with a timeout of typically 5 minutes", and
   that a device may publish "rarely or not at all" without one. The
   adapter deliberately never sent a trigger, so nothing ever asked
   the station to publish.

The verified v3.9.2 surface offers exactly one trigger-shaped publish
for the A1763: `AnkerSolixMqttSession.realtime_trigger(deviceDict,
timeout=300, wait_for_publish=0)`. The A1763 message map offers
`realtime_trigger` and no `status_request`, so no status request is
needed or used. The command range for the trigger timeout is 30–600s
(`CMD_REALTIME_TRIGGER`; default 60s in the command map,
`TRIGGER_TIMEOUT_DEF` 300s).

## Decision

One narrowly-scoped, explicitly-gated exception to the subscribe-only
design:

- While subscribed, the adapter re-sends the library's
  `realtime_trigger` publish every `SOLIX_TRIGGER_INTERVAL_SECONDS`
  (default **240s**, under the ~5-minute trigger timeout; `0`
  disables it and restores subscribe-only silence). The timeout sent
  with each trigger is the interval clamped to 30–600s.
- The trigger is sent ONLY from `_send_trigger` in
  `src/solix2nut/anker_client.py` — a single choke point, enforced by
  the no-control source-scan test (exactly one `realtime_trigger(`
  call site, inside `_send_trigger`; `status_request(`, `publish(`,
  `run_command(`, `message_poller(`, and `.set_*` remain forbidden
  everywhere). It changes no device setting and carries no control
  payload beyond "publish realtime data".
- A failed trigger is logged and retried after the normal interval;
  it never kills the stream or tight-loops. Triggers are skipped
  while the MQTT session reports disconnected.
- Every trigger attempt is audit-logged at DEBUG; the first
  successful trigger per process start logs at INFO. The poller also
  logs its first received reading and first successful InfluxDB write
  once per process start, so a working stream is provable from logs
  without per-reading spam.
- This exception does NOT touch the gated-actions design (ADR 0011):
  the trigger is poller-internal, never user-invoked, never exposed
  via the API or MCP, and the actions allowlist still excludes it.

## Authorisation

Sherman authorised the fix in two explicit steps on 14 Dec 2026 (SGT):

- 17:52 — "Go ahead to fix the solix reading to ensure energy
  readings start flowing", after the options (accept trigger-less
  silence / authorise a periodic trigger / REST polling) were put to
  him.
- 17:55 — "Go ahead despite the flag, build the trigger", after the
  first build attempt stopped at an execution-risk check on a fresh
  clone with nothing built. The re-dispatched build verified the
  flagged clone (remote, HEAD, clean tree, hooks) and reused it, and
  verified the trigger method against the actually-installed pinned
  v3.9.2 library before writing code.

## Consequences

- The station should now publish realtime data continuously without
  the Anker app open, so readings and InfluxDB rows should flow at
  the configured sampling cadence.
- Trade-off, stated honestly: the poller now sends a small periodic
  publish to the device command topic, mimicking app-open behaviour.
  Anker-side rate limiting for repeated triggers is unknown; the
  failure-backoff behaviour above bounds the exposure, and the
  disable switch (`0`) restores the previous silence immediately on
  recreate.
- If readings still do not flow with triggers firing, the next
  hypothesis is the trigger payload/device handling, not the
  subscription — check `/health` counters first; do not re-enter
  credentials or recreate blindly.

## Alternatives considered

- **Accept trigger-less silence** (data only while the Anker app is
  open): rejected by the operator — the dashboard feed needs
  continuous data.
- **REST-API polling path**: unverified whether the library's
  site/device API returns live values without MQTT; not pursued.
- **`status_request` instead of `realtime_trigger`**: the A1763 map
  has no status-request command; the realtime trigger is the
  documented mechanism for this model.
