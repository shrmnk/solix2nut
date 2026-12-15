"""Settings UI: one dead-simple page, one form, token-authenticated.

Enabled ONLY when SETTINGS_UI is exactly the string "true" (re-read
from the .env file on every request, so the off-switch takes effect
on the next request without a restart). Every route requires the
existing API bearer token; no token is a 401 even when the UI is off.

The page never displays a stored value: fields show only a
set / not set indicator. Blank fields on save keep the stored value.
Saving writes the encrypted credential store (see credential_store)
and blanks plaintext credential fields in .env; it never hot-reloads
secrets — a restart is required, via POST /restart or by recreating
the container. No JavaScript, no external resources, plain inline
CSS, Helvetica/Arial sans-serif stack.
"""

from __future__ import annotations

import html
import logging

from .credential_store import (
    CREDENTIAL_KEYS,
    load_store_values,
    parse_env_file,
    presence_from_values,
    read_settings_ui_flag,
    resolve_credentials,
    save_credentials,
    set_settings_ui,
)

LOGGER = logging.getLogger(__name__)

# Form order, per the brief: Anker first, then InfluxDB.
FIELDS = (
    ("ANKER_EMAIL", "Anker email", "text", "owner@example.invalid"),
    ("ANKER_PASSWORD", "Anker password", "password", ""),
    ("ANKER_COUNTRY", "Country code", "text", "SG"),
    ("ANKER_DEVICE_SN", "Device serial", "text", ""),
    ("INFLUXDB_URL", "InfluxDB URL", "text", "http://<influxdb-host>:8086"),
    ("INFLUXDB_BUCKET", "InfluxDB bucket", "text", ""),
    ("INFLUXDB_ORG", "InfluxDB organisation", "text", ""),
    ("INFLUXDB_TOKEN", "InfluxDB token", "password", ""),
)

RESTART_HINT = ("Restart the app for saved credentials to take effect: "
                "use the restart button below, or run "
                "`docker restart solix2nut` (Docker) / `solix2nut restart` "
                "(service). Hand-edited .env changes still need a container "
                "recreate, because Docker does not re-read --env-file on "
                "restart.")

_STYLE = (
    "body{font-family:Helvetica,Arial,sans-serif;margin:2em auto;"
    "max-width:560px;padding:0 1em;color:#222;line-height:1.45}"
    "label{display:block;margin:1em 0 .25em;font-weight:bold}"
    "input[type=text],input[type=password]{width:100%;padding:.5em;"
    "font-size:1em;box-sizing:border-box}"
    ".status{font-weight:normal;color:#555;margin-left:.5em}"
    "button{font-size:1em;padding:.6em 1.2em;margin-top:1em;cursor:pointer}"
    ".notice{border:1px solid #888;padding:.75em 1em;margin:1em 0}"
    ".warning{border:2px solid #b00;background:#fee;padding:.75em 1em;"
    "margin:1em 0}"
    ".warning h2{margin-top:0;color:#900}"
    "p.hint{color:#555}"
)


class SettingsSaveError(Exception):
    """Save/disable failed; message is safe to show (no values)."""


def _escape(text):
    return html.escape(str(text), quote=True)


class SettingsService:
    def __init__(self, config, env_file_path=None, store_path=None):
        self.config = config
        self.env_file_path = env_file_path
        self.store_path = store_path

    def enabled(self):
        return read_settings_ui_flag(
            self.env_file_path, fallback=self.config.settings_ui_enabled)

    def _current(self):
        env_values = parse_env_file(self.env_file_path) if self.env_file_path else {}
        key = (self.config.decryption_key or "").strip() or (
            env_values.get("DECRYPTION_KEY", "") or "").strip()
        store_values, status = ({}, "absent"), "absent"
        if self.store_path:
            store_values, status = load_store_values(self.store_path, key)
        plaintext = {k: env_values.get(k, "") for k in CREDENTIAL_KEYS}
        resolved, flags = resolve_credentials(plaintext, store_values, status)
        presence = presence_from_values(resolved)
        return {
            "presence": presence,
            "decryption_key_set": bool(key),
            "store_present": status != "absent",
            "store_unreadable": status in ("no_key", "corrupt"),
            "plaintext_warning": flags["plaintext_warning"],
            "store_wins_warning": flags["store_wins_warning"],
            "resolved": resolved,
        }

    def status_payload(self):
        current = self._current()
        return {
            "settings_ui_enabled": True,
            "fields": current["presence"],
            "decryption_key_set": current["decryption_key_set"],
            "store_present": current["store_present"],
            "store_unreadable": current["store_unreadable"],
            "plaintext_credentials_present": current["plaintext_warning"],
            "restart_required_notice": RESTART_HINT,
        }

    def save(self, submitted):
        if not self.env_file_path or not self.store_path:
            raise SettingsSaveError("settings storage is not configured")
        cleaned = {}
        for field in CREDENTIAL_KEYS:
            value = submitted.get(field)
            if value is None:
                continue
            if not isinstance(value, str):
                raise SettingsSaveError("invalid value for {}".format(field))
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
                raise SettingsSaveError("invalid value for {}".format(field))
            cleaned[field] = value.strip()
        try:
            presence, _key_created = save_credentials(
                self.env_file_path, self.store_path, cleaned,
                existing_key=self.config.decryption_key)
        except Exception as exc:
            LOGGER.warning("settings save failed (%s)", type(exc).__name__)
            raise SettingsSaveError("could not save settings") from exc
        return presence

    def disable(self, confirm):
        confirmed = confirm is True or str(confirm).strip().lower() in (
            "true", "1", "on", "yes")
        if not confirmed:
            raise SettingsSaveError("confirmation required to turn off")
        if not self.env_file_path:
            raise SettingsSaveError("settings storage is not configured")
        try:
            set_settings_ui(self.env_file_path, False)
        except Exception as exc:
            LOGGER.warning("settings disable failed (%s)", type(exc).__name__)
            raise SettingsSaveError("could not turn off settings UI") from exc

    def render_page(self, notice=None, show_restart=False):
        current = self._current()
        presence = current["presence"]
        anker_complete = bool(
            presence["ANKER_EMAIL"] and presence["ANKER_PASSWORD"]
            and presence["ANKER_DEVICE_SN"])
        parts = ["<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n",
                 "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n",
                 "<title>solix2nut settings</title>\n",
                 "<style>{}</style>\n</head>\n<body>\n".format(_STYLE),
                 "<h1>solix2nut settings</h1>\n",
                 "<p>Credentials are stored encrypted and are never shown "
                 "here. Leave a field blank to keep its current value. "
                 "The decryption key lives in the .env file as "
                 "DECRYPTION_KEY (it is never displayed here). "
                 "After saving, restart the app for the new credentials "
                 "to take effect.</p>\n"]
        if notice:
            parts.append("<div class=\"notice\">{}</div>\n".format(_escape(notice)))
        if anker_complete:
            parts.append(
                "<div class=\"warning\">\n<h2>Turn the settings UI off now</h2>\n"
                "<p>Your Anker email, password, and device serial are saved "
                "and encrypted. While the settings UI stays enabled it is "
                "an open door to change them: turn it off now. Turning it "
                "off does not delete the saved credentials.</p>\n"
                "<p>To turn it back on later, edit the .env file to "
                "SETTINGS_UI=true and restart the app. There is no way back "
                "through this page once it is off.</p>\n"
                "<form method=\"post\" action=\"/settings/disable\">\n"
                "<label><input type=\"checkbox\" name=\"confirm\" value=\"true\"> "
                "Yes, turn the settings UI off</label>\n"
                "<button type=\"submit\">Turn settings UI off</button>\n"
                "</form>\n</div>\n")
        parts.append("<form method=\"post\" action=\"/settings\">\n")
        for key, label, kind, placeholder in FIELDS:
            state = "Set" if presence[key] else "Not set"
            ph = " placeholder=\"{}\"".format(_escape(placeholder)) if placeholder else ""
            autocomplete = (" autocomplete=\"off\"" if kind == "password"
                            else " autocomplete=\"off\"")
            parts.append(
                "<label>{}<span class=\"status\">{}</span></label>\n"
                "<input type=\"{}\" name=\"{}\"{}>\n".format(
                    _escape(label), state, kind, key, ph + autocomplete))
        parts.append("<button type=\"submit\">Save</button>\n</form>\n")
        if show_restart:
            parts.append(
                "<div class=\"notice\"><p><strong>Restart required.</strong> "
                "{}</p>\n"
                "<form method=\"post\" action=\"/restart\">\n"
                "<label>Reason (optional, shown in the restart event)</label>\n"
                "<input type=\"text\" name=\"reason\" maxlength=\"200\">\n"
                "<label><input type=\"checkbox\" name=\"confirm\" value=\"true\"> "
                "Yes, restart the app now</label>\n"
                "<button type=\"submit\">Restart</button>\n"
                "</form>\n</div>\n".format(_escape(RESTART_HINT)))
        parts.append("<p class=\"hint\">Keep this page on localhost or "
                     "tailnet-only (Tailscale Serve). Never expose it to "
                     "the public internet. See docs/settings-ui.md.</p>\n")
        parts.append("</body>\n</html>\n")
        return "".join(parts)


def render_token_form(message=None):
    """Token-entry page for unauthenticated browser requests.

    Shown instead of a JSON 401 when a browser (HTML Accept, no
    credentials presented) opens GET /settings. The submitted token
    is never echoed back; stored values are never rendered.
    """
    parts = ["<!DOCTYPE html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n",
             "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n",
             "<title>solix2nut settings</title>\n",
             "<style>{}</style>\n</head>\n<body>\n".format(_STYLE),
             "<h1>solix2nut settings</h1>\n",
             "<p>Enter the API token from the .env file to continue. "
             "The token is checked once and kept only as a session "
             "cookie for this page; it is never shown again.</p>\n"]
    if message:
        parts.append("<div class=\"notice\">{}</div>\n".format(_escape(message)))
    parts.append(
        "<form method=\"post\" action=\"/settings/auth\">\n"
        "<label>API token</label>\n"
        "<input type=\"password\" name=\"api_token\" autocomplete=\"off\">\n"
        "<button type=\"submit\">Continue</button>\n"
        "</form>\n")
    parts.append("<p class=\"hint\">Keep this page on localhost or "
                 "tailnet-only (Tailscale Serve). Never expose it to "
                 "the public internet. See docs/settings-ui.md.</p>\n")
    parts.append("</body>\n</html>\n")
    return "".join(parts)
