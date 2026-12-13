# 0008 — Daemon install: hb-service-style installer + Compose v2 sample

- **Date:** 2026-12-13
- **Status:** Accepted

## Context

A daemon that needs a manual unit-file exercise will be installed
wrong. The target experience is one command: service running, logs one
command away — the way Homebridge's `hb-service` works. Hosts differ
(systemd Linux, launchd macOS, Unraid Docker), and the installer must
not pretend otherwise.

## Decision

- A CLI installer (`install` / `uninstall` / `start` / `stop` /
  `restart` / `status` / `logs`, plus `update`) in the same Python
  codebase: systemd units on Linux, launchd plists on macOS, detected
  per host, restart-on-failure, start-on-boot, logs wired to a location
  `logs` reads. Privilege failures refuse loudly and write nothing.
  Dry-run mode renders the exact definition per platform from fixtures
  without touching the service manager.
- Unraid is detected and refused with the Docker steps (Unraid is not
  systemd; never install a systemd unit there). The Unraid path is a
  Docker container with a restart policy.
- A sample Docker Compose v2 file (`docker-compose.yml`, `docker
  compose` syntax) at the repo root: pinned build/image, restart
  `unless-stopped`, `env_file`, token-aware healthcheck, logging and
  resource limits, no InfluxDB service (it runs on the Mac mini),
  commented opt-in blocks for NUT/relay modes. It is the portable
  reference definition; Unraid deploys via the Docker tab/template
  mechanism, kept consistent with it (same image, env names, health
  endpoint). `docker compose config` must pass cleanly in build checks.

## Alternatives considered

- Hand-written unit/plist docs only (rejected: error-prone, drift).
- A Rust service-manager crate approach (not applicable: the
  implementation language is Python per ADR 0001; the installer is a
  small script + templates with the same commands and behaviour).
- Compose as the Unraid-native path (rejected: Compose does not run
  natively under Unraid's UI; claiming otherwise would be false).

## Consequences

- `uninstall` removes the service definition and stops the service,
  leaving data untouched, and says so.
- `update` pulls + restarts cleanly, refusing on a dirty tree; on
  Unraid it refuses with rebuild instructions.
