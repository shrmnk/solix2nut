import json
import time
import unittest

from fakes import FakeMqttClient
from solix2nut.config import Config
from solix2nut.relay import RelayPublisher, relay_topics, telemetry_payload


class RecordingClient(FakeMqttClient):
    def __init__(self):
        super().__init__()
        self.subscribes = []
        self.connect_calls = 0

    def subscribe(self, *args, **kwargs):
        self.subscribes.append(args)

    def connect(self, host, port, keepalive=60):
        self.connect_calls += 1
        return super().connect(host, port, keepalive)


class RelayTest(unittest.TestCase):
    def _config(self, **overrides):
        kwargs = {"relay_mqtt_broker_url": "mqtt://broker.local:1883"}
        kwargs.update(overrides)
        return Config(**kwargs)

    def test_topics_and_payload(self):
        topics = relay_topics("anker", "anker_solix_c1000")
        self.assertEqual(topics["telemetry"],
                         "anker/anker_solix_c1000/telemetry")
        self.assertEqual(topics["latest"], "anker/anker_solix_c1000/latest")
        payload = telemetry_payload(
            {"soc_percent": 62, "ac_output_watts": 150}, 1700000000, "A1763")
        self.assertEqual(payload["soc_percent"], 62)
        self.assertEqual(payload["timestamp"], "2023-11-14T22:13:20Z")
        self.assertEqual(payload["device_model"], "A1763")

    def test_off_by_default_zero_publishes(self):
        created = []
        config = Config()  # no broker
        relay = RelayPublisher(config, client_factory=lambda: created.append(1))
        relay.start()
        relay.publish_reading({"soc_percent": 62}, 1700000000)
        time.sleep(0.2)
        self.assertEqual(created, [])
        self.assertFalse(relay.enabled)

    def test_telemetry_and_latest_retained_only_latest(self):
        clients = []

        def factory():
            client = RecordingClient()
            clients.append(client)
            return client

        relay = RelayPublisher(self._config(), client_factory=factory)
        relay.start()
        relay.publish_reading({"soc_percent": 62, "ac_output_watts": 150},
                              1700000000,
                              raw_cache={"battery_soc": 62, "a1": "wire"})
        deadline = time.time() + 5
        while (not clients or len(clients[0].publishes) < 2) and time.time() < deadline:
            time.sleep(0.05)
        relay.stop()
        publishes = clients[0].publishes
        by_topic = {p["topic"]: p for p in publishes}
        self.assertIn("anker/anker_solix_c1000/telemetry", by_topic)
        self.assertIn("anker/anker_solix_c1000/latest", by_topic)
        # Raw is OFF by default.
        self.assertNotIn("anker/anker_solix_c1000/raw", by_topic)
        self.assertFalse(by_topic["anker/anker_solix_c1000/telemetry"]["retain"])
        self.assertTrue(by_topic["anker/anker_solix_c1000/latest"]["retain"])
        body = json.loads(by_topic["anker/anker_solix_c1000/telemetry"]["payload"])
        self.assertEqual(body["soc_percent"], 62)
        # Never subscribes; never touches control topics.
        self.assertEqual(clients[0].subscribes, [])
        for topic in by_topic:
            self.assertNotIn("cmd", topic)
            self.assertNotIn("control", topic)

    def test_raw_forwarded_only_when_enabled(self):
        clients = []

        def factory():
            client = RecordingClient()
            clients.append(client)
            return client

        relay = RelayPublisher(self._config(relay_raw_enabled=True),
                               client_factory=factory)
        relay.start()
        relay.publish_reading({"soc_percent": 62}, 1700000000,
                              raw_cache={"battery_soc": 62})
        deadline = time.time() + 5
        while (not clients or len(clients[0].publishes) < 3) and time.time() < deadline:
            time.sleep(0.05)
        relay.stop()
        topics = [p["topic"] for p in clients[0].publishes]
        self.assertIn("anker/anker_solix_c1000/raw", topics)

    def test_broker_down_never_stalls_and_queue_bounded(self):
        class FailingClient(RecordingClient):
            def publish(self, *args, **kwargs):
                raise ConnectionError("broker down")

        relay = RelayPublisher(self._config(relay_queue_max=2),
                               client_factory=FailingClient)
        relay.start()
        started = time.time()
        for _ in range(20):
            relay.publish_reading({"soc_percent": 62}, 1700000000)
        elapsed = time.time() - started
        self.assertLess(elapsed, 2.0)  # publishing never blocks the caller
        time.sleep(0.3)
        self.assertLessEqual(relay._queue.qsize(), 2)
        relay.stop()


if __name__ == "__main__":
    unittest.main()
