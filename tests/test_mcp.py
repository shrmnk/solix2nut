import json
import os
import subprocess
import sys
import unittest

from fakes import FakeInfluxServer, LATEST_CSV
from solix2nut.config import Config
from solix2nut.mcp_server import TOOLS, handle_request
from solix2nut.state import PollerState
from solix2nut.store import InfluxDBStore


def _env():
    return {"store": None, "state": PollerState(),
            "config": Config(device_model="A1763")}


class McpUnitTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeInfluxServer(query_csv=LATEST_CSV)
        config = Config(influxdb_url=self.server.url,
                        influxdb_token="fake-token", influxdb_org="fake-org",
                        influxdb_bucket="test-bucket", device_sn="TESTSN0000")
        self.store = InfluxDBStore(config)
        self.store.set_device_sn("TESTSN0000")
        self.state = PollerState()
        self.config = config

    def tearDown(self):
        self.server.stop()

    def test_tools_list_is_read_only_only(self):
        names = [t["name"] for t in TOOLS]
        self.assertEqual(names, ["get_latest_reading", "query_readings",
                                 "get_status"])
        response = handle_request({"jsonrpc": "2.0", "id": 1,
                                   "method": "tools/list"},
                                  self.store, self.state, self.config)
        self.assertEqual([t["name"] for t in response["result"]["tools"]], names)

    def test_latest_tool_matches_api_shape(self):
        response = handle_request(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": "get_latest_reading", "arguments": {}}},
            self.store, self.state, self.config)
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertEqual(payload["reading"]["soc_percent"], 62.0)
        self.assertEqual(payload["reading"]["charge_state"], "discharging")

    def test_status_tool_reports_retention(self):
        response = handle_request(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "get_status", "arguments": {}}},
            self.store, self.state, self.config)
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertEqual(payload["retention"]["configured_days"], 45)
        self.assertEqual(payload["retention"]["bucket_actual_days"], 45.0)

    def test_unknown_tool_errors(self):
        response = handle_request(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "delete_everything", "arguments": {}}},
            self.store, self.state, self.config)
        self.assertIn("error", response)


class McpStdioSmokeTest(unittest.TestCase):
    """End-to-end stdio smoke test against the fake InfluxDB backend."""

    def test_stdio_list_and_call_each_tool(self):
        server = FakeInfluxServer(query_csv=LATEST_CSV)
        try:
            root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
            env = dict(os.environ)
            env["PYTHONPATH"] = os.path.join(root, "src")
            env["INFLUXDB_URL"] = server.url
            env["INFLUXDB_TOKEN"] = "fake-token"
            env["INFLUXDB_ORG"] = "fake-org"
            env["INFLUXDB_BUCKET"] = "test-bucket"
            env["ANKER_DEVICE_SN"] = "TESTSN0000"
            proc = subprocess.Popen(
                [sys.executable, "-m", "solix2nut.cli", "mcp"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, cwd=root, env=env)
            requests = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "get_latest_reading", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                 "params": {"name": "query_readings",
                            "arguments": {"from": "2026-12-13T00:00:00Z",
                                          "to": "2026-12-13T02:00:00Z"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
                 "params": {"name": "get_status", "arguments": {}}},
            ]
            payload = "\n".join(json.dumps(r) for r in requests) + "\n"
            out, err = proc.communicate(input=payload, timeout=20)
            lines = [json.loads(line) for line in out.strip().splitlines()]
            self.assertEqual(len(lines), 5)
            tool_names = [t["name"] for t in lines[1]["result"]["tools"]]
            self.assertEqual(tool_names, ["get_latest_reading",
                                          "query_readings", "get_status"])
            for line in lines[2:]:
                text = json.loads(line["result"]["content"][0]["text"])
                self.assertIsInstance(text, dict)
            self.assertEqual(
                json.loads(lines[2]["result"]["content"][0]["text"])
                ["reading"]["soc_percent"], 62.0)
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
