"""In-memory poller health state. Kept in memory + the health endpoint only.

Deliberate choice (see README): poller state is NOT written as a second
InfluxDB measurement. Writing health rows would create data even when the
station is silent, and the health endpoint already exposes last-write age
derived from the real measurement. Nothing here is persisted across restarts;
a restart is itself visible as a gap in last-write age.
"""
from __future__ import annotations

import threading
import time


class PollerState:
    def __init__(self):
        self._lock = threading.Lock()
        self.started_at = time.time()
        self.last_mqtt_message_at = None
        self.last_successful_write_at = None
        self.mqtt_connected = False
        self.buffered_points = 0
        self.dropped_points = 0
        self.write_failures = 0
        self.readings_received = 0
        self.readings_written = 0
        self.nut_last_write_at = None
        self.nut_stale = False

    def note_nut_write(self, at, stale):
        with self._lock:
            self.nut_last_write_at = at
            self.nut_stale = bool(stale)

    def note_mqtt_message(self, at=None):
        with self._lock:
            self.last_mqtt_message_at = at if at is not None else time.time()
            self.mqtt_connected = True
            self.readings_received += 1

    def note_mqtt_disconnected(self):
        with self._lock:
            self.mqtt_connected = False

    def note_write(self, at=None):
        with self._lock:
            self.last_successful_write_at = at if at is not None else time.time()
            self.readings_written += 1

    def note_buffer(self, buffered, dropped, failures=0):
        with self._lock:
            self.buffered_points = buffered
            self.dropped_points = dropped
            self.write_failures += failures

    def snapshot(self, now=None):
        now = time.time() if now is None else now
        with self._lock:
            def age(ts):
                return None if ts is None else max(0.0, now - ts)
            return {
                "poller_up": True,
                "uptime_seconds": max(0.0, now - self.started_at),
                "mqtt_connected": self.mqtt_connected,
                "last_mqtt_message_age_seconds": age(self.last_mqtt_message_at),
                "last_successful_write_age_seconds": age(self.last_successful_write_at),
                "buffered_points": self.buffered_points,
                "dropped_points": self.dropped_points,
                "write_failures": self.write_failures,
                "readings_received": self.readings_received,
                "readings_written": self.readings_written,
                "nut_last_write_age_seconds": age(self.nut_last_write_at),
                "nut_stale": self.nut_stale,
            }
