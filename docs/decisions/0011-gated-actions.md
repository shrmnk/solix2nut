# 0011 — Gated write/actions behind one unmistakable opt-in

- **Date:** 2026-12-13
- **Status:** Accepted
- **Supersedes (partially):** [0005](0005-read-only-v1.md)

## Context

ADR 0005 made v1 read-only. Operators may still legitimately want a
small set of station actions (e.g. charge-limit changes) from the same
daemon — but only with the risk made unmistakable, the surface
narrowed to an allowlist, and every attempt audited. A scattered set
of per-callsite checks, a generic publish path, or an MCP action tool
would each reintroduce the risk 0005 removed.

## Decision

- One gate: env var `ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING`, enabled
  only when exactly the string `true` (case-sensitive). Default is
  read-only in every example, compose file, and doc. Startup logs the
  mode once, in plain words. Ambiguous gate values warn loudly and
  stay read-only.
- One choke point: `ActionExecutor.execute()` checks the gate,
  validates parameters, enforces destructive confirmations, and writes
  audit entries. Every action path (CLI first, gated HTTP API only)
  goes through it.
- Allowlist only, from the library's verified A1763 control map, with
  strict parameter validation. No generic/arbitrary MQTT publish
  anywhere, in either mode. Polling triggers and unverified
  mode/schedule structures are excluded.
- MCP never exposes actions, in either mode; the tool list is asserted
  action-free in tests. NUT output, MQTT relay, webhooks, and HA
  discovery stay read-only outbound paths; the gate changes nothing
  about them.
- Every attempted action (allowed AND rejected) is audited: timestamp,
  action, parameters, actor/source, result — never secrets.
- Destructive actions (cutting output power) need an explicit
  per-invocation confirmation in addition to the gate, plus a
  `--dry-run` mode on the CLI that prints what would be sent.
- The shutdown-ownership rule (ADR 0006) is unchanged: direct daemon
  shutdown remains separate and mutually exclusive with NUT mode.

## Alternatives considered

- Keeping the daemon read-only forever (rejected by this decision: a
  gated, audited path serves explicit operator intent without
  weakening the default).
- Per-surface gates (rejected: drift risk; one choke point only).
- Generic publish / raw MQTT endpoints (rejected outright: unbounded
  control surface).

## Consequences

- Live action mapping (`set_*` methods on the library device object)
  is unverified-live in this build and must be confirmed on the first
  gated live run; the executor fails cleanly rather than improvising.
- The marketing one-pager must not advertise actions.
- Docs: `docs/actions.md` is the single source for gate semantics,
  allowlist, and audit format.
