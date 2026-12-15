"""Subscribe-only Anker cloud client. READ-ONLY BY CONSTRUCTION.

Verified against the actually-installed anker-solix-api v3.9.2 (pinned git
tag; the adapter was reworked after the 0.1.0 build shipped with import
paths and a callback design the installed library does not have, so
entering real credentials ended at "waiting" with no watts flowing).
The verified v3.9.2 surface used here is:

- ``AnkerSolixApi`` lives in ``anker_solix_api.api``. The package top
  level exports nothing usable; importing the class from the package
  root raises ``ImportError``. There is exactly one import path and no
  fallback: a fallback import masked this bug in 0.1.0.
- ``SolixMqttDeviceFactory`` lives in ``anker_solix_api.mqtt_factory``
  (not ``mqtt_device``). ``factory(api, device_sn).create_device()``
  returns a ``SolixMqttDevicePps`` for an A1763, the base
  ``SolixMqttDevice`` for unmapped models, or ``None``. The factory
  reads ``api.devices[sn]``, a plain dict with ``device_sn``,
  ``device_pn``, ``type``, ``mqtt_supported`` and ``is_passive`` keys.
- The device object has NO subscribe method and NO message callback
  attribute. It exposes ``get_status()`` (a copy of the accumulated
  MQTT data cache: ``battery_soc``, ``ac_input_power``,
  ``ac_output_power``, ``working_status``, ...) and
  ``get_combined_cache()``, plus ``is_subscribed()`` / ``is_connected()``
  / ``is_passive()``. Control entry points (the ``set_*`` methods, the
  status request, ``run_command``) are never called by this module;
  see ``NEVER_CALL`` and the no-control tests. The ONE exception is
  the session-level ``realtime_trigger`` publish, called ONLY from
  ``_send_trigger`` (the single choke point) on a fixed interval
  while subscribed -- the gated realtime trigger of ADR 0018,
  Sherman-authorised 14 Dec 2026, without which the station
  publishes almost nothing (see below).
- Subscription and delivery are session-level, on the API object:

  1. ``await api.update_sites()`` then ``await api.get_bind_devices()``
     populate ``api.devices``. Login is lazy inside the library's
     session: it authenticates on the first request, refreshes the
     token when under 60s to expiry, and retries once after a 401/403
     before raising ``AuthorizationError``. A 429 surfaces as
     ``RequestLimitError``. Treat the library's authcache directory as
     a secret store: chmod-restricted, on a private volume, never
     committed or logged. The owner account must be used: shared/member
     accounts receive no device data.
  2. ``await api.startMqttSession()`` with NO custom message callback.
     Passing a custom callback replaces the library's default
     extraction (``mqtt_received``), which is what decodes messages
     into the device cache -- so this adapter deliberately passes
     none, and the default extraction runs.
  3. ``api.mqtt_update_callback(func)`` registers ``func(sn)``, invoked
     whenever new MQTT values update a device cache. This handler
     reads ``device.get_status()`` and forwards the dict to
     ``on_reading``. The per-device cache callback
     (``register_device_callback``) is NOT a per-message hook -- it
     fires only on first data / description changes -- so it is not
     used for readings.
  4. ``session.subscribe(session.get_topic_prefix(deviceDict=info) + "#")``
     subscribes the ``dt/<app>/<pn>/<sn>/`` topic tree. The return
     value is an MQTT error code (0 on success) when already
     connected, or ``None`` when the topic is queued for (re)connect.
     The subscription set survives reconnects: the session
     resubscribes from ``on_connect``.
  5. ``api.stopMqttSession()`` on shutdown: cleans the session, clears
     the MQTT data from the device cache, and drops the update
     callback, so a later restart never reads stale data as fresh.

Without a realtime trigger the poller sees only the slower
unsolicited messages the device already emits (plus whatever the
Anker app itself triggers). That cadence -- silent for over an hour
on the live 0.4.0 deployment -- is why ADR 0018 authorises ONE
gated exception: the adapter re-sends the library's realtime
trigger every ``SOLIX_TRIGGER_INTERVAL_SECONDS`` (default 240s,
0 disables) while subscribed, mimicking the app-open trigger the
maintainer documents. The trigger authorises the next ``timeout``
seconds of realtime publication (clamped to the library's 30-600s
command range); it changes no device setting and carries no
control payload beyond "publish realtime data".

Failure behaviour: setup failures (device not found, passive device,
no MQTT session, subscribe error, authentication failure) raise
``AnkerAdapterError`` so the poller's run loop backs off (60s) instead
of hammering login/subscribe in a tight loop. A missing library
installation instead waits on the stop event, as before: that is a
deployment problem, not a transient one, and retrying it would spam
the log. Once subscribed, the paho network thread drives delivery;
the update callback runs on that thread and ``on_reading``
(``Poller.handle_reading``) is synchronous throughout (urllib store,
deque buffer, file writes), matching the library's own consumers.
Handler errors are caught and logged so a bad reading never kills the
network loop. Disconnects are handled by the library (reconnect +
resubscribe); prolonged silence surfaces as staleness in the NUT
writer / health endpoint, never as fresh-looking data.
"""
from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging

LOGGER = logging.getLogger(__name__)

# Methods that must NEVER be invoked by this poller. Listed here for the
# no-control test and for reviewers; none of these names is called below.
# ("publish" is a session-level control path; the device has no such
# method in v3.9.2, but the name stays listed so a future drift that
# reintroduces a publish call is caught by the source scan.)
# EXCEPTION (ADR 0018, Sherman-authorised 14 Dec 2026): the
# session-level ``realtime_trigger`` IS called -- but ONLY from
# ``_send_trigger``, the single choke point, on a fixed interval while
# subscribed. ``status_request`` (the other trigger-shaped publish)
# stays forbidden: the A1763 supports realtime_trigger and needs no
# status request, and no other publish of any kind is allowed.
NEVER_CALL = (
    "publish", "status_request", "message_poller",
    "run_command", "set_ac_output_switch", "set_ac_charge_limit",
)


class AnkerAdapterError(Exception):
    """Setup/subscription failure: the poller backs off and retries."""


def _maybe_await(value):
    if inspect.isawaitable(value):
        return value

    async def _done():
        return value

    return _done()


class AnkerClientAdapter:
    """Wraps anker-solix-api in subscribe-only mode (v3.9.2 surface)."""

    def __init__(self, config, on_reading, stop_event=None):
        self.config = config
        self.on_reading = on_reading
        self.stop_event = stop_event or asyncio.Event()
        self._device = None
        self._api = None
        self._trigger_logged_first = False

    async def start(self):
        """Connect, subscribe, and block until stop_event is set."""
        try:
            from anker_solix_api.api import AnkerSolixApi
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
            self._api = api
            try:
                await _maybe_await(api.update_sites())
                await _maybe_await(api.get_bind_devices())
                device_info = self._lookup_device(api)
                device = self._create_device(api)
                mqtt_session = await _maybe_await(api.startMqttSession())
                if mqtt_session is None:
                    raise AnkerAdapterError(
                        "MQTT session did not start (no connection to "
                        "the Anker MQTT server)")
                if not self._session_connected(mqtt_session):
                    raise AnkerAdapterError(
                        "MQTT session reported not connected after start")
                self._device = device
                api.mqtt_update_callback(self._on_mqtt_update)
                self._subscribe(mqtt_session, device_info)
                LOGGER.info("Subscribed (subscribe-only) to station "
                            "MQTT stream")
                trigger_task = None
                interval = self._trigger_interval()
                if interval > 0:
                    LOGGER.info(
                        "Realtime trigger enabled: sending every %ds "
                        "(timeout %ds); set "
                        "SOLIX_TRIGGER_INTERVAL_SECONDS=0 to disable",
                        interval, self._trigger_timeout(interval))
                    trigger_task = asyncio.create_task(
                        self._trigger_loop(mqtt_session, device_info))
            except AnkerAdapterError:
                self._stop_session(api)
                raise
            except Exception as exc:
                # Authentication failures (AuthorizationError /
                # InvalidCredentialsError) and rate limits land here
                # too; the poller backs off 60s on any exception from
                # start(), so login is never hammered in a tight loop.
                LOGGER.error("Anker setup failed (%s: %s); will retry "
                             "after backoff", type(exc).__name__, exc)
                self._stop_session(api)
                raise AnkerAdapterError(str(exc)) from exc
            try:
                await self.stop_event.wait()
            finally:
                if trigger_task is not None:
                    trigger_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await trigger_task
                self._stop_session(api)

    def _trigger_interval(self):
        """Realtime-trigger cadence in seconds; 0 disables the trigger."""
        try:
            interval = int(
                getattr(self.config, "trigger_interval_seconds", 240) or 0)
        except (TypeError, ValueError):
            interval = 240
        return max(0, interval)

    @staticmethod
    def _trigger_timeout(interval):
        """Trigger authorisation window, clamped to the library's
        command range (30-600s; see CMD_REALTIME_TRIGGER)."""
        return max(30, min(600, interval))

    async def _trigger_loop(self, mqtt_session, device_info):
        """Re-send the realtime trigger while subscribed (ADR 0018).

        Fires immediately, then every interval. A failed send is
        logged and retried after the normal interval -- never a tight
        loop, never fatal to the stream. The loop ends when the stop
        event is set or the session has no realtime_trigger method
        (library drift: disable loudly rather than guessing).
        """
        trigger = getattr(mqtt_session, "realtime_trigger", None)
        if not callable(trigger):
            LOGGER.error("Realtime trigger unavailable: MQTT session "
                         "has no realtime_trigger method; trigger "
                         "disabled, stream stays subscribe-only")
            return
        interval = self._trigger_interval()
        while not self.stop_event.is_set():
            if self._session_connected(mqtt_session):
                self._send_trigger(mqtt_session, device_info)
            else:
                LOGGER.debug("Skipping realtime trigger: MQTT session "
                             "not connected")
            try:
                await asyncio.wait_for(self.stop_event.wait(),
                                       timeout=interval)
            except asyncio.TimeoutError:
                pass

    def _send_trigger(self, mqtt_session, device_info):
        """THE single choke point for realtime_trigger (ADR 0018).

        The only place in this codebase that calls the library's
        realtime_trigger publish: one trigger authorising the device
        to publish realtime data for the next ``timeout`` seconds. It
        changes no device setting and carries no control payload.
        Every attempt is audit-logged at DEBUG; the first success is
        logged at INFO. Failures are logged and never raised: a failed
        trigger must not kill the stream.
        """
        interval = self._trigger_interval()
        timeout = self._trigger_timeout(interval)
        LOGGER.debug("Realtime trigger audit: sending (interval=%ds "
                     "timeout=%ds)", interval, timeout)
        try:
            resp = mqtt_session.realtime_trigger(deviceDict=device_info,
                                                 timeout=timeout)
        except Exception as exc:
            LOGGER.warning("Realtime trigger failed (%s); will retry "
                           "in %ds", type(exc).__name__, interval)
            return False
        if getattr(resp, "rc", 0):
            LOGGER.warning("Realtime trigger not accepted by MQTT "
                           "client (rc=%s); will retry in %ds",
                           getattr(resp, "rc", "?"), interval)
            return False
        if not self._trigger_logged_first:
            self._trigger_logged_first = True
            LOGGER.info("First realtime trigger sent (timeout %ds); "
                        "station should publish realtime data", timeout)
        return True

    def _lookup_device(self, api):
        devices = getattr(api, "devices", None) or {}
        if not isinstance(devices, dict):
            raise AnkerAdapterError("Anker device list is not a mapping")
        info = devices.get(self.config.device_sn)
        if not isinstance(info, dict):
            raise AnkerAdapterError(
                "Device not found in Anker account device list; check "
                "ANKER_DEVICE_SN and that the owner account is used")
        if info.get("is_passive"):
            raise AnkerAdapterError(
                "Device is passive (no Wi-Fi binding); it cannot be "
                "subscribed to")
        if info.get("mqtt_supported") is False:
            raise AnkerAdapterError(
                "Device does not support MQTT streaming")
        return info

    def _create_device(self, api):
        # Exactly one import path (verified against v3.9.2). No fallback:
        # the 0.1.0 fallback imports silently failed and the adapter
        # waited forever with no subscription.
        try:
            from anker_solix_api.mqtt_factory import SolixMqttDeviceFactory
        except ImportError as exc:
            raise AnkerAdapterError(
                "MQTT device factory import failed: {}".format(exc)) from exc
        try:
            factory = SolixMqttDeviceFactory(api, self.config.device_sn)
            device = factory.create_device()
        except Exception as exc:
            raise AnkerAdapterError(
                "MQTT device creation failed ({})".format(
                    type(exc).__name__)) from exc
        if device is None:
            raise AnkerAdapterError(
                "Could not create the MQTT device object for the "
                "configured serial")
        return device

    @staticmethod
    def _session_connected(mqtt_session):
        checker = getattr(mqtt_session, "is_connected", None)
        if not callable(checker):
            return True
        try:
            return bool(checker())
        except Exception:
            return False

    def _subscribe(self, mqtt_session, device_info):
        get_prefix = getattr(mqtt_session, "get_topic_prefix", None)
        if not callable(get_prefix):
            raise AnkerAdapterError(
                "MQTT session has no topic-prefix helper")
        try:
            prefix = get_prefix(deviceDict=device_info)
        except Exception as exc:
            raise AnkerAdapterError(
                "Could not build the MQTT topic prefix ({})".format(
                    type(exc).__name__)) from exc
        if not prefix:
            raise AnkerAdapterError(
                "Empty MQTT topic prefix; MQTT connection info is missing")
        topic = prefix + "#"
        try:
            err = mqtt_session.subscribe(topic)
        except Exception as exc:
            raise AnkerAdapterError(
                "MQTT subscribe failed ({})".format(
                    type(exc).__name__)) from exc
        # subscribe() returns an MQTT error code (0 on success) when
        # connected, or None when the topic is queued. Any truthy code
        # is a failure; the SUBACK populates the subscription set
        # asynchronously, so is_subscribed() is not gated on here.
        if err:
            raise AnkerAdapterError(
                "MQTT subscribe failed (error code {})".format(err))
        # The serial is deliberately not logged with the topic.

    def _on_mqtt_update(self, device_sn, *args, **kwargs):
        """Per-message hook: read the decoded cache, never command.

        Invoked by the library (on the paho network thread) with the
        serial whose cache gained new values.
        """
        if device_sn != self.config.device_sn:
            return
        device = self._device
        if device is None:
            return
        try:
            raw = device.get_status()
        except Exception as exc:
            LOGGER.warning("Reading device cache failed (%s)",
                           type(exc).__name__)
            return
        if isinstance(raw, dict) and raw:
            try:
                self.on_reading(raw)
            except Exception as exc:
                LOGGER.warning("Reading handler failed (%s)",
                               type(exc).__name__)

    def _stop_session(self, api):
        try:
            api.stopMqttSession()
        except Exception as exc:
            LOGGER.debug("Stopping MQTT session failed (%s)",
                         type(exc).__name__)
        self._device = None
        self._api = None
