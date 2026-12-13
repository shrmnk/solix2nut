# Docker Compose deploy

`docker-compose.yml` at the repo root is the portable reference
definition (Compose v2, `docker compose` syntax). It runs the poller +
its API/MCP surfaces in one service, from the published image
(`ghcr.io/shrmnk/solix2nut:latest`, also tagged `0.1.0`; `build: .`
tags a local build with the same name).

## What the file contains

- `restart: unless-stopped`.
- `env_file: .env` — all secrets come from `.env`; the committed
  `.env.example` carries empty values only. No real credentials, tokens,
  serials, or hostnames appear in the compose file or the example.
- Healthcheck hitting the API health endpoint (`/health`), reading
  `API_TOKEN` from the container env (the endpoint requires the token;
  with no token configured the check reports unhealthy by design).
- Logging limits (`json-file`, `max-size: 10m`, `max-file: 3`) and
  resource limits appropriate to a lightweight daemon (0.5 CPU / 512 MB
  limit, 0.1 CPU / 64 MB reservation).
- A volume for runtime data (`./data:/app/data`, chmod 700 in the
  image). The library's auth cache uses its tmpdir fallback in the
  non-root container and is ephemeral; treat the directory as secret
  storage anyway (gitignored).
- Commented optional blocks for the opt-in modes: the NUT `.dev` file
  volume mount (uncomment + set `NUT_*` in `.env`), and notes for the
  MQTT relay / HA targets, which are env-only and need no extra service.
- **InfluxDB is NOT a compose service.** It already runs on the Mac mini
  (Homebrew) and is reached over the network via `INFLUXDB_URL` /
  `INFLUXDB_TOKEN` in `.env` only.

## Commands

```bash
cp .env.example .env   # fill it in yourself; chmod 600 .env
docker compose up -d
docker compose ps
docker compose logs -f solix2nut
docker compose down    # stops/removes the container; InfluxDB data untouched
```

## Validation

`docker compose config` passes cleanly against the example env. It was
run in this build on the Unraid host with the standalone Compose v2
binary (v5.8.1, downloaded to `/tmp` for the check; the host has no
Compose plugin): exit code 0, service `solix2nut` resolved with the
published image name, `restart: unless-stopped`, `env_file`, healthcheck,
logging/resource limits, and no InfluxDB service. The resolved
environment confirms `API_HOST` is absent from `.env` (the image's
explicit `0.0.0.0` applies inside the container). Re-run the check after
any compose-file change:

```bash
cp .env.example .env
docker compose config
```

The compose file and the Unraid deployment stay consistent: same image
tag, same env names, same health endpoint (see below).

## Unraid note

Unraid users deploy via the Docker tab / template mechanism — the
compose file is the reference definition, not the Unraid-native path.
Do not claim Compose runs natively under Unraid's UI. The container
actually deployed on Unraid (stub/no-credential mode) uses the same
image, same env names, and same health endpoint as this file; see
[deploy/unraid/README.md](../deploy/unraid/README.md) for the Unraid
steps. Keep the two consistent when either changes.
