"""NUT dummy-ups definition-file writer (opt-in, OFF by default).

Field mapping -- every mapping, and every omission, documented here and in
docs/nut.md. Only fields the A1763 MQTT stream actually provides are used:

  battery_soc        -> battery.charge            (percent)
  battery_soc        -> battery.charge.low        (configured LB threshold;
                                                   a NUT threshold var, not
                                                   a measured value)
  working_status     -> ups.status                (OL / OB / OB LB / OFF;
                                                   see status_flags())
  ac_input_power     -> input.realpower           (watts; real power, NOT
                                                   input.power which is VA)
  ac_output_power    -> output.realpower          (watts)
  temperature        -> ups.temperature           (deg C, single sensor)
  remaining_time     -> battery.runtime           (seconds; hours x 0.1
                                                   converted to seconds)
  (identity)         -> ups.mfr / ups.model
  (freshness)        -> experimental.poller.last_update_utc (ISO 8601 UTC)
                        experimental.poller.stale = false
                        (experimental.* names follow the NUT developer
                        guide for unrecorded concepts)

OMITTED -- never invented, never derived:
  input.voltage / output.voltage: AC input voltage is NOT in the A1763
    0421 field map. Do not derive voltage from watts.
  battery.voltage, input.current, output.current, ups.load: not in the
    stream.
  output.frequency: ac_frequency in the stream is a settings value, not a
    live measurement; omitted rather than mislabelled.
  Device serial: omitted from the file on purpose (no identifier in a
    world-readable driver file).

Staleness -- verified EMPIRICALLY against the real dummy-ups 2.8.5
binary on the Unraid host (sandbox, 13 Dec 2026; see docs/nut.md):
  * dummy-ups in dummy-once mode (the *.dev default since NUT 2.8.0) calls
    dstate_dataok() on EVERY update cycle even when the file has not
    changed, so an untouched file NEVER goes stale in upsd. File age
    alone is therefore NOT a stale signal for this driver, and the
    driver never emits the DATASTALE path itself.
  * REMOVING the definition file is NOT a usable stale mechanism: in
    dummy-loop mode the driver EXITS when its file vanishes (process
    gone, driver socket gone, upsd reports "Driver not connected"), and
    restoring the file does NOT bring it back. A writer that removes
    the file would kill the driver and break resume.
  * The proven mechanism is to REWRITE the file IN PLACE with the stale
    representation: ``ups.status: OFF``,
    ``experimental.poller.stale: true``, the frozen last-update
    timestamp, and the last-known values for the other vars. The driver
    stays alive and re-reads the file on its next cycle; upsc shows
    OFF + stale flag (never a fresh-looking OL/OB); upsmon logs the UPS
    as "administratively OFF or asleep" and does NOT shut down (proven
    in the sandbox with a marker shutdown command). Rewriting a fresh
    file on resume restores the live status with the same driver.
  The writer therefore REQUIRES the ups.conf block to use
  ``mode = dummy-loop`` (documented in docs/nut.md) so rewrites are
  picked up promptly, and implements staleness ONLY by in-place rewrite.
  The file is NEVER removed or moved aside by this writer.
  Silence is measured against the last DECODED reading, not TCP activity:
  the subscribe-only stream legitimately delivers slow unsolicited
  messages (0889 at ~300s), so the default stale interval is 600s.

Shutdown ownership: when this mode is on, NUT/upsmon owns shutdown.
validate_config() refuses NUT mode + direct shutdown together. This
module never runs, configures, or enables upsmon; enabling shutdown is a
separate, destructive-config step for Sherman (see docs/nut.md).

File format: upsc dump format, one ``name: value`` line per variable.
Writes are atomic (temp file in the same directory + os.replace) and the
file is chmod 0644 so the driver (user ``nut``) can read it. The parent
directory must be executable by that user; see docs/nut.md.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

LOGGER = logging.getLogger(__name__)


def status_flags(fields, lb_threshold=20.0):
    """Derive NUT ups.status flags from normalised reading fields.

    Rules:
    - working_status 4 (shutdown) -> OFF
    - working_status 2 (charging) -> OL
    - working_status 1 (discharging) -> OB
    - otherwise (idle/sleep/OTA/unknown): OL when AC input is plugged in
      (plug status true, or input watts > 0), else OB.
    - LB is appended when SOC is STRICTLY below the threshold; SOC exactly
      at the threshold is NOT low battery (edge case, tested).
    """
    working = fields.get("working_status")
    try:
        working = int(working) if working is not None else None
    except (TypeError, ValueError):
        working = None
    if working == 4:
        base = "OFF"
    elif working == 2:
        base = "OL"
    elif working == 1:
        base = "OB"
    else:
        plugged = fields.get("ac_input_plug_status")
        ac_in = fields.get("ac_input_watts", fields.get("ac_input_power"))
        try:
            ac_in = float(ac_in) if ac_in is not None else 0.0
        except (TypeError, ValueError):
            ac_in = 0.0
        base = "OL" if (plugged is True or ac_in > 0) else "OB"
    soc = fields.get("soc_percent", fields.get("battery_soc"))
    try:
        soc = float(soc) if soc is not None else None
    except (TypeError, ValueError):
        soc = None
    if soc is not None and soc < float(lb_threshold):
        return base + " LB" if base != "OFF" else "OFF LB"
    return base


def _fmt_number(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return repr(value)


def render_dev_file(fields, timestamp_seconds, device_model,
                    lb_threshold=20.0, stale=False):
    """Render the dummy-ups definition file content for one reading.

    With stale=True the file is the stale representation proven against
    dummy-ups 2.8.5: ups.status is forced to OFF, the stale flag is true,
    and timestamp_seconds must be the LAST DECODED reading time (frozen),
    so the file never claims freshness it does not have. The file itself
    is never removed: dummy-ups exits if its file vanishes.
    """
    stamp = datetime.fromtimestamp(timestamp_seconds, tz=timezone.utc)
    iso = stamp.isoformat().replace("+00:00", "Z")
    lines = []
    soc = fields.get("soc_percent", fields.get("battery_soc"))
    if soc is not None:
        lines.append("battery.charge: {}".format(_fmt_number(float(soc))))
    lines.append("battery.charge.low: {}".format(_fmt_number(float(lb_threshold))))
    remaining = fields.get("remaining_time_hours")
    if remaining is not None:
        try:
            lines.append("battery.runtime: {}".format(
                int(float(remaining) * 3600)))
        except (TypeError, ValueError):
            pass
    if stale:
        lines.append("ups.status: OFF")
    else:
        lines.append("ups.status: {}".format(status_flags(fields, lb_threshold)))
    lines.append("ups.mfr: Anker")
    lines.append("ups.model: {}".format(device_model))
    temp = fields.get("temperature_c", fields.get("temperature"))
    if temp is not None:
        lines.append("ups.temperature: {}".format(_fmt_number(float(temp))))
    ac_in = fields.get("ac_input_watts", fields.get("ac_input_power"))
    if ac_in is not None:
        lines.append("input.realpower: {}".format(_fmt_number(float(ac_in))))
    ac_out = fields.get("ac_output_watts", fields.get("ac_output_power"))
    if ac_out is not None:
        lines.append("output.realpower: {}".format(_fmt_number(float(ac_out))))
    lines.append("experimental.poller.last_update_utc: {}".format(iso))
    lines.append("experimental.poller.stale: {}".format(
        "true" if stale else "false"))
    return "\n".join(lines) + "\n"


def parse_dev_file(text):
    """Strict parser for the file format (used by tests + verify mode).

    Returns a dict. Raises ValueError on any malformed line, so a corrupt
    file is never mistaken for valid driver data.
    """
    result = {}
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if ":" not in line:
            raise ValueError("malformed .dev line (no colon): {!r}".format(raw))
        name, value = line.split(":", 1)
        name = name.strip()
        value = value.strip()
        if not name or not value:
            raise ValueError("malformed .dev line: {!r}".format(raw))
        result[name] = value
    return result


class NutWriter:
    def __init__(self, config, state=None):
        self.enabled = bool(config.nut_enabled)
        self.dev_file = config.nut_dev_file
        self.stale_after = max(1, int(config.nut_stale_after_seconds))
        self.lb_threshold = float(config.nut_lb_threshold)
        self.device_model = config.device_model
        self.state = state
        self._last_reading_at = None
        self._last_fields = None
        self._stale = False
        self._wrote_once = False

    @property
    def is_stale(self):
        return self._stale

    def _atomic_write(self, content):
        """Write content to the definition file atomically (0644).

        The file itself is NEVER removed or moved aside: dummy-ups 2.8.5
        exits if its definition file vanishes (proven in the sandbox),
        which would kill the driver and break resume.
        """
        directory = os.path.dirname(self.dev_file) or "."
        tmp_path = os.path.join(directory, ".{}.tmp".format(
            os.path.basename(self.dev_file)))
        try:
            with open(tmp_path, "w", encoding="utf-8") as fh:
                fh.write(content)
            os.chmod(tmp_path, 0o644)
            os.replace(tmp_path, self.dev_file)
        except OSError as exc:
            LOGGER.warning("NUT .dev write failed (%s)", type(exc).__name__)
            return False
        return True

    def write(self, fields, timestamp_seconds):
        """Write a fresh definition file. No-op when disabled/unconfigured."""
        if not self.enabled:
            return False
        if not self.dev_file:
            LOGGER.error("NUT output enabled but NUT_DEV_FILE is empty; "
                         "refusing to guess a path")
            return False
        content = render_dev_file(fields, timestamp_seconds,
                                  self.device_model, self.lb_threshold)
        if not self._atomic_write(content):
            return False
        self._last_reading_at = timestamp_seconds
        self._last_fields = dict(fields)
        self._stale = False
        self._wrote_once = True
        if self.state is not None:
            try:
                self.state.note_nut_write(timestamp_seconds, False)
            except Exception:
                pass
        return True

    def check_stale(self, now):
        """Rewrite the file with the stale representation on silence.

        Returns True if the file was just marked stale. Idempotent: a
        second call while already stale does nothing. The stale file
        keeps the last-known values, forces ups.status OFF, sets the
        stale flag, and freezes the freshness timestamp at the last
        decoded reading -- the driver stays alive and resume is a plain
        fresh write. The file is never removed.
        """
        if not self.enabled or not self.dev_file:
            return False
        if self._last_reading_at is None or self._stale:
            return False
        if self._last_fields is None:
            return False
        if now - self._last_reading_at <= self.stale_after:
            return False
        content = render_dev_file(
            self._last_fields, self._last_reading_at,
            self.device_model, self.lb_threshold, stale=True)
        if not self._atomic_write(content):
            return False
        self._stale = True
        LOGGER.warning(
            "NUT data stale: no decoded reading for %ds; definition file "
            "rewritten in place with ups.status OFF + stale flag so upsd "
            "never shows a fresh-looking status (file never removed: "
            "dummy-ups exits if its file vanishes)",
            int(now - self._last_reading_at))
        if self.state is not None:
            try:
                self.state.note_nut_write(self._last_reading_at, True)
            except Exception:
                pass
        return True
