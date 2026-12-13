# 0005 — Read-only v1: no control, no shutdown in the first build

- **Date:** 2026-12-13
- **Status:** Superseded (partially) by [0011](0011-gated-actions.md) — see below

## Context

The station powers live loads. A first build that could send control
commands or shut the station down would risk cutting power on a bug,
a misread field, or a stale reading. The value of v1 is observation:
accurate history and status, proven against fakes, before any action.

## Decision (original)

The first build is read-only against the station: subscribe + record
only, never send control commands, and no shutdown/powerdown logic of
any kind. The repo is structured so a future shutdown feature lands as
an explicit opt-in module, default OFF, dry-run first.

## What superseded it, and what did not

[0011](0011-gated-actions.md) (same date) partially supersedes this
ADR: it adds a gated, allowlisted, audited write/actions capability
behind one unmistakable opt-in, default read-only. The default did not
change — read-only remains the default in every example, compose file,
and doc — and the MCP server remains read-only in both modes. What
0011 changes is only that a deliberate, gated operator action is
possible; what it does not change is the shutdown position: there is
still no shutdown logic in the daemon, and the NUT-ownership rule in
[0006](0006-shutdown-ownership-nut.md) is unchanged.

## Alternatives considered

- Shipping control in v1 (rejected: unproven field mapping + live
  loads = unacceptable risk for a first build).
- Never allowing writes (rejected by 0011: a gated, audited path serves
  operators who explicitly want it, without weakening the default).

## Consequences

- The subscribe-only design, the no-control test assertion, and the
  "no control path" code comments remain in force.
- Any future shutdown feature still requires its own ADR, its own
  opt-in, and dry-run-first behaviour.
