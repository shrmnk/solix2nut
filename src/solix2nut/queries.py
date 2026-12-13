"""ONE shared read path against InfluxDB, used by both the HTTP API and MCP.

No query logic is duplicated: the API handlers and the MCP tools both call
these functions and return the same shapes.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from .field_map import charge_state_for


def _public_reading(reading):
    if reading is None:
        return None
    fields = {k: v for k, v in reading.items() if k != "timestamp"}
    return {
        "timestamp": reading.get("timestamp"),
        "soc_percent": reading.get("soc_percent", reading.get("battery_soc")),
        "ac_input_watts": reading.get("ac_input_watts",
                                      reading.get("ac_input_power")),
        "ac_output_watts": reading.get("ac_output_watts",
                                       reading.get("ac_output_power")),
        "charge_state": reading.get(
            "charge_state", charge_state_for(reading.get("working_status"))),
        "working_status": reading.get("working_status"),
        "fields": fields,
    }


def _reading_age_seconds(reading, now):
    if not reading:
        return None
    stamp = reading.get("timestamp")
    if not isinstance(stamp, str) or not stamp:
        return None
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return max(0.0, now - parsed.timestamp())


def latest_reading(store):
    reading = store.latest()
    return {"reading": _public_reading(reading)}


def range_readings(store, start_iso, end_iso, aggregate_window_seconds=None):
    rows = store.range_query(start_iso, end_iso, aggregate_window_seconds)
    points = []
    for row in rows:
        public = _public_reading(row)
        if public is not None:
            points.append(public)
    return {
        "from": start_iso,
        "to": end_iso,
        "aggregate_window_seconds": aggregate_window_seconds,
        "count": len(points),
        "points": points,
    }


def service_status(store, state, config, now=None):
    now = time.time() if now is None else now
    snapshot = state.snapshot(now=now)
    retention_actual = None
    retention_infinite = False
    influx_reachable = False
    try:
        influx_reachable = store.ping()
    except Exception:
        influx_reachable = False
    try:
        info = store.bucket_retention()
        if info is not None:
            retention_actual = info.get("days")
            retention_infinite = bool(info.get("infinite"))
    except Exception:
        retention_actual = None
    try:
        _latest = store.latest()
    except Exception:
        _latest = None
    configured = config.retention_days
    drift = None
    if retention_actual is not None:
        drift = abs(float(retention_actual) - float(configured)) > 0.001
    elif retention_infinite:
        drift = True
    return {
        "service": "solix2nut",
        "poller_up": True,
        "credentials_configured": config.credentials_configured,
        "influxdb_configured": store.configured,
        "influxdb_reachable": influx_reachable,
        "device_model": config.device_model,
        "last_mqtt_message_age_seconds": snapshot["last_mqtt_message_age_seconds"],
        "last_successful_write_age_seconds": snapshot["last_successful_write_age_seconds"],
        "mqtt_connected": snapshot["mqtt_connected"],
        "buffered_points": snapshot["buffered_points"],
        "dropped_points": snapshot["dropped_points"],
        "write_failures": snapshot["write_failures"],
        "readings_received": snapshot["readings_received"],
        "readings_written": snapshot["readings_written"],
        "retention": {
            "configured_days": configured,
            "bucket_actual_days": retention_actual,
            "bucket_infinite": retention_infinite,
            "drift": drift,
        },
        "webhooks_enabled": config.webhooks_enabled,
        "ha_mqtt_enabled": config.ha_enabled,
        "relay_enabled": config.relay_enabled,
        "nut_enabled": config.nut_enabled,
        "nut_stale": snapshot["nut_stale"],
        "nut_last_write_age_seconds": snapshot["nut_last_write_age_seconds"],
        "actions_enabled": config.actions_enabled,
        "actions_mode": ("enabled" if config.actions_enabled
                         else "disabled (read-only)"),
        "latest_reading": _public_reading(_latest),
        "latest_reading_age_seconds": _reading_age_seconds(_latest, now),
    }
