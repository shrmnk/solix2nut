"""Home Assistant MQTT Discovery (outbound-only, disabled by default).

Publishes HA discovery messages (retained) plus a JSON state message to a
LOCAL MQTT broker, so Home Assistant auto-discovers sensors for SOC %,
AC input watts, AC output watts, and charging/discharging state. No custom
HA integration code in v1 -- discovery only. Prerequisite: the HA MQTT
integration pointed at the same broker.

Publishing runs on a worker thread fed by a bounded queue, so a slow or
unreachable broker never stalls polling or InfluxDB writes. Discovery is
published once, on first successful connect. State is published on each
*emitted* (sampled) reading, matching the InfluxDB sampling rule.

Disabled by default: no broker URL configured = no client, no publishing,
no connection attempts. Broker URL/credentials/topics come only from env;
nothing about the broker is hardcoded. This module never subscribes, never
receives commands, and never issues commands to the station.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from urllib.parse import urlparse

LOGGER = logging.getLogger(__name__)

SENSORS = (
    {
        "key": "soc",
        "name": "Battery",
        "device_class": "battery",
        "unit": " %",
        "value_key": "soc_percent",
    },
    {
        "key": "ac_input",
        "name": "AC Input Power",
        "device_class": "power",
        "unit": "W",
        "value_key": "ac_input_watts",
    },
    {
        "key": "ac_output",
        "name": "AC Output Power",
        "device_class": "power",
        "unit": "W",
        "value_key": "ac_output_watts",
    },
    {
        "key": "charge_state",
        "name": "Charge State",
        "device_class": None,
        "unit": None,
        "value_key": "charge_state",
    },
)


def _sensor_unit(sensor):
    return (sensor["unit"] or "").strip() or None


def discovery_payload(sensor, config, device_sn):
    prefix = config.ha_mqtt_discovery_prefix.strip("/") or "homeassistant"
    node = config.ha_mqtt_node_id
    topic = "{}/sensor/{}_{}/config".format(prefix, node, sensor["key"])
    state_topic = "{}/sensor/{}/state".format(prefix, node)
    payload = {
        "name": "Anker SOLIX {}".format(sensor["name"]),
        "unique_id": "{}_{}".format(node, sensor["key"]),
        "state_topic": state_topic,
        "value_template": "{{{{ value_json.{} }}}}".format(sensor["value_key"]),
        "device": {
            "identifiers": [node] + ([device_sn] if device_sn else []),
            "manufacturer": "Anker",
            "model": config.device_model,
            "name": "Anker SOLIX {}".format(config.device_model),
        },
    }
    if sensor["device_class"]:
        payload["device_class"] = sensor["device_class"]
    unit = _sensor_unit(sensor)
    if unit:
        payload["unit_of_measurement"] = unit
        payload["state_class"] = "measurement"
    return topic, payload


def state_payload(fields):
    return {
        "soc_percent": fields.get("soc_percent", fields.get("battery_soc")),
        "ac_input_watts": fields.get("ac_input_watts",
                                     fields.get("ac_input_power")),
        "ac_output_watts": fields.get("ac_output_watts",
                                      fields.get("ac_output_power")),
        "charge_state": fields.get("charge_state", "unknown"),
        "working_status": fields.get("working_status"),
    }


def parse_broker_url(url):
    """Return (host, port) for mqtt:// / mqtts:// URLs; raise ValueError."""
    parsed = urlparse(url)
    if parsed.scheme not in ("mqtt", "mqtts", "tcp", "ssl"):
        raise ValueError("unsupported broker scheme")
    host = parsed.hostname
    if not host:
        raise ValueError("broker URL has no host")
    default_port = 8883 if parsed.scheme in ("mqtts", "ssl") else 1883
    return host, parsed.port or default_port


class HaPublisher:
    def __init__(self, config, client_factory=None):
        self.config = config
        self.enabled = bool(config.ha_mqtt_broker_url)
        self._client_factory = client_factory
        self._queue = queue.Queue(maxsize=100)
        self._thread = None
        self._client = None
        self._discovery_sent = False
        self._stop = threading.Event()

    def start(self):
        if not self.enabled or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._worker, daemon=True,
                                        name="ha-mqtt-publisher")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._client is not None:
            try:
                self._client.disconnect()
            except Exception:
                pass

    def publish_reading(self, fields):
        """Enqueue a state publish. Drops (counted in logs) when full."""
        if not self.enabled:
            return
        try:
            self._queue.put_nowait(dict(fields))
        except queue.Full:
            LOGGER.warning("HA MQTT queue full; dropping a state update")

    def _make_client(self):
        if self._client_factory is not None:
            return self._client_factory()
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            LOGGER.warning("HA MQTT disabled: paho-mqtt is not installed")
            return None
        return mqtt.Client()

    def _connect(self):
        host, port = parse_broker_url(self.config.ha_mqtt_broker_url)
        client = self._make_client()
        if client is None:
            return None
        use_tls = self.config.ha_mqtt_broker_url.startswith(("mqtts://", "ssl://"))
        if use_tls:
            try:
                client.tls_set()
            except Exception:
                LOGGER.warning("HA MQTT TLS setup failed")
        if self.config.ha_mqtt_username:
            client.username_pw_set(self.config.ha_mqtt_username,
                                   self.config.ha_mqtt_password or None)
        client.connect(host, port, keepalive=60)
        try:
            client.loop_start()
        except Exception:
            pass
        return client

    def _publish_discovery(self):
        prefix = self.config.ha_mqtt_discovery_prefix.strip("/") or "homeassistant"
        _ = prefix
        for sensor in SENSORS:
            topic, payload = discovery_payload(
                sensor, self.config, self.config.device_sn)
            self._client.publish(topic, json.dumps(payload), qos=0, retain=True)
        self._discovery_sent = True

    def _worker(self):
        while not self._stop.is_set():
            try:
                fields = self._queue.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                if self._client is None:
                    self._client = self._connect()
                    if self._client is None:
                        time.sleep(5)
                        continue
                if not self._discovery_sent:
                    self._publish_discovery()
                prefix = self.config.ha_mqtt_discovery_prefix.strip("/") or "homeassistant"
                state_topic = "{}/sensor/{}/state".format(
                    prefix, self.config.ha_mqtt_node_id)
                self._client.publish(state_topic,
                                     json.dumps(state_payload(fields)),
                                     qos=0, retain=False)
            except Exception as exc:
                # Broker failures are logged by class only; the client is
                # dropped so the next reading reconnects. Polling is unaffected.
                LOGGER.warning("HA MQTT publish failed (%s)", type(exc).__name__)
                self._client = None
                self._discovery_sent = False
