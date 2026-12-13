# Home Assistant MQTT Discovery (opt-in, OFF by default)

Publishes Home Assistant MQTT Discovery messages (retained) plus a JSON
state message to a **local** MQTT broker, so Home Assistant auto-discovers
sensors for SOC %, AC input watts, AC output watts, and
charging/discharging state.

No custom HA integration code in v1 — discovery only. Prerequisite: the
Home Assistant MQTT integration pointed at the same broker. Disabled by
default: no broker URL configured = no publishing, no connection
attempts. Broker URL/credentials/topics come only from env; nothing
about the broker is hardcoded.

This output is distinct from the [MQTT relay](mqtt-relay.md), which
forwards decoded telemetry JSON under its own prefix. Discovery
publishes HA discovery/state payloads under the HA discovery prefix.

## Discovery

Discovery prefix: `HA_MQTT_DISCOVERY_PREFIX` (default `homeassistant`).
Node id: `HA_MQTT_NODE_ID` (default `anker_solix_c1000`).

| Sensor | Topic | Device class / unit | Value template |
|---|---|---|---|
| Battery | `homeassistant/sensor/<node>_soc/config` | `battery`, `%` | `{{ value_json.soc_percent }}` |
| AC Input Power | `homeassistant/sensor/<node>_ac_input/config` | `power`, `W` | `{{ value_json.ac_input_watts }}` |
| AC Output Power | `homeassistant/sensor/<node>_ac_output/config` | `power`, `W` | `{{ value_json.ac_output_watts }}` |
| Charge State | `homeassistant/sensor/<node>_charge_state/config` | — | `{{ value_json.charge_state }}` |

Example discovery payload (SOC sensor):

```json
{
  "name": "Anker SOLIX Battery",
  "unique_id": "anker_solix_c1000_soc",
  "state_topic": "homeassistant/sensor/anker_solix_c1000/state",
  "value_template": "{{ value_json.soc_percent }}",
  "device_class": "battery",
  "unit_of_measurement": "%",
  "state_class": "measurement",
  "device": {
    "identifiers": ["anker_solix_c1000"],
    "manufacturer": "Anker",
    "model": "A1763",
    "name": "Anker SOLIX A1763"
  }
}
```

Discovery is published once, on first successful connect, retained.

## State

State topic: `homeassistant/sensor/<node>/state` (not retained). State is
published on each *emitted* (sampled) reading, matching the InfluxDB
sampling rule — on change + at most one per minute, plus heartbeat.

```json
{
  "soc_percent": 62.0,
  "ac_input_watts": 0.0,
  "ac_output_watts": 150.0,
  "charge_state": "discharging",
  "working_status": 1
}
```

Publishing runs on a worker thread fed by a bounded queue, so a slow or
unreachable broker never stalls polling or writes. Failures are logged
by class only. This output never subscribes, never receives commands,
and never issues commands to the station.
