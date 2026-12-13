import os
import stat
import tempfile
import unittest

from solix2nut.config import Config, validate_config
from solix2nut.nut import (NutWriter, parse_dev_file, render_dev_file,
                              status_flags)


def _fields(**overrides):
    fields = {"soc_percent": 62.0, "ac_input_watts": 0.0,
              "ac_output_watts": 150.0, "working_status": 1,
              "charge_state": "discharging", "temperature_c": 28.5,
              "remaining_time_hours": 15.0}
    fields.update(overrides)
    return fields


class StatusFlagsTest(unittest.TestCase):
    def test_charging_is_ol(self):
        self.assertEqual(status_flags(_fields(working_status=2,
                                              charge_state="charging",
                                              ac_input_watts=500)), "OL")

    def test_discharging_is_ob(self):
        self.assertEqual(status_flags(_fields()), "OB")

    def test_low_battery_appended(self):
        self.assertEqual(status_flags(_fields(soc_percent=15.0)), "OB LB")

    def test_threshold_edge_exactly_at_threshold_is_not_lb(self):
        self.assertEqual(status_flags(_fields(soc_percent=20.0)), "OB")
        self.assertEqual(status_flags(_fields(soc_percent=19.9)), "OB LB")

    def test_shutdown_is_off(self):
        self.assertEqual(status_flags(_fields(working_status=4,
                                              charge_state="shutdown")),
                         "OFF")

    def test_idle_plugged_is_ol_idle_unplugged_is_ob(self):
        self.assertEqual(status_flags(_fields(
            working_status=0, charge_state="idle",
            ac_input_plug_status=True, ac_input_watts=0)), "OL")
        self.assertEqual(status_flags(_fields(
            working_status=0, charge_state="idle",
            ac_input_plug_status=False, ac_input_watts=0)), "OB")


class RenderTest(unittest.TestCase):
    def test_render_and_parse_roundtrip(self):
        text = render_dev_file(_fields(), 1700000000, "A1763")
        parsed = parse_dev_file(text)
        self.assertEqual(parsed["battery.charge"], "62")
        self.assertEqual(parsed["ups.status"], "OB")
        self.assertEqual(parsed["input.realpower"], "0")
        self.assertEqual(parsed["output.realpower"], "150")
        self.assertEqual(parsed["ups.mfr"], "Anker")
        self.assertEqual(parsed["ups.model"], "A1763")
        self.assertEqual(parsed["battery.runtime"], "54000")
        self.assertEqual(parsed["experimental.poller.stale"], "false")

    def test_no_voltage_or_invented_vars(self):
        text = render_dev_file(_fields(), 1700000000, "A1763")
        for forbidden in ("voltage", "ups.load", "battery.voltage",
                          "input.current", "output.current"):
            self.assertNotIn(forbidden, text)

    def test_malformed_file_rejected(self):
        with self.assertRaises(ValueError):
            parse_dev_file("this line has no colon\n")


class WriterTest(unittest.TestCase):
    def test_off_by_default_writes_nothing(self):
        config = Config()  # NUT disabled
        writer = NutWriter(config)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "anker.dev")
            self.assertFalse(writer.write(_fields(), 1700000000))
            self.assertFalse(os.path.exists(path))

    def test_write_is_atomic_and_readable(self):
        config = Config(nut_enabled=True, nut_dev_file="")
        # Empty path must refuse, not guess.
        with self.assertRaises(ValueError):
            validate_config(config)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "anker.dev")
            config = Config(nut_enabled=True, nut_dev_file=path)
            writer = NutWriter(config)
            self.assertTrue(writer.write(_fields(), 1700000000))
            self.assertTrue(os.path.exists(path))
            mode = stat.S_IMODE(os.stat(path).st_mode)
            self.assertEqual(mode, 0o644)
            parsed = parse_dev_file(open(path, encoding="utf-8").read())
            self.assertEqual(parsed["ups.status"], "OB")

    def test_stale_render_forces_off(self):
        # The stale representation never shows a live OL/OB status.
        text = render_dev_file(_fields(), 1700000000, "A1763", stale=True)
        parsed = parse_dev_file(text)
        self.assertEqual(parsed["ups.status"], "OFF")
        self.assertEqual(parsed["experimental.poller.stale"], "true")
        # Freshness timestamp is the caller's (last decoded reading) time.
        self.assertEqual(parsed["experimental.poller.last_update_utc"],
                         "2023-11-14T22:13:20Z")

    def test_stale_after_silence_rewrites_file_in_place(self):
        # Proven mechanism (dummy-ups 2.8.5 sandbox): the file is NEVER
        # removed -- the driver exits if its file vanishes. Staleness is
        # an in-place rewrite: OFF + stale flag + frozen timestamp.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "anker.dev")
            config = Config(nut_enabled=True, nut_dev_file=path,
                            nut_stale_after_seconds=600)
            writer = NutWriter(config)
            writer.write(_fields(), 1700000000)
            # Within the interval: still fresh.
            self.assertFalse(writer.check_stale(1700000500))
            parsed = parse_dev_file(open(path, encoding="utf-8").read())
            self.assertEqual(parsed["ups.status"], "OB")
            self.assertEqual(parsed["experimental.poller.stale"], "false")
            # Past the interval: file rewritten in place, idempotent.
            self.assertTrue(writer.check_stale(1700000700))
            self.assertTrue(os.path.exists(path))
            self.assertFalse(os.path.exists(path + ".stale"))
            parsed = parse_dev_file(open(path, encoding="utf-8").read())
            self.assertEqual(parsed["ups.status"], "OFF")
            self.assertEqual(parsed["experimental.poller.stale"], "true")
            self.assertEqual(parsed["experimental.poller.last_update_utc"],
                             "2023-11-14T22:13:20Z")
            self.assertEqual(parsed["battery.charge"], "62")
            self.assertTrue(writer.is_stale)
            self.assertFalse(writer.check_stale(1700000800))
            # Feed resumes: fresh file returns with the same driver.
            self.assertTrue(writer.write(_fields(), 1700000800))
            parsed = parse_dev_file(open(path, encoding="utf-8").read())
            self.assertEqual(parsed["ups.status"], "OB")
            self.assertEqual(parsed["experimental.poller.stale"], "false")
            self.assertFalse(writer.is_stale)

    def test_validation_refuses_nut_plus_direct_shutdown(self):
        config = Config(nut_enabled=True, nut_dev_file="/tmp/x.dev",
                        direct_shutdown_enabled=True)
        with self.assertRaises(ValueError):
            validate_config(config)
        config.direct_shutdown_enabled = False
        validate_config(config)  # no raise


if __name__ == "__main__":
    unittest.main()
