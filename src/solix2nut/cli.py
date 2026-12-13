"""CLI: run (poller + API), api, mcp, and daemon service commands."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
import threading

from .config import load_config, load_dotenv_file
from .state import PollerState
from .store import InfluxDBStore

LOGGER = logging.getLogger(__name__)


def _setup_logging(level="INFO"):
    logging.basicConfig(
        level=getattr(logging, str(level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _add_common(parser):
    parser.add_argument("--env-file", default=None,
                        help="Path to a .env file to load (default: .env in cwd if present)")
    parser.add_argument("--working-dir", default=None,
                        help="Working directory (used by service installs)")
    parser.add_argument("--log-level", default="INFO")


def _load_env(args):
    if getattr(args, "env_file", None):
        load_dotenv_file(args.env_file)
    elif os.path.exists(".env"):
        load_dotenv_file(".env")
    if getattr(args, "working_dir", None):
        os.chdir(args.working_dir)


def _build_store_state(config):
    store = InfluxDBStore(config)
    store.set_device_sn(config.device_sn)
    return store, PollerState()


def _startup_config(args):
    """Load config with a fresh .env re-read + encrypted-store overlay.

    Docker restarts do not re-read --env-file, so the .env FILE is
    re-read here for DECRYPTION_KEY / store path, and the encrypted
    credential store is read fresh. Hand-edited changes to OTHER
    .env vars still need a container recreate.
    """
    from .config import apply_encrypted_credentials, reload_credential_env
    env_file = getattr(args, "env_file", None)
    if env_file:
        reload_credential_env(env_file)
    elif os.path.exists(".env"):
        reload_credential_env(".env")
    config = load_config()
    apply_encrypted_credentials(config)
    return config


def _announce_online(config, store, relay_publish=None):
    from .lifecycle import LifecycleAnnouncer
    announcer = LifecycleAnnouncer(config, store,
                                   relay_publish=relay_publish)
    announcer.announce_online()
    return announcer


def cmd_run(args):
    _load_env(args)
    _setup_logging(args.log_level)
    config = _startup_config(args)
    from .config import validate_config
    try:
        validate_config(config)
    except ValueError as exc:
        LOGGER.error("%s", exc)
        return 2
    from .actions import ActionsGate
    gate = ActionsGate(config.actions_gate_raw)
    LOGGER.info("%s", gate.mode_message())
    LOGGER.info("settings UI %s",
                "enabled" if config.settings_ui_enabled else "disabled")
    if config.actions_gate_present_but_off:
        LOGGER.warning(
            "WARNING: ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING is set to %r, "
            "which is not exactly 'true'; staying READ-ONLY. Remove it or "
            "set it to exactly 'true' to enable actions.",
            config.actions_gate_raw)
    LOGGER.info("solix2nut starting (stub-verified build; "
                "live verification owed)")
    LOGGER.info("config: %s", config.safe_summary())
    if not config.credentials_configured:
        LOGGER.info("Waiting for credentials: ANKER_EMAIL, ANKER_PASSWORD "
                    "and ANKER_DEVICE_SN are not all set. The poller stays "
                    "up and writes nothing in this mode.")
    store, state = _build_store_state(config)
    from .api_server import create_server
    from .poller import Poller
    poller = Poller(config, store, state)
    lifecycle = _announce_online(
        config, store, relay_publish=poller.relay.publish_status)
    server = create_server(config, store, state, lifecycle=lifecycle)
    api_thread = threading.Thread(target=server.serve_forever, daemon=True,
                                  name="http-api")
    api_thread.start()
    LOGGER.info("HTTP API listening on %s:%d (token auth on every endpoint)",
                config.api_host, config.api_port)

    def _on_signal(signum, frame):
        LOGGER.info("Signal %s received; shutting down", signum)
        poller.stop()
        server.shutdown()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)
    try:
        asyncio.run(poller.run_forever())
    finally:
        server.shutdown()
    return 0


def cmd_api(args):
    _load_env(args)
    _setup_logging(args.log_level)
    config = _startup_config(args)
    store, state = _build_store_state(config)
    _announce_online(config, store)
    from .api_server import serve_forever
    serve_forever(config, store, state)
    return 0


def cmd_mcp(args):
    _load_env(args)
    _setup_logging(args.log_level)
    config = _startup_config(args)
    store, state = _build_store_state(config)
    from .mcp_server import serve_stdio
    serve_stdio(store, state, config)
    return 0


def _installer(args):
    from .service import ServiceInstaller
    return ServiceInstaller(
        service_name=getattr(args, "service_name", "solix2nut"),
        env_file=getattr(args, "env_file", None),
        working_dir=getattr(args, "working_dir", None),
        repo_dir=getattr(args, "repo_dir", None) or os.getcwd())


def _print_result(ok, messages):
    for message in messages:
        print(message)
    return 0 if ok else 1


def cmd_install(args):
    installer = _installer(args)
    ok, messages = installer.install(dry_run=args.dry_run)
    return _print_result(ok, messages)


def cmd_uninstall(args):
    installer = _installer(args)
    ok, messages = installer.uninstall(dry_run=args.dry_run)
    return _print_result(ok, messages)


def cmd_service_action(args, verb):
    installer = _installer(args)
    ok, messages = installer.service_action(verb)
    return _print_result(ok, messages)


def cmd_logs(args):
    installer = _installer(args)
    ok, messages = installer.logs(lines=args.lines)
    return _print_result(ok, messages)


def cmd_update(args):
    installer = _installer(args)
    ok, messages = installer.update(dry_run=args.dry_run)
    return _print_result(ok, messages)


def cmd_verify_nut(args):
    from .verify_nut import main_verify
    return main_verify(args)


def _parse_action_params(raw_params):
    params = {}
    for item in raw_params or []:
        if "=" not in item:
            raise ValueError("parameter must be key=value: {!r}".format(item))
        key, value = item.split("=", 1)
        params[key.strip()] = value.strip()
    return params


async def _run_live_action(config, action, params, confirm):
    """Open a short-lived Anker session and execute one gated action."""
    from .actions import ActionExecutor, LibraryActionClient
    from .anker_client import _maybe_await
    import aiohttp
    from anker_solix_api import AnkerSolixApi
    async with aiohttp.ClientSession() as session:
        api = AnkerSolixApi(config.anker_email, config.anker_password,
                            config.anker_country, session, LOGGER)
        await _maybe_await(api.update_sites())
        await _maybe_await(api.get_bind_devices())
        devices = getattr(api, "devices", {}) or {}
        if config.device_sn not in devices:
            raise RuntimeError("device not found in Anker account device list")
        await _maybe_await(api.startMqttSession())
        try:
            from anker_solix_api import SolixMqttDeviceFactory
        except ImportError:
            from anker_solix_api.mqtt_device import SolixMqttDeviceFactory
        device = SolixMqttDeviceFactory(api, config.device_sn).create_device()
        executor = ActionExecutor(config, control_client=LibraryActionClient(device))
        return executor.execute(action, params, actor="cli", confirm=confirm)


def cmd_action(args):
    _load_env(args)
    _setup_logging(args.log_level)
    config = _startup_config(args)
    from .actions import ActionError, ActionExecutor, ActionsGate
    gate = ActionsGate(config.actions_gate_raw)
    print(gate.mode_message())
    if config.actions_gate_present_but_off:
        print("WARNING: gate value {!r} is not exactly 'true'; "
              "staying read-only.".format(config.actions_gate_raw))
    executor = ActionExecutor(config)
    try:
        params = _parse_action_params(args.param)
    except ValueError as exc:
        print("error: {}".format(exc))
        return 2
    if args.dry_run:
        try:
            result = executor.execute(args.action, params, actor="cli",
                                      confirm=args.confirm, dry_run=True)
        except ActionError as exc:
            print("rejected: {}".format(exc))
            return 2
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    if not gate.enabled:
        try:
            executor.execute(args.action, params, actor="cli",
                             confirm=args.confirm)
        except ActionError as exc:
            print("rejected: {}".format(exc))
            return 2
        return 2
    if not config.credentials_configured:
        executor.audit.write(args.action, params, "cli", "rejected",
                             reason="no Anker credentials configured")
        print("rejected: no Anker credentials configured")
        return 2
    try:
        result = asyncio.run(_run_live_action(
            config, args.action, params, args.confirm))
    except ActionError as exc:
        print("rejected: {}".format(exc))
        return 1
    except Exception as exc:
        executor.audit.write(args.action, params, "cli", "rejected",
                             reason="{}: {}".format(type(exc).__name__, exc))
        print("failed: {}: {}".format(type(exc).__name__, exc))
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="solix2nut",
        description="Read-only Anker SOLIX C1000 Gen 2 poller to InfluxDB 2.")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run poller + read-only HTTP API")
    _add_common(run_p)
    run_p.set_defaults(func=cmd_run)

    api_p = sub.add_parser("api", help="Run the read-only HTTP API only")
    _add_common(api_p)
    api_p.set_defaults(func=cmd_api)

    mcp_p = sub.add_parser("mcp", help="Run the MCP server over stdio")
    _add_common(mcp_p)
    mcp_p.set_defaults(func=cmd_mcp)

    for name, func in (("install", cmd_install), ("uninstall", cmd_uninstall),
                       ("update", cmd_update)):
        p = sub.add_parser(name, help="Daemon service: {}".format(name))
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--service-name", default="solix2nut")
        p.add_argument("--env-file", default=None)
        p.add_argument("--working-dir", default=None)
        p.add_argument("--repo-dir", default=None)
        p.set_defaults(func=func)

    for name, verb in (("start", "start"), ("stop", "stop"),
                       ("restart", "restart"), ("status", "status")):
        p = sub.add_parser(name, help="Daemon service: {}".format(name))
        p.add_argument("--service-name", default="solix2nut")
        p.set_defaults(func=lambda args, v=verb: cmd_service_action(args, v))

    logs_p = sub.add_parser("logs", help="Show service logs")
    logs_p.add_argument("--service-name", default="solix2nut")
    logs_p.add_argument("-n", "--lines", type=int, default=100)
    logs_p.set_defaults(func=cmd_logs)

    nut_p = sub.add_parser(
        "verify-nut",
        help="Sandbox check: write a sample .dev file and run the real "
             "dummy-ups + upsd against it (never touches /etc/nut)")
    nut_p.add_argument("--dev-file", required=True)
    nut_p.add_argument("--ups-name", default="anker-verify")
    nut_p.add_argument("--port", type=int, default=34999)
    nut_p.add_argument("--maxage", type=int, default=5)
    nut_p.add_argument("--conf-dir", default=None)
    nut_p.add_argument("--keep", action="store_true")
    nut_p.set_defaults(func=cmd_verify_nut)

    act_p = sub.add_parser(
        "action",
        help="Gated station action (read-only by default; see docs/actions.md)")
    _add_common(act_p)
    act_p.add_argument("action", help="Allowlisted action name")
    act_p.add_argument("--param", action="append", default=[],
                       help="Parameter as key=value (repeatable)")
    act_p.add_argument("--dry-run", action="store_true",
                       help="Validate and print what WOULD be sent; send nothing")
    act_p.add_argument("--confirm", action="store_true",
                       help="Per-invocation confirmation for destructive actions")
    act_p.set_defaults(func=cmd_action)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
