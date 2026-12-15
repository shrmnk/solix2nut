# Configuration

- [Environment variables](#environment-variables)
- [InfluxDB bucket and token](#influxdb-bucket-and-token)
- [The `.env` file](#the-env-file)

All configuration is through environment variables. There is no config
file format, no CLI-stored credentials, and no default that contains a
real value. `.env.example` ships with empty values only; copy it to `.env`
and fill it in yourself.

## Environment variables

"Required" means required for that surface to do anything; the daemon
still starts without them (see the behaviour column). Example values are
shapes with placeholders only — never real values.

| Variable | Required? | Default | Example shape | Notes |
|---|---|---|---|---|
| `ANKER_EMAIL` | For polling | (empty) | `owner@example.invalid` | Anker owner-account email. Shared/member accounts get no device data. |
| `ANKER_PASSWORD` | For polling | (empty) | `<account password>` | Never logged. |
| `ANKER_COUNTRY` | For polling | (empty) | `SG` | Country code of the Anker account; selects the cloud region endpoint. |
| `ANKER_DEVICE_SN` | For polling | (empty) | `<device serial>` | Serial of the station, from the Anker app / device label. Never commit it. |
| `ANKER_DEVICE_MODEL` | No | `A1763` | `A1763` | Station model tag stored with readings. |
| `INFLUXDB_URL` | For writes | (empty) | `http://<influxdb-host>:8086` | InfluxDB 2 base URL, no trailing slash. Reached over the network from the poller host. |
| `INFLUXDB_TOKEN` | For writes | (empty) | `<influxdb token>` | Token with read/write access to the one bucket only. Never logged/committed. |
| `INFLUXDB_ORG` | For writes | (empty) | `<organisation name>` | InfluxDB organisation. |
| `INFLUXDB_BUCKET` | For writes | (empty) | `<bucket name>` | Bucket created with the retention below. |
| `INFLUXDB_RETENTION_DAYS` | No | `45` | `45` | Configured retention, reported by `/health` next to the bucket-actual value. Changing it requires changing the bucket RP too (setup step). |
| `POLLER_MIN_INTERVAL_SECONDS` | No | `60` | `60` | Sampling cap: at most one row per this interval; changes inside it coalesce. |
| `POLLER_HEARTBEAT_SECONDS` | No | `900` | `900` | Emit the latest reading even unchanged after this long without a write. |
| `POLLER_BUFFER_MAX_POINTS` | No | `1000` | `1000` | Bounded write buffer when InfluxDB is unreachable; oldest dropped past the bound, drops counted/logged. |
| `SOLIX_TRIGGER_INTERVAL_SECONDS` | No | `240` | `240` | Gated realtime-trigger cadence (ADR 0018): re-send the library's realtime trigger every N seconds while subscribed, so the station keeps publishing. `0` disables (subscribe-only silence). The trigger timeout sent is the interval clamped to 30–600s. |
| `API_HOST` | No | `127.0.0.1` | `127.0.0.1` | Bind address for the HTTP API (localhost-only by default). The Docker image sets `0.0.0.0` explicitly, scoped to the container; never set `0.0.0.0` on a bare host install without an explicit decision. |
| `API_PORT` | No | `8080` | `8080` | HTTP API port. |
| `API_TOKEN` | For API use | (empty) | `<long random token>` | Bearer token required on EVERY API endpoint. Empty = every request denied (401). Pick a long random value; it is not the InfluxDB token. |
| `WEBHOOK_URLS` | No | (empty) | `https://<hook-host>/hook,https://<other>/hook` | Comma-separated. Empty = webhooks fully off. No secrets in URLs. |
| `WEBHOOK_EVENTS` | No | (all events) | `soc_low,ac_input_lost` | Comma-separated subset of `discharging_started`, `ac_input_lost`, `ac_input_restored`, `charging_state_changed`, `soc_low`. Empty = all events. |
| `WEBHOOK_SECRET` | No (strongly recommended) | (empty) | `<signing secret>` | HMAC-SHA256 signing secret. Empty = no signature header is sent. |
| `WEBHOOK_SOC_LOW_THRESHOLD` | No | `20` | `20` | SOC percent; `soc_low` fires on a downward crossing only. |
| `WEBHOOK_TIMEOUT_SECONDS` | No | `5` | `5` | Per-attempt delivery timeout. |
| `WEBHOOK_MAX_RETRIES` | No | `2` | `2` | Retries after the first attempt. |
| `WEBHOOK_RETRY_BACKOFF_SECONDS` | No | `1` | `1` | Base backoff, multiplied by attempt number. |
| `HA_MQTT_BROKER_URL` | No | (empty) | `mqtt://<broker-host>:1883` | Empty = HA output fully off. No credentials in the URL. |
| `HA_MQTT_USERNAME` | No | (empty) | `<broker username>` | Broker credentials, if the broker needs them. |
| `HA_MQTT_PASSWORD` | No | (empty) | `<broker password>` | Never logged. |
| `HA_MQTT_DISCOVERY_PREFIX` | No | `homeassistant` | `homeassistant` | HA discovery prefix. |
| `HA_MQTT_NODE_ID` | No | `anker_solix_c1000` | `anker_solix_c1000` | Node id used in discovery/state topics. |
| `RELAY_MQTT_BROKER_URL` | No | (empty) | `mqtt://<broker-host>:1883` | Empty = relay fully off. |
| `RELAY_MQTT_USERNAME` | No | (empty) | `<broker username>` | |
| `RELAY_MQTT_PASSWORD` | No | (empty) | `<broker password>` | Never logged. |
| `RELAY_TOPIC_PREFIX` | No | `anker` | `anker` | Topic prefix for relay topics. |
| `RELAY_NODE_ID` | No | `anker_solix_c1000` | `anker_solix_c1000` | Node id used in relay topics. |
| `RELAY_RAW_ENABLED` | No | `false` | `false` | Forward decoded-cache (wire field names) payloads too. Default off. |
| `RELAY_QOS` | No | `1` | `1` | MQTT QoS for relay publishes (0-2). |
| `RELAY_QUEUE_MAX` | No | `100` | `100` | Bounded relay queue; oldest dropped on overflow. |
| `NUT_ENABLED` | No | `false` | `false` | Opt-in NUT `.dev` file writer. `true` enables it (requires `NUT_DEV_FILE`). |
| `NUT_DEV_FILE` | With NUT on | (empty) | `/<path>/anker.dev` | Absolute path of the dummy-ups definition file. Required when `NUT_ENABLED=true`; the daemon refuses to guess. |
| `NUT_STALE_AFTER_SECONDS` | No | `600` | `600` | Silence (no decoded reading) after which the `.dev` file is rewritten in place with the stale representation (`ups.status: OFF` + stale flag). Default exceeds the ~300 s slow unsolicited cadence. The file is never removed (removal kills the dummy-ups driver — see [nut.md](nut.md)). |
| `NUT_LB_THRESHOLD` | No | `20` | `20` | SOC percent below which `LB` is added to `ups.status` (strictly below; exactly at the threshold is not LB). Also written as `battery.charge.low`. |
| `DIRECT_SHUTDOWN_ENABLED` | No | `false` | `false` | Future gated shutdown path. Must never be `true` together with `NUT_ENABLED` (config validation refuses). No shutdown code exists in v1 either way. |
| `ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING` | No | (empty) | (empty) | Gated actions. Enabled ONLY when exactly `true` (case-sensitive). Anything else = read-only. See [actions.md](actions.md). |
| `ACTIONS_AUDIT_LOG` | No | (empty) | `/<path>/actions-audit.log` | Optional JSON-lines audit file for actions. Entries are also logged. |
| `SETTINGS_UI` | No | `false` | `true` | Settings page gate. Enabled ONLY when exactly `true` (case-sensitive); re-read from the `.env` file on every request. See [settings-ui.md](settings-ui.md). |
| `DECRYPTION_KEY` | No (generated) | (empty) | `<fernet key>` | Fernet key for the encrypted credential store. Generated by the settings UI on first save; never hand-fill, never display, never log. Rotating it orphans the store. |
| `CREDENTIALS_STORE_FILE` | No | `data/credentials.enc` | `<path>/credentials.enc` | Encrypted credential store file (atomic writes, chmod 600). |
| `SETTINGS_ENV_FILE` | No | (empty = `.env`) | `<path>/.env` | The `.env` file the settings UI writes and the startup re-read uses. |

## InfluxDB bucket and token

Bucket + token creation is a **setup step the operator performs**. It was
not verified live by the builder (no token was available, and none was
invented). The poller never creates buckets or changes retention at
runtime; `/health` reports configured vs bucket-actual retention so drift
is visible.

Using the InfluxDB CLI (v2), with placeholders only:

```bash
influx bucket create --name <bucket> --org <org> --retention 45d
influx auth create --org <org> --description "solix2nut bucket token" \
  --read-bucket <bucket-id> --write-bucket <bucket-id>
```

Use the returned token as `INFLUXDB_TOKEN`. Keep the token scoped to the
one bucket (read + write on that bucket only). Equivalent via the HTTP API:

```bash
curl -X POST "http://<influxdb-host>:8086/api/v2/buckets" \
  -H "Authorization: Token <operator-token>" \
  -H "Content-Type: application/json" \
  -d '{"org": "<org>", "name": "<bucket>",
       "retentionRules": [{"type": "expire", "everySeconds": 3888000}]}'
```

`3888000` seconds is 45 days. To change retention later: update
`INFLUXDB_RETENTION_DAYS` **and** the bucket retention policy (setup
step), never via the API/MCP — there are no retention-write endpoints.

## The `.env` file

- Copy `.env.example` to `.env` and fill it in yourself. The template
  ships empty; a filled `.env` is gitignored and must never be committed.
- On the whitebox deployment, the template lives at the documented
  appdata path with mode `600` (see [deploy/unraid/README.md](../deploy/unraid/README.md)).
- The daemon loads `.env` from the working directory (or `--env-file`) if
  present; existing environment variables win over `.env` values.
  Exception: at startup the daemon re-reads the `.env` FILE fresh for
  `DECRYPTION_KEY`, `CREDENTIALS_STORE_FILE`, and `SETTINGS_ENV_FILE`
  (Docker restarts do not re-read `--env-file`). Other `.env` edits
  still need a container recreate. See [settings-ui.md](settings-ui.md).
- Credentials entered via the settings UI are stored encrypted in
  `CREDENTIALS_STORE_FILE`, keyed by `DECRYPTION_KEY` in `.env`.
  Plaintext credential vars still load with a warning, and a
  settings-UI save migrates + blanks them. See
  [settings-ui.md](settings-ui.md) for precedence, backup, and the
  same-box trade-off.
- The library caches the Anker login response (including the auth token)
  as plaintext JSON in its authcache location. Treat that directory as a
  secret store: chmod-restricted, on a private volume, never committed
  or logged. See [security.md](security.md).
