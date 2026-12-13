import logging
import unittest

from fakes import FakeInfluxServer, LATEST_CSV
from solix2nut.config import Config
from solix2nut.poller import Poller
from solix2nut.state import PollerState
from solix2nut.store import InfluxDBStore


class DegradationTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeInfluxServer(query_csv=LATEST_CSV)
        self.server.fail_writes = True
        config = Config(influxdb_url=self.server.url,
                        influxdb_token="fake-token", influxdb_org="fake-org",
                        influxdb_bucket="test-bucket",
                        device_sn="TESTSN0000", min_interval_seconds=0,
                        buffer_max_points=3)
        self.store = InfluxDBStore(config)
        self.store.set_device_sn("TESTSN0000")
        self.poller = Poller(config, self.store, PollerState())

    def tearDown(self):
        self.server.stop()

    def _reading(self, soc):
        return {"battery_soc": soc, "ac_input_power": 0,
                "ac_output_power": 10, "working_status": 1}

    def test_buffer_bounded_drops_oldest_and_logs_gap(self):
        with self.assertLogs("solix2nut.poller", level="WARNING") as logs:
            for index, soc in enumerate((60, 59, 58, 57, 56)):
                self.poller.handle_reading(
                    self._reading(soc), 1700000000 + index * 61)
        self.assertEqual(len(self.poller.buffer), 3)
        self.assertEqual(self.poller.buffer.dropped, 2)
        self.assertTrue(any("buffering" in line for line in logs.output))
        self.assertEqual(self.server.writes, [])

    def test_flush_on_recovery(self):
        for index, soc in enumerate((60, 59, 58)):
            self.poller.handle_reading(
                self._reading(soc), 1700000000 + index * 61)
        self.assertEqual(len(self.poller.buffer), 3)
        self.server.fail_writes = False
        self.poller.handle_reading(self._reading(57), 1700000000 + 3 * 61)
        total_lines = sum(len(w.splitlines()) for w in self.server.writes)
        self.assertEqual(total_lines, 4)  # 1 new + 3 buffered
        self.assertEqual(len(self.poller.buffer), 0)


if __name__ == "__main__":
    unittest.main()
