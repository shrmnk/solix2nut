# 0004 — Scope: backend-only, standalone repo, open-source-ready

- **Date:** 2026-12-13
- **Status:** Accepted

## Context

The poller serves operators and agents, not a browser audience. A
second codebase inside an existing personal project would entangle
unrelated concerns and make open-sourcing impractical.

## Decision

- **Backend-only.** No frontend: no web UI, dashboard/chart page, or
  frontend assets/framework/build step. The API root is a plain-text
  response. (The single static marketing page under `site/` is
  collateral, not an app UI, and must not depend on backend code.)
- **Standalone repo**, separate from Bob/CRM: no CRM code, imports, or
  references anywhere in this repo.
- **Open-source-ready hygiene:** nothing personal or environment-specific
  is committed — no device serials, account emails, tokens, IPs/
  hostnames, bucket/org names, or Tailnet addresses. Everything is via
  env vars with a documented `.env.example` (empty values only).
  Secrets never appear in logs, tests, fixtures, or docs. A secret-scan
  pass runs before any readiness claim.
- **No publishing without review:** no GitHub repo is created and
  nothing is pushed by the builder, public or private. Readiness is
  reported with a checklist.

## Alternatives considered

- Embedding the poller in the existing CRM/Bob codebase (rejected:
  unrelated concerns, harder to open-source, wider blast radius).
- Shipping a dashboard (rejected for v1: the API + MCP surfaces serve
  the consumers; a UI would add a frontend toolchain for no v1 need).

## Consequences

- Dependencies stay minimal: stdlib + the Anker library + the smallest
  HTTP/MCP plumbing. No frontend toolchain.
- The repo can be published as-is once reviewed; publishing itself is a
  separate, explicit decision.
