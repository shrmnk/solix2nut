# 0001 — Language: Python + anker-solix-api

- **Date:** 2026-12-13
- **Status:** Accepted

## Context

The poller must talk to the Anker cloud (HTTPS login + MQTT stream with
payload handling) from a small daemon, using a maintained client rather
than reimplementing an unofficial protocol.

## Decision

Build in Python, using `anker-solix-api` (thomluther/anker-solix-api),
pinned to the exact git tag `v3.9.2` (commit `b307d03`, released
26 Nov 2026). Verified from the library's own source at that tag:

- There is **no PyPI package**; the README states no PyPI release is
  planned. Install from git / `pip install .` (Poetry >= 2.1 build).
  Main is ahead of 3.9.2 with unversioned changes — never pin main.
- Auth is compatible with a plain email/password owner account
  (country code selects the region endpoint); the login response is
  cached as plaintext JSON (authcache) — treated as a secret store.
- MQTT is subscribe-only in this build: endpoint + certificates come
  from the cloud `get_user_mqtt_info` call; the A1763 field map
  (`_A1763_0421`) provides SOC, AC in/out watts, and working status.
- Requires Python >= 3.12 (supported 3.12/3.13/3.14).

## Alternatives considered

- **Rust** (recorded evaluation): a good daemon language, but only a
  BLE-only crate exists and there is no cloud client; adopting it
  would mean reimplementing the cloud/MQTT client. Rejected for v1
  on reimplementation risk. Recorded as the brief's evaluation, not as
  newly verified fact; no crate name is asserted here.
- **JavaScript/TypeScript** (recorded evaluation): `@t21n/solix-api`,
  described as actively maintained with release 1.0.2 on 12 Dec 2026,
  but a thin cloud-API wrapper with no MQTT client. Rejected for v1
  for the same reason: the MQTT stream is the core of this poller.
  Recorded as the brief's evaluation, not as newly verified fact.
- A future port to another language is noted as possible, but is not
  planned and must re-verify the same library facts before proceeding.

## Consequences

- Docker image and dev environments use Python 3.13/3.14.
- The poller depends on an unofficial, unmaintained-by-Anker API that
  can break at any time; the subscribe-only design limits exposure.
- Live library behaviour (endpoint address, concurrent subscription,
  firmware-dependent cadence) remains unverified until a live run with
  operator-placed credentials.
