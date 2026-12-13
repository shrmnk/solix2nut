# Contributing

## Running tests

All tests run against fakes — never the real InfluxDB, never the real
Anker cloud, never a real broker. Python 3.12+ is required (the pinned
`anker-solix-api` requires >= 3.12); the test suite itself uses only
the standard library.

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install .
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

The suite covers: sampling (on-change + 1/min cap), line-protocol and
Flux parsing, API auth/range/retention, MCP stdio smoke, no-control
assertion, no-credential startup, degradation/buffering, webhooks
(signature + retries + off), HA discovery (payloads + off), NUT
mapping/staleness/validation, MQTT relay (topics + raw-off + broker-down
+ off), installer dry-run rendering, and the actions gate (default
read-only, allowlist, audit, MCP action-free), plus the settings UI
(gate, auth, encrypted store, migration, off-switch, no values ever)
and lifecycle events (online/restarting payloads, restart endpoint
confirm/reason, failure-safe announcements). Anything that could not
be tested without live credentials is listed in the README/handoff as
live-owed, not claimed.

## Keeping docs and code in sync

Docs are a deliverable, not an afterthought. When a flag, endpoint, or
env var changes in code, its doc page changes in the same commit.
README is the standalone summary; `docs/` holds the focused pages;
cross-link, never duplicate the env-var table or endpoint list in both
places with diverging content. Internal links are relative and must
resolve to files that exist in the tree (dead-link check before
reporting ready).

## Decisions

Architecture decisions live in `docs/decisions/` as ADRs (see
[decisions/README.md](decisions/README.md)). ADRs are append-only
history: to change a decision, write a new ADR superseding the old one
and update statuses — never silently rewrite an old ADR's decision.

## Scope guardrails

- Backend only. No frontend, no UI assets, no JS/CSS build step. The
  exceptions are the static marketing page under `site/`, which must
  not import or depend on backend code, and the single gated settings
  page (`GET /settings`), which is one served HTML string with inline
  CSS, no JavaScript, and no external resources.
- Standalone repo: no Bob/CRM code, imports, or references anywhere.
- No publishing: do not create a remote, do not push. Readiness is
  reported with a checklist, not a publish.
- Read-only by default, always. New write/control surface must go
  through the actions gate + allowlist + audit design in
  [actions.md](actions.md), and MCP must stay read-only.
- No secrets in the tree, ever. See [security.md](security.md).
