# Gated actions (opt-in, DEFAULT READ-ONLY)

> **Default is read-only, always.** The daemon starts read-only unless
> the gate below is set to exactly `true`. Nothing in this document
> changes the default. The marketing one-pager does not advertise
> actions. Turning actions on is a deliberate, audited, power-user
> choice.

- [The gate](#the-gate)
- [Allowlist](#allowlist)
- [CLI](#cli)
- [HTTP API control endpoints](#http-api-control-endpoints)
- [MCP: never](#mcp-never)
- [Audit log](#audit-log)
- [How to turn it off](#how-to-turn-it-off)
- [Live-mapping caveat](#live-mapping-caveat)

## The gate

Env var `ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING`, enabled **only** when set
to exactly the string `true` (case-sensitive). Any other value, empty,
or absent = read-only. On startup the daemon logs its mode exactly once,
in plain words:

```text
actions DISABLED (read-only)
```

or

```text
actions ENABLED — ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING=true
```

Enforcement is at ONE choke point in code: `ActionExecutor.execute()`
in `src/solix2nut/actions.py`. Every action path (CLI, HTTP API)
goes through it. There are no per-callsite gate checks that can drift.
If action-related config is present while the gate is off (e.g. the
gate var set to a non-`true` value), the daemon warns loudly on startup
and stays read-only — it never silently enables.

## Allowlist

Only actions the `anker-solix-api` A1763 control map describes, with
strict parameter validation. Ranges/enums come from the library's own
maps where stated; other bounds are daemon-side sanity bounds, labelled
as such in code. There is NO generic/arbitrary MQTT publish anywhere:
no raw-topic, no raw-payload endpoint, CLI command, or tool — ever, in
either mode.

| Action | Parameters | Notes |
|---|---|---|
| `ac_output_switch` | `on`: boolean | **Destructive when off** (cuts AC output): requires `--confirm` / `"confirm": true` |
| `ac_charge_limit` | `watts`: int 100–1200 | Library range from the field map |
| `ac_fast_charge_switch` | `on`: boolean | |
| `ac_output_timeout_seconds` | `seconds`: int 0–86400 | Sanity bound |
| `dc_output_switch` | `on`: boolean | **Destructive when off** (cuts DC output): requires confirmation |
| `dc_output_timeout_seconds` | `seconds`: int 0–86400 | Sanity bound |
| `display_switch` | `on`: boolean | |
| `display_timeout_seconds` | `seconds`: int 0–86400 | Sanity bound |
| `port_memory_switch` | `on`: boolean | |
| `temp_unit_switch` | `fahrenheit`: boolean | `true` = Fahrenheit |
| `soc_limits` | `min_soc`, `max_soc`: int 0–100 | Requires `min_soc < max_soc` |
| `backup_soc` | `soc`: int 0–100 | Backup reserve SOC |

Excluded (present in the control map but not exposed): polling triggers
(`status_request`, `realtime_trigger`, `theme_request`), mode/language/
theme/clock selects, usage-mode and schedule structures, and device
timeout — their parameter enums/structures are unverified or complex,
and exposing them would risk sending malformed commands. The executor
validates every action against the allowlist at call time and refuses
anything unlisted. The allowlist is self-checked at import against the
verified control list; if the map drifts, import fails loudly.

## CLI

Explicit, human-invoked, first surface:

```bash
# Dry run: validates and prints exactly what WOULD be sent; sends nothing.
solix2nut action ac_charge_limit --param watts=800 --dry-run

# Real (gate must be on; credentials configured):
solix2nut action ac_charge_limit --param watts=800

# Destructive: explicit per-invocation confirmation in addition to the gate.
solix2nut action ac_output_switch --param on=false --confirm
```

Parameters are `key=value` pairs, typed per the allowlist. Invalid
params are rejected before anything is sent.

## HTTP API control endpoints

`POST /api/v1/actions/<action>` — token-authenticated AND gated.
Documented as dangerous on every control endpoint (see
[http-api.md](http-api.md)). With the gate off: `403`, audited. Invalid
params / missing confirmation: `400`. Gate on but no live backend in the
process: `503`. Body: `{"params": {...}, "confirm": true}`.

## MCP: never

The MCP server stays read-only in both modes. No action tools exist
there, and the tool list is asserted action-free in tests with the gate
on and off. Agents that need actions must use the CLI or the gated HTTP
API — never MCP.

NUT output, MQTT relay, webhooks, and Home Assistant discovery stay
read-only outbound paths in both modes; the gate changes nothing about
them. The shutdown-ownership rule is unchanged: direct daemon shutdown
remains separate and mutually exclusive with NUT mode
(see [nut.md](nut.md)).

## Audit log

Every attempted action — allowed AND rejected — writes an audit entry:
timestamp, action name, parameters, actor/source (`cli`/`api`), result,
and (for dry-runs) the would-send description. Entries go to the
`solix2nut.audit` logger and, when `ACTIONS_AUDIT_LOG` is set, to a
JSON-lines file at that path. Audit entries never contain secrets: no
tokens, credentials, or auth-cache contents — parameters are allowlisted
values only.

Example entry:

```json
{"action": "ac_charge_limit", "actor": "cli", "dry_run": false,
 "params": {"watts": 800}, "result": "ok",
 "timestamp": "2026-12-13T00:00:00Z"}
```

## How to turn it off

Unset the gate var (or set it to anything other than exactly `true`)
and restart the daemon. The startup log must read
`actions DISABLED (read-only)`. Removing the var from `.env` and
restarting is sufficient; no other cleanup is needed. Audit entries
from the enabled period remain in the audit log/file as history.

## Live-mapping caveat

The executor calls `set_<control>` methods on the library's MQTT device
object, following the library's documented `set_*` pattern. That live
mapping has NOT been verified against a real device in this build (no
credentials were used). If a method is absent in the installed library
version, execution fails cleanly with an error instead of improvising
a raw publish. The first gated live run must confirm the mapping; until
then, treat gate-on execution as unverified-live. Gate-on execution
against the fake backend IS tested (see `tests/test_actions.py`).
