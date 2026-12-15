# 0015 — Lifecycle events: online / restarting announcements + restart endpoint

- **Date:** 2026-12-14
- **Status:** Accepted

## Context

A silent feed looks the same as a planned restart to anyone watching
InfluxDB or the MQTT relay: readings just stop, then resume. And a
settings-UI save is useless without a restart that actually picks
the new credentials up — Docker restart-policy restarts do not
re-read `--env-file`, so the app must re-read the credential keys
itself, and the operator needs a one-action restart from the page.

## Decision

- `POST /restart`: token-authenticated, gated by `SETTINGS_UI=true`
  (the management surface — NOT the station-actions gate), POST
  only, explicit `confirm` required, optional `reason` (trimmed,
  max 200 chars, control characters rejected, never a secret).
  Behaviour in order: (a) best-effort restarting event to InfluxDB;
  (b) best-effort restarting announcement on the MQTT relay status
  topic; (c) exit the process so the supervisor / Docker restart
  policy / systemd / launchd brings it back. Foreground runs
  without a supervisor just exit. Failures in (a)/(b) are logged
  by class and never block the restart. Never exposed via MCP.
- Online announcement: on every successful startup (after
  poller/store init), best-effort `online` event to InfluxDB and
  the relay status topic. Failures logged by class, never blocking
  startup.
- Payloads (no secrets, presence/mode flags only):
  `event=online|restarting`, ISO `timestamp`, `version`, mode
  flags (`read_only`, `actions_enabled`), `reason` on restarting
  events only.
- InfluxDB: measurement `solix_event`, tag `type=online|restart`,
  string/boolean fields as above. This is a lifecycle measurement,
  distinct from `solix_reading`; health state remains derivable
  from last-write age and is not duplicated here.
- MQTT relay: new `status` topic under the relay prefix
  (`<prefix>/<node>/status`, not retained, telemetry/status only,
  never a command topic). Status items are never re-queued on
  failure. The relay otherwise keeps its telemetry-only direction.
- File re-read on startup: the app re-reads the `.env` FILE fresh
  at startup for `DECRYPTION_KEY`, `CREDENTIALS_STORE_FILE`, and
  `SETTINGS_ENV_FILE`, and reads the encrypted store fresh. Other
  `.env` changes still need a container recreate — documented in
  [settings-ui.md](../settings-ui.md) and the Unraid notes.

## Alternatives considered

- No restart endpoint (operator restarts by hand): rejected — the
  settings page's post-save flow needs the one-action restart,
  and the restarting event is what makes the gap explicable.
- Gating `/restart` on the actions gate: rejected — restarting
  the daemon is a management action, not a station control
  command; conflating the gates would hide a safe operation
  behind a dangerous-sounding flag.
- Writing lifecycle state into the readings measurement:
  rejected — it would pollute the readings schema and create
  rows when the station is silent for unrelated reasons.

## Consequences

- Listeners on the relay status topic or the `solix_event`
  measurement can now distinguish planned restarts from outages.
- A restart loses buffered (in-memory) points, as before — the
  gap remains visible, now with an explanation attached.
- The restart endpoint exits the process: callers must expect
  the connection to close and the supervisor to bring it back.
  Without a supervisor, the process stays down until started
  again by hand.
