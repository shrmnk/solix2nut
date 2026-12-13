import json
import threading
import unittest
import urllib.request

from fakes import EMPTY_CSV, FakeInfluxServer, LATEST_CSV, RANGE_CSV
from solix2nut.api_server import create_server
from solix2nut.config import Config
from solix2nut.state import PollerState
from solix2nut.store import InfluxDBStore


def _make_api(server, retention_days=45):
    config = Config(influxdb_url=server.url, influxdb_token="fake-token",
                    influxdb_org="fake-org", influxdb_bucket="test-bucket",
                    device_sn="TESTSN0000", api_token="test-api-token",
                    retention_days=retention_days)
    store = InfluxDBStore(config)
    store.set_device_sn("TESTSN0000")
    httpd = create_server(config, store, PollerState(), "127.0.0.1", 0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, "http://127.0.0.1:{}".format(httpd.server_address[1])


def _get(base, path, token=None):
    req = urllib.request.Request(base + path)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeInfluxServer(query_csv=LATEST_CSV)
        self.httpd, self.base = _make_api(self.server)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.server.stop()

    def test_auth_rejected_without_token(self):
        for path in ("/", "/health", "/api/v1/latest", "/api/v1/readings"):
            status, _ = _get(self.base, path)
            self.assertEqual(status, 401, path)
        status, _ = _get(self.base, "/api/v1/latest", token="wrong-token")
        self.assertEqual(status, 401)

    def test_root_is_plain_text_not_html(self):
        req = urllib.request.Request(self.base + "/")
        req.add_header("Authorization", "Bearer test-api-token")
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = resp.read().decode()
            self.assertIn("solix2nut", body)
            self.assertNotIn("<html", body.lower())

    def test_latest_shape(self):
        status, payload = _get(self.base, "/api/v1/latest",
                               token="test-api-token")
        self.assertEqual(status, 200)
        reading = payload["reading"]
        self.assertEqual(reading["soc_percent"], 62.0)
        self.assertEqual(reading["ac_input_watts"], 0.0)
        self.assertEqual(reading["ac_output_watts"], 150.0)
        self.assertEqual(reading["charge_state"], "discharging")
        self.assertEqual(reading["timestamp"], "2026-12-13T00:00:00Z")

    def test_health_reports_retention_configured_vs_actual(self):
        status, payload = _get(self.base, "/health", token="test-api-token")
        self.assertEqual(status, 200)
        self.assertEqual(payload["retention"]["configured_days"], 45)
        self.assertEqual(payload["retention"]["bucket_actual_days"], 45.0)
        self.assertFalse(payload["retention"]["drift"])
        self.assertTrue(payload["influxdb_reachable"])

    def test_range_and_empty_range(self):
        self.server.query_csv = RANGE_CSV
        status, payload = _get(
            self.base,
            "/api/v1/readings?from=2026-12-13T00:00:00Z&to=2026-12-13T02:00:00Z&window=5m",
            token="test-api-token")
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 2)
        self.assertEqual(payload["aggregate_window_seconds"], 300)
        self.assertEqual(payload["points"][0]["soc_percent"], 60.0)
        self.server.query_csv = EMPTY_CSV
        status, payload = _get(
            self.base,
            "/api/v1/readings?from=2026-12-13T00:00:00Z&to=2026-12-13T01:00:00Z",
            token="test-api-token")
        self.assertEqual(status, 200)
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["points"], [])

    def test_bad_range_rejected(self):
        status, payload = _get(
            self.base,
            "/api/v1/readings?from=2026-12-13T02:00:00Z&to=2026-12-13T01:00:00Z",
            token="test-api-token")
        self.assertEqual(status, 400)


class RetentionDriftTest(unittest.TestCase):
    def test_drift_visible_when_bucket_differs(self):
        server = FakeInfluxServer(query_csv=LATEST_CSV, retention_seconds=30 * 86400)
        try:
            httpd, base = _make_api(server, retention_days=45)
            try:
                _, payload = _get(base, "/health", token="test-api-token")
                self.assertEqual(payload["retention"]["bucket_actual_days"], 30.0)
                self.assertTrue(payload["retention"]["drift"])
            finally:
                httpd.shutdown()
                httpd.server_close()
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
