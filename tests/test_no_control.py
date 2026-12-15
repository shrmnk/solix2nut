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
        # The run loop re-reads env for credentials AND InfluxDB on
        # every iteration (per-iteration config refresh) and the
        # adapter/store are built from that fresh config, so the env
        # patch must carry the fake InfluxDB values too -- the
        # constructor config alone no longer reaches the store.
        with mock.patch.dict(os.environ, {"ANKER_EMAIL": "fake",
                                         "ANKER_PASSWORD": "fake",
                                         "ANKER_DEVICE_SN": "TESTSN0000",
                                         "INFLUXDB_URL": "http://fake",
                                         "INFLUXDB_TOKEN": "fake-token",
                                         "INFLUXDB_ORG": "fake-org",
                                         "INFLUXDB_BUCKET": "b"}):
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

    def test_settings_ui_save_mid_loop_reaches_adapter_and_store(self):
        # Stale-config regression (14 Dec 2026 login-10000 loop): the
        # run loop re-read the encrypted store only for its
        # credentials gate, while the adapter kept the
        # startup-frozen config and the InfluxDB store kept its
        # startup snapshot. A settings-UI save mid-loop must reach
        # BOTH on the next iteration: the first adapter already sees
        # the saved store values (not the stale startup values), and
        # a second save during the first adapter's run is picked up
        # by the second adapter, with the store refreshed to match.
        first = {
            "ANKER_EMAIL": "first-owner@example.invalid",
            "ANKER_PASSWORD": "first-fake-password-123",
            "ANKER_COUNTRY": "SG",
            "ANKER_DEVICE_SN": "FIRSTSERIAL01",
            "INFLUXDB_URL": "http://first-influx:8086",
            "INFLUXDB_TOKEN": "first-fake-token-456",
            "INFLUXDB_ORG": "first-org",
            "INFLUXDB_BUCKET": "first-bucket",
        }
        second = {
            "ANKER_EMAIL": "second-owner@example.invalid",
            "ANKER_PASSWORD": "second-fake-password-123",
            "ANKER_COUNTRY": "SG",
            "ANKER_DEVICE_SN": "SECONDSERIAL2",
            "INFLUXDB_URL": "http://second-influx:8086",
            "INFLUXDB_TOKEN": "second-fake-token-456",
            "INFLUXDB_ORG": "second-org",
            "INFLUXDB_BUCKET": "second-bucket",
        }
        with tempfile.TemporaryDirectory() as tmp:
            env_path = os.path.join(tmp, ".env")
            store_path = os.path.join(tmp, "credentials.enc")
            with open(env_path, "w", encoding="utf-8") as fh:
                fh.write("SETTINGS_UI=true\n")
            save_credentials(env_path, store_path, first)
            key = parse_env_file(env_path).get("DECRYPTION_KEY", "")
            self.assertTrue(key)
            # Startup-frozen values the bug would have kept using.
            config = Config(device_sn="STALESERIAL00",
                            influxdb_url="http://stale:8086",
                            influxdb_token="stale-token",
                            influxdb_org="stale-org",
                            influxdb_bucket="stale-bucket",
                            min_interval_seconds=0)
            store = RecordingStore(config)
            poller = Poller(config, store, PollerState())
            seen = []

            def factory(poller_obj, stop_event):
                seen.append({
                    "email": poller_obj.config.anker_email,
                    "device_sn": poller_obj.config.device_sn,
                    "url": poller_obj.store.url,
                    "token": poller_obj.store.token,
                    "org": poller_obj.store.org,
                    "bucket": poller_obj.store.bucket,
                })
                invocation = len(seen)

                class Adapter:
                    async def start(self):
                        if invocation == 1:
                            # Settings-UI save during the stream.
                            save_credentials(env_path, store_path, second)
                            return
                        # Second iteration: emit one reading, then stop.
                        poller_obj.handle_reading(
                            {"battery_soc": 62, "ac_input_power": 0,
                             "ac_output_power": 150, "working_status": 1})
                        poller_obj.stop()

                return Adapter()

            poller._adapter_factory = factory
            env_patch = {"ANKER_EMAIL": "", "ANKER_PASSWORD": "",
                         "ANKER_DEVICE_SN": "", "ANKER_COUNTRY": "",
                         "INFLUXDB_URL": "", "INFLUXDB_TOKEN": "",
                         "INFLUXDB_ORG": "", "INFLUXDB_BUCKET": "",
                         "DECRYPTION_KEY": key,
                         "CREDENTIALS_STORE_FILE": store_path,
                         "SETTINGS_ENV_FILE": env_path}

            async def _run():
                with mock.patch.dict(os.environ, env_patch):
                    task = asyncio.create_task(poller.run_forever())
                    await asyncio.sleep(7.0)
                    poller.stop()
                    await asyncio.wait_for(task, timeout=10)

            asyncio.run(_run())
            self.assertEqual(len(seen), 2)
            # Iteration 1 already uses the saved store, not startup.
            self.assertEqual(seen[0]["email"], first["ANKER_EMAIL"])
            self.assertEqual(seen[0]["device_sn"], first["ANKER_DEVICE_SN"])
            self.assertEqual(seen[0]["url"], first["INFLUXDB_URL"])
            self.assertEqual(seen[0]["token"], first["INFLUXDB_TOKEN"])
            self.assertEqual(seen[0]["org"], first["INFLUXDB_ORG"])
            self.assertEqual(seen[0]["bucket"], first["INFLUXDB_BUCKET"])
            # Iteration 2 picks up the mid-loop save.
            self.assertEqual(seen[1]["email"], second["ANKER_EMAIL"])
            self.assertEqual(seen[1]["device_sn"], second["ANKER_DEVICE_SN"])
            self.assertEqual(seen[1]["url"], second["INFLUXDB_URL"])
            self.assertEqual(seen[1]["token"], second["INFLUXDB_TOKEN"])
            self.assertEqual(seen[1]["org"], second["INFLUXDB_ORG"])
            self.assertEqual(seen[1]["bucket"], second["INFLUXDB_BUCKET"])
            # Poller config + store hold the second save; the emitted
            # reading is tagged with the fresh serial.
            self.assertEqual(poller.config.device_sn,
                             second["ANKER_DEVICE_SN"])
            self.assertEqual(store.url, second["INFLUXDB_URL"])
            self.assertTrue(store.lines)
            self.assertIn(second["ANKER_DEVICE_SN"], store.lines[0])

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
