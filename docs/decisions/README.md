# Architecture Decision Records

Decisions live in this repo, not only in chat. ADRs are append-only
history: when a decision changes, write a new ADR superseding the old
one and update statuses — never silently rewrite an old ADR's decision.

| No. | Title | Date | Status |
|---|---|---|---|
| [0001](0001-language-python-anker-solix-api.md) | Language: Python + anker-solix-api | 2026-12-13 | Accepted |
| [0002](0002-store-influxdb2.md) | Store: InfluxDB 2 on the Mac mini (SQLite design superseded) | 2026-12-13 | Accepted |
| [0003](0003-placement-whitebox.md) | Placement: poller on the whitebox | 2026-12-13 | Accepted |
| [0004](0004-scope-backend-only-standalone.md) | Scope: backend-only, standalone repo, open-source-ready | 2026-12-13 | Accepted |
| [0005](0005-read-only-v1.md) | Read-only v1: no control, no shutdown in the first build | 2026-12-13 | Superseded (partially) by [0011](0011-gated-actions.md) and [0018](0018-gated-realtime-trigger.md) |
| [0006](0006-shutdown-ownership-nut.md) | Shutdown ownership: NUT dummy-ups output; upsmon owns shutdown | 2026-12-13 | Accepted |
| [0007](0007-integrations-webhooks-ha-relay.md) | Integrations: webhooks + HA Discovery + optional MQTT relay | 2026-12-13 | Accepted |
| [0008](0008-daemon-install-compose.md) | Daemon install: hb-service-style installer + Compose v2 sample | 2026-12-13 | Accepted |
| [0009](0009-data-honesty-load-attribution.md) | Data honesty: station output watts are the whole connected load | 2026-12-13 | Accepted |
| [0010](0010-credentials-operator-managed.md) | Credentials: operator-managed, env-file only | 2026-12-13 | Superseded (partially) by [0014](0014-settings-ui-encrypted-credentials.md) |
| [0011](0011-gated-actions.md) | Gated write/actions behind one unmistakable opt-in | 2026-12-13 | Accepted |
| [0012](0012-container-ghcr-unraid-template.md) | Container as primary distribution + Unraid CA template | 2026-12-13 | Accepted |
| [0013](0013-mcp-streamable-http-tailscale-serve.md) | MCP over Streamable HTTP + tailnet-only exposure via Tailscale Serve | 2026-12-13 | Accepted |
| [0014](0014-settings-ui-encrypted-credentials.md) | Settings UI + encrypted credential store (Fernet, key in .env) | 2026-12-14 | Accepted |
| [0015](0015-lifecycle-events.md) | Lifecycle events + restart endpoint | 2026-12-14 | Accepted |
| [0016](0016-browser-settings-auth.md) | Browser token-entry flow for the settings UI (session cookie) | 2026-12-14 | Accepted |
| [0017](0017-anker-adapter-v392-surface.md) | Anker adapter reworked against the verified v3.9.2 library surface | 2026-12-14 | Accepted |
| [0018](0018-gated-realtime-trigger.md) | Gated realtime trigger: one periodic trigger publish so readings flow without the Anker app open | 2026-12-14 | Accepted |
