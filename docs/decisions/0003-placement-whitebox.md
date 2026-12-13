# 0003 — Placement: poller on the whitebox

- **Date:** 2026-12-13
- **Status:** Accepted

## Context

The poller must run continuously, survive brief outages, and — as the
eventual shutdown actor via NUT — be on the machine whose power state
matters, with no extra network hop between the data file and the NUT
driver that reads it.

## Decision

The poller runs on the whitebox (Unraid host) as a Docker container.
It is the UPS-kept machine in this deployment, it hosts the NUT driver
that reads the `.dev` file, and placing the writer and the driver on
the same host removes a network hop from the shutdown path.

## Alternatives considered

- **Mac mini placement** (rejected for the shutdown job): the mini's
  UPS status is unknown and placing the poller there adds failure
  modes (a second host, a second power domain, a network dependency)
  between the station data and the shutdown decision. The mini remains
  the InfluxDB host; the poller reaches it over the network for writes
  only, with buffering on failure.

## Consequences

- Deployment artefacts target Unraid Docker (appdata path, restart
  policy); the Compose file is the portable reference for other hosts.
- The whitebox deployment is a consumer of the repo, not the repo home;
  the canonical repo lives elsewhere and is copied/deployed to the
  whitebox.
- If the whitebox loses power, the poller stops with it; gaps are
  visible in last-write age and there is no backfill.
