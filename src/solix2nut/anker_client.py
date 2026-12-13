"""Subscribe-only Anker cloud client. READ-ONLY BY CONSTRUCTION.

This module subscribes to the station's MQTT data topic and records the
decoded readings. It NEVER sends a control command to the station:

- It uses subscribe + a message callback with an EMPTY trigger set.
- It never calls the publish / realtime-trigger / status-request / command
  paths, and never calls any ``set_*`` method on the device object.
- The only HTTP calls are reads: site/device enumeration and the MQTT
  credential exchange (``get_user_mqtt_info``), which returns the MQTT
  endpoint and certificates. The endpoint address is taken from that call
  and is never hard-coded.

Without an active realtime trigger the poller sees only the slower
unsolicited messages the device already emits (plus whatever the Anker app
itself triggers). That cadence is documented honestly in the README; this
poller does not manufacture a faster cadence with status requests.

Auth (verified from the library's own source at v3.9.2): plain
email/password + country code; the library encrypts the password, caches
the login response (including the auth token) as plaintext JSON in its
authcache location, re-authenticates when under 60s to expiry, and retries
once after 401/403. Treat the authcache directory as a secret store:
chmod-restricted, on a private volume, never committed or logged. The
owner account must be used: shared/member accounts receive no device data.
No MFA field exists in the library's login payload.

Live wiring caveat: the factory / callback attribute names below follow the
library's documented factory and subscribe/callback design. They have NOT
been exercised against the live cloud in this build (no credentials were
used). If the installed library's shape differs, the adapter logs the
mismatch and stays in waiting mode -- it never writes fake data and never
falls back to a control path.
"""
from __future__ import annotations

import asyncio
import inspect
import logging

LOGGER = logging.getLogger(__name__)

# Methods that must NEVER be invoked by this poller. Listed here for the
# no-control test and for reviewers; none of these names is called below.
NEVER_CALL = (
    "publish", "realtime_trigger", "status_request", "message_poller",
    "run_command", "set_ac_output_switch", "set_ac_charge_limit",
)


def _maybe_await(value):
    if inspect.isawaitable(value):
        return value
    async def _done():
        return value
    return _done()


class AnkerClientAdapter:
    """Wraps anker-solix-api in subscribe-only mode."""

    def __init__(self, config, on_reading, stop_event=None):
        self.config = config
        self.on_reading = on_reading
        self.stop_event = stop_event or asyncio.Event()
        self._device = None

    async def start(self):
        """Connect, subscribe, and block until stop_event is set."""
        try:
            from anker_solix_api import AnkerSolixApi
        except ImportError as exc:
            LOGGER.error("anker-solix-api is not installed (%s); "
                         "waiting for a working installation", exc)
            await self.stop_event.wait()
            return
        try:
            import aiohttp
        except ImportError as exc:
            LOGGER.error("aiohttp is not installed (%s); waiting", exc)
            await self.stop_event.wait()
            return

        async with aiohttp.ClientSession() as session:
            api = AnkerSolixApi(
                self.config.anker_email,
                self.config.anker_password,
                self.config.anker_country,
                session,
                LOGGER,
            )
            # Read-only enumeration only.
            await _maybe_await(api.update_sites())
            await _maybe_await(api.get_bind_devices())
            devices = getattr(api, "devices", {}) or {}
            if self.config.device_sn not in devices:
                LOGGER.error(
                    "Device not found in Anker account device list; "
                    "check ANKER_DEVICE_SN and that the owner account is used. "
                    "Waiting without subscribing.")
                await self.stop_event.wait()
                return
            device_info = devices[self.config.device_sn]
            if getattr(device_info, "is_passive", False):
                LOGGER.error("Device is passive (no Wi-Fi binding); "
                             "it cannot be subscribed to. Waiting.")
                await self.stop_event.wait()
                return
            await _maybe_await(api.startMqttSession())
            device = self._create_device(api)
            if device is None:
                LOGGER.error("Could not create the MQTT device object; "
                             "waiting without subscribing.")
                await self.stop_event.wait()
                return
            self._device = device
            self._attach_callback(device)
            # Subscribe only. No trigger set, no status request.
            await _maybe_await(device.subscribe())
            LOGGER.info("Subscribed (subscribe-only) to station MQTT stream")
            await self.stop_event.wait()

    def _create_device(self, api):
        try:
            from anker_solix_api import SolixMqttDeviceFactory
        except ImportError:
            try:
                from anker_solix_api.mqtt_device import SolixMqttDeviceFactory
            except ImportError as exc:
                LOGGER.error("MQTT device factory import failed (%s)", exc)
                return None
        try:
            factory = SolixMqttDeviceFactory(api, self.config.device_sn)
            return factory.create_device()
        except Exception as exc:
            LOGGER.error("MQTT device creation failed (%s)", type(exc).__name__)
            return None

    def _attach_callback(self, device):
        callback = self._on_mqtt_message
        # Prefer an explicit setter when present; fall back to the plain
        # attribute the library documents. Either way this is a passive
        # callback: receiving data only.
        setter = getattr(device, "set_message_callback", None)
        if callable(setter):
            try:
                setter(callback)
                return
            except Exception as exc:
                LOGGER.warning("set_message_callback failed (%s); "
                               "trying attribute assignment",
                               type(exc).__name__)
        try:
            device.message_callback = callback
        except Exception as exc:
            LOGGER.error("Could not attach MQTT message callback (%s)",
                         type(exc).__name__)

    def _on_mqtt_message(self, *args, **kwargs):
        """Passive callback: read the decoded cache, never publish."""
        device = self._device
        if device is None:
            return
        raw = None
        for getter_name in ("get_combined_cache", "get_status"):
            getter = getattr(device, getter_name, None)
            if callable(getter):
                try:
                    raw = getter()
                    break
                except Exception as exc:
                    LOGGER.warning("Reading device cache failed (%s)",
                                   type(exc).__name__)
        if isinstance(raw, dict) and raw:
            try:
                self.on_reading(raw)
            except Exception as exc:
                LOGGER.warning("Reading handler failed (%s)",
                               type(exc).__name__)
