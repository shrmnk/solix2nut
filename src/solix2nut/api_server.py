"""Read-only HTTP API (stdlib only). Token auth on EVERY endpoint.

Endpoints:
  GET /                    plain-text root (token required)
  GET /health              service status (token required)
  GET /api/v1/latest       latest reading
  GET /api/v1/readings     time-range query; params from, to, window
  POST /mcp                MCP over Streamable HTTP: JSON-RPC 2.0, same
                           tools and shapes as the stdio MCP server.
                           Token auth required, like every endpoint.
                           GET /mcp is rejected (405, POST only).
  POST /api/v1/actions/<action>
                           DANGEROUS: gated control endpoint. Works ONLY when
                           ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING=true AND
                           token-authenticated; otherwise every attempt is
                           rejected and audited. See docs/actions.md.
  GET /settings            Settings UI page (ONE HTML page; gated by
                           SETTINGS_UI=true, token auth required).
  GET /settings/status     Presence-only settings status (JSON).
  POST /settings           Save credentials (encrypted store; gated).
  POST /settings/disable   Turn the settings UI off (confirm required).
  POST /restart            Restart the process (confirm required; gated
                           by SETTINGS_UI=true, NOT the actions gate;
                           never exposed via MCP). Records a restarting
                           lifecycle event, then exits so the supervisor
                           brings the process back.

No control or write endpoints exist in v1 besides the gated actions
endpoint, the settings UI (its own explicit gate), and /restart.
The root response is plain text; the settings page is the only HTML.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, parse_qsl, urlparse

from . import queries

LOGGER = logging.getLogger(__name__)


def parse_window(value):
    """Parse '300', '5m', '1h', '2d' into seconds. None -> None."""
    if value is None or value == "":
        return None
    text = str(value).strip().lower()
    multipliers = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    if text[-1] in multipliers and text[:-1].isdigit():
        return int(text[:-1]) * multipliers[text[-1]]
    if text.isdigit():
        return int(text)
    raise ValueError("invalid window: {!r}".format(value))


def parse_time(value, default):
    if value is None or value == "":
        return default
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _validate_reason(body):
    """Optional restart reason: trimmed, max 200 chars, no control chars."""
    reason = body.get("reason", "")
    if reason is None:
        reason = ""
    if not isinstance(reason, str):
        raise ValueError("reason must be a string")
    reason = reason.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in reason):
        raise ValueError("reason contains control characters")
    return reason[:200]


def _is_confirmed(body):
    value = body.get("confirm")
    return value is True or str(value).strip().lower() in ("true", "1", "on", "yes")


def _off_page(title, message):
    return ("<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<title>{}</title>\n"
            "<style>body{{font-family:Helvetica,Arial,sans-serif;"
            "margin:2em auto;max-width:560px;padding:0 1em}}</style>\n"
            "</head>\n<body>\n<h1>{}</h1>\n<p>{}</p>\n</body>\n</html>\n"
            ).format(title, title, message)


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "solix2nut/0.1.0"

    def log_message(self, fmt, *args):  # keep stdout clean; debug only
        LOGGER.debug(fmt, *args)

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, status, text):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, status, page):
        body = page.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        """Parse a JSON or form-encoded body into a flat dict."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        if not raw.strip():
            return {}, False
        content_type = (self.headers.get("Content-Type") or "").lower()
        if "application/x-www-form-urlencoded" in content_type:
            return dict(parse_qsl(raw, keep_blank_values=True)), True
        try:
            parsed = json.loads(raw)
        except ValueError:
            raise ValueError("invalid JSON body")
        if not isinstance(parsed, dict):
            raise ValueError("body must be a JSON object")
        return parsed, False

    def _settings_service(self):
        service = getattr(self.server, "settings_service", None)
        if service is not None:
            return service
        from .settings_ui import SettingsService
        config = self.server.config
        return SettingsService(
            config,
            env_file_path=config.settings_env_file or ".env",
            store_path=config.credentials_store_file)

    def _settings_enabled(self):
        return self._settings_service().enabled()

    def _settings_gate(self):
        """404 as if the UI does not exist when the gate is off."""
        if not self._settings_enabled():
            self._send_json(404, {"error": "not found"})
            return False
        return True

    def _authorized(self):
        expected = self.server.api_token or ""
        auth = self.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return False
        provided = auth[len("Bearer "):].strip()
        if not expected or not provided:
            return False
        return hmac.compare_digest(provided, expected)

    def do_GET(self):
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        parsed = urlparse(self.path)
        if parsed.path.rstrip("/") == "/mcp":
            self._send_json(405, {"error": "MCP over HTTP is POST only"})
            return
        params = parse_qs(parsed.query)
        try:
            if parsed.path == "/":
                self._send_text(200, "solix2nut ok\n")
            elif parsed.path == "/settings":
                if not self._settings_gate():
                    return
                self._send_html(200, self._settings_service().render_page())
            elif parsed.path == "/settings/status":
                if not self._settings_gate():
                    return
                self._send_json(200, self._settings_service().status_payload())
            elif parsed.path == "/health":
                payload = queries.service_status(
                    self.server.store, self.server.state, self.server.config)
                self._send_json(200, payload)
            elif parsed.path == "/api/v1/latest":
                self._send_json(200, queries.latest_reading(self.server.store))
            elif parsed.path == "/api/v1/readings":
                now = datetime.now(timezone.utc)
                start = parse_time(params.get("from", [None])[0],
                                   now - timedelta(hours=24))
                end = parse_time(params.get("to", [None])[0], now)
                if end <= start:
                    self._send_json(400, {"error": "to must be after from"})
                    return
                window = parse_window(params.get("window", [None])[0])
                if window is not None and window < 0:
                    self._send_json(400, {"error": "window must be >= 0"})
                    return
                payload = queries.range_readings(
                    self.server.store, _iso(start), _iso(end), window)
                self._send_json(200, payload)
            else:
                self._send_json(404, {"error": "not found"})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
        except Exception as exc:
            LOGGER.warning("API handler failed (%s)", type(exc).__name__)
            self._send_json(500, {"error": "internal error"})

    def do_POST(self):
        # MCP over Streamable HTTP: same read-only tools as stdio, same
        # shapes, token-authenticated. No action tools on either
        # transport, in either mode. (Local import: mcp_server imports
        # this module, so importing at module level would cycle.)
        parsed_mcp = urlparse(self.path)
        if parsed_mcp.path.rstrip("/") == "/mcp":
            if not self._authorized():
                self._send_json(401, {"error": "unauthorized"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            try:
                body = json.loads(
                    self.rfile.read(length).decode("utf-8") or "{}")
            except ValueError:
                self._send_json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                self._send_json(400, {"error": "body must be a JSON object"})
                return
            from .mcp_server import handle_request
            response = handle_request(
                body, self.server.store, self.server.state,
                self.server.config)
            if response is None:
                # JSON-RPC notification: no response body.
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self._send_json(200, response)
            return
        # Control endpoints ONLY: POST /api/v1/actions/<action>.
        # Token-authenticated, and additionally gated: the executor rejects
        # every attempt while the actions gate is off (audited). MCP has
        # no equivalent -- it stays read-only in both modes.
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return
        parsed = urlparse(self.path)
        # Settings UI routes (own explicit gate; re-read per request).
        if parsed.path in ("/settings", "/settings/status", "/settings/disable"):
            if not self._settings_gate():
                return
            if parsed.path == "/settings/status":
                self._send_json(404, {"error": "not found"})
                return
            service = self._settings_service()
            if parsed.path == "/settings/disable":
                try:
                    body, is_form = self._read_body()
                except ValueError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                from .settings_ui import SettingsSaveError
                try:
                    service.disable(body.get("confirm"))
                except SettingsSaveError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                if is_form:
                    self._send_html(200, _off_page(
                        "Settings UI off",
                        "The settings UI is now off. Your saved credentials "
                        "are untouched. To turn it back on, edit the .env "
                        "file to SETTINGS_UI=true and restart the app."))
                else:
                    self._send_json(200, {"settings_ui_enabled": False})
                return
            # POST /settings: save credentials.
            try:
                body, is_form = self._read_body()
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            from .settings_ui import RESTART_HINT, SettingsSaveError
            try:
                presence = service.save(body)
            except SettingsSaveError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            if is_form:
                self._send_html(200, service.render_page(
                    notice="Saved. Restart required: " + RESTART_HINT,
                    show_restart=True))
            else:
                self._send_json(200, {
                    "saved": True,
                    "restart_required": True,
                    "restart_hint": RESTART_HINT,
                    "restart_endpoint": "/restart",
                    "fields": presence,
                })
            return
        # POST /restart: gated by SETTINGS_UI (management surface), NOT
        # the station-actions gate; never exposed via MCP.
        if parsed.path.rstrip("/") == "/restart":
            if not self._settings_gate():
                return
            try:
                body, _is_form = self._read_body()
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            if not _is_confirmed(body):
                self._send_json(400, {"error": "confirmation required"})
                return
            try:
                reason = _validate_reason(body)
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
                return
            lifecycle = getattr(self.server, "lifecycle", None)
            if lifecycle is not None:
                try:
                    lifecycle.record_restart(reason)
                except Exception:
                    LOGGER.warning("restart event failed")
            self._send_json(200, {"restarting": True, "reason": reason})
            exit_func = getattr(self.server, "exit_func", None) or (
                lambda: os._exit(0))
            timer = threading.Timer(0.2, exit_func)
            timer.daemon = True
            timer.start()
            return
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "v1" \
                and parts[2] == "actions":
            self._send_json(404, {"error": "action name required"})
            return
        if len(parts) != 4 or parts[0] != "api" or parts[1] != "v1" \
                or parts[2] != "actions":
            self._send_json(404, {"error": "not found"})
            return
        action = parts[3]
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except ValueError:
            self._send_json(400, {"error": "invalid JSON body"})
            return
        if not isinstance(body, dict):
            self._send_json(400, {"error": "body must be a JSON object"})
            return
        params = body.get("params") or {}
        confirm = bool(body.get("confirm", False))
        from .actions import ActionError
        try:
            result = self.server.action_executor.execute(
                action, params, actor="api", confirm=confirm)
        except ActionError as exc:
            status = {"gate_disabled": 403, "no_backend": 503,
                      "confirmation_required": 400}.get(exc.code, 400)
            self._send_json(status, {"error": str(exc), "code": exc.code})
            return
        self._send_json(200, result)

    def do_PUT(self):
        self._send_json(404, {"error": "not found"})

    def do_DELETE(self):
        self._send_json(404, {"error": "not found"})


def create_server(config, store, state, host=None, port=None,
                  action_executor=None, settings_service=None,
                  lifecycle=None, exit_func=None):
    server = ThreadingHTTPServer(
        (host if host is not None else config.api_host,
         port if port is not None else config.api_port),
        ApiHandler)
    server.config = config
    server.store = store
    server.state = state
    server.api_token = config.api_token
    if action_executor is None:
        from .actions import ActionExecutor
        action_executor = ActionExecutor(config)
    server.action_executor = action_executor
    if lifecycle is None:
        from .lifecycle import LifecycleAnnouncer
        lifecycle = LifecycleAnnouncer(config, store)
    server.lifecycle = lifecycle
    server.exit_func = exit_func
    if settings_service is None:
        from .settings_ui import SettingsService
        settings_service = SettingsService(
            config,
            env_file_path=config.settings_env_file or ".env",
            store_path=config.credentials_store_file)
    server.settings_service = settings_service
    server.daemon_threads = True
    return server


def serve_forever(config, store, state):
    server = create_server(config, store, state)
    LOGGER.info("settings UI %s",
                "enabled" if config.settings_ui_enabled else "disabled")
    LOGGER.info("HTTP API listening on %s:%d", config.api_host, config.api_port)
    server.serve_forever()
