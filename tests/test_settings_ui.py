import http.client
import json
import os
import stat
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

from solix2nut.api_server import SETTINGS_COOKIE_NAME, create_server
from solix2nut.config import (
    Config,
    apply_encrypted_credentials,
    load_config,
    reload_credential_env,
)
from solix2nut.credential_store import (
    CREDENTIAL_KEYS,
    decrypt_credentials,
    encrypt_credentials,
    generate_decryption_key,
    load_store_values,
    resolve_credentials,
    save_credentials,
    update_env_file,
)
from solix2nut.lifecycle import LifecycleAnnouncer, build_event_line
from solix2nut.settings_ui import SettingsService
from solix2nut.state import PollerState
from solix2nut.store import InfluxDBStore

TOKEN = "test-api-token-value"
FAKES = {
    "ANKER_EMAIL": "fake-owner@example.invalid",
    "ANKER_PASSWORD": "fake-anker-password-123",
    "ANKER_COUNTRY": "SG",
    "ANKER_DEVICE_SN": "FAKESERIAL0001",
    "INFLUXDB_URL": "http://fake-influx:8086",
    "INFLUXDB_TOKEN": "fake-influx-token-456",
    "INFLUXDB_ORG": "fake-org",
    "INFLUXDB_BUCKET": "fake-bucket",
}


def _write_env(directory, lines):
    path = os.path.join(directory, ".env")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("".join(lines))
    return path


class FakeLifecycle:
    def __init__(self, fail=False):
        self.restart_calls = []
        self.fail = fail

    def record_restart(self, reason):
        if self.fail:
            raise RuntimeError("fake lifecycle failure")
        self.restart_calls.append(reason)
        return {"event": "restarting", "reason": reason}

    def announce_online(self):
        return None


class FakeEventStore:
    def __init__(self, fail=False):
        self.lines = []
        self.fail = fail

    def write_lines(self, lines, timeout=10):
        if self.fail:
            raise RuntimeError("fake influx failure")
        self.lines.extend(lines)
        return True


class CredentialStoreTest(unittest.TestCase):
    def test_round_trip(self):
        key = generate_decryption_key()
        blob = encrypt_credentials(key, FAKES)
        self.assertEqual(decrypt_credentials(key, blob), FAKES)
        self.assertNotIn(FAKES["ANKER_PASSWORD"].encode(), blob)
        self.assertNotIn(FAKES["INFLUXDB_TOKEN"].encode(), blob)

    def test_wrong_key_fails_closed(self):
        key = generate_decryption_key()
        blob = encrypt_credentials(key, FAKES)
        with tempfile.TemporaryDirectory() as tmp:
            store_path = os.path.join(tmp, "credentials.enc")
            with open(store_path, "wb") as fh:
                fh.write(blob)
            values, status = load_store_values(store_path, generate_decryption_key())
            self.assertEqual(status, "corrupt")
            resolved, flags = resolve_credentials(FAKES, values, status)
            self.assertEqual(resolved, {k: "" for k in CREDENTIAL_KEYS})
            self.assertTrue(flags["store_unreadable"])

    def test_tampered_blob_fails_closed(self):
        key = generate_decryption_key()
        blob = bytearray(encrypt_credentials(key, FAKES))
        blob[len(blob) // 2] ^= 0x01
        with tempfile.TemporaryDirectory() as tmp:
            store_path = os.path.join(tmp, "credentials.enc")
            with open(store_path, "wb") as fh:
                fh.write(bytes(blob))
            values, status = load_store_values(store_path, key)
            self.assertEqual(status, "corrupt")
            self.assertEqual(values, {})

    def test_missing_key_with_store_fails_closed(self):
        key = generate_decryption_key()
        with tempfile.TemporaryDirectory() as tmp:
            store_path = os.path.join(tmp, "credentials.enc")
            with open(store_path, "wb") as fh:
                fh.write(encrypt_credentials(key, FAKES))
            values, status = load_store_values(store_path, "")
            self.assertEqual(status, "no_key")
            resolved, _ = resolve_credentials(FAKES, values, status)
            self.assertEqual(resolved, {k: "" for k in CREDENTIAL_KEYS})

    def test_store_wins_over_plaintext_with_warning(self):
        key = generate_decryption_key()
        plaintext = dict(FAKES)
        plaintext["ANKER_PASSWORD"] = "old-plaintext-password"
        resolved, flags = resolve_credentials(
            plaintext, FAKES, "ok")
        self.assertEqual(resolved["ANKER_PASSWORD"], FAKES["ANKER_PASSWORD"])
        self.assertTrue(flags["store_wins_warning"])
        self.assertTrue(flags["plaintext_warning"])

    def test_update_env_file_preserves_comments_and_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, ".env")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("# a comment\nFOO=bar\nANKER_EMAIL=\n\n# tail\n")
            update_env_file(path, {"ANKER_EMAIL": "a@b.invalid", "NEW_KEY": "x"})
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("# a comment\nFOO=bar\nANKER_EMAIL=a@b.invalid\n\n# tail\n",
                          text)
            self.assertIn("NEW_KEY=x", text)
            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode, 0o600)

    def test_update_env_file_falls_back_to_direct_write(self):
        # Bind-mounted .env files (container /app/.env) live in a
        # directory the app user cannot write, so mkstemp in that
        # directory fails; the write must still reach the file.
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_env(tmp, ["SETTINGS_UI=false\n", "# comment\n"])
            original_mkstemp = tempfile.mkstemp
            def _failing_mkstemp(*args, **kwargs):
                raise PermissionError("read-only directory")
            tempfile.mkstemp = _failing_mkstemp
            try:
                update_env_file(path, {"SETTINGS_UI": "true"})
            finally:
                tempfile.mkstemp = original_mkstemp
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("SETTINGS_UI=true", text)
            self.assertIn("# comment", text)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
    def test_save_generates_key_migrates_and_blanks_plaintext(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = _write_env(tmp, [
                "# keep me\n",
                "FOO=bar\n",
                "ANKER_EMAIL={}\n".format(FAKES["ANKER_EMAIL"]),
                "ANKER_PASSWORD={}\n".format(FAKES["ANKER_PASSWORD"]),
                "ANKER_COUNTRY=SG\n",
                "ANKER_DEVICE_SN={}\n".format(FAKES["ANKER_DEVICE_SN"]),
                "INFLUXDB_URL={}\n".format(FAKES["INFLUXDB_URL"]),
                "INFLUXDB_TOKEN={}\n".format(FAKES["INFLUXDB_TOKEN"]),
                "INFLUXDB_ORG=fake-org\n",
                "INFLUXDB_BUCKET=fake-bucket\n",
            ])
            store_path = os.path.join(tmp, "data", "credentials.enc")
            presence, key_created = save_credentials(
                env_path, store_path, {"ANKER_PASSWORD": "new-fake-password-9"})
            self.assertTrue(key_created)
            self.assertTrue(all(presence.values()))
            with open(env_path, encoding="utf-8") as fh:
                env_text = fh.read()
            with open(store_path, "rb") as fh:
                store_bytes = fh.read()
            for secret in (FAKES["ANKER_PASSWORD"], FAKES["INFLUXDB_TOKEN"],
                           "new-fake-password-9", FAKES["ANKER_DEVICE_SN"]):
                self.assertNotIn(secret, env_text)
                self.assertNotIn(secret.encode(), store_bytes)
            self.assertIn("DECRYPTION_KEY=", env_text)
            self.assertIn("# keep me", env_text)
            self.assertIn("FOO=bar", env_text)
            self.assertIn("ANKER_PASSWORD=\n", env_text)
            self.assertEqual(stat.S_IMODE(os.stat(env_path).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(store_path).st_mode), 0o600)
            # Resolved values after migration: new password + old others.
            key = None
            for line in env_text.splitlines():
                if line.startswith("DECRYPTION_KEY="):
                    key = line.split("=", 1)[1].strip()
            values, status = load_store_values(store_path, key)
            self.assertEqual(status, "ok")
            self.assertEqual(values["ANKER_PASSWORD"], "new-fake-password-9")
            self.assertEqual(values["ANKER_EMAIL"], FAKES["ANKER_EMAIL"])

    def test_blank_fields_preserve_stored_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_path = _write_env(tmp, ["FOO=bar\n"])
            store_path = os.path.join(tmp, "credentials.enc")
            save_credentials(env_path, store_path, dict(FAKES))
            presence, _ = save_credentials(env_path, store_path,
                                           {"ANKER_EMAIL": "",
                                            "ANKER_PASSWORD": "  "})
            self.assertTrue(presence["ANKER_EMAIL"])
            key = [l.split("=", 1)[1] for l in open(env_path).read().splitlines()
                   if l.startswith("DECRYPTION_KEY=")][0]
            values, _ = load_store_values(store_path, key)
            self.assertEqual(values["ANKER_EMAIL"], FAKES["ANKER_EMAIL"])

    def test_plaintext_warning_logged(self):
        config = Config(anker_email=FAKES["ANKER_EMAIL"],
                        anker_password=FAKES["ANKER_PASSWORD"],
                        device_sn=FAKES["ANKER_DEVICE_SN"])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertLogs("solix2nut.config", level="WARNING") as logs:
                apply_encrypted_credentials(
                    config,
                    env_file_path=os.path.join(tmp, ".env"),
                    store_path=os.path.join(tmp, "credentials.enc"))
            self.assertTrue(any("plaintext credentials" in m for m in logs.output))
        self.assertEqual(config.anker_email, FAKES["ANKER_EMAIL"])

    def test_fresh_startup_loads_encrypted_store(self):
        # Simulate a restart: fresh process env from the .env FILE.
        with tempfile.TemporaryDirectory() as tmp:
            env_path = _write_env(tmp, ["SETTINGS_UI=false\n"])
            store_path = os.path.join(tmp, "credentials.enc")
            save_credentials(env_path, store_path, dict(FAKES))
            old_environ = dict(os.environ)
            try:
                for key in CREDENTIAL_KEYS:
                    os.environ.pop(key, None)
                os.environ.pop("DECRYPTION_KEY", None)
                reload_credential_env(env_path)
                config = load_config()
                apply_encrypted_credentials(
                    config, env_file_path=env_path, store_path=store_path)
                self.assertEqual(config.anker_email, FAKES["ANKER_EMAIL"])
                self.assertEqual(config.anker_password, FAKES["ANKER_PASSWORD"])
                self.assertEqual(config.device_sn, FAKES["ANKER_DEVICE_SN"])
                self.assertEqual(config.influxdb_token, FAKES["INFLUXDB_TOKEN"])
                self.assertTrue(config.credentials_configured)
            finally:
                os.environ.clear()
                os.environ.update(old_environ)


def _request(base, method, path, token=None, body=None, form=False):
    url = base + path
    data = None
    headers = {}
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode(), resp.headers.get_content_type()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(), exc.headers.get_content_type()


class SettingsApiTest(unittest.TestCase):
    def _make_server(self, env_lines, ui_enabled=True):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env_path = _write_env(self.tmp.name, env_lines)
        store_path = os.path.join(self.tmp.name, "data", "credentials.enc")
        config = Config(
            api_token=TOKEN,
            settings_ui_enabled=ui_enabled,
            decryption_key="",
            credentials_store_file=store_path,
            settings_env_file=env_path)
        self.lifecycle = FakeLifecycle()
        self.exit_event = threading.Event()
        self.exit_calls = []

        def _exit():
            self.exit_calls.append(True)
            self.exit_event.set()

        store = InfluxDBStore(Config())
        service = SettingsService(config, env_file_path=env_path,
                                  store_path=store_path)
        httpd = create_server(config, store, PollerState(), "127.0.0.1", 0,
                              settings_service=service,
                              lifecycle=self.lifecycle,
                              exit_func=_exit)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.shutdown)
        self.addCleanup(httpd.server_close)
        return httpd, "http://127.0.0.1:{}".format(httpd.server_address[1]), env_path, store_path

    def test_gate_off_404s_with_token(self):
        _, base, _, _ = self._make_server(["SETTINGS_UI=false\n"], ui_enabled=False)
        for method, path in (("GET", "/settings"), ("GET", "/settings/status"),
                             ("POST", "/settings"), ("POST", "/restart")):
            status, _, _ = _request(base, method, path, token=TOKEN, body={})
            self.assertEqual(status, 404, (method, path))

    def test_gate_on_no_token_401(self):
        _, base, _, _ = self._make_server(["SETTINGS_UI=true\n"])
        for method, path in (("GET", "/settings"), ("GET", "/settings/status"),
                             ("POST", "/settings"), ("POST", "/settings/disable"),
                             ("POST", "/restart")):
            status, _, _ = _request(base, method, path, body={})
            self.assertEqual(status, 401, (method, path))

    def test_page_serves_without_values_and_shows_banner_when_complete(self):
        _, base, _, _ = self._make_server([
            "SETTINGS_UI=true\n",
            "ANKER_EMAIL={}\n".format(FAKES["ANKER_EMAIL"]),
            "ANKER_PASSWORD={}\n".format(FAKES["ANKER_PASSWORD"]),
            "ANKER_DEVICE_SN={}\n".format(FAKES["ANKER_DEVICE_SN"]),
        ])
        status, body, ctype = _request(base, "GET", "/settings", token=TOKEN)
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn("Turn the settings UI off now", body)
        self.assertIn("Helvetica", body)
        self.assertNotIn("Times New Roman", body)
        for secret in (FAKES["ANKER_EMAIL"], FAKES["ANKER_PASSWORD"],
                       FAKES["ANKER_DEVICE_SN"]):
            self.assertNotIn(secret, body)
        self.assertIn("Set", body)

    def test_banner_hidden_when_any_anker_field_missing(self):
        _, base, _, _ = self._make_server([
            "SETTINGS_UI=true\n",
            "ANKER_EMAIL={}\n".format(FAKES["ANKER_EMAIL"]),
            "ANKER_PASSWORD={}\n".format(FAKES["ANKER_PASSWORD"]),
        ])
        _, body, _ = _request(base, "GET", "/settings", token=TOKEN)
        self.assertNotIn("Turn the settings UI off now", body)

    def test_status_presence_only(self):
        _, base, _, _ = self._make_server([
            "SETTINGS_UI=true\n",
            "ANKER_EMAIL={}\n".format(FAKES["ANKER_EMAIL"]),
        ])
        status, body, _ = _request(base, "GET", "/settings/status", token=TOKEN)
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertTrue(payload["settings_ui_enabled"])
        self.assertTrue(payload["fields"]["ANKER_EMAIL"])
        self.assertFalse(payload["fields"]["ANKER_PASSWORD"])
        for secret in FAKES.values():
            self.assertNotIn(secret, body)

    def test_save_json_encrypts_and_reports_restart(self):
        _, base, env_path, store_path = self._make_server(["SETTINGS_UI=true\n"])
        status, body, _ = _request(base, "POST", "/settings", token=TOKEN,
                                   body=dict(FAKES))
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertTrue(payload["saved"])
        self.assertTrue(payload["restart_required"])
        self.assertIn("/restart", payload["restart_endpoint"])
        for secret in FAKES.values():
            self.assertNotIn(secret, body)
        with open(store_path, "rb") as fh:
            self.assertNotIn(FAKES["ANKER_PASSWORD"].encode(), fh.read())
        with open(env_path, encoding="utf-8") as fh:
            env_text = fh.read()
        self.assertIn("DECRYPTION_KEY=", env_text)
        self.assertNotIn(FAKES["ANKER_PASSWORD"], env_text)
        self.assertNotIn(FAKES["INFLUXDB_TOKEN"], env_text)

    def test_save_form_returns_restart_notice_page(self):
        _, base, _, _ = self._make_server(["SETTINGS_UI=true\n"])
        status, body, ctype = _request(base, "POST", "/settings", token=TOKEN,
                                       body=dict(FAKES), form=True)
        self.assertEqual(status, 200)
        self.assertIn("text/html", ctype)
        self.assertIn("Restart required", body)
        # Country code "SG" is a visible placeholder, not a stored value;
        # assert only the genuinely secret/identifying values are absent.
        for secret in (FAKES["ANKER_EMAIL"], FAKES["ANKER_PASSWORD"],
                       FAKES["ANKER_DEVICE_SN"], FAKES["INFLUXDB_TOKEN"],
                       FAKES["INFLUXDB_URL"], FAKES["INFLUXDB_BUCKET"]):
            self.assertNotIn(secret, body)

    def test_disable_requires_confirmation(self):
        _, base, _, _ = self._make_server(["SETTINGS_UI=true\n"])
        status, _, _ = _request(base, "POST", "/settings/disable",
                                token=TOKEN, body={})
        self.assertEqual(status, 400)
        status, _, _ = _request(base, "POST", "/settings/disable",
                                token=TOKEN, body={"confirm": True})
        self.assertEqual(status, 200)
        status, _, _ = _request(base, "GET", "/settings", token=TOKEN)
        self.assertEqual(status, 404)

    def test_disable_preserves_credentials_and_env(self):
        _, base, env_path, store_path = self._make_server(["SETTINGS_UI=true\n"])
        _request(base, "POST", "/settings", token=TOKEN, body=dict(FAKES))
        with open(store_path, "rb") as fh:
            before = fh.read()
        status, _, _ = _request(base, "POST", "/settings/disable",
                                token=TOKEN, body={"confirm": "true"})
        self.assertEqual(status, 200)
        with open(store_path, "rb") as fh:
            self.assertEqual(fh.read(), before)
        with open(env_path, encoding="utf-8") as fh:
            env_text = fh.read()
        self.assertIn("SETTINGS_UI=false", env_text)
        self.assertIn("DECRYPTION_KEY=", env_text)

    def test_restart_requires_confirm_and_records_event(self):
        _, base, _, _ = self._make_server(["SETTINGS_UI=true\n"])
        status, _, _ = _request(base, "POST", "/restart", token=TOKEN, body={})
        self.assertEqual(status, 400)
        status, body, _ = _request(base, "POST", "/restart", token=TOKEN,
                                  body={"confirm": True,
                                        "reason": "credentials saved"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["reason"], "credentials saved")
        self.assertEqual(self.lifecycle.restart_calls, ["credentials saved"])
        self.assertTrue(self.exit_event.wait(timeout=2))
        self.assertEqual(len(self.exit_calls), 1)

    def test_restart_reason_capped_and_control_chars_rejected(self):
        _, base, _, _ = self._make_server(["SETTINGS_UI=true\n"])
        status, _, _ = _request(base, "POST", "/restart", token=TOKEN,
                                body={"confirm": True, "reason": "bad\x01reason"})
        self.assertEqual(status, 400)
        status, body, _ = _request(base, "POST", "/restart", token=TOKEN,
                                  body={"confirm": True, "reason": "x" * 500})
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["reason"]), 200)

    def test_restart_still_exits_when_event_recording_fails(self):
        _, base, _, _ = self._make_server(["SETTINGS_UI=true\n"])
        self.lifecycle.fail = True
        status, _, _ = _request(base, "POST", "/restart", token=TOKEN,
                                body={"confirm": True})
        self.assertEqual(status, 200)
        self.assertTrue(self.exit_event.wait(timeout=2))

    def test_restart_not_in_mcp_tools(self):
        from solix2nut.mcp_server import TOOLS
        names = [t["name"] for t in TOOLS]
        self.assertNotIn("restart", names)
        self.assertNotIn("settings", names)


class LifecycleTest(unittest.TestCase):
    def test_online_announcement_no_secrets_and_failure_safe(self):
        relay_payloads = []
        store = FakeEventStore()
        config = Config(anker_password="fake-secret-pw",
                        influxdb_token="fake-secret-tok")
        announcer = LifecycleAnnouncer(config, store,
                                       relay_publish=relay_payloads.append)
        announcer.announce_online()
        self.assertEqual(len(store.lines), 1)
        self.assertIn("solix_event", store.lines[0])
        self.assertIn("type=online", store.lines[0])
        self.assertNotIn("fake-secret-pw", store.lines[0])
        self.assertEqual(relay_payloads[0]["event"], "online")
        self.assertIn("timestamp", relay_payloads[0])
        self.assertNotIn("fake-secret-tok", json.dumps(relay_payloads[0]))
        # Failures never block.
        failing = LifecycleAnnouncer(config, FakeEventStore(fail=True),
                                     relay_publish=lambda p: (_ for _ in ()).throw(
                                         RuntimeError("relay down")))
        failing.announce_online()
        failing.record_restart("why")

    def test_restart_event_line_shape(self):
        store = FakeEventStore()
        announcer = LifecycleAnnouncer(Config(), store)
        payload = announcer.record_restart("credentials saved")
        self.assertEqual(payload["event"], "restarting")
        self.assertEqual(payload["reason"], "credentials saved")
        line = store.lines[0]
        self.assertIn("type=restart", line)
        self.assertIn('reason="credentials saved"', line)
        parsed = build_event_line("restart", {"event": "restarting",
                                              "reason": "a b",
                                              "read_only": True}, 1000.0)
        self.assertTrue(parsed.startswith("solix_event,type=restart "))

    def test_event_line_never_empty(self):
        self.assertIsNone(build_event_line("online", {}, 1.0))


def _raw_request(base, method, path, token=None, cookie=None, body=None,
                 form=False, headers=None):
    """Full-control request: no redirect following, headers visible."""
    target = urllib.parse.urlparse(base)
    conn = http.client.HTTPConnection(target.hostname, target.port, timeout=5)
    hdrs = dict(headers or {})
    if token:
        hdrs["Authorization"] = "Bearer " + token
    if cookie:
        hdrs["Cookie"] = cookie
    data = None
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=hdrs)
    resp = conn.getresponse()
    payload = resp.read().decode()
    out = {key.lower(): value for key, value in resp.getheaders()}
    status = resp.status
    conn.close()
    return status, payload, out


def _cookie_header(set_cookie):
    return set_cookie.split(";", 1)[0].strip()


class BrowserAuthTest(unittest.TestCase):
    def _make_server(self, env_lines, ui_enabled=True):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        env_path = _write_env(self.tmp.name, env_lines)
        store_path = os.path.join(self.tmp.name, "data", "credentials.enc")
        config = Config(
            api_token=TOKEN,
            settings_ui_enabled=ui_enabled,
            decryption_key="",
            credentials_store_file=store_path,
            settings_env_file=env_path)
        self.lifecycle = FakeLifecycle()
        self.exit_event = threading.Event()
        self.exit_calls = []

        def _exit():
            self.exit_calls.append(True)
            self.exit_event.set()

        store = InfluxDBStore(Config())
        service = SettingsService(config, env_file_path=env_path,
                                  store_path=store_path)
        httpd = create_server(config, store, PollerState(), "127.0.0.1", 0,
                              settings_service=service,
                              lifecycle=self.lifecycle,
                              exit_func=_exit)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(httpd.shutdown)
        self.addCleanup(httpd.server_close)
        return httpd, "http://127.0.0.1:{}".format(httpd.server_address[1])

    def _login_cookie(self, base):
        status, _, headers = _raw_request(
            base, "POST", "/settings/auth", body={"api_token": TOKEN}, form=True)
        self.assertEqual(status, 303)
        self.assertEqual(headers.get("location"), "/settings")
        cookie = _cookie_header(headers["set-cookie"])
        self.assertTrue(cookie.startswith(SETTINGS_COOKIE_NAME + "="))
        return cookie

    def test_browser_get_settings_shows_token_form(self):
        _, base = self._make_server(["SETTINGS_UI=true\n"])
        status, body, headers = _raw_request(
            base, "GET", "/settings", headers={"Accept": "text/html"})
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn('action="/settings/auth"', body)
        self.assertIn('name="api_token"', body)
        self.assertIn('type="password"', body)
        self.assertNotIn("ANKER_EMAIL", body)
        self.assertNotIn(TOKEN, body)
        self.assertNotIn('"error"', body)

    def test_api_get_settings_without_credentials_stays_json_401(self):
        _, base = self._make_server(["SETTINGS_UI=true\n"])
        status, body, _ = _raw_request(base, "GET", "/settings")
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body), {"error": "unauthorized"})
        status, body, _ = _raw_request(
            base, "GET", "/settings", headers={"Accept": "application/json"})
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body), {"error": "unauthorized"})

    def test_wrong_credentials_presented_stay_json_401(self):
        _, base = self._make_server(["SETTINGS_UI=true\n"])
        html = {"Accept": "text/html"}
        status, body, _ = _raw_request(base, "GET", "/settings",
                                       token="wrong-token", headers=html)
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body), {"error": "unauthorized"})
        status, body, _ = _raw_request(
            base, "GET", "/settings",
            cookie=SETTINGS_COOKIE_NAME + "=wrong-value", headers=html)
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body), {"error": "unauthorized"})

    def test_auth_wrong_token_rerenders_form_without_cookie(self):
        _, base = self._make_server(["SETTINGS_UI=true\n"])
        status, body, headers = _raw_request(
            base, "POST", "/settings/auth",
            body={"api_token": "wrong-token"}, form=True)
        self.assertEqual(status, 401)
        self.assertIn("Token not accepted", body)
        self.assertIn('action="/settings/auth"', body)
        self.assertNotIn("set-cookie", headers)
        self.assertNotIn("wrong-token", body)

    def test_auth_correct_token_sets_cookie_and_redirects(self):
        _, base = self._make_server(["SETTINGS_UI=true\n"])
        status, body, headers = _raw_request(
            base, "POST", "/settings/auth",
            body={"api_token": TOKEN}, form=True)
        self.assertEqual(status, 303)
        self.assertEqual(headers.get("location"), "/settings")
        set_cookie = headers["set-cookie"]
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("Secure", set_cookie)
        self.assertIn("SameSite=Lax", set_cookie)
        self.assertIn("Path=/", set_cookie)
        self.assertNotIn(TOKEN, body)
        self.assertNotIn(TOKEN, headers.get("location", ""))
        cookie = _cookie_header(set_cookie)
        status, body, _ = _raw_request(base, "GET", "/settings", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertIn("Anker email", body)
        status, body, _ = _raw_request(base, "GET", "/settings/status",
                                       cookie=cookie)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["settings_ui_enabled"])

    def test_auth_accepts_json_body_with_token_field(self):
        _, base = self._make_server(["SETTINGS_UI=true\n"])
        status, _, headers = _raw_request(
            base, "POST", "/settings/auth", body={"token": TOKEN})
        self.assertEqual(status, 303)
        self.assertIn("set-cookie", headers)

    def test_auth_gate_off_404s(self):
        _, base = self._make_server(["SETTINGS_UI=false\n"], ui_enabled=False)
        status, _, _ = _raw_request(
            base, "POST", "/settings/auth",
            body={"api_token": TOKEN}, form=True)
        self.assertEqual(status, 404)

    def test_failed_auth_logs_no_token(self):
        _, base = self._make_server(["SETTINGS_UI=true\n"])
        with self.assertLogs("solix2nut.api_server", level="WARNING") as logs:
            _raw_request(base, "POST", "/settings/auth",
                         body={"api_token": "wrong-token"}, form=True)
        self.assertTrue(any("settings auth failed" in m for m in logs.output))
        self.assertNotIn("wrong-token", "\n".join(logs.output))

    def test_cookie_rejected_on_api_and_mcp(self):
        _, base = self._make_server(["SETTINGS_UI=true\n"])
        cookie = self._login_cookie(base)
        for method, path, body in (
                ("GET", "/health", None),
                ("GET", "/api/v1/latest", None),
                ("POST", "/mcp", {"jsonrpc": "2.0", "id": 1,
                                  "method": "tools/list", "params": {}})):
            status, _, _ = _raw_request(base, method, path, cookie=cookie,
                                        body=body)
            self.assertEqual(status, 401, (method, path))

    def test_cookie_save_and_restart_from_settings_forms(self):
        _, base = self._make_server(["SETTINGS_UI=true\n"])
        cookie = self._login_cookie(base)
        status, body, _ = _raw_request(base, "POST", "/settings", cookie=cookie,
                                       body=dict(FAKES), form=True)
        self.assertEqual(status, 200)
        self.assertIn("Restart required", body)
        status, body, _ = _raw_request(
            base, "POST", "/restart", cookie=cookie,
            body={"confirm": "true", "reason": "credentials saved"}, form=True)
        self.assertEqual(status, 200)
        self.assertIn("Restarting", body)
        self.assertEqual(self.lifecycle.restart_calls, ["credentials saved"])
        self.assertTrue(self.exit_event.wait(timeout=2))


if __name__ == "__main__":
    unittest.main()
