import json
import os
import tempfile
import threading
import unittest
import urllib.request

from solix2nut.actions import (ALLOWLIST, VERIFIED_A1763_CONTROLS,
                                  ActionError, ActionExecutor, ActionsGate,
                                  AuditLog, validate_params)
from solix2nut.config import Config
from solix2nut.mcp_server import TOOLS, handle_request


class FakeControlClient:
    def __init__(self):
        self.calls = []

    def call(self, action, typed_params):
        self.calls.append((action, dict(typed_params)))
        return {"called": action}


def _config(**overrides):
    kwargs = {"actions_gate_raw": ""}
    kwargs.update(overrides)
    return Config(**kwargs)


class GateTest(unittest.TestCase):
    def test_default_read_only(self):
        gate = ActionsGate("")
        self.assertFalse(gate.enabled)
        self.assertIn("DISABLED", gate.mode_message())

    def test_only_exact_true_enables(self):
        for raw in ("True", "TRUE", "1", "yes", " true", "true "):
            self.assertFalse(ActionsGate(raw).enabled, raw)
        self.assertTrue(ActionsGate("true").enabled)

    def test_allowlist_subset_of_verified_controls(self):
        for spec in ALLOWLIST.values():
            self.assertIn(spec["control"], VERIFIED_A1763_CONTROLS)
        # Polling triggers are NOT actions and must not be allowlisted.
        self.assertNotIn("status_request", ALLOWLIST)
        self.assertNotIn("realtime_trigger", ALLOWLIST)


class ValidationTest(unittest.TestCase):
    def test_valid_params(self):
        self.assertEqual(
            validate_params("ac_charge_limit", {"watts": 800}),
            {"watts": 800})
        self.assertEqual(
            validate_params("soc_limits", {"min_soc": 20, "max_soc": 80}),
            {"min_soc": 20, "max_soc": 80})

    def test_invalid_params_rejected(self):
        with self.assertRaises(ActionError):
            validate_params("ac_charge_limit", {"watts": 50})
        with self.assertRaises(ActionError):
            validate_params("ac_charge_limit", {"watts": 1300})
        with self.assertRaises(ActionError):
            validate_params("soc_limits", {"min_soc": 80, "max_soc": 20})
        with self.assertRaises(ActionError):
            validate_params("ac_output_switch", {"on": "maybe"})
        with self.assertRaises(ActionError):
            validate_params("ac_output_switch", {"on": True, "extra": 1})
        with self.assertRaises(ActionError):
            validate_params("self_destruct", {})

    def test_unknown_action_rejected(self):
        with self.assertRaises(ActionError):
            validate_params("raw_publish", {"topic": "x"})


class ExecutorTest(unittest.TestCase):
    def test_rejected_without_gate_and_with_wrong_values(self):
        for raw in ("", "True", "1", "yes"):
            with tempfile.TemporaryDirectory() as tmp:
                audit_path = os.path.join(tmp, "audit.log")
                executor = ActionExecutor(
                    _config(actions_gate_raw=raw),
                    control_client=FakeControlClient(),
                    audit=AuditLog(audit_path))
                with self.assertRaises(ActionError):
                    executor.execute("ac_output_switch", {"on": False},
                                     actor="cli", confirm=True)
                entries = [json.loads(line) for line in
                           open(audit_path, encoding="utf-8")]
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0]["result"], "rejected")
                self.assertEqual(entries[0]["actor"], "cli")

    def test_destructive_requires_confirmation(self):
        client = FakeControlClient()
        executor = ActionExecutor(_config(actions_gate_raw="true"),
                                  control_client=client)
        with self.assertRaises(ActionError):
            executor.execute("ac_output_switch", {"on": False}, actor="cli")
        self.assertEqual(client.calls, [])
        result = executor.execute("ac_output_switch", {"on": False},
                                  actor="cli", confirm=True)
        self.assertTrue(result["ok"])
        self.assertEqual(client.calls, [("ac_output_switch", {"on": False})])

    def test_gate_on_allowlisted_action_succeeds_against_fake(self):
        client = FakeControlClient()
        executor = ActionExecutor(_config(actions_gate_raw="true"),
                                  control_client=client)
        result = executor.execute("ac_charge_limit", {"watts": 800},
                                  actor="api")
        self.assertTrue(result["ok"])
        self.assertEqual(client.calls, [("ac_charge_limit", {"watts": 800})])

    def test_dry_run_sends_nothing_but_audits(self):
        client = FakeControlClient()
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = os.path.join(tmp, "audit.log")
            executor = ActionExecutor(
                _config(actions_gate_raw="true"), control_client=client,
                audit=AuditLog(audit_path))
            result = executor.execute("ac_charge_limit", {"watts": 800},
                                      actor="cli", dry_run=True)
            self.assertTrue(result["dry_run"])
            self.assertIn("would call", result["would_send"])
            self.assertEqual(client.calls, [])
            entries = [json.loads(line) for line in
                       open(audit_path, encoding="utf-8")]
            self.assertEqual(entries[0]["result"], "dry-run")

    def test_audit_never_contains_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = os.path.join(tmp, "audit.log")
            executor = ActionExecutor(
                _config(actions_gate_raw="true",
                        actions_audit_log=audit_path),
                control_client=FakeControlClient())
            executor.execute("ac_charge_limit", {"watts": 800}, actor="cli")
            content = open(audit_path, encoding="utf-8").read()
            self.assertNotIn("token", content.lower())
            self.assertIn("ac_charge_limit", content)

    def test_no_raw_publish_path_in_source(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        for dirpath, _, filenames in os.walk(os.path.join(root, "src")):
            for filename in filenames:
                if filename.endswith(".py"):
                    text = open(os.path.join(dirpath, filename),
                                encoding="utf-8").read()
                    self.assertNotIn("raw_publish", text, filename)
                    self.assertNotIn("raw_topic", text, filename)


class ApiActionTest(unittest.TestCase):
    def _post(self, base, path, body, token=None):
        data = json.dumps(body).encode()
        req = urllib.request.Request(base + path, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", "Bearer " + token)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def test_api_rejects_when_gate_off_and_accepts_when_on(self):
        from fakes import FakeInfluxServer, LATEST_CSV
        from solix2nut.api_server import create_server
        from solix2nut.state import PollerState
        from solix2nut.store import InfluxDBStore
        server = FakeInfluxServer(query_csv=LATEST_CSV)
        try:
            for raw, expected_status in (("", 403), ("true", 200)):
                config = Config(influxdb_url=server.url,
                                influxdb_token="fake-token",
                                influxdb_org="fake-org",
                                influxdb_bucket="test-bucket",
                                device_sn="TESTSN0000",
                                api_token="test-api-token",
                                actions_gate_raw=raw)
                store = InfluxDBStore(config)
                store.set_device_sn("TESTSN0000")
                client = FakeControlClient()
                executor = ActionExecutor(config, control_client=client)
                httpd = create_server(config, store, PollerState(),
                                      "127.0.0.1", 0,
                                      action_executor=executor)
                thread = threading.Thread(target=httpd.serve_forever,
                                          daemon=True)
                thread.start()
                try:
                    base = "http://127.0.0.1:{}".format(httpd.server_address[1])
                    status, payload = self._post(
                        base, "/api/v1/actions/ac_charge_limit",
                        {"params": {"watts": 800}}, token="test-api-token")
                    self.assertEqual(status, expected_status, payload)
                    if expected_status == 200:
                        self.assertTrue(payload["ok"])
                        self.assertEqual(
                            client.calls, [("ac_charge_limit", {"watts": 800})])
                    # No token -> 401 even with the gate on.
                    status, _ = self._post(
                        base, "/api/v1/actions/ac_charge_limit",
                        {"params": {"watts": 800}})
                    self.assertEqual(status, 401)
                finally:
                    httpd.shutdown()
                    httpd.server_close()
        finally:
            server.stop()


class McpActionFreeTest(unittest.TestCase):
    def test_tool_list_action_free_in_both_modes(self):
        from solix2nut.state import PollerState
        for raw in ("", "true"):
            config = Config(actions_gate_raw=raw)
            response = handle_request(
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                store=None, state=PollerState(), config=config)
            names = [t["name"] for t in response["result"]["tools"]]
            for name in names:
                self.assertNotIn("action", name)
                self.assertNotIn("control", name)
                self.assertNotIn("set_", name)
            self.assertEqual(names, ["get_latest_reading", "query_readings",
                                     "get_status"])


if __name__ == "__main__":
    unittest.main()
