# Security

- [Secret handling](#secret-handling)
- [Encrypted credential store](#encrypted-credential-store)
- [Settings UI threat notes](#settings-ui-threat-notes)
- [The library authcache](#the-library-authcache)
- [Token-auth API threat notes](#token-auth-api-threat-notes)
- [NUT exposure](#nut-exposure)
- [Webhook signing](#webhook-signing)
- [Open-source hygiene](#open-source-hygiene)

## Secret handling

- All secrets come from environment variables / `.env` only. `.env` is
  gitignored, mode `600`, and never committed. `.env.example` carries
  empty values only.
- Secrets are never logged: not in poller logs, not in webhook failure
  logs (class/status only), not in audit entries (allowlisted params
  only), not in tests or fixtures, and not in docs.
- The Anker account password, the InfluxDB token, the API token, webhook
  secrets, and broker passwords are all operator-managed. The builder
  never had any of them and never invented one.
- The API token and the InfluxDB token are different tokens with
  different scopes. Do not reuse one for the other.

## Encrypted credential store

- Credentials saved via the settings UI live in one Fernet blob
  (`CREDENTIALS_STORE_FILE`, default `data/credentials.enc`, chmod
  600, atomic writes) keyed by `DECRYPTION_KEY` in `.env`. The store
  holds the Anker email/password/country/serial and the InfluxDB
  URL/token/org/bucket — all of them, not just the two secrets.
- The key and the ciphertext live on the same box. The `.env` file's
  chmod 600 is the protection for the key: anyone who can read
  `.env` can decrypt the store. The encryption protects against
  store-file, backup, and repo leaks — not against `.env`
  disclosure. Back up `.env` (key) alongside the store; rotating or
  losing the key orphans the store and requires re-entry.
- A present-but-undecryptable store (missing/wrong key, tampered
  blob) fails closed to no credentials. Tampering is detected by
  Fernet authentication; there is no plaintext fallback in that
  state. Legacy plaintext `.env` fields still load with a loud
  warning and are migrated + blanked by the next settings save;
  after migration the `.env` must never again contain the raw
  Anker password or raw InfluxDB token.
- The store is decrypted once at startup, into memory only. No
  credential value is ever logged, returned, or displayed — the
  settings UI and status endpoint carry presence booleans only.

## Settings UI threat notes

- The settings page is a credential-entry surface: it accepts the
  Anker password and the InfluxDB token over HTTP. It is off by
  default (`SETTINGS_UI` exactly `true`), token-authenticated on
  every route, and must stay localhost-only or tailnet-only via
  Tailscale Serve. **Never** expose it via Funnel or any public
  route. Turn it off immediately after saving (the page warns and
  offers the off-switch once all three Anker fields are set).
- `POST /restart` shares the settings-UI gate (not the actions
  gate) and requires an explicit confirmation + optional reason.
  It exits the process; a supervisor must bring it back. It is
  never exposed via MCP, and the restart reason is the only
  free-text field on the page (capped, control characters
  rejected, recorded in the lifecycle event only).
- The page has no JavaScript and no external resources, so there
  is no script-injection surface beyond the rendered presence
  indicators (all dynamic text is HTML-escaped; no stored value
  is ever rendered).

## The library authcache

`anker-solix-api` caches the full login response — including the auth
token — as **plaintext JSON** in its authcache location (per the
library: `authcache/<email>.json` under the library, falling back to a
tmpdir `authcache/`). Treat that directory as a secret store:
chmod-restricted, on a private volume (the Docker `./data` mount /
`/app/data`), never committed, never logged, never backed up to a
shared location. If the cache is exposed, rotate the Anker account
password and delete the cache files.

No MFA field exists in the library's login payload. If the Anker account
has MFA/step-up, the library has no path for it (unverified) — use an
account without an MFA step-up for this poller, or expect login to fail
cleanly (waiting mode, no crash-loop).

## Token-auth API threat notes

- The HTTP API requires a bearer token on every endpoint. It is not
  authentication against an identity provider: anyone holding the token
  can read all recorded readings and the health status. Treat the token
  like a password; rotate it if exposed.
- The API has no rate limiting in v1. Do not expose it to the internet
  without a reverse proxy / firewall in front of it. Intended exposure:
  LAN/Tailnet only.
- The MCP server does not enforce the API token (stdio is a local
  per-process channel). Do not socket-expose the MCP process.
- Gated control endpoints (`POST /api/v1/actions/*`) additionally
  require the actions gate. See [actions.md](actions.md). The gate and
  the token are independent controls; both must hold.
- `upsd` auth (see below) is a shared password, not strong auth.

## NUT exposure

- `upsd` must never be exposed beyond the LAN/Tailnet unauthenticated.
  Firewall the NUT port (default `3493`) to LAN/Tailnet sources only.
  The `dummy-ups` file itself is world-readable by design (the driver
  runs as `nut`); it contains no credentials and no serial, but do not
  put secrets in it or in its directory.
- Enabling `upsmon` shutdown for this device is a separate,
  destructive-config authorisation (see [nut.md](nut.md)). A stale or
  wrong `ups.status` must never be allowed to shut a server down
  unobserved: prove the stale behaviour first.

## Webhook signing

Webhook bodies are HMAC-SHA256 signed when `WEBHOOK_SECRET` is set.
Receivers must verify the signature over the raw body with the shared
secret (constant-time compare) and reject unsigned/unverifiable posts
if they rely on the events. Webhook URLs must not contain secrets; the
secret travels only in the signature computation, never in the URL or
in logs.

## Open-source hygiene

Nothing personal or environment-specific is committed: no device
serials, account emails, tokens, IPs/hostnames, bucket/org names, or
Tailnet addresses. Everything is via env vars. A secret-scan pass
(grep for serial/email/token/IP/hostname shapes) is run before any
release-readiness claim; its result is recorded in the handoff, and
fixture values are obviously fake (`TESTSN0000`, loopback addresses
only). If a real value is ever found in the tree, remove it from
history before publishing — do not just delete it in a later commit.
