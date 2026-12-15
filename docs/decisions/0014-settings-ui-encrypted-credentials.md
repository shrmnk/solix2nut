# 0014 — Settings UI + encrypted credential store

- **Date:** 2026-12-14
- **Status:** Accepted
- **Supersedes (partially):** [0010](0010-credentials-operator-managed.md)
- **Related:** [0004](0004-scope-backend-only-standalone.md) (narrow UI exception)

## Context

Credentials were operator-managed, env-file only (ADR 0010):
plaintext in a chmod-600 `.env` the operator edits by hand. That is
correct but unfriendly — the operator asked for a small browser form
to enter the credentials instead, with the credentials stored
encrypted at rest, and with the UI itself easy to turn off afterwards.

## Decision

- One dead-simple settings page (`GET /settings`, one form, no JS,
  no external resources, inline basic CSS, Helvetica/Arial stack).
  Fields: Anker email, password, country, serial, then InfluxDB URL,
  bucket, organisation, token. Set / not set indicators only; stored
  values are never displayed. Blank fields keep stored values.
  This is a narrow exception to ADR 0004's no-frontend scope: a
  single gated page, no dashboard chrome, no build step.
- Gate: `SETTINGS_UI` exactly the string `true` (case-sensitive),
  re-read from the `.env` file on every request. Anything else =
  every settings route `404`s. Token auth is checked before the
  gate (`401` without a token, in both modes). Startup logs the
  mode once in plain words.
- Encrypted store: one Fernet blob (pinned `cryptography` package,
  no home-rolled crypto) in `CREDENTIALS_STORE_FILE` (default
  `data/credentials.enc`, atomic writes, chmod 600), holding all
  credential fields. Key: `DECRYPTION_KEY` in `.env` (Fernet-format
  key string, generated on first settings save if absent, written
  atomically, never displayed by the UI). Decrypt once at startup
  into memory only. Missing/wrong key or tampered store fails
  closed into waiting-for-credentials, never a crash-loop, never
  a plaintext fallback.
- Same-box trade-off, stated honestly: key and ciphertext live on
  the same box, protected by the `.env` file's chmod 600. Encryption
  protects against store-file / backup / repo leaks, not against
  `.env` disclosure. Backing up `.env` backs up the key; rotating
  or losing the key orphans the store and requires re-entry.
- Legacy plaintext still loads, with a loud once-per-startup
  warning. The settings UI's next save migrates plaintext fields
  into the store and blanks them in `.env`. Precedence: encrypted
  store wins; both present and differing warns. After migration
  the `.env` must never again contain the raw Anker password or
  raw InfluxDB token.
- Post-save warning + off-switch: when Anker email, password, and
  serial are all set, the page shows a prominent warning
  recommending turning the UI off (it is an open door while
  enabled; turning it off does not delete credentials) with a
  confirmation-required button that writes `SETTINGS_UI=false`
  into `.env` and takes effect on the next request. Re-enable only
  by editing `.env` to `SETTINGS_UI=true` + restart; no UI path back.
- Restart: saves never hot-reload secrets. The page offers a
  restart (see ADR 0015). A restarted process re-reads the `.env`
  file fresh for `DECRYPTION_KEY`/store path (Docker restarts do
  not re-read `--env-file`); other `.env` edits still need a
  container recreate.
- Exposure: localhost by default; tailnet-only via Tailscale Serve
  if remote access is wanted. Never Funnel/public.

## Alternatives considered

- Separate key file (rejected by the operator: the key lives in
  `.env` as `DECRYPTION_KEY`; the `.env` permission is the
  protection, and the trade-off is documented rather than hidden
  behind a second file).
- Plaintext-only `.env` editing (status quo, kept as the legacy
  path with warning + migration, not removed).
- A fuller settings surface / dashboard (rejected: dead simple,
  one form, nothing else).

## Consequences

- First settings save creates the store + key; until then the
  plaintext path (with warning) is the only credential source.
- Operators must back up `.env` (key) alongside the store, and
  must turn the UI off after saving.
- The settings routes are the only HTML in the app and the only
  write surface besides gated actions and `/restart`; MCP exposes
  none of them.
