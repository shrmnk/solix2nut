import unittest

from solix2nut.store import (build_line_protocol, parse_flux_csv,
                                pivot_rows)
from fakes import (EMPTY_CSV, FakeInfluxServer, LATEST_CSV, RANGE_CSV)
from solix2nut.config import Config
from solix2nut.store import InfluxDBStore


def _config(server):
    config = Config(influxdb_url=server.url, influxdb_token="fake-token",
                    influxdb_org="fake-org", influxdb_bucket="test-bucket")
    return config


class LineProtocolTest(unittest.TestCase):
    def test_line_shape(self):
        line = build_line_protocol(
            {"soc_percent": 62.0, "working_status": 1,
             "charge_state": "discharging", "ac_output_power_switch": True},
            {"device_sn": "TESTSN0000", "station_model": "A1763"},
            1700000000)
        self.assertTrue(line.startswith("solix_reading,device_sn=TESTSN0000,"
                                        "station_model=A1763 "))
        self.assertIn("soc_percent=62.0", line)
        self.assertIn("working_status=1i", line)
        self.assertIn('charge_state="discharging"', line)
        self.assertIn("ac_output_power_switch=t", line)
        self.assertTrue(line.endswith(" 1700000000000000000"))

    def test_empty_fields_returns_none(self):
        self.assertIsNone(build_line_protocol({}, {"device_sn": "X"}, 1))


class FluxParseTest(unittest.TestCase):
    def test_latest_csv_pivots(self):
        rows = parse_flux_csv(LATEST_CSV)
        self.assertEqual(len(rows), 5)
        readings = pivot_rows(rows)
        self.assertEqual(len(readings), 1)
        self.assertEqual(readings[0]["soc_percent"], 62.0)
        self.assertEqual(readings[0]["charge_state"], "discharging")
        self.assertEqual(readings[0]["device_sn"], "TESTSN0000")

    def test_empty_csv_yields_no_rows(self):
        self.assertEqual(parse_flux_csv(EMPTY_CSV), [])


class StoreAgainstFakeTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeInfluxServer(query_csv=LATEST_CSV)
        self.store = InfluxDBStore(_config(self.server))
        self.store.set_device_sn("TESTSN0000")

    def tearDown(self):
        self.server.stop()

    def test_write_goes_to_fake_endpoint(self):
        ok = self.store.write_reading(
            {"soc_percent": 62.0}, {"device_sn": "TESTSN0000"}, 1700000000)
        self.assertTrue(ok)
        self.assertEqual(len(self.server.writes), 1)
        self.assertIn("solix_reading", self.server.writes[0])

    def test_latest_and_retention(self):
        reading = self.store.latest()
        self.assertIsNotNone(reading)
        self.assertEqual(reading["soc_percent"], 62.0)
        info = self.store.bucket_retention()
        self.assertEqual(info["days"], 45.0)
        self.assertFalse(info["infinite"])

    def test_range_aggregation_flux_contains_window(self):
        self.server.query_csv = RANGE_CSV
        rows = self.store.range_query("2026-12-13T00:00:00Z",
                                      "2026-12-13T02:00:00Z", 300)
        self.assertEqual(len(rows), 2)
        self.assertIn("aggregateWindow(every: 300s", self.server.queries[-1])
        self.assertIn("aggregateWindow", self.server.queries[-1])

    def test_ping(self):
        self.assertTrue(self.store.ping())


class StoreRefreshTest(unittest.TestCase):
    def test_refresh_from_config_replaces_endpoint_and_credentials(self):
        old = Config(device_sn="OLDSN0000", influxdb_url="http://old:8086",
                     influxdb_token="old-token", influxdb_org="old-org",
                     influxdb_bucket="old-bucket")
        store = InfluxDBStore(old)
        store.set_device_sn("OLDSN0000")
        request = store._request
        self.assertTrue(store.configured)
        new = Config(device_sn="NEWSN0000", influxdb_url="http://new:8086",
                     influxdb_token="new-token", influxdb_org="new-org",
                     influxdb_bucket="new-bucket")
        store.refresh_from_config(new)
        self.assertEqual(store.url, "http://new:8086")
        self.assertEqual(store.token, "new-token")
        self.assertEqual(store.org, "new-org")
        self.assertEqual(store.bucket, "new-bucket")
        self.assertEqual(store._current_sn(), "NEWSN0000")
        self.assertTrue(store.configured)
        self.assertIs(store._request, request)

    def test_refresh_to_empty_clears_configured(self):
        store = InfluxDBStore(Config(
            device_sn="TESTSN0000", influxdb_url="http://fake",
            influxdb_token="fake-token", influxdb_org="fake-org",
            influxdb_bucket="fake-bucket"))
        self.assertTrue(store.configured)
        store.refresh_from_config(Config(device_sn="TESTSN0000"))
        self.assertFalse(store.configured)
        self.assertEqual(store.url, "")
        self.assertEqual(store.token, "")


if __name__ == "__main__":
    unittest.main()
