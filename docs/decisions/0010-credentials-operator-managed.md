# 0010 — Credentials: operator-managed, env-file only

- **Date:** 2026-12-13
- **Status:** Accepted

## Context

The poller needs an Anker account login and an InfluxDB token. Both are
secrets the builder must never see, store, or invent — and live
verification is impossible without them.

## Decision

- Credentials are **operator-managed, env-file only**: a `.env`
  template (mode `600`, gitignored, never committed) with empty
  credential fields + setup instructions, created on the deployment
  host. The operator places their own Anker account credentials in
  that file themselves.
- The builder does NOT ask for credentials in chat and does NOT use
  any Secure Vault flow for this build.
- Live verification (real MQTT stream, real watts rows) is BLOCKED
  until the operator confirms they have placed credentials in the file
  themselves. It must not be claimed before then; stub/no-credential
  behaviour is what is verified instead.
- Secrets are never logged, committed, or included in tests, fixtures,
  or docs. The library's plaintext auth-token cache is treated as a
  secret store (see `docs/security.md`).

## Alternatives considered

- Builder-held / vault-mediated credentials (rejected for this build:
  the operator-placement rule is explicit, and the builder has no need
  to hold the secrets to deliver a stub-verified build).
- Hardcoded or committed defaults (rejected outright: open-source
  hygiene, ADR 0004).

## Consequences

- The whitebox deployment runs in stub/no-credential mode until the
  operator acts; its logs must show waiting-for-credentials, not
  errors, and it must write nothing fake.
- The handoff must state exactly what the operator must fill in
  (Anker credentials + InfluxDB bucket/token setup) and what remains
  live-owed.
