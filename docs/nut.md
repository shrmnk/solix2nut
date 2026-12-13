# NUT output (opt-in, OFF by default)

The daemon can maintain a NUT `dummy-ups` definition file (`.dev`) from
the live MQTT stream, so `upsd`/`upsmon` can see the station as a UPS.
This mode is opt-in: `NUT_ENABLED=true` plus `NUT_DEV_FILE`. With it off,
no file is written.

> **One shutdown owner.** When NUT output mode is on, NUT/`upsmon` owns
> shutdown. The daemon's own direct-shutdown path stays DISABLED, and
> config validation refuses NUT mode + direct shutdown together. This
> build delivers the file writer + verify mode + docs only. It does NOT
> reconfigure `upsd`/`upsmon`, and it does NOT enable NUT shutdown.
> Enabling shutdown on Unraid is a separate, destructive-config step
> needing explicit go-ahead at deploy time (see [Enabling shutdown](#enabling-shutdown-separate-authorisation)).

- [Field mapping](#field-mapping)
- [Staleness](#staleness)
- [Host verification (Unraid 7.4.1)](#host-verification-unraid-741)
- [Setup steps (operator)](#setup-steps-operator)
- [Remote devices / slaves](#remote-devices--slaves)
- [Verify mode](#verify-mode)

## Field mapping

Only fields the A1763 MQTT stream actually provides are used. Nothing is
invented or derived from watts.

| NUT variable | Source | Notes |
|---|---|---|
| `battery.charge` | `battery_soc` | Percent |
| `battery.charge.low` | `NUT_LB_THRESHOLD` | Configured threshold (a NUT threshold var, not a measurement) |
| `battery.runtime` | `remaining_time_hours` | Seconds (hours x 0.1, converted to seconds) |
| `ups.status` | `working_status` + plug state + SOC | See below |
| `ups.mfr` | — | `Anker` |
| `ups.model` | `ANKER_DEVICE_MODEL` | Default `A1763` |
| `ups.temperature` | `temperature` | Single sensor, °C |
| `input.realpower` | `ac_input_power` | Watts. Real power — **not** `input.power`, which is apparent power (VA) |
| `output.realpower` | `ac_output_power` | Watts |
| `experimental.poller.last_update_utc` | Write time | ISO 8601 UTC freshness timestamp on every write; **frozen** at the last decoded reading while stale |
| `experimental.poller.stale` | Writer state | `false` fresh, `true` stale (see staleness) |

`ups.status` flags:

| Stream state | `ups.status` |
|---|---|
| Charging (`working_status` 2) | `OL` |
| Discharging (`working_status` 1) | `OB` |
| Shutdown (`working_status` 4) | `OFF` |
| Idle / sleep / OTA, AC input plugged in | `OL` |
| Idle / sleep / OTA, AC input not plugged in | `OB` |
| SOC strictly below `NUT_LB_THRESHOLD` | `LB` appended (e.g. `OB LB`); SOC exactly at the threshold is **not** LB |

Omitted on purpose, with the reason:

| Omitted variable | Reason |
|---|---|
| `input.voltage`, `output.voltage` | AC input voltage is NOT in the A1763 0421 field map. Never derive voltage from watts. |
| `battery.voltage`, `input.current`, `output.current`, `ups.load` | Not in the stream. |
| `output.frequency` | `ac_frequency` in the stream is a settings value, not a live measurement; omitted rather than mislabelled. |
| Device serial | Deliberately omitted from a world-readable driver file. |

Example file (fixture values):

```text
battery.charge: 62
battery.charge.low: 20
battery.runtime: 54000
ups.status: OB
ups.mfr: Anker
ups.model: A1763
ups.temperature: 28.5
input.realpower: 0
output.realpower: 150
experimental.poller.last_update_utc: 2026-12-13T00:00:00Z
experimental.poller.stale: false
```

## Staleness

Staleness is first-class, and the mechanism is verified empirically
against the real driver — not assumed, and not taken from source
reading alone.

Verified facts (NUT 2.8.5, sandbox on the real Unraid host, 13 Dec 2026,
sandbox-only, nothing in `/etc/nut` touched, cleaned up after):

1. `dummy-ups` in **dummy-once** mode (the `*.dev` default since NUT
   2.8.0) calls `dstate_dataok()` on **every** update cycle even when the
   file has not changed. An untouched file therefore **never** goes stale
   in `upsd`. File age alone is not a stale signal for this driver, and
   the driver never emits the DATASTALE path itself.
2. **Removing the definition file kills the driver.** In **dummy-loop**
   mode, when the file vanished the `dummy-ups` process exited (no
   process, no driver socket), `upsd` reported "Driver not connected",
   and restoring the file did **not** bring the driver back. A writer
   that removes the file on silence would destroy the driver session
   and break resume. This was tested twice (two sandbox runs); do not
   reintroduce file removal as a stale mechanism.
3. **The working mechanism is an in-place rewrite.** With the driver
   kept alive, rewriting the file with `ups.status: OFF`,
   `experimental.poller.stale: true`, the frozen last-update timestamp,
   and the last-known values for the other variables: `upsc` showed
   `OFF` + `stale: true` (never a fresh-looking `OL`/`OB`), the driver
   stayed alive, `upsmon` logged the UPS as "administratively OFF or
   asleep" and did **not** shut down (verified with a marker shutdown
   command that was never invoked), and rewriting a fresh file restored
   `OB` with the same driver process. NUT's native DATA-STALE state is
   not produced by `dummy-ups` in either mode; the stale state is
   surfaced in-file (`OFF` + stale flag + frozen timestamp), which is
   what `upsmon` and operators see.

Consequences, implemented in `src/solix2nut/nut.py`:

- The documented `ups.conf` block **must** use `mode = dummy-loop`,
  so rewrites are picked up on the driver's next cycle.
- The writer rewrites the file (atomically, `0644`) on every emitted
  reading, refreshing its mtime.
- Silence is measured against the last **decoded** reading, not TCP
  activity: the subscribe-only stream legitimately delivers slow
  unsolicited messages (~300 s cadence for some message types), so the
  default stale interval is **600 s** (`NUT_STALE_AFTER_SECONDS`).
- When silence exceeds the interval, the writer rewrites the file
  **in place** with the stale representation above. The file is never
  removed or moved aside. When readings resume, a fresh file is written
  and the same driver picks it up.
- Limitation, stated honestly: if the writer process itself dies
  abruptly, the last file stays in place and looks fresh until the
  process restarts (restart-on-failure covers the service case). The
  freshness timestamp var and the file mtime are the operator checks for
  that case; the API health endpoint's last-MQTT-message age is the
  authoritative cross-check.

## Host verification (Unraid 7.4.1)

Verified on the actual Unraid host (13 Dec 2026, before touching
anything; ping alone was not relied on — services and config were
checked):

- NUT `2.8.5` is bundled. `dummy-ups` ships at
  `/usr/libexec/nut/dummy-ups` (not on `PATH`); `upsd`, `upsc`,
  `upsmon`, and `upsdrvctl` are present.
- Config files live in `/etc/nut/`: `nut.conf`, `ups.conf`, `upsd.conf`,
  `upsd.users`, `upsmon.conf`, `upssched.conf`.
- Driver state path: `/run/nut` (also `/var/run/nut`).
- **The host's `/etc/nut` files are GUI-managed** (Unraid NUT plugin:
  sections marked reserved/overwritten by the GUI). Do not hand-edit
  them and expect the edit to survive; the setup steps below go through
  the plugin GUI / manual mode, performed by the operator. This build
  never edits them.
- No NUT daemons were running at verification time, and the existing
  device entry (a different driver) was left untouched. The sandbox
  verify mode never touches `/etc/nut`.

## Setup steps (operator)

Performed by the operator, not by this build:

1. Choose the file location, e.g. under the documented appdata path, in a
   directory the `nut` user can traverse (directory `0755`, file `0644`
   — the writer sets the file mode; ensure parent directories are
   executable by `nut`).
2. Set in `.env`:
   `NUT_ENABLED=true`, `NUT_DEV_FILE=<absolute path>/anker.dev`,
   plus `NUT_LB_THRESHOLD` if a different low-battery level is wanted.
3. In the NUT plugin GUI (or manual mode), add a device entry:

   ```ini
   [anker-solix]
   driver = dummy-ups
   port = <absolute path>/anker.dev
   mode = dummy-loop
   desc = "Anker SOLIX C1000 Gen 2 (read-only bridge)"
   ```

   `mode = dummy-loop` is required (see staleness). Do not use the
   `dummy-once` default for this file.
4. Restart/reload the NUT driver for the new entry through the plugin
   GUI, then check with `upsc anker-solix` (or the configured name).
5. Confirm the file updates when the station state changes, and confirm
   the stale behaviour by stopping the poller and watching `upsc`
   report `ups.status: OFF` + `experimental.poller.stale: true` after
   `NUT_STALE_AFTER_SECONDS` (see verify mode below for the sandbox
   equivalent, and the staleness section for why the file is rewritten
   in place rather than removed).

## Remote devices / slaves

Setup steps the operator performs (not done by this build):

- `upsd.conf`: `LISTEN` address — bind only to the LAN/Tailnet address
  the slaves use. Never bind `0.0.0.0` for this device unless the host
  firewall already restricts it (the host's existing config binds
  broadly; do not copy that choice blindly for a new deployment).
- `upsd.users`: a dedicated `upsmon` user for slaves (slave role), with
  its own password, separate from any master/admin user. Passwords are
  never committed or written into this repo.
- `upsmon.conf` on each slave: a `MONITOR` line pointing at
  `<ups-name>@<upsd-host>` with the slave user, plus the slave's own
  `SHUTDOWNCMD` / powerdown flag. Slaves must be on the LAN/Tailnet
  only.
- Firewall: allow the NUT port (default `3493`) only from the LAN/Tailnet
  sources that need it; block it from anywhere else.

> **Security warning.** `upsd` must never be exposed beyond the LAN/Tailnet
> unauthenticated. The NUT protocol's auth is a shared password, not
> strong authentication; treat the NUT port as LAN-only, firewall it
> accordingly, and never publish it to the internet.

## Enabling shutdown (separate authorisation)

Enabling `upsmon` shutdown for this device — `MONITOR ... master`,
`SHUTDOWNCMD`, powerdown flag — is a destructive-config step. It is NOT
done by this build, NOT done by the installer, and NOT done by the verify
mode. It needs Sherman's explicit go-ahead at deploy time, after the
stale behaviour above has been proven on the real host. Record the
decision and the exact config change in a new ADR when it happens; do
not silently enable it.

## Verify mode

`solix2nut verify-nut` writes a sample `.dev` file from fixture
fields, starts the real `dummy-ups` + `upsd` in a **sandbox** config
directory (`NUT_CONFPATH`, non-default port), queries the variables with
`upsc`, prints them as JSON, and stops both processes. It never touches
`/etc/nut` and never enables `upsmon` shutdown.

```bash
solix2nut verify-nut --dev-file /tmp/anker-verify.dev --port 34999 --maxage 5
```

The sandbox config, state dir, and any sandbox password are temporary
and removed afterwards (unless `--keep` is passed for inspection).
