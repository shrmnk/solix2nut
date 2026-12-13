# 0012 — Container as primary distribution + Unraid Community Applications template

- **Date:** 2026-12-13
- **Status:** Accepted

## Context

The poller must run unattended on the whitebox (Unraid), and be usable
unchanged by another C1000 owner. A bare Python install on every host
is fragile (interpreter version, git dependency install, service
wiring); a container pins the whole runtime. On Unraid, the native
install path is the Docker tab / Community Applications (CA) template
mechanism, not Compose and not systemd.

## Decision

- Ship a production `Dockerfile` (multi-stage, slim Python base, pinned
  `anker-solix-api` v3.9.2, non-root user, `HEALTHCHECK` against the
  token-authenticated `/health` endpoint, no secrets baked in) and
  publish the image to GHCR as `ghcr.io/shrmnk/solix2nut:latest` plus a
  version tag (`0.1.0`) matching the release/commit pushed.
- `docker-compose.yml` stays the portable reference definition: it
  builds locally and tags the build with the published image name, so
  the compose path and the Unraid path run the same image, env names,
  and health endpoint.
- Ship one Unraid CA template (`solix2nut.xml`) in the separate public
  `shrmnk/docker-templates` repo (never inside this tree), following
  that repo's XML conventions, referencing the published GHCR image
  only. The template carries empty credential defaults and the
  read-only actions default; the NUT `.dev` volume is an opt-in mapping.
- The GHCR publish happens only after the code-push gates pass (tests
  green, secret scan clean). If the image publish fails, the template
  update holds too — a template pointing at a nonexistent image helps
  nobody.

## Alternatives considered

- **Bare install only (service installer):** kept as an option for
  macOS/Linux hosts (see ADR 0008), but not the primary Unraid path —
  Unraid has no systemd and its Python environment is not a stable
  target.
- **Compose as the Unraid path:** rejected — Compose does not run
  natively under Unraid's UI; the compose file is a reference
  definition, documented as such.
- **Another registry:** rejected — GHCR is where the repo's owner
  publishes; no workaround registry is used if GHCR auth fails (the
  failure is reported instead).

## Consequences

- The image build needs `git` at build time only (the library has no
  PyPI package); the runtime stage has no git and runs as a non-root
  user. The library's auth-token cache uses its tmpdir fallback inside
  the non-root container and is ephemeral — the poller re-authenticates
  on restart; the cache is never committed or logged.
- The container binds `0.0.0.0` inside the container only (explicit,
  container-scoped); bare installs still default to localhost-only.
  Deployments publish the port on the host loopback unless the
  operator explicitly chooses otherwise.
- The template's image reference must be re-checked whenever the image
  tag changes; the template repo is a separate push with its own
  fast-forward discipline.
