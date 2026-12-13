import hashlib
import hmac
import json
import threading
import time
import unittest

from solix2nut.config import Config
from solix2nut.events import EventDetector
from solix2nut.webhooks import WebhookDispatcher, SIGNATURE_HEADER


def _fields(state="charging", soc=50, ac_in=100):
    working = {"charging": 2, "discharging": 1, "idle": 0}[state]
    return {"charge_state": state, "working_status": working,
            "soc_percent": soc, "ac_input_watts": ac_in,
            "ac_output_watts": 10}


class EventDetectorTest(unittest.TestCase):
    def test_first_reading_fires_nothing(self):
        detector = EventDetector(20)
        self.assertEqual(detector.detect(_fields("discharging", 10, 0)), [])

    def test_state_change_and_discharging_started(self):
        detector = EventDetector(20)
        detector.detect(_fields("charging", 50, 100))
        events = detector.detect(_fields("discharging", 49, 0))
        self.assertIn("charging_state_changed", events)
        self.assertIn("discharging_started", events)
        self.assertIn("ac_input_lost", events)

    def test_ac_input_restored(self):
        detector = EventDetector(20)
        detector.detect(_fields("discharging", 49, 0))
        events = detector.detect(_fields("charging", 50, 100))
        self.assertIn("ac_input_restored", events)

    def test_soc_low_only_on_downward_crossing(self):
        detector = EventDetector(20)
        detector.detect(_fields("discharging", 21, 0))
        self.assertIn("soc_low", detector.detect(_fields("discharging", 19, 0)))
        # Already below: no repeat fire.
        self.assertNotIn("soc_low",
                         detector.detect(_fields("discharging", 18, 0)))

    def test_soc_exactly_at_threshold_is_not_low(self):
        detector = EventDetector(20)
        detector.detect(_fields("discharging", 25, 0))
        self.assertNotIn("soc_low",
                         detector.detect(_fields("discharging", 20, 0)))


class WebhookDispatcherTest(unittest.TestCase):
    def test_signature_and_payload(self):
        received = []
        done = threading.Event()

        def sender(url, body, headers, timeout):
            received.append((url, body, headers))
            done.set()
            return 200

        config = Config(webhook_urls=["https://example.invalid/hook"],
                        webhook_secret="test-secret")
        dispatcher = WebhookDispatcher(config, sender=sender)
        dispatcher.dispatch("soc_low", _fields(), 1700000000)
        self.assertTrue(done.wait(timeout=5))
        url, body, headers = received[0]
        self.assertEqual(url, "https://example.invalid/hook")
        expected = "sha256=" + hmac.new(
            b"test-secret", body, hashlib.sha256).hexdigest()
        self.assertEqual(headers[SIGNATURE_HEADER], expected)
        payload = json.loads(body.decode())
        self.assertEqual(payload["event"], "soc_low")
        self.assertEqual(payload["timestamp"], "2023-11-14T22:13:20Z")
        self.assertEqual(payload["reading"]["soc_percent"], 50)

    def test_retries_then_succeeds(self):
        calls = []

        def sender(url, body, headers, timeout):
            calls.append(1)
            if len(calls) < 3:
                raise ConnectionError("down")
            return 200

        config = Config(webhook_urls=["https://example.invalid/hook"],
                        webhook_max_retries=2,
                        webhook_retry_backoff_seconds=0)
        dispatcher = WebhookDispatcher(config, sender=sender)
        dispatcher.dispatch("soc_low", _fields(), 1700000000)
        deadline = time.time() + 5
        while len(calls) < 3 and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(len(calls), 3)

    def test_no_send_when_unconfigured(self):
        calls = []

        def sender(url, body, headers, timeout):
            calls.append(1)
            return 200

        config = Config()  # no webhook URLs
        dispatcher = WebhookDispatcher(config, sender=sender)
        dispatcher.dispatch("soc_low", _fields(), 1700000000)
        time.sleep(0.3)
        self.assertEqual(calls, [])
        self.assertFalse(dispatcher.enabled)

    def test_event_filter(self):
        config = Config(webhook_urls=["https://example.invalid/hook"],
                        webhook_events=["soc_low"])
        dispatcher = WebhookDispatcher(config, sender=lambda *a: 200)
        self.assertTrue(dispatcher.wants("soc_low"))
        self.assertFalse(dispatcher.wants("ac_input_lost"))


if __name__ == "__main__":
    unittest.main()
