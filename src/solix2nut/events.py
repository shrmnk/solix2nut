"""Station-event detection from observed (recorded) readings only.

Events fire only on state transitions seen in the subscribe-only MQTT
stream's normalised readings -- never by polling the device with status
requests, and never by issuing any command. Detection runs on *emitted*
(sampled) readings so events line up with what was actually recorded.

Events:
- ``charging_state_changed``: charge_state changed since the previous
  emitted reading.
- ``discharging_started``: charge_state entered ``discharging``. Fires in
  addition to ``charging_state_changed`` for that transition.
- ``ac_input_lost``: AC input watts went from > 0 to 0.
- ``ac_input_restored``: AC input watts went from 0 to > 0.
- ``soc_low``: SOC crossed the configured low threshold *downward*
  (previous >= threshold, new < threshold). A first reading that is already
  below the threshold does not fire, so a restart does not alert-storm.
"""
from __future__ import annotations

from .field_map import charge_state_for

ALL_EVENTS = (
    "discharging_started",
    "ac_input_lost",
    "ac_input_restored",
    "charging_state_changed",
    "soc_low",
)


def _soc(fields):
    value = fields.get("soc_percent", fields.get("battery_soc"))
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _ac_input(fields):
    value = fields.get("ac_input_watts", fields.get("ac_input_power"))
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


class EventDetector:
    def __init__(self, soc_low_threshold=20.0):
        self.soc_low_threshold = float(soc_low_threshold)
        self._previous = None

    def detect(self, fields):
        """Return the list of event names for this emitted reading."""
        events = []
        previous = self._previous
        self._previous = dict(fields)
        if previous is None:
            return events

        prev_state = previous.get("charge_state",
                                  charge_state_for(previous.get("working_status")))
        new_state = fields.get("charge_state",
                               charge_state_for(fields.get("working_status")))
        if new_state != prev_state:
            events.append("charging_state_changed")
            if new_state == "discharging":
                events.append("discharging_started")

        prev_ac = _ac_input(previous)
        new_ac = _ac_input(fields)
        if prev_ac is not None and new_ac is not None:
            if prev_ac > 0 and new_ac == 0:
                events.append("ac_input_lost")
            elif prev_ac == 0 and new_ac > 0:
                events.append("ac_input_restored")

        prev_soc = _soc(previous)
        new_soc = _soc(fields)
        if (prev_soc is not None and new_soc is not None
                and prev_soc >= self.soc_low_threshold
                and new_soc < self.soc_low_threshold):
            events.append("soc_low")
        return events
