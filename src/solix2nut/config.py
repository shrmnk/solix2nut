"""Configuration from environment variables only. No secrets are logged.

Every value is optional at startup: with Anker credentials absent the poller
starts in stub/waiting mode, logs that it is waiting for credentials, and
writes nothing. Nothing in this module validates an email format or contacts
any network service.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

LOGGER = logging.getLogger(__name__)


def parse_dotenv_text(text):
    """Minimal KEY=VALUE parser (stdlib only). Existing env wins; no expansion."""
    values = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    return values


def load_dotenv_file(path, override=False):
    """Load a .env file into os.environ without overwriting existing vars.

    With ``override=True`` the file's values replace existing ones; the
    startup path uses that for credential keys only (see
    reload_credential_env), because a Docker restart does not re-read
    --env-file.
    """
    try:
        with open(path, "r", encoding="utf-8") as fh:
            parsed = parse_dotenv_text(fh.read())
    except OSError:
        return {}
    loaded = {}
    for key, value in parsed.items():
        if override or key not in os.environ:
            os.environ[key] = value
            loaded[key] = value
    return loaded


def reload_credential_env(path):
    """Re-read credential-relevant keys from the .env FILE at startup.

    Docker restart-policy restarts do NOT re-read --env-file, so a
    restarted process must re-read the file itself for DECRYPTION_KEY
    and the credential-store path, or settings-UI saves would only
    take effect after a container recreate. Only these keys are
    overridden; every other .env change still needs a recreate (see
    docs/settings-ui.md). Returns the keys re-read (names only).
    """
    from .credential_store import parse_env_file

    values = parse_env_file(path)
    reloaded = {}
    for key in ("DECRYPTION_KEY", "CREDENTIALS_STORE_FILE",
                "SETTINGS_ENV_FILE"):
        if key in values:
            os.environ[key] = values[key]
            reloaded[key] = values[key]
    if reloaded:
        LOGGER.info("re-read credential keys from env file (values not logged)")
    return reloaded


def apply_encrypted_credentials(config, env_file_path=None, store_path=None):
    """Overlay the encrypted credential store onto a loaded Config.

    The store wins over plaintext .env fields; a present-but-
    unreadable store fails closed to no credentials. Plaintext
    credential fields log a loud once-per-startup warning. Returns
    the resolve flags dict (presence only). Never logs a value.
    """
    from .credential_store import (
        CREDENTIAL_KEYS,
        load_store_values,
        parse_env_file,
        resolve_credentials,
    )

    env_path = env_file_path or config.settings_env_file or ".env"
    store = store_path or config.credentials_store_file
    env_values = parse_env_file(env_path)
    key = (config.decryption_key or "").strip() or (
        env_values.get("DECRYPTION_KEY", "") or "").strip()
    if key and not config.decryption_key:
        config.decryption_key = key
    store_values, status = load_store_values(store, key)
    plaintext = {
        "ANKER_EMAIL": config.anker_email,
        "ANKER_PASSWORD": config.anker_password,
        "ANKER_COUNTRY": config.anker_country,
        "ANKER_DEVICE_SN": config.device_sn,
        "INFLUXDB_URL": config.influxdb_url,
        "INFLUXDB_TOKEN": config.influxdb_token,
        "INFLUXDB_ORG": config.influxdb_org,
        "INFLUXDB_BUCKET": config.influxdb_bucket,
    }
    resolved, flags = resolve_credentials(plaintext, store_values, status)
    if flags["store_unreadable"]:
        LOGGER.warning(
            "WARNING: credential store is present but cannot be decrypted "
            "(missing or wrong DECRYPTION_KEY, or tampered store). Running "
            "with no credentials. Re-enter credentials via the settings UI.")
    if flags["plaintext_warning"]:
        LOGGER.warning(
            "WARNING: plaintext credentials in .env — re-save via the "
            "settings UI to encrypt them; the encrypted store will then "
            "replace the plaintext fields.")
    if flags["store_wins_warning"]:
        LOGGER.warning(
            "WARNING: both an encrypted credential store and plaintext "
            ".env credential fields are present and differ; the encrypted "
            "store wins.")
    if status == "ok":
        config.anker_email = resolved["ANKER_EMAIL"]
        config.anker_password = resolved["ANKER_PASSWORD"]
        config.anker_country = resolved["ANKER_COUNTRY"]
        config.device_sn = resolved["ANKER_DEVICE_SN"]
        config.influxdb_url = resolved["INFLUXDB_URL"]
        config.influxdb_token = resolved["INFLUXDB_TOKEN"]
        config.influxdb_org = resolved["INFLUXDB_ORG"]
        config.influxdb_bucket = resolved["INFLUXDB_BUCKET"]
    elif status in ("no_key", "corrupt"):
        config.anker_email = ""
        config.anker_password = ""
        config.anker_country = ""
        config.device_sn = ""
        config.influxdb_url = ""
        config.influxdb_token = ""
        config.influxdb_org = ""
        config.influxdb_bucket = ""
    return flags


def _int_env(env, name, default):
    try:
        return int(str(env.get(name, "")).strip() or default)
    except (TypeError, ValueError):
        return default


def _float_env(env, name, default):
    try:
        return float(str(env.get(name, "")).strip() or default)
    except (TypeError, ValueError):
        return default


def _list_env(env, name):
    raw = str(env.get(name, "") or "")
    return [part.strip() for part in raw.split(",") if part.strip()]


@dataclass
class Config:
    anker_email: str = ""
    anker_password: str = ""
    anker_country: str = ""
    device_sn: str = ""
    device_model: str = "A1763"

    influxdb_url: str = ""
    influxdb_token: str = ""
    influxdb_org: str = ""
    influxdb_bucket: str = ""
    retention_days: int = 45

    min_interval_seconds: int = 60
    heartbeat_seconds: int = 900
    buffer_max_points: int = 1000

    # --- Gated realtime trigger (ADR 0018, Sherman-authorised) ---
    # The station publishes realtime data mainly while a realtime
    # trigger is active (~5-min timeout, as when the Anker app is
    # open). The adapter re-sends the library's realtime_trigger
    # publish every trigger_interval_seconds while subscribed; 0
    # disables it (subscribe-only silence). Default 240s.
    trigger_interval_seconds: int = 240

    api_host: str = "127.0.0.1"
    api_port: int = 8080
    api_token: str = ""

    webhook_urls: list = field(default_factory=list)
    webhook_events: list = field(default_factory=list)
    webhook_secret: str = ""
    webhook_soc_low_threshold: float = 20.0
    webhook_timeout_seconds: float = 5.0
    webhook_max_retries: int = 2
    webhook_retry_backoff_seconds: float = 1.0

    ha_mqtt_broker_url: str = ""
    ha_mqtt_username: str = ""
    ha_mqtt_password: str = ""
    ha_mqtt_discovery_prefix: str = "homeassistant"
    ha_mqtt_node_id: str = "anker_solix_c1000"

    # --- Optional local MQTT relay (telemetry-only, OFF by default) ---
    relay_mqtt_broker_url: str = ""
    relay_mqtt_username: str = ""
    relay_mqtt_password: str = ""
    relay_topic_prefix: str = "anker"
    relay_node_id: str = "anker_solix_c1000"
    relay_raw_enabled: bool = False
    relay_qos: int = 1
    relay_queue_max: int = 100

    # --- NUT dummy-ups output (opt-in, OFF by default) ---
    nut_enabled: bool = False
    nut_dev_file: str = ""
    nut_stale_after_seconds: int = 600
    nut_lb_threshold: float = 20.0

    # --- Shutdown ownership (future gated feature; no shutdown code exists) ---
    # Exactly one shutdown owner may ever be armed. See validate_config().
    direct_shutdown_enabled: bool = False

    # --- Gated write/actions (DEFAULT READ-ONLY, always) ---
    # Enabled ONLY when ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING is exactly
    # the string "true" (case-sensitive). Anything else = read-only.
    actions_gate_raw: str = ""
    actions_audit_log: str = ""

    # --- Settings UI + encrypted credential store ---
    # SETTINGS_UI enables the settings page ONLY when exactly "true"
    # (case-sensitive); the flag is re-read from the .env file per
    # request. DECRYPTION_KEY is the Fernet key for the encrypted
    # credential store and lives in .env (chmod 600); see
    # docs/settings-ui.md for the same-box trade-off.
    settings_ui_enabled: bool = False
    decryption_key: str = ""
    credentials_store_file: str = "data/credentials.enc"
    settings_env_file: str = ""

    @property
    def trigger_enabled(self):
        return self.trigger_interval_seconds > 0

    @property
    def credentials_configured(self):
        return bool(self.anker_email and self.anker_password and self.device_sn)

    @property
    def influx_configured(self):
        return bool(self.influxdb_url and self.influxdb_token
                    and self.influxdb_org and self.influxdb_bucket)

    @property
    def webhooks_enabled(self):
        return bool(self.webhook_urls)

    @property
    def ha_enabled(self):
        return bool(self.ha_mqtt_broker_url)

    @property
    def relay_enabled(self):
        return bool(self.relay_mqtt_broker_url)

    @property
    def nut_configured(self):
        return bool(self.nut_enabled and self.nut_dev_file)

    @property
    def actions_enabled(self):
        return self.actions_gate_raw == "true"

    @property
    def actions_gate_present_but_off(self):
        return bool(self.actions_gate_raw) and not self.actions_enabled

    def safe_summary(self):
        """Log-safe summary: presence flags only, never secret values."""
        return {
            "device_model": self.device_model,
            "credentials_configured": self.credentials_configured,
            "influx_configured": self.influx_configured,
            "retention_days": self.retention_days,
            "min_interval_seconds": self.min_interval_seconds,
            "trigger_interval_seconds": self.trigger_interval_seconds,
            "api_port": self.api_port,
            "api_token_configured": bool(self.api_token),
            "webhooks_enabled": self.webhooks_enabled,
            "webhook_url_count": len(self.webhook_urls),
            "ha_enabled": self.ha_enabled,
            "relay_enabled": self.relay_enabled,
            "nut_enabled": self.nut_enabled,
            "settings_ui_enabled": self.settings_ui_enabled,
            "decryption_key_configured": bool(self.decryption_key),
        }


def _bool_env(env, name, default=False):
    raw = str(env.get(name, "") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off", ""):
        return False if raw else default
    return default


def validate_config(config):
    """One-shutdown-owner rule + NUT sanity. Raises ValueError on conflict.

    NUT mode and the (future) direct-shutdown path must never both be
    armed. There is no direct-shutdown code in v1; the flag exists so the
    rule is enforced from the start and a future shutdown feature cannot
    be enabled alongside NUT output by accident.
    """
    if config.nut_enabled and config.direct_shutdown_enabled:
        raise ValueError(
            "NUT output mode and direct shutdown must never both be enabled: "
            "when NUT output is on, NUT/upsmon owns shutdown. Disable one.")
    if config.nut_enabled and not config.nut_dev_file:
        raise ValueError(
            "NUT_ENABLED is set but NUT_DEV_FILE is empty; refusing to guess "
            "a path for the dummy-ups definition file.")
    return config


def load_config(env=None):
    env = os.environ if env is None else env
    return Config(
        anker_email=str(env.get("ANKER_EMAIL", "") or "").strip(),
        anker_password=str(env.get("ANKER_PASSWORD", "") or ""),
        anker_country=str(env.get("ANKER_COUNTRY", "") or "").strip(),
        device_sn=str(env.get("ANKER_DEVICE_SN", "") or "").strip(),
        device_model=str(env.get("ANKER_DEVICE_MODEL", "") or "A1763").strip() or "A1763",
        influxdb_url=str(env.get("INFLUXDB_URL", "") or "").strip().rstrip("/"),
        influxdb_token=str(env.get("INFLUXDB_TOKEN", "") or ""),
        influxdb_org=str(env.get("INFLUXDB_ORG", "") or "").strip(),
        influxdb_bucket=str(env.get("INFLUXDB_BUCKET", "") or "").strip(),
        retention_days=_int_env(env, "INFLUXDB_RETENTION_DAYS", 45),
        min_interval_seconds=_int_env(env, "POLLER_MIN_INTERVAL_SECONDS", 60),
        heartbeat_seconds=_int_env(env, "POLLER_HEARTBEAT_SECONDS", 900),
        buffer_max_points=_int_env(env, "POLLER_BUFFER_MAX_POINTS", 1000),
        trigger_interval_seconds=max(
            0, _int_env(env, "SOLIX_TRIGGER_INTERVAL_SECONDS", 240)),
        api_host=str(env.get("API_HOST", "") or "127.0.0.1").strip(),
        api_port=_int_env(env, "API_PORT", 8080),
        api_token=str(env.get("API_TOKEN", "") or ""),
        webhook_urls=_list_env(env, "WEBHOOK_URLS"),
        webhook_events=_list_env(env, "WEBHOOK_EVENTS"),
        webhook_secret=str(env.get("WEBHOOK_SECRET", "") or ""),
        webhook_soc_low_threshold=_float_env(env, "WEBHOOK_SOC_LOW_THRESHOLD", 20.0),
        webhook_timeout_seconds=_float_env(env, "WEBHOOK_TIMEOUT_SECONDS", 5.0),
        webhook_max_retries=_int_env(env, "WEBHOOK_MAX_RETRIES", 2),
        webhook_retry_backoff_seconds=_float_env(env, "WEBHOOK_RETRY_BACKOFF_SECONDS", 1.0),
        ha_mqtt_broker_url=str(env.get("HA_MQTT_BROKER_URL", "") or "").strip(),
        ha_mqtt_username=str(env.get("HA_MQTT_USERNAME", "") or ""),
        ha_mqtt_password=str(env.get("HA_MQTT_PASSWORD", "") or ""),
        ha_mqtt_discovery_prefix=str(
            env.get("HA_MQTT_DISCOVERY_PREFIX", "") or "homeassistant").strip(),
        ha_mqtt_node_id=str(
            env.get("HA_MQTT_NODE_ID", "") or "anker_solix_c1000").strip(),
        relay_mqtt_broker_url=str(env.get("RELAY_MQTT_BROKER_URL", "") or "").strip(),
        relay_mqtt_username=str(env.get("RELAY_MQTT_USERNAME", "") or ""),
        relay_mqtt_password=str(env.get("RELAY_MQTT_PASSWORD", "") or ""),
        relay_topic_prefix=str(
            env.get("RELAY_TOPIC_PREFIX", "") or "anker").strip(),
        relay_node_id=str(
            env.get("RELAY_NODE_ID", "") or "anker_solix_c1000").strip(),
        relay_raw_enabled=_bool_env(env, "RELAY_RAW_ENABLED", False),
        relay_qos=_int_env(env, "RELAY_QOS", 1),
        relay_queue_max=_int_env(env, "RELAY_QUEUE_MAX", 100),
        nut_enabled=_bool_env(env, "NUT_ENABLED", False),
        nut_dev_file=str(env.get("NUT_DEV_FILE", "") or "").strip(),
        nut_stale_after_seconds=_int_env(env, "NUT_STALE_AFTER_SECONDS", 600),
        nut_lb_threshold=_float_env(env, "NUT_LB_THRESHOLD", 20.0),
        direct_shutdown_enabled=_bool_env(env, "DIRECT_SHUTDOWN_ENABLED", False),
        actions_gate_raw=str(env.get(
            "ALLOW_ACTIONS_I_KNOW_WHAT_I_AM_DOING", "") or ""),
        actions_audit_log=str(env.get("ACTIONS_AUDIT_LOG", "") or "").strip(),
        settings_ui_enabled=str(env.get("SETTINGS_UI", "") or "") == "true",
        decryption_key=str(env.get("DECRYPTION_KEY", "") or "").strip(),
        credentials_store_file=str(
            env.get("CREDENTIALS_STORE_FILE", "") or "data/credentials.enc"
        ).strip() or "data/credentials.enc",
        settings_env_file=str(env.get("SETTINGS_ENV_FILE", "") or "").strip(),
    )
