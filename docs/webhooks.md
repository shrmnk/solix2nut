# Webhooks (opt-in, OFF by default)

Outbound-only POSTs to user-configured URLs on station events. Zero URLs
configured = webhooks fully off. Webhooks never issue commands to the
station and never trigger shutdown; they are notifications only.

## Events

Events fire only on state transitions observed in the recorded
(emitted/sampled) readings — never by polling the device.

| Event | Fires when |
|---|---|
| `discharging_started` | Charge state enters `discharging` (in addition to `charging_state_changed`) |
| `ac_input_lost` | AC input watts go from > 0 to 0 |
| `ac_input_restored` | AC input watts go from 0 to > 0 |
| `charging_state_changed` | Charge state changes at all |
| `soc_low` | SOC crosses `WEBHOOK_SOC_LOW_THRESHOLD` (default 20) downward; a first reading already below the threshold does not fire |

Configure the subset with `WEBHOOK_EVENTS` (comma-separated); empty
means all events.

## Payload

JSON, one object per event:

```json
{
  "event": "soc_low",
  "timestamp": "2026-12-13T00:00:00Z",
  "device_model": "A1763",
  "reading": {
    "soc_percent": 19.0,
    "ac_input_watts": 0.0,
    "ac_output_watts": 150.0,
    "charge_state": "discharging",
    "working_status": 1
  }
}
```

## Signing

When `WEBHOOK_SECRET` is set, the body is signed HMAC-SHA256 and sent as:

```http
X-Anker-Poller-Signature: sha256=<hex>
```

Verify on the receiving end by recomputing the HMAC over the raw request
body with the shared secret and comparing in constant time. With no
secret configured, the header is omitted — a secret is strongly
recommended. Never put secrets in webhook URLs; signing uses the env
secret only, and secrets are never logged.

## Delivery

Fire-and-forget per event, on a daemon thread: a slow or failing
endpoint never stalls polling or InfluxDB writes. Bounded retries
(`WEBHOOK_MAX_RETRIES`, default 2, plus the first attempt) with backoff
(`WEBHOOK_RETRY_BACKOFF_SECONDS` x attempt number) and a per-attempt
timeout (`WEBHOOK_TIMEOUT_SECONDS`, default 5 s). Failures are logged by
class/status only — no URL, payload, or secret appears in a log line.
