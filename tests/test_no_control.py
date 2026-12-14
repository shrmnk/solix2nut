import asyncio
import logging
import os
import tempfile
import time
import unittest
from unittest import mock

from solix2nut.config import Config
from solix2nut.credential_store import (
    parse_env_file,
    save_credentials,
)
from solix2nut.poller import Poller
from solix2nut.state import PollerState
from solix2nut.store import InfluxDBStore


class RecordingStore(InfluxDBStore):
    def __init__(self, config):
        super().__init__(config)
        self.lines = []

    def write_lines(self, lines, timeout=10):
        self.lines.extend(lines)
        return True


class StubAnkerFeed:
    """Fake subscribe-only feed. Records any control attempt as a failure."""

    def __init__(self, on_reading):
        self.on_reading = on_reading
        self.control_calls = []

    def publish(self, *args, **kwargs):
        self.control_calls.append("publish")

    def realtime_trigger(self, *args, **kwargs):
        self.control_calls.append("realtime_trigger")

    def status_request(self, *args, **kwargs):
        self.control_calls.append("status_request")

    def run_command(self, *args, **kwargs):
        self.control_calls.append("run_command")

    async def start(self):
        # Subscribe-only delivery: two readings, no control calls.
        self.on_reading({"battery_soc": 62, "ac_input_power": 0,
                         "ac_output_power": 150, "working_status": 1})
        self.on_reading({"battery_soc": 61, "ac_input_power": 0,
                         "ac_output_power": 150, "working_status": 1})


class NoControlTest(unittest.TestCase):
    def test_stub_feed_never_calls_control_methods(self):
        config = Config(device_sn="TESTSN0000", influxdb_url="http://fake",
                        influxdb_token="t", influxdb_org="o",
                        influxdb_bucket="b", min_interval_seconds=0)
        store = RecordingStore(config)
        poller = Poller(config, store, PollerState())
        feeds = []

        def factory(poller_obj, stop_event):
            feed = StubAnkerFeed(poller_obj.handle_reading)
            feeds.append(feed)

            class Adapter:
                async def start(self):
                    await feed.start()
            return Adapter()

        poller._adapter_factory = factory
        asyncio.run(self._run_once(poller))
        self.assertEqual(feeds[0].control_calls, [])
        self.assertTrue(store.lines)

    async def _run_once(self, poller):
        # The run loop re-reads env for credentials; give it fake ones so
        # the stub adapter is actually invoked.
        with mock.patch.dict(os.environ, {"ANKER_EMAIL": "fake",
                                         "ANKER_PASSWORD": "fake",
                                         "ANKER_DEVICE_SN": "TESTSN0000"}):
            task = asyncio.create_task(poller.run_forever())
            await asyncio.sleep(0.2)
            poller.stop()
            await asyncio.wait_for(task, timeout=5)

    def test_first_reading_and_first_write_logged_once(self):
        # ADR 0018 observability: the first reading and first write
        # each log exactly one INFO line per process start, so a
        # working stream is provable from logs without per-reading
        # spam. Two readings spaced past the 1s sampler floor both
        # emit, but the first-lines must appear once each.
        config = Config(device_sn="TESTSN0000", influxdb_url="http://fake",
                        influxdb_token="t", influxdb_org="o",
                        influxdb_bucket="b", min_interval_seconds=0)
        store = RecordingStore(config)
        poller = Poller(config, store, PollerState())
        feeds = []

        class SpacedFeed:
            def __init__(self, on_reading):
                self.on_reading = on_reading

            async def start(self):
                base = time.time()
                self.on_reading(
                    {"battery_soc": 62, "ac_input_power": 0,
                     "ac_output_power": 150, "working_status": 1},
                    timestamp_seconds=base)
                self.on_reading(
                    {"battery_soc": 61, "ac_input_power": 0,
                     "ac_output_power": 150, "working_status": 1},
                    timestamp_seconds=base + 2)

        def factory(poller_obj, stop_event):
            feed = SpacedFeed(poller_obj.handle_reading)
            feeds.append(feed)

            class Adapter:
                async def start(self):
                    await feed.start()
            return Adapter()

        poller._adapter_factory = factory
        with self.assertLogs("solix2nut.poller", level="INFO") as logs:
            asyncio.run(self._run_once(poller))
        combined = "\n".join(logs.output)
        self.assertEqual(combined.count("First MQTT reading received"), 1)
        self.assertEqual(combined.count("First InfluxDB write succeeded"), 1)
        self.assertEqual(len(store.lines), 2)

    def test_store_only_credentials_reach_poller_loop(self):
        # Regression: credentials saved via the settings UI live only
        # in the encrypted store (never in os.environ). The run loop
        # re-reads config itself, so it must apply the store overlay
        # or it waits for credentials forever despite a valid save.
        with tempfile.TemporaryDirectory() as tmp:
            env_path = os.path.join(tmp, ".env")
            store_path = os.path.join(tmp, "credentials.enc")
            with open(env_path, "w", encoding="utf-8") as fh:
                fh.write("SETTINGS_UI=true\n")
            save_credentials(env_path, store_path, {
                "ANKER_EMAIL": "fake-owner@example.invalid",
                "ANKER_PASSWORD": "fake-anker-password-123",
                "ANKER_COUNTRY": "SG",
                "ANKER_DEVICE_SN": "FAKESERIAL0001",
                "INFLUXDB_URL": "http://fake-influx:8086",
                "INFLUXDB_TOKEN": "fake-influx-token-456",
                "INFLUXDB_ORG": "fake-org",
                "INFLUXDB_BUCKET": "fake-bucket",
            })
            key = parse_env_file(env_path).get("DECRYPTION_KEY", "")
            self.assertTrue(key)
            config = Config(influxdb_url="http://fake",
                            influxdb_token="fake", influxdb_org="o",
                            influxdb_bucket="b", min_interval_seconds=0)
            store = RecordingStore(config)
            poller = Poller(config, store, PollerState())
            feeds = []

            def factory(poller_obj, stop_event):
                feed = StubAnkerFeed(poller_obj.handle_reading)
                feeds.append(feed)

                class Adapter:
                    async def start(self):
                        await feed.start()
                return Adapter()

            poller._adapter_factory = factory
            env_patch = {"ANKER_EMAIL": "", "ANKER_PASSWORD": "",
                         "ANKER_DEVICE_SN": "",
                         "DECRYPTION_KEY": key,
                         "CREDENTIALS_STORE_FILE": store_path,
                         "SETTINGS_ENV_FILE": env_path}

            async def _run():
                with mock.patch.dict(os.environ, env_patch):
                    task = asyncio.create_task(poller.run_forever())
                    await asyncio.sleep(0.2)
                    poller.stop()
                    await asyncio.wait_for(task, timeout=5)

            asyncio.run(_run())
            self.assertTrue(feeds)
            self.assertTrue(store.lines)

    def test_adapter_source_contains_no_control_calls(self):
        root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        path = os.path.join(root, "src", "solix2nut", "anker_client.py")
        with open(path, encoding="utf-8") as fh:
            source = fh.read()
        for forbidden in ("publish(", "status_request(",
                          "message_poller(", "run_command(", ".set_"):
            self.assertNotIn(forbidden, source,
                             "forbidden control call present: " + forbidden)
        # ADR 0018 exception: realtime_trigger may appear EXACTLY once,
        # inside _send_trigger (the single choke point), nowhere else.
        self.assertEqual(source.count("realtime_trigger("), 1,
                         "realtime_trigger must be called only from "
                         "_send_trigger")
        start = source.index("def _send_trigger")
        end = source.index("\n    def ", start + 1)
        self.assertIn("realtime_trigger(",
                      source[start:end])


class NoCredentialStartupTest(unittest.TestCase):
    def test_starts_stays_up_writes_nothing(self):
        config = Config()  # no credentials, no InfluxDB config
        store = RecordingStore(config)
        poller = Poller(config, store, PollerState())
        with self.assertLogs("solix2nut.poller", level="INFO") as logs:
            asyncio.run(self._run_once(poller))
        combined = "\n".join(logs.output)
        self.assertIn("Waiting for credentials", combined)
        self.assertEqual(store.lines, [])

    async def _run_once(self, poller):
        with mock.patch.dict(os.environ, {"ANKER_EMAIL": "",
                                         "ANKER_PASSWORD": "",
                                         "ANKER_DEVICE_SN": ""}):
            task = asyncio.create_task(poller.run_forever())
            await asyncio.sleep(0.2)
            poller.stop()
            await asyncio.wait_for(task, timeout=5)


if __name__ == "__main__":
    unittest.main()
