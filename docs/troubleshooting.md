# Troubleshooting

## How to check it is recording

```bash
curl -H "Authorization: Bearer $API_TOKEN" http://127.0.0.1:8080/health
curl -H "Authorization: Bearer $API_TOKEN" http://127.0.0.1:8080/api/v1/latest
```

`/health` shows `last_mqtt_message_age_seconds` and
`last_successful_write_age_seconds`. A growing write age with a fresh
MQTT age means InfluxDB writes are failing (check `buffered_points` /
`dropped_points` and the logs). A growing MQTT age means the cloud
stream is silent — check credentials, the device serial, and whether
the station is on Wi-Fi in the Anker app. Note the stream is quiet
by design at INFO level: a working stream logs only the first reading
and first write per process start. If both ages keep growing past one
trigger interval, check the logs for "Realtime trigger failed" lines
and that `SOLIX_TRIGGER_INTERVAL_SECONDS` is not `0`.

## Common failures

| Symptom | Likely cause | Check |
|---|---|---|
| Daemon logs "Waiting for credentials" forever | `ANKER_EMAIL` / `ANKER_PASSWORD` / `ANKER_DEVICE_SN` not all set | `.env` contents (never paste secrets into chat/logs); restart after editing `.env` (env-file changes need a restart) |
| "Device not found in device list" | Wrong serial, or a shared/member account | Use the owner account; verify the serial in the Anker app |
| Log repeats "Anker setup failed" about every 60s | Cloud/MQTT unreachable, or auth rejected | Check the network path to the Anker cloud; verify the owner-account credentials; a 401/403 means re-authentication failed — re-enter credentials, do not shorten the backoff |
| Stream silent after credentials entered, no errors | The device only sends unsolicited messages without a trigger, or the trigger is disabled | The gated trigger (ADR 0018) re-sends every `SOLIX_TRIGGER_INTERVAL_SECONDS` (default 240s); `0` disables it. Check the startup log for "Realtime trigger enabled" and the logs for "First MQTT reading received"; check station Wi-Fi in the Anker app; `/health` MQTT age grows until the next message |
| "Could not create the MQTT device object" | Serial/model not in the library factory map, or installed library drift | Confirm serial + model A1763; check the installed library is exactly v3.9.2; see ADR 0017 |
| API returns 401 on every endpoint | `API_TOKEN` unset or wrong header | Header must be `Authorization: Bearer <token>`; an empty token denies everything |
| `/health` shows retention drift | Bucket RP differs from `INFLUXDB_RETENTION_DAYS` | Reconcile the bucket RP (setup step) and the env value; the poller never changes it |
| Writes failing, buffer growing | InfluxDB down / wrong URL / token scope | `INFLUXDB_URL` reachable from the poller host; token scoped to the bucket |
| NUT file never appears | `NUT_ENABLED` unset/false, or `NUT_DEV_FILE` empty | Both must be set; the daemon refuses to guess a path |
| `upsc` shows stale/old values | File not updating, or `mode` is not `dummy-loop` | Check the file mtime + freshness var; confirm `mode = dummy-loop` in the `ups.conf` block |
| Webhooks never fire | No URLs, or event filtered out | `WEBHOOK_URLS` set? `WEBHOOK_EVENTS` subset includes the event? Receiving endpoint reachable? |
| HA sensors missing | Broker URL unset, or HA MQTT integration not pointed at the same broker | `HA_MQTT_BROKER_URL`; discovery is retained, state needs a fresh reading |
| Actions rejected with "DISABLED" | Gate not exactly `true` | Startup log must read `actions ENABLED — ...=true`; see [actions.md](actions.md) |
| `install` refuses on Linux | Not run as root | Run with `sudo`; it writes nothing without root |
| `install` refuses on Unraid | Expected: Unraid is not systemd | Use the Docker path in [deploy/unraid/README.md](../deploy/unraid/README.md) |

## Stopping / removing

```bash
solix2nut stop
solix2nut uninstall   # service installs; data untouched
docker compose down      # Compose deploys; InfluxDB data untouched
docker stop solix2nut && docker rm solix2nut   # Unraid Docker path
```

Removing the container/service never deletes the InfluxDB bucket or the
`.env` file. Delete those explicitly if wanted.

## Getting help from logs

```bash
solix2nut logs -n 200
docker compose logs -f solix2nut
docker logs -f solix2nut   # Unraid container
```

Logs never contain secrets. If a log line ever appears to contain one,
treat it as a bug and report it; do not forward the log.
