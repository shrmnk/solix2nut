"""Mapping from the A1763 subscribe-only MQTT field map to InfluxDB fields.

Source: the anker-solix-api field map ``_A1763_0421`` (shared by MQTT
messages 0421 and 0900), as verified from the library's own source at
v3.9.2. Requested values: SOC = ``battery_soc`` (plus ``main_battery_soc``),
AC input = ``ac_input_power``, AC output = ``ac_output_power``, state =
``working_status`` (there is no separate charging_status field in this map).

Canonical InfluxDB field names used by the API/MCP read path:
``soc_percent``, ``ac_input_watts``, ``ac_output_watts``, ``charge_state``
plus ``working_status``. All other decoded fields are stored under their
MQTT-derived names so nothing decoded is silently dropped.

Caveats, stated honestly:
- ``rssi`` is raw 0-200 in the map; stored as ``rssi_dbm = raw / 2 - 100``.
- ``remaining_time_hours`` is stored as the raw value x 0.1, per the map.
- Expansion-battery fields (``exp_1_*``) follow the same pattern as the
  C2000 Gen 2 in the library and are UNCONFIRMED on a real A1763.
- NOT present in this map: per-cell voltages, cumulative kWh, separate
  solar vs car input (``dc_input_power_total`` is solar+car combined),
  or a fourth USB-C port. None of those are invented here.
"""
from __future__ import annotations

WORKING_STATUS_LABELS = {
    0: "idle",
    1: "discharging",
    2: "charging",
    3: "sleep",
    4: "shutdown",
    5: "ota_update",
}

# mqtt key (flattened, nested dicts joined with "_", "settings_" prefix
# stripped where the library nests settings) -> (influx field, kind)
# kind: "int", "float", "str", "bool"
FIELD_MAP = {
    "device_pn": ("device_pn", "str"),
    "sw_version": ("sw_version", "str"),
    "working_status": ("working_status", "int"),
    "error_code": ("error_code", "int"),
    "package_count": ("package_count", "int"),
    "ac_input_limit_max": ("ac_input_limit_max", "int"),
    "ota_progress": ("ota_progress", "float"),
    "silent_charge_power": ("silent_charge_power", "float"),
    "ac_output_timeout_seconds": ("ac_output_timeout_seconds", "int"),
    "ac_input_limit": ("ac_input_limit", "float"),
    "ac_frequency": ("ac_frequency", "float"),
    "ac_output_mode": ("ac_output_mode", "int"),
    "dc_output_timeout_seconds": ("dc_output_timeout_seconds", "int"),
    "display_timeout_seconds": ("display_timeout_seconds", "int"),
    "display_mode": ("display_mode", "int"),
    "temp_unit_fahrenheit": ("temp_unit_fahrenheit", "bool"),
    "ac_fast_charge_switch": ("ac_fast_charge_switch", "bool"),
    "display_switch": ("display_switch", "bool"),
    "port_memory_switch": ("port_memory_switch", "bool"),
    "max_soc": ("max_soc", "float"),
    "min_soc": ("min_soc", "float"),
    "display_language": ("display_language", "str"),
    "temperature": ("temperature_c", "float"),
    "battery_soc": ("battery_soc", "float"),
    "battery_soh": ("battery_soh", "float"),
    "output_power_total": ("output_power_total", "float"),
    "ac_input_power_total": ("ac_input_power_total", "float"),
    "dc_input_power_total": ("dc_input_power_total", "float"),
    "remaining_time_hours": ("remaining_time_hours", "float"),
    "main_battery_soc": ("main_battery_soc", "float"),
    "ac_output_power_switch": ("ac_output_power_switch", "bool"),
    "ac_output_power": ("ac_output_power", "float"),
    "ac_input_plug_status": ("ac_input_plug_status", "bool"),
    "ac_input_power": ("ac_input_power", "float"),
    "dc_input_power_switch": ("dc_input_power_switch", "bool"),
    "dc_input_power": ("dc_input_power", "float"),
    "usbc_1_status": ("usbc_1_status", "bool"),
    "usbc_1_power": ("usbc_1_power", "float"),
    "usbc_2_status": ("usbc_2_status", "bool"),
    "usbc_2_power": ("usbc_2_power", "float"),
    "usbc_3_status": ("usbc_3_status", "bool"),
    "usbc_3_power": ("usbc_3_power", "float"),
    "usba_1_status": ("usba_1_status", "bool"),
    "usba_1_power": ("usba_1_power", "float"),
    "dc_output_power_switch": ("dc_output_power_switch", "bool"),
    "dc_output_power_total": ("dc_output_power_total", "float"),
    "exp_1_sn": ("exp_1_sn", "str"),
    "exp_1_temperature": ("exp_1_temperature_c", "float"),
    "exp_1_soc": ("exp_1_soc", "float"),
    "exp_1_type": ("exp_1_type", "str"),
    "active_tariff": ("active_tariff", "str"),
    "usage_mode": ("usage_mode", "str"),
    "backup_soc": ("backup_soc", "float"),
    "backup_charge_soc": ("backup_charge_soc", "float"),
    "backup_discharge_soc": ("backup_discharge_soc", "float"),
    "tou_mode_schedule": ("tou_mode_schedule", "str"),
    "backup_status": ("backup_status", "int"),
    "backup_switch": ("backup_switch", "bool"),
    "storm_guard_switch": ("storm_guard_switch", "bool"),
    "clock_mode": ("clock_mode", "str"),
    "display_brightness": ("display_brightness", "int"),
    "display_night_brightness": ("display_night_brightness", "int"),
    "display_theme": ("display_theme", "str"),
    "clock_display_schedule": ("clock_display_schedule", "str"),
    "bms_version": ("bms_version", "str"),
    "hw_version": ("hw_version", "str"),
    "transaction_id": ("transaction_id", "str"),
    "msg_timestamp": ("msg_timestamp", "int"),
}

# Numeric fields that may be mean-aggregated by range queries.
NUMERIC_FIELDS = [
    "soc_percent", "battery_soc", "main_battery_soc", "battery_soh",
    "ac_input_watts", "ac_output_watts", "ac_input_power", "ac_output_power",
    "dc_input_watts", "dc_input_power", "dc_output_watts",
    "output_power_total", "ac_input_power_total", "dc_input_power_total",
    "temperature_c", "remaining_time_hours", "rssi_dbm",
    "working_status", "error_code",
]


def charge_state_for(working_status):
    if working_status is None:
        return "unknown"
    try:
        return WORKING_STATUS_LABELS.get(int(working_status), "unknown")
    except (TypeError, ValueError):
        return "unknown"


def _flatten(raw, prefix=""):
    """Flatten nested dicts with '_' joins; drop lists/dicts that stay nested."""
    flat = {}
    if not isinstance(raw, dict):
        return flat
    for key, value in raw.items():
        name = "{}_{}".format(prefix, key) if prefix else str(key)
        if isinstance(value, dict):
            flat.update(_flatten(value, name))
        elif isinstance(value, (str, int, float, bool)) or value is None:
            flat[name] = value
    return flat


def _coerce(value, kind):
    if value is None:
        return None
    try:
        if kind == "int":
            if isinstance(value, bool):
                return int(value)
            return int(float(value)) if isinstance(value, str) else int(value)
        if kind == "float":
            return float(value)
        if kind == "bool":
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return bool(value)
            return str(value).strip().lower() in ("1", "true", "on", "yes")
        return str(value)
    except (TypeError, ValueError):
        return None


def _sanitize_field_name(name):
    cleaned = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in str(name))
    cleaned = cleaned.strip("_")
    return cleaned[:128] or "field"


def normalize_reading(raw):
    """Convert one decoded MQTT cache dict to InfluxDB fields.

    Returns a dict of field name -> scalar value. Unknown scalar fields are
    passed through under sanitised names (never dropped silently); the
    canonical aliases below are always derived when their source is present.
    """
    flat = _flatten(raw or {})
    # Accept both flat keys and settings_-prefixed nested keys.
    lookup = dict(flat)
    for key in list(flat):
        if key.startswith("settings_"):
            lookup.setdefault(key[len("settings_"):], flat[key])

    fields = {}
    for mqtt_key, (influx_name, kind) in FIELD_MAP.items():
        if mqtt_key in lookup:
            value = _coerce(lookup[mqtt_key], kind)
            if value is not None:
                fields[influx_name] = value

    # Special conversions from the field map.
    if "rssi" in lookup:
        raw_rssi = _coerce(lookup["rssi"], "float")
        if raw_rssi is not None:
            fields["rssi_dbm"] = raw_rssi / 2.0 - 100.0
    if "remaining_time_hours" in fields:
        fields["remaining_time_hours"] = fields["remaining_time_hours"] * 0.1

    # Canonical aliases used by the API / MCP read path.
    if "battery_soc" in fields:
        fields["soc_percent"] = fields["battery_soc"]
    if "main_battery_soc" in fields:
        fields["main_battery_soc_percent"] = fields["main_battery_soc"]
    if "ac_input_power" in fields:
        fields["ac_input_watts"] = fields["ac_input_power"]
    if "ac_output_power" in fields:
        fields["ac_output_watts"] = fields["ac_output_power"]
    if "dc_input_power" in fields:
        fields["dc_input_watts"] = fields["dc_input_power"]
    if "dc_output_power_total" in fields:
        fields["dc_output_watts"] = fields["dc_output_power_total"]
    fields["charge_state"] = charge_state_for(fields.get("working_status"))

    # Pass through any other scalar field under a sanitised name.
    known_sources = set(FIELD_MAP) | {"rssi"} | {
        "settings_" + k for k in FIELD_MAP}
    for key, value in flat.items():
        short = key[len("settings_"):] if key.startswith("settings_") else key
        if short in known_sources or key in known_sources:
            continue
        if isinstance(value, bool):
            fields[_sanitize_field_name(short)] = value
        elif isinstance(value, (int, float)):
            fields[_sanitize_field_name(short)] = value
        elif isinstance(value, str) and value:
            fields[_sanitize_field_name(short)] = value[:256]
    return fields
