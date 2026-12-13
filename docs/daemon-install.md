# Daemon install / service management

One command installs the daemon as a system service, modelled on
Homebridge's `hb-service`. The installer is `src/solix2nut/service.py`;
rendering is pure and fixture-tested in dry-run mode without touching
the real service manager.

## Commands

```bash
solix2nut install [--dry-run] [--service-name NAME] [--env-file PATH] [--working-dir PATH]
solix2nut uninstall [--dry-run]
solix2nut start | stop | restart | status
solix2nut logs [-n LINES]
solix2nut update [--dry-run] [--repo-dir PATH]
```

`install` creates the service definition for the host platform, sets
restart-on-failure, wires stdout/stderr to a log location the `logs`
command reads, enables start-on-boot, and starts the service immediately.
`uninstall` stops the service and removes the service definition, and
leaves data untouched (InfluxDB bucket, `.env` file) — it says so when
it runs. `update` pulls the new version (`git pull --ff-only`, refusing
on a dirty tree or a non-git directory) and restarts cleanly.

## Platforms

| Host | Service definition | Privileges | Log location |
|---|---|---|---|
| Linux (systemd) | `/etc/systemd/system/<name>.service` | Must run as root (`sudo`); without root it refuses clearly and writes nothing | `/var/log/<name>.log` (+ `journalctl -u <name>`) |
| macOS (launchd) | `~/Library/LaunchAgents/<name>.plist` (user agent), or `/Library/LaunchDaemons/` when run as root | No root needed for the user agent | `~/Library/Logs/<name>.log` |
| Unraid | **None** — detected and refused | — | `docker logs <container>` |

The systemd unit sets `Restart=on-failure`, `RestartSec=10`, and
`EnvironmentFile=-<env-file>` (the `-` prefix means a missing file does
not fail the unit — the daemon then runs in waiting mode). The launchd
plist sets `RunAtLoad` and `KeepAlive` (restart unless the exit was
clean). Both pass `--env-file` to the daemon so secrets stay in the
`.env` file, never in the unit/plist.

## Unraid

Unraid is NOT systemd. The installer detects Unraid (via
`/etc/unraid-version` or the OS release) and **refuses** to write a
systemd unit there, printing the Docker steps instead. The Unraid path
is a Docker container with `restart: unless-stopped` — see
[deploy/unraid/README.md](../deploy/unraid/README.md) and
[docker-compose.md](docker-compose.md). `update` on Unraid likewise
refuses with the rebuild instructions.

## Dry-run

`--dry-run` renders the exact unit/plist and lists every action without
writing anything or calling the service manager:

```bash
solix2nut install --dry-run
solix2nut uninstall --dry-run
solix2nut update --dry-run
```

Dry-run rendering for Linux, macOS, and Unraid fixtures is covered by
`tests/test_service.py` (correct unit/plist per platform; uninstall
dry-run shows exactly what would be removed).

## Logs

```bash
solix2nut logs
solix2nut logs -n 200
```

On systemd it prefers `journalctl -u <name>` and falls back to the log
file; on launchd it tails the log file; on Unraid it runs
`docker logs` for the container and otherwise prints the Docker steps.
