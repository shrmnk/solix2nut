# Settings UI

- [What it is](#what-it-is)
- [Turning it on](#turning-it-on)
- [Using the page](#using-the-page)
- [Turning it off](#turning-it-off)
- [Restarting after a save](#restarting-after-a-save)
- [Encrypted credentials at rest](#encrypted-credentials-at-rest)
- [Security posture](#security-posture)
- [Troubleshooting](#troubleshooting)

One dead-simple page, one form. It exists so the operator can enter
the Anker + InfluxDB credentials in a browser instead of editing the
`.env` file by hand. It is **off by default** and must be turned on
explicitly. There is no other UI: no dashboard, no tabs, no extra
settings, no styling framework, no JavaScript, no external resources.

## What it is

- One page: `GET /settings` (token auth required, same bearer token
  as the rest of the API).
- One form: Anker email, Anker password, country code, device serial,
  then InfluxDB URL, bucket, organisation, token. Each field shows
  only a **Set / Not set** indicator — stored values are never
  displayed, in the page, in any response, or in any log line.
- One Save button. Blank fields keep their stored value.
- `GET /settings/status` returns presence booleans only (per field),
  the settings-UI-enabled flag, and the restart-required hint. No
  values, ever.

## Turning it on

Set in `.env` and restart the app (recreate the container on Docker /
Unraid — see below):

```text
SETTINGS_UI=true
```

The flag is read exactly: only the string `true` (case-sensitive)
enables the UI. Any other value, or absent, means every settings
route returns `404` as if the UI does not exist. Startup logs the
mode once in plain words ("settings UI enabled/disabled").

For the UI to be able to write, the process needs write access to
the `.env` file and to the credential store file:

- Bare / service install: the `.env` file in the working directory
  (or `--env-file` / `SETTINGS_ENV_FILE`), and the store at
  `CREDENTIALS_STORE_FILE` (default `data/credentials.enc`).
- Docker / Compose: bind-mount the `.env` file into the container
  (see [docker-compose.md](docker-compose.md)) and keep the existing
  `./data:/app/data` mount for the store. Without the `.env` mount,
  saves fail with a plain error and nothing is written.
- Unraid: see [deploy/unraid/README.md](../deploy/unraid/README.md)
  for the `.env` mount + template notes. The Unraid template ships
  the flag empty/off; turn it on deliberately, per deploy.

## Using the page

1. Open `http://<api-host>:<api-port>/settings` in a browser. With
   no credentials it shows a token-entry form: enter the API token
   from the `.env` file (`API_TOKEN`) once. A correct token sets a
   session cookie (scoped to the settings routes only, `HttpOnly`,
   `Secure`, `SameSite=Lax`, no expiry beyond the browser session)
   and takes you to the form. The cookie only works over HTTPS
   (Tailscale Serve) — over plain `http://` the browser will not
   send a `Secure` cookie, so the token form will keep coming back.
   API clients keep sending `Authorization: Bearer <token>`; the
   cookie is never accepted on the read API or MCP routes, and
   tokens are never accepted in the URL (`?token=` is not
   supported — URLs get logged).
2. Fill in the fields you want to set. Leave a field blank to keep
   its current value. There is no "clear" affordance: to replace a
   value, enter the new one.
3. Save. The page shows the restart-required notice and a restart
   button (see below). Credentials are **not** live until the app
   restarts.

When the Anker email, password, and device serial are all set, the
page shows a prominent warning recommending turning the settings UI
off (see below). The warning appears only in that state — never
before, never when any of the three is missing.

## Turning it off

**Recommended: turn it off as soon as the credentials are saved.**
While enabled, the page is an open door to change the credentials
for anyone holding the API token. Turning it off does **not** delete
the saved credentials.

- On the page (only when the warning shows): tick the confirmation
  checkbox and press **Turn settings UI off**. The switch writes
  `SETTINGS_UI=false` into `.env` (atomic write, everything else
  preserved, chmod 600) and takes effect on the **next request**
  without a restart: the flag is re-read from the `.env` file on
  every request. After switching off, the settings routes return
  `404` as if the UI does not exist. The credential store is
  untouched by the switch.
- Or edit `.env` directly to `SETTINGS_UI=false` (and restart, or
  just reload the page — the per-request re-read picks it up).

To turn it back on: edit `.env` to `SETTINGS_UI=true` and restart
the app. There is no way back through the page once it is off.

## Restarting after a save

Saving writes the encrypted store and the `.env` key (below).
The poller loop re-reads the encrypted store on every iteration and
builds its Anker adapter and InfluxDB connection from the fresh
values, so a save takes effect on the next stream (re)connect
without a container recreate. A restart is still the full pickup
for everything else the process holds from startup (API/MCP
config, non-credential `.env` values). Restart:

- From the page: the post-save notice includes a restart form
  (optional reason + confirmation checkbox) posting to
  `POST /restart` — see [http-api.md](http-api.md#post-restart).
- Or: `docker restart solix2nut` (Docker) / `solix2nut restart`
  (service install).

**File re-read on startup.** A restarted process re-reads the
`.env` FILE fresh for `DECRYPTION_KEY` and the store path, and reads
the encrypted store file fresh — Docker restart-policy restarts do
not re-read `--env-file`, so the app does the re-read itself.
Hand-edited changes to *other* `.env` variables still need a
container recreate (stop/remove/recreate, or re-apply the Unraid
template), because Docker does not re-read `--env-file` on restart
and the app only re-reads the credential keys.

## Encrypted credentials at rest

Credentials are stored **encrypted**, never plaintext, after the
first settings-UI save:

- Store file: `CREDENTIALS_STORE_FILE` (default
  `data/credentials.enc`, under the data volume in Docker). One
  authenticated-encryption blob (Fernet / AES-GCM via the pinned
  `cryptography` package — no home-rolled crypto). It holds all
  credential fields: Anker email, password, country, serial, and
  InfluxDB URL, token, organisation, bucket. The store file is
  written atomically and chmod 600.
- Key: `DECRYPTION_KEY` in the `.env` file — a Fernet-format key
  string (base64-encoded 32 bytes), generated by the app on the
  first settings save if absent, written to `.env` atomically
  (other vars/comments preserved, chmod 600). The UI **never**
  displays the key value (presence-only, like other secrets); read
  the `.env` file directly if you need it.
- The app decrypts once at startup, into memory only. Missing key,
  wrong key, or a tampered store fails closed into "waiting for
  credentials" with a plain-words log (no values, no key material),
  never a crash-loop, never a plaintext fallback.

**Same-box trade-off, stated plainly:** the key (in `.env`) and
the ciphertext (the store file) live on the same box, protected by
the `.env` file's chmod 600. Anyone who can read the `.env` file
can decrypt the store. The encryption protects against store-file
leaks, backups, and repo exposure — **not** against `.env`
disclosure. Backing up the `.env` backs up the key. Rotating
`DECRYPTION_KEY` orphans the old store: re-enter the credentials
via the settings UI. Losing the key means the same: re-entry, no
recovery.

**Legacy plaintext + migration.** Plaintext credential vars in
`.env` still load (the operator may still edit `.env` directly),
with a loud once-per-startup warning. The settings UI's next save
migrates them: it writes the encrypted store, blanks the plaintext
credential fields in `.env`, and ensures `DECRYPTION_KEY` is
present. Precedence afterwards: the encrypted store wins over
plaintext `.env` fields; both present and differing logs a
warning. If plaintext fields are re-added later, they warn again
but do not silently override the store. The `.env` file must never
contain the raw Anker password (or raw InfluxDB token) again after
migration.

## Security posture

- Auth on the settings routes is the API token, as a Bearer header
  or, for browsers only, a session cookie from the token-entry form
  (`POST /settings/auth`, constant-time check, generic "not
  accepted" message on failure, submitted values never logged).
  The cookie holds the token itself, `HttpOnly`, `Secure`,
  `SameSite=Lax`, `Path=/`, session-only — and is accepted ONLY on
  the settings routes (`/settings`, `/settings/status`,
  `/settings/disable`, `/restart`); the read API and MCP routes
  take Bearer only, so a cookie presented there still gets `401`.
  No token → `401`, whether the UI is on or off. Auth is checked
  before the gate, so a disabled UI still answers `401` to
  unauthenticated requests and `404` to authenticated ones.
- Bind localhost by default (the API's `127.0.0.1` default on bare
  installs; the Docker image's `0.0.0.0` is container-scoped — the
  published port controls exposure). For remote access, expose via
  **Tailscale Serve, tailnet-only** (see
  [tailscale-serve.md](tailscale-serve.md) for the MCP surface; the
  same posture applies). **Never** expose the settings page via
  Funnel or any public route: credentials travel through it.
- The page has no JavaScript and no external resources. The only
  write paths are `POST /settings` (save), `POST /settings/disable`
  (off-switch, confirmation required), and `POST /restart`
  (confirmation required). None of them is reachable via MCP.
- Secrets are never logged, echoed, or returned — responses carry
  presence booleans only. The restart reason (optional, max 200
  chars, no control characters) is recorded in the lifecycle event
  and is the only free text the page accepts.

## Troubleshooting

| Symptom | Meaning / fix |
|---|---|
| Settings routes `404` with a valid token | `SETTINGS_UI` is not exactly `true` in the `.env` file the process reads. Set it and restart. |
| Settings routes `401` | Missing/wrong API token. |
| Browser shows the token form | Expected when signed out: enter the `API_TOKEN` from the `.env` file the process reads. |
| Token form says "not accepted" | Wrong token (or none configured). Generic message by design; check `API_TOKEN`. |
| Token form keeps coming back after a correct token | The session cookie is `Secure`: use the HTTPS (Tailscale Serve) URL, not plain `http://`. |
| JSON `401` opening `/settings` in a browser | Credentials were presented but wrong, or the request was not a plain browser navigation. Clear the site's cookies and open the URL directly. |
| Save fails | The process cannot write the `.env` file or the store file (Docker: missing `.env` bind mount or unwritable `data/` volume). Check paths/permissions; nothing is half-written (atomic writes). |
| "Waiting for credentials" after a save + restart | Missing/wrong `DECRYPTION_KEY`, or the store file was not read fresh (check the store path and that the restart actually happened). Re-enter via the settings UI. |
| Plaintext warning at startup | Plaintext credential vars are still in `.env`. Save once via the settings UI to migrate + blank them. |
| Page shows Set but the poller still waits | A restart is required after saving (see above). If already restarted, check the store path / key (previous row). |
