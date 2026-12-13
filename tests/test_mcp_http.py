"""MCP over Streamable HTTP: token auth, identical tools/shapes vs stdio,
localhost-only default bind. All against the fake InfluxDB backend."""
import json
import threading
import unittest
import urllib.error
import urllib.request

from fakes import FakeInfluxServer, LATEST_CSV
from solix2nut.api_server import create_server
from solix2nut.config import Config, load_config
from solix2nut.mcp_server import TOOLS, handle_request
from solix2nut.state import PollerState
from solix2nut.store import InfluxDBStore


def _make_server():
    fake = FakeInfluxServer(query_csv=LATEST_CSV)
    config = Config(influxdb_url=fake.url, influxdb_token="fake-token",
                    influxdb_org="fake-org", influxdb_bucket="test-bucket",
                    device_sn="TESTSN0000", api_token="test-api-token")
    store = InfluxDBStore(config)
    store.set_device_sn("TESTSN0000")
    state = PollerState()
    httpd = create_server(config, store, state, "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:{}".format(httpd.server_address[1])
    return fake, httpd, base, store, state, config


def _post_mcp(base, payload, token=None):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(base + "/mcp", data=data,
                                 headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode()
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, {"raw": body}


class McpHttpTest(unittest.TestCase):
    def setUp(self):
        self.fake, self.httpd, self.base, self.store, self.state, \
            self.config = _make_server()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.fake.stop()

    def test_unauthenticated_mcp_gets_401(self):
        status, _ = _post_mcp(self.base, {"jsonrpc": "2.0", "id": 1,
                                          "method": "tools/list"})
        self.assertEqual(status, 401)
        status, _ = _post_mcp(self.base, {"jsonrpc": "2.0", "id": 1,
                                          "method": "tools/list"},
                              token="wrong-token")
        self.assertEqual(status, 401)

    def test_get_mcp_is_post_only(self):
        req = urllib.request.Request(self.base + "/mcp")
        req.add_header("Authorization", "Bearer test-api-token")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 405)

    def test_tools_list_identical_to_stdio(self):
        status, payload = _post_mcp(
            self.base, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            token="test-api-token")
        self.assertEqual(status, 200)
        http_tools = payload["result"]["tools"]
        self.assertEqual([t["name"] for t in http_tools],
                         [t["name"] for t in TOOLS])
        self.assertEqual(http_tools, TOOLS)

    def test_tool_calls_same_shape_as_stdio(self):
        for tool, args in (("get_latest_reading", {}),
                           ("get_status", {})):
            status, http_payload = _post_mcp(
                self.base,
                {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                 "params": {"name": tool, "arguments": args}},
                token="test-api-token")
            self.assertEqual(status, 200)
            stdio_payload = handle_request(
                {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
                 "params": {"name": tool, "arguments": args}},
                self.store, self.state, self.config)
            # Ages are live floats: they legitimately differ between the
            # two calls. Compare shapes with age fields normalised.
            http_text = json.loads(
                http_payload["result"]["content"][0]["text"])
            stdio_text = json.loads(
                stdio_payload["result"]["content"][0]["text"])
            for payload in (http_text, stdio_text):
                for key in list(payload):
                    if key.endswith("_age_seconds"):
                        self.assertIsInstance(payload[key], (int, float, type(None)))
                        payload[key] = "AGE"
            self.assertEqual(http_text, stdio_text)
            self.assertEqual(http_payload["jsonrpc"], stdio_payload["jsonrpc"])
            self.assertEqual(http_payload["id"], stdio_payload["id"])

    def test_status_includes_modes_and_actions_flag(self):
        status, payload = _post_mcp(
            self.base,
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
             "params": {"name": "get_status", "arguments": {}}},
            token="test-api-token")
        self.assertEqual(status, 200)
        result = json.loads(payload["result"]["content"][0]["text"])
        self.assertEqual(result["actions_mode"], "disabled (read-only)")
        self.assertFalse(result["actions_enabled"])
        for key in ("webhooks_enabled", "ha_mqtt_enabled", "relay_enabled",
                    "nut_enabled", "latest_reading"):
            self.assertIn(key, result)

    def test_mcp_is_action_free(self):
        names = [t["name"] for t in TOOLS]
        for name in names:
            self.assertNotIn("action", name.lower())
            self.assertNotIn("set_", name)
            self.assertNotIn("control", name.lower())

    def test_localhost_bind_default(self):
        # The default bind is localhost-only; 0.0.0.0 requires an explicit
        # API_HOST decision (the Docker image sets it, scoped to the
        # container). Asserted on config + on the bound server address.
        config = load_config({})
        self.assertEqual(config.api_host, "127.0.0.1")
        default_httpd = create_server(self.config, self.store, self.state,
                                      None, 0)
        try:
            self.assertEqual(default_httpd.server_address[0], "127.0.0.1")
        finally:
            default_httpd.server_close()


if __name__ == "__main__":
    unittest.main()
