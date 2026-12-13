"""Lifecycle announcements: online / restarting events.

On startup the daemon announces itself (best-effort) and before a
restart it records a restarting event, so listeners can tell a planned
restart apart from a silent feed loss. Both go to the same places:

- InfluxDB: measurement ``solix_event``, tag ``type=online|restart``,
  string fields ``event``/``reason``/``version`` plus boolean mode
  fields. Never a reading row; never a secret.
- MQTT relay: the ``status`` topic under the relay prefix
  (telemetry/status only, never a command topic), JSON payload with
  the same fields plus an ISO timestamp.

Every failure is logged by exception class only and never blocks
startup or a restart. When InfluxDB or the relay is unconfigured,
announcements are silently skipped.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone

from . import __version__

LOGGER = logging.getLogger(__name__)

EVENTS_MEASUREMENT = "solix_event"


def _iso_now(timestamp_seconds=None):
    stamp = datetime.fromtimestamp(
        time.time() if timestamp_seconds is None else timestamp_seconds,
        tz=timezone.utc)
    return stamp.isoformat().replace("+00:00", "Z")


def _escape_tag(value):
    return (str(value).replace("\\", "\\\\").replace(",", "\\,")
            .replace("=", "\\=").replace(" ", "\\ "))


def _escape_string(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"')


def build_event_line(event_type, fields, timestamp_seconds):
    """One line-protocol line for the solix_event measurement."""
    tag_part = "type={}".format(_escape_tag(event_type))
    parts = []
    for key in sorted(fields):
        value = fields[key]
        if value is None:
            continue
        if isinstance(value, bool):
            parts.append("{}={}".format(_escape_tag(key), "t" if value else "f"))
        elif isinstance(value, int):
            parts.append("{}={}i".format(_escape_tag(key), value))
        elif isinstance(value, float):
            parts.append("{}={}".format(_escape_tag(key), repr(value)))
        else:
            parts.append('{}="{}"'.format(_escape_tag(key), _escape_string(value)))
    if not parts:
        return None
    nanos = int(timestamp_seconds * 1_000_000_000)
    return "{},{} {} {}".format(
        _escape_tag(EVENTS_MEASUREMENT), tag_part, ",".join(parts), nanos)


class LifecycleAnnouncer:
    """Best-effort online/restart announcements. Never raises."""

    def __init__(self, config, store=None, relay_publish=None):
        self.config = config
        self.store = store
        self._relay_publish = relay_publish

    def _payload(self, event, reason=None):
        payload = {
            "event": event,
            "timestamp": _iso_now(),
            "version": __version__,
            "read_only": not self.config.actions_enabled,
            "actions_enabled": self.config.actions_enabled,
        }
        if reason is not None:
            payload["reason"] = reason
        return payload

    def _write_influx(self, event_type, payload, timestamp_seconds):
        if self.store is None:
            return
        try:
            line = build_event_line(event_type, payload, timestamp_seconds)
            if line is not None:
                self.store.write_lines([line])
        except Exception as exc:
            LOGGER.warning("lifecycle event write failed (%s)",
                           type(exc).__name__)

    def _publish_relay(self, payload):
        if self._relay_publish is None:
            return
        try:
            self._relay_publish(payload)
        except Exception as exc:
            LOGGER.warning("lifecycle relay publish failed (%s)",
                           type(exc).__name__)

    def announce_online(self):
        payload = self._payload("online")
        now = time.time()
        self._write_influx("online", payload, now)
        self._publish_relay(payload)

    def record_restart(self, reason):
        payload = self._payload("restarting", reason=reason or "")
        now = time.time()
        self._write_influx("restart", payload, now)
        self._publish_relay(payload)
        return payload

    def relay_payload_json(self, payload):
        return json.dumps(payload, sort_keys=True)
