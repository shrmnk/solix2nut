# 0006 — Shutdown ownership: NUT dummy-ups output; upsmon owns shutdown

- **Date:** 2026-12-13
- **Status:** Accepted

## Context

A power station that backs a server needs a shutdown story that the
operating system already understands. NUT (`upsd`/`upsmon`) is that
story on Unraid, and Unraid's bundled NUT (2.8.5, verified on the host)
ships `dummy-ups`, which can present file-backed data as a UPS. The
alternative — the daemon shutting the host down directly — would
duplicate `upsmon`, split the shutdown logic across two owners, and
risk double or conflicting shutdown decisions.

## Decision

- The daemon maintains a NUT `dummy-ups` definition file (`.dev`) from
  the live stream, in `dummy-loop` mode, with verified field mapping
  and file-removal staleness (see `docs/nut.md`).
- When NUT output mode is on, NUT/`upsmon` owns shutdown. The daemon's
  direct-shutdown path stays disabled, and config validation refuses
  NUT mode + direct shutdown together — the two must never both be
  armed. This rule is recorded in code (`validate_config`) and in docs.
- The build does NOT reconfigure `upsd`/`upsmon` and does NOT enable
  NUT shutdown. Enabling shutdown is a separate, destructive-config
  step needing explicit go-ahead at deploy time, after staleness is
  proven on the real host.

## Alternatives considered

- Daemon-owned direct shutdown (rejected as the owner: duplicates
  `upsmon`, splits ownership; kept only as a future gated module that
  remains mutually exclusive with NUT mode).
- No NUT output at all (rejected: loses the standard shutdown path
  the host already provides).

## Consequences

- `ups.conf` must use `mode = dummy-loop` for the writer's file;
  `dummy-once` would mask feed silence (verified from driver source).
- Staleness is defined against the last decoded reading, with a
  default interval exceeding the slow unsolicited cadence.
- Remote `upsd` slaves are an operator setup step with LAN/Tailnet-only
  exposure (see `docs/nut.md`).
