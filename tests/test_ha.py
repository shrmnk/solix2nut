import json
import time
import unittest

from fakes import FakeMqttClient
from solix2nut.config import Config
from solix2nut.ha import HaPublisher, discovery_payload, state_payload, SENSORS


class HaDiscoveryTest(unittest.TestCase):
    def test_discovery_payload_shape(self):
        config = Config(device_model="A1763", device_sn="TESTSN0000")
        sensor = [s for s in SENSORS if s["key"] == "soc"][0]
        topic, payload = discovery_payload(sensor, config, "TESTSN0000")
        self.assertEqual(topic, "homeassistant/sensor/anker_solix_c1000_soc/config")
        self.assertEqual(payload["device_class"], "battery")
        self.assertEqual(payload["unit_of_measurement"], "%")
        self.assertEqual(payload["value_template"], "{{ value_json.soc_percent }}")
        self.assertEqual(payload["device"]["manufacturer"], "Anker")
        self.assertEqual(payload["device"]["model"], "A1763")
        state_topic = payload["state_topic"]
        self.assertEqual(state_topic, "homeassistant/sensor/anker_solix_c1000/state")

    def test_state_payload(self):
        payload = state_payload({"soc_percent": 62, "ac_input_watts": 0,
                                 "ac_output_watts": 150,
                                 "charge_state": "discharging",
                                 "working_status": 1})
        self.assertEqual(payload["soc_percent"], 62)
        self.assertEqual(payload["charge_state"], "discharging")


class HaPublisherTest(unittest.TestCase):
    def test_disabled_by_default_no_client(self):
        created = []
        config = Config()  # no broker URL
        publisher = HaPublisher(config, client_factory=lambda: created.append(1))
        publisher.start()
        publisher.publish_reading({"soc_percent": 62})
        time.sleep(0.2)
        self.assertEqual(created, [])
        self.assertFalse(publisher.enabled)

    def test_discovery_retained_and_state_published(self):
        clients = []

        def factory():
            client = FakeMqttClient()
            clients.append(client)
            return client

        config = Config(ha_mqtt_broker_url="mqtt://broker.local:1883",
                        device_sn="TESTSN0000", device_model="A1763")
        publisher = HaPublisher(config, client_factory=factory)
        publisher.start()
        publisher.publish_reading({"soc_percent": 62, "ac_input_watts": 0,
                                   "ac_output_watts": 150,
                                   "charge_state": "discharging"})
        deadline = time.time() + 5
        while (not clients or len(clients[0].publishes) < 5) and time.time() < deadline:
            time.sleep(0.05)
        publisher.stop()
        self.assertTrue(clients)
        publishes = clients[0].publishes
        discovery = [p for p in publishes if p["topic"].endswith("/config")]
        self.assertEqual(len(discovery), 4)
        self.assertTrue(all(p["retain"] for p in discovery))
        state = [p for p in publishes if p["topic"].endswith("/state")]
        self.assertEqual(len(state), 1)
        self.assertFalse(state[0]["retain"])
        body = json.loads(state[0]["payload"])
        self.assertEqual(body["soc_percent"], 62)


if __name__ == "__main__":
    unittest.main()
