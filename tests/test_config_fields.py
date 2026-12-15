import unittest

from solix2nut.config import Config, load_config, parse_dotenv_text
from solix2nut.field_map import normalize_reading


class ConfigTest(unittest.TestCase):
    def test_defaults_retention_45(self):
        config = load_config({})
        self.assertEqual(config.retention_days, 45)
        self.assertEqual(config.min_interval_seconds, 60)
        self.assertFalse(config.credentials_configured)
        self.assertFalse(config.webhooks_enabled)
        self.assertFalse(config.ha_enabled)

    def test_trigger_interval_default_and_disable(self):
        # ADR 0018: default 240s, on by default; 0 disables; negative
        # clamps to 0; garbage falls back to the default.
        self.assertEqual(load_config({}).trigger_interval_seconds, 240)
        self.assertTrue(load_config({}).trigger_enabled)
        self.assertEqual(
            load_config({"SOLIX_TRIGGER_INTERVAL_SECONDS": "0"})
            .trigger_interval_seconds, 0)
        self.assertFalse(
            load_config({"SOLIX_TRIGGER_INTERVAL_SECONDS": "0"})
            .trigger_enabled)
        self.assertEqual(
            load_config({"SOLIX_TRIGGER_INTERVAL_SECONDS": "-5"})
            .trigger_interval_seconds, 0)
        self.assertEqual(
            load_config({"SOLIX_TRIGGER_INTERVAL_SECONDS": "abc"})
            .trigger_interval_seconds, 240)

    def test_dotenv_parser(self):
        parsed = parse_dotenv_text(
            "# comment\nA=1\nB=\"quoted value\"\nexport C=3\n")
        self.assertEqual(parsed, {"A": "1", "B": "quoted value", "C": "3"})

    def test_safe_summary_never_contains_secrets(self):
        config = Config(anker_password="pw-secret-value",
                        influxdb_token="tok-secret-value",
                        api_token="api-secret-value",
                        webhook_secret="wh-secret-value")
        summary = str(config.safe_summary())
        for secret in ("pw-secret-value", "tok-secret-value",
                       "api-secret-value", "wh-secret-value"):
            self.assertNotIn(secret, summary)
        self.assertIn("api_token_configured", summary)


class FieldMapTest(unittest.TestCase):
    def test_canonical_aliases_and_state(self):
        fields = normalize_reading({
            "battery_soc": 62, "ac_input_power": 0, "ac_output_power": 150,
            "working_status": 1, "temperature": 28.5, "rssi": 120,
            "remaining_time_hours": 15,
        })
        self.assertEqual(fields["soc_percent"], 62.0)
        self.assertEqual(fields["ac_input_watts"], 0.0)
        self.assertEqual(fields["ac_output_watts"], 150.0)
        self.assertEqual(fields["charge_state"], "discharging")
        self.assertEqual(fields["temperature_c"], 28.5)
        self.assertEqual(fields["rssi_dbm"], -40.0)
        self.assertEqual(fields["remaining_time_hours"], 1.5)

    def test_nested_settings_flattened(self):
        fields = normalize_reading(
            {"settings": {"ac_input_limit": 800, "max_soc": 90}})
        self.assertEqual(fields["ac_input_limit"], 800.0)
        self.assertEqual(fields["max_soc"], 90.0)

    def test_unknown_scalar_passes_through_sanitised(self):
        fields = normalize_reading({"some-new-field": 7})
        self.assertEqual(fields["some_new_field"], 7)

    def test_no_solar_car_split_invented(self):
        fields = normalize_reading({"dc_input_power_total": 100})
        self.assertEqual(fields["dc_input_power_total"], 100.0)
        self.assertNotIn("solar_power", fields)
        self.assertNotIn("car_power", fields)


if __name__ == "__main__":
    unittest.main()
