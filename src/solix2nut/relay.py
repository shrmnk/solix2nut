"""Optional local MQTT relay (telemetry-only, OFF by default).

Shares the ONE subscribe-only cloud subscription: its input is the same
decoded readings the poller records. It never opens a second Anker session,
never calls any realtime_trigger/status_request publish, and never
subscribes to anything -- it only PUBLISHES to a local broker.

Forwarded (when a broker is configured):
  <prefix>/<node>/telemetry   JSON, one message per emitted reading, the
                              same mapped fields the poller records
                              (plus timestamp + device_model). Not retained.
  <prefix>/<node>/latest      Same payload, retained. ONLY this topic
                              retains, so a new subscriber sees the latest
                              reading without a retained history.
  <prefix>/<node>/raw         ONLY when RELAY_RAW_ENABLED=true (default
                              off): the decoded cache dict as received,
                              before field mapping -- Anker's wire field
                              names, documented as such. Not retained.

NEVER forwarded, subscribed, or published: anything on command/control
topics. The relay publishes only under its own topic prefix, never
subscribes to its own output topics, and the local broker must not bridge
the relay prefix back into any cloud topic (loop prevention -- see
docs/relay.md). This is distinct from the Home Assistant MQTT Discovery
output (ha.py), which publishes HA discovery/state payloads under the HA
discovery prefix; the two outputs keep separate topics and payloads and
are never merged.

Delivery: worker thread + bounded queue (dropping oldest on overflow, so
memory never grows without bound), QoS 1 (at-least-once) by default,
reconnect with capped exponential backoff. Broker outages never stall
polling or InfluxDB writes; failures are logged by class only.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

LOGGER = logging.getLogger(__name__)

FORBIDDEN_TOPIC_HINTS = ("cmd", "control", "set", "command")


def relay_topics(prefix, node_id):
    prefix = (prefix or "anker").strip("/") or "anker"
    node = (node_id or "anker_solix_c1000").strip("/") or "anker_solix_c1000"
    return {
        "telemetry": "{}/{}/telemetry".format(prefix, node),
        "latest": "{}/{}/latest".format(prefix, node),
        "raw": "{}/{}/raw".format(prefix, node),
        "status": "{}/{}/status".format(prefix, node),
    }


def telemetry_payload(fields, timestamp_seconds, device_model):
    stamp = datetime.fromtimestamp(timestamp_seconds, tz=timezone.utc)
    payload = dict(fields)
    payload["timestamp"] = stamp.isoformat().replace("+00:00", "Z")
    payload["device_model"] = device_model
    return payload


def parse_broker_url(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("mqtt", "mqtts", "tcp", "ssl"):
        raise ValueError("unsupported broker scheme")
    host = parsed.hostname
    if not host:
        raise ValueError("broker URL has no host")
    default_port = 8883 if parsed.scheme in ("mqtts", "ssl") else 1883
    return host, parsed.port or default_port


class RelayPublisher:
    def __init__(self, config, client_factory=None):
        self.config = config
        self.enabled = bool(config.relay_mqtt_broker_url)
        self.topics = relay_topics(config.relay_topic_prefix,
                                   config.relay_node_id)
        self.qos = max(0, min(2, int(config.relay_qos)))
        self._client_factory = client_factory
        self._queue = queue.Queue(maxsize=max(1, int(config.relay_queue_max)))
        self._thread = None
        self._client = None
        self._stop = threading.Event()
        self.dropped = 0

    def start(self):
        if not self.enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._worker, daemon=True,
                                        name="mqtt-relay")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._client is not None:
            try:
                self._client.disconnect()
            except Exception:
                pass

    def publish_reading(self, fields, timestamp_seconds, raw_cache=None):
        """Enqueue telemetry (+latest, +raw if enabled). Drops oldest on
        overflow so the queue stays bounded."""
        if not self.enabled:
            return
        item = {
            "fields": dict(fields),
            "timestamp": timestamp_seconds,
            "raw": dict(raw_cache) if raw_cache is not None else None,
        }
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            self.dropped += 1
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                pass

    def _make_client(self):
        if self._client_factory is not None:
            return self._client_factory()
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            LOGGER.warning("MQTT relay disabled: paho-mqtt is not installed")
            return None
        return mqtt.Client()

    def _connect(self):
        host, port = parse_broker_url(self.config.relay_mqtt_broker_url)
        client = self._make_client()
        if client is None:
            return None
        if self.config.relay_mqtt_broker_url.startswith(("mqtts://", "ssl://")):
            try:
                client.tls_set()
            except Exception:
                LOGGER.warning("MQTT relay TLS setup failed")
        if self.config.relay_mqtt_username:
            client.username_pw_set(self.config.relay_mqtt_username,
                                   self.config.relay_mqtt_password or None)
        client.connect(host, port, keepalive=60)
        try:
            client.loop_start()
        except Exception:
            pass
        return client

    def publish_status(self, payload):
        """Enqueue a lifecycle payload (online/restarting) for the
        status topic only. Status items are never re-queued on
        failure: they are informational and must not become a loop.
        The status topic is telemetry/status only, never a command
        topic, and its payloads never carry secrets."""
        if not self.enabled:
            return
        item = {"status": dict(payload),
                "timestamp": time.time()}
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            self.dropped += 1
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                pass

    def _publish_one(self, item):
        if "status" in item:
            body = json.dumps(item["status"], sort_keys=True, default=str)
            self._client.publish(self.topics["status"], body,
                                 qos=self.qos, retain=False)
            return
        payload = telemetry_payload(item["fields"], item["timestamp"],
                                    self.config.device_model)
        body = json.dumps(payload, sort_keys=True)
        # Telemetry: not retained. Latest: retained (only retaining topic).
        self._client.publish(self.topics["telemetry"], body,
                             qos=self.qos, retain=False)
        self._client.publish(self.topics["latest"], body,
                             qos=self.qos, retain=True)
        if self.config.relay_raw_enabled and item["raw"] is not None:
            self._client.publish(
                self.topics["raw"],
                json.dumps(item["raw"], sort_keys=True, default=str),
                qos=self.qos, retain=False)

    def _worker(self):
        backoff = 1.0
        while not self._stop.is_set():
            try:
                item = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                if self._client is None:
                    self._client = self._connect()
                    if self._client is None:
                        time.sleep(min(backoff, 30.0))
                        backoff = min(backoff * 2, 30.0)
                        # Re-queue reading items (bounded: drop oldest if
                        # full). Status items are dropped, never re-queued.
                        if "fields" in item:
                            self.publish_reading(item["fields"], item["timestamp"],
                                                 item["raw"])
                        continue
                backoff = 1.0
                self._publish_one(item)
            except Exception as exc:
                LOGGER.warning("MQTT relay publish failed (%s)",
                               type(exc).__name__)
                self._client = None
                if "fields" in item:
                    self.publish_reading(item["fields"], item["timestamp"],
                                         item["raw"])
