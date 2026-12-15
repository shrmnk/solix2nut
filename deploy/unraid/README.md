# Unraid deployment

Unraid is not systemd: there is no unit file here. The poller runs as a
Docker container with `restart: unless-stopped`. This directory is the
deployment record for the whitebox (Unraid 7.4.1); the canonical repo
lives elsewhere and is copied here for the build.

## Layout (on the whitebox)

```text
/mnt/user/appdata/solix2nut/
  .env        # template, chmod 600, filled in by the operator (never committed)
  src/        # optional local-build copy of the repo (Dockerfile + source)
  data/       # runtime data directory (chmod 700; secret storage)
  nut/        # optional: NUT .dev file location (only with NUT_ENABLED=true)
```

Durable files live under `/mnt/user/appdata/...`, never `/tmp`-only.
The primary distribution is the published GHCR image
(`ghcr.io/shrmnk/solix2nut:latest`); the `src/` copy is only needed
when building locally instead of pulling.

Durable files live under `/mnt/user/appdata/...`, never `/tmp`-only.

## First deploy (stub / no-credential mode)

The container starts cleanly with credentials absent: it logs that it
is waiting for credentials, stays up, and writes nothing (no fake
data). Live verification is blocked until the operator places
credentials in `.env` themselves.

```bash
# On the whitebox, as root:
mkdir -p /mnt/user/appdata/solix2nut/data
cp .env.example /mnt/user/appdata/solix2nut/.env
chmod 600 /mnt/user/appdata/solix2nut/.env
# Pull the published image (or build locally from the repo copy in
# .../src with: docker build -t ghcr.io/shrmnk/solix2nut:latest .../src):
docker pull ghcr.io/shrmnk/solix2nut:latest
docker run -d --name solix2nut --restart unless-stopped \
  --env-file /mnt/user/appdata/solix2nut/.env \
  -p 127.0.0.1:8080:8080 \
  -v /mnt/user/appdata/solix2nut/data:/app/data \
  ghcr.io/shrmnk/solix2nut:latest
docker logs -f solix2nut
```

## What the operator fills in

In `/mnt/user/appdata/solix2nut/.env` (the operator's
own values, never committed):

- Anker owner-account credentials + device serial (`ANKER_EMAIL`,
  `ANKER_PASSWORD`, `ANKER_COUNTRY`, `ANKER_DEVICE_SN`).
- InfluxDB settings (`INFLUXDB_URL`, `INFLUXDB_TOKEN`, `INFLUXDB_ORG`,
  `INFLUXDB_BUCKET`) — the bucket (45-day retention) + scoped token are
  created by the operator as a setup step; see `docs/configuration.md`
  in the repo. The token is operator-managed and never logged.
- `API_TOKEN` (long random value) for the read-only API.

Restart the container after editing `.env` — but note the
recreate-not-restart rule: `docker restart` does NOT re-read
`--env-file`, so hand-edited `.env` changes need stop/remove/recreate
(or re-applying the template). The one exception is credential keys
written by the settings UI: a restarted process re-reads the `.env`
file fresh for `DECRYPTION_KEY`/store path, so a settings-UI save +
`POST /restart` (or `docker restart`) picks the new credentials up.
See `docs/settings-ui.md` in the repo.

## Settings UI (opt-in, off by default)

The Unraid template ships `SETTINGS_UI` empty/off. To use the
settings page: set `SETTINGS_UI=true`, add a path mapping for the
`.env` file itself (host `/mnt/user/appdata/solix2nut/.env` →
container `/app/.env`, read/write) so saves can persist, and
recreate the container. The encrypted store lands in the existing
`data/` mount (`data/credentials.enc`). Keep the page
localhost/tailnet-only, turn it off from the page as soon as the
credentials are saved, and do not add the flag to the template
defaults — it stays empty/off there.

Permissions: the image runs as non-root uid 10001, so the
bind-mounted `.env` file and the `data/` directory must be writable
by uid 10001 (for example `chown 10001` on both, keeping `.env`
chmod 600 and `data/` chmod 700) — otherwise settings saves fail,
because the app cannot write the store or the `.env` file. The
poller itself needs no writes while waiting for credentials.

## NUT output (optional)

Only with `NUT_ENABLED=true` + `NUT_DEV_FILE` in `.env`, and the
`nut/` directory mounted so the driver can read the file:

```bash
docker run -d --name solix2nut --restart unless-stopped \
  --env-file /mnt/user/appdata/solix2nut/.env \
  -p 127.0.0.1:8080:8080 \
  -v /mnt/user/appdata/solix2nut/data:/app/data \
  -v /mnt/user/appdata/solix2nut/nut:/nut \
  ghcr.io/shrmnk/solix2nut:latest
```

With `NUT_DEV_FILE=/nut/anker.dev`. The `ups.conf` block must use
`mode = dummy-loop` (see `docs/nut.md`). Enabling NUT shutdown is a
separate, destructive-config step needing explicit go-ahead — it is not
done here.

## Update / stop / remove

```bash
# Update: pull the new image, recreate (or re-copy the repo into
# .../src, rebuild with the same tag, recreate):
docker stop solix2nut && docker rm solix2nut
docker pull ghcr.io/shrmnk/solix2nut:latest
docker run -d --name solix2nut --restart unless-stopped \
  --env-file /mnt/user/appdata/solix2nut/.env \
  -p 127.0.0.1:8080:8080 \
  -v /mnt/user/appdata/solix2nut/data:/app/data \
  ghcr.io/shrmnk/solix2nut:latest

# Stop / remove (InfluxDB data untouched):
docker stop solix2nut && docker rm solix2nut
```

The `docker-compose.yml` at the repo root is the portable reference
definition for the same image/env/health endpoint; on Unraid, this
Docker-tab mechanism is the native path. A Community Applications
template for the published image lives in the separate
`shrmnk/docker-templates` repo (`solix2nut.xml`): install from the
Community Applications plugin, fill in `.env` values as template
variables (credentials empty by default), and point the NUT volume at
the appdata `nut/` directory only when NUT output is wanted. The
template references the published GHCR image only — if the image
publish ever fails, the template must not be updated to point at it.
