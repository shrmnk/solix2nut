# 0017. Anker adapter reworked against the verified anker-solix-api v3.9.2 surface

| Field | Value |
|---|---|
| Date | 2026-12-14 |
| Status | Accepted |
| Supersedes | Adapter wiring described in [0001](0001-language-python-anker-solix-api.md) (the language/library decision in 0001 stands) |

## Context

The 0.1.0 build shipped an Anker adapter (`anker_client.py`) that could
never subscribe. It imported `AnkerSolixApi` from the package top level
(which exports nothing in v3.9.2), imported `SolixMqttDeviceFactory`
from `anker_solix_api.mqtt_device` (it lives in `mqtt_factory`), then
called `device.subscribe()` and assigned a `message_callback` attribute
— neither exists on the device object in v3.9.2. A fallback import
swallowed the failure, the adapter logged "waiting" forever, and no
test exercised the adapter against the real library surface: all prior
verification used fakes that mirrored the wrong shape. Entering real
credentials would therefore have ended at "waiting" with no watts
flowing. The deploy-time check of the installed package confirmed every
part of this.

## Decision

Rework the adapter (and the CLI live-action path, which shared the
broken imports) against the surface verified by reading the installed
v3.9.2 package:

- `AnkerSolixApi` from `anker_solix_api.api`; factory from
  `anker_solix_api.mqtt_factory`. Exactly one import path each, no
  fallbacks — a fallback is what masked the breakage.
- `api.devices` is a dict of plain dicts; `is_passive` /
  `mqtt_supported` are dict keys. Passive or MQTT-unsupported devices
  fail setup loudly instead of waiting silently.
- `api.startMqttSession()` with NO custom message callback, so the
  library's default extraction (`mqtt_received`) decodes messages into
  the device cache. Passing a custom callback would replace that
  extraction.
- `api.mqtt_update_callback(func)` with `func(sn)` as the per-message
  hook; the handler reads `device.get_status()` and forwards the dict.
  The per-device cache callback is not a per-message hook and is not
  used for readings.
- `session.subscribe(session.get_topic_prefix(deviceDict=info) + "#")`
  on the session object; the error-code return is checked. No
  `status_request` / realtime trigger: unsolicited messages only, as
  before, with the same honest cadence caveat.
- Setup failures raise `AnkerAdapterError` so the poller run loop backs
  off 60s instead of hammering login/subscribe. `stopMqttSession()` runs
  on every exit path so stale cache data is cleared.
- Tests: fakes in `tests/test_anker_client.py` now mimic the real
  surface (same module paths, signatures, and callback shape), and
  `tests/test_library_surface.py` smoke-checks the real installed
  package (imports, signatures, A1763 in the PPS model list, device
  method presence/absence) with no network and no credentials. The
  smoke test skips where the library is not installed.

## Consequences

- Live data still needs Sherman's credentials and a real stream; this
  change proves the wiring only up to the cloud boundary. The remaining
  live proof is unchanged: real credentials in, watts rows out.
- If upstream moves a class or method in a future pin, the smoke test
  fails first, before any live run.
- The `set_*` action path (ADR 0011) is untouched apart from the shared
  import fix in the CLI; the gated-actions behaviour is unchanged.
- The old fakes that mirrored the wrong surface are gone: any future
  fake must match the verified surface documented in the adapter
  docstring, or the smoke test and the adapter tests will disagree
  loudly.
