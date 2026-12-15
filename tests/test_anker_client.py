"""Tests for the Anker adapter against the REAL anker-solix-api v3.9.2
surface, via fakes that mimic that surface exactly.

The 0.1.0 adapter shipped with fakes-free code that imported
``AnkerSolixApi`` from the package top level (which exports nothing)
and ``SolixMqttDeviceFactory`` from ``mqtt_device`` (it lives in
``mqtt_factory``), then called ``device.subscribe()`` and set a
``message_callback`` attribute -- none of which exist in v3.9.2. No
test exercised the adapter against the real surface, so the breakage
slipped through. These fakes reproduce the verified v3.9.2 shape:

- ``anker_solix_api.api.AnkerSolixApi`` (NOT the package top level)
- ``anker_solix_api.mqtt_factory.SolixMqttDeviceFactory``
- ``api.devices`` is a dict of plain dicts (``is_passive`` /
  ``mqtt_supported`` are dict keys, not attributes)
- ``api.startMqttSession(message_callback=None)``; passing no custom
  callback keeps the library's default extraction running
- ``api.mqtt_update_callback(func)`` with ``func(sn)`` per new-values
  update; ``device.get_status()`` returns the MQTT data cache
- ``session.subscribe(topic)`` on the session, topic
  ``dt/<app>/<pn>/<sn>/#``; error code 0 on success
- ``session.realtime_trigger(deviceDict, timeout, ...)`` is the ONE
  gated publish (ADR 0018): the fake records it; ``status_request``
  exists on the fake only as a recorder proving it is never called
  (the A1763 needs no status request)
- ``api.stopMqttSession()`` on shutdown

No test here touches a real Anker account, broker, or network. The
``aiohttp`` module is faked too: the adapter only needs a client
session object to hand to the (fake) API constructor.
"""
import asyncio
import sys
import types
import unittest

from solix2nut.anker_client import AnkerAdapterError, AnkerClientAdapter
from solix2nut.config import Config


class _FakeAuthorizationError(Exception):
    pass


class _FakeInvalidCredentialsError(Exception):
    pass


class _FakeClientSession:
    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakePublishInfo:
    """Mimics paho.mqtt.client.MQTTMessageInfo (rc 0 = accepted)."""

    def __init__(self, rc=0):
        self.rc = rc


class _FakeMqttSession:
    """Mimics AnkerSolixMqttSession (mqtt.py) subscription behaviour."""

    def __init__(self, api):
        self._api = api
        self.connected = True
        self.subscriptions = set()
        self.subscribe_calls = []
        self.subscribe_error = 0
        self.publish_calls = []
        self.trigger_calls = []
        self.status_request_calls = []
        self.trigger_error = None
        self.mqtt_info = {"app_name": "fakeapp"}

    def get_topic_prefix(self, deviceDict=None, publish=False):
        info = deviceDict or {}
        return "dt/{}/{}/{}/".format(
            self.mqtt_info.get("app_name", ""),
            info.get("device_pn", ""),
            info.get("device_sn", ""),
        )

    def subscribe(self, topic):
        self.subscribe_calls.append(topic)
        if self.subscribe_error:
            return self.subscribe_error
        self.subscriptions.add(topic)
        return 0

    def is_connected(self):
        return self.connected

    def cleanup(self):
        self.connected = False

    def publish(self, *args, **kwargs):
        self.publish_calls.append((args, kwargs))

    def realtime_trigger(self, deviceDict=None, timeout=300,
                         wait_for_publish=0):
        """Mimics AnkerSolixMqttSession.realtime_trigger (mqtt.py).

        Real signature: (deviceDict, timeout=TRIGGER_TIMEOUT_DEF=300,
        wait_for_publish=0). Records the call; raises trigger_error
        when set, to exercise the adapter's failure containment.
        """
        if self.trigger_error is not None:
            raise self.trigger_error
        self.trigger_calls.append({
            "device_sn": (deviceDict or {}).get("device_sn"),
            "timeout": timeout,
        })
        return _FakePublishInfo(rc=0)

    def status_request(self, *args, **kwargs):
        """Recorder only: the adapter must never call this."""
        self.status_request_calls.append((args, kwargs))

    def deliver(self, device_sn, values):
        """Simulate one decoded MQTT message arriving for a device.

        Mirrors the default-extraction path: when the adapter passed no
        custom message callback, the library decodes into the device
        cache and fires the update callback. If a custom callback was
        passed, extraction is replaced by it (and no update fires).
        """
        if self._api.message_callback_arg is not None:
            self._api.message_callback_arg(
                self, "dt/fakeapp/A1763/{}/x".format(device_sn),
                {}, b"", "A1763", device_sn, dict(values))
            return
        device = self._api.created_device
        if device is not None and device.sn == device_sn:
            device.mqttdata.update(values)
        if callable(self._api.update_callback):
            self._api.update_callback(device_sn)


class _FakeDevice:
    """Mimics SolixMqttDevicePps: get_status(), no subscribe/callback."""

    def __init__(self, api, device_sn):
        self.api = api
        self.sn = device_sn
        self.mqttdata = {}
        self.control_calls = []

    def get_status(self):
        return dict(self.mqttdata)

    def get_combined_cache(self):
        base = dict(self.api.devices.get(self.sn, {}))
        base.update(self.mqttdata)
        return base

    def is_subscribed(self):
        return True

    def is_connected(self):
        return True

    def is_passive(self):
        return False

    def publish(self, *args, **kwargs):
        self.control_calls.append("publish")

    def realtime_trigger(self, *args, **kwargs):
        self.control_calls.append("realtime_trigger")

    def status_request(self, *args, **kwargs):
        self.control_calls.append("status_request")

    def run_command(self, *args, **kwargs):
        self.control_calls.append("run_command")

    def set_ac_output(self, *args, **kwargs):
        self.control_calls.append("set_ac_output")


class _FakeDeviceFactory:
    """Mimics SolixMqttDeviceFactory (mqtt_factory.py)."""

    created = []

    def __init__(self, api_instance, device_sn):
        self.api = api_instance
        self.device_sn = device_sn

    def create_device(self):
        if self.api.factory_result is _FakeDeviceFactory.NO_DEVICE:
            return None
        device = _FakeDevice(self.api, self.device_sn)
        self.api.created_device = device
        _FakeDeviceFactory.created.append(device)
        return device

    NO_DEVICE = object()


class _FakeAnkerSolixApi:
    """Mimics AnkerSolixApi (api.py) session/cache behaviour."""

    instances = []
    preset_devices = {}
    preset_update_sites_error = None
    preset_session_result = "session"

    def __init__(self, email, password, countryId, websession, logger,
                 apisession=None):
        self.email = email
        self.password = password
        self.countryId = countryId
        self.devices = dict(_FakeAnkerSolixApi.preset_devices)
        self.mqttsession = None
        self.update_sites_calls = 0
        self.get_bind_devices_calls = 0
        self.message_callback_arg = "unset"
        self.update_callback = None
        self.stop_calls = 0
        self.factory_result = None
        self.created_device = None
        _FakeAnkerSolixApi.instances.append(self)

    async def update_sites(self):
        self.update_sites_calls += 1
        if _FakeAnkerSolixApi.preset_update_sites_error is not None:
            raise _FakeAnkerSolixApi.preset_update_sites_error
        return dict(self.devices)

    async def get_bind_devices(self):
        self.get_bind_devices_calls += 1
        return dict(self.devices)

    async def startMqttSession(self, message_callback=None, fromFile=False):
        self.message_callback_arg = message_callback
        if _FakeAnkerSolixApi.preset_session_result is None:
            return None
        self.mqttsession = _FakeMqttSession(self)
        return self.mqttsession

    def mqtt_update_callback(self, func=None):
        if callable(func):
            self.update_callback = func
        return self.update_callback

    def stopMqttSession(self):
        self.stop_calls += 1
        if self.mqttsession is not None:
            self.mqttsession.cleanup()
            self.mqttsession = None
        self.update_callback = None
        for dev in self.devices.values():
            if isinstance(dev, dict):
                dev.pop("mqtt_data", None)


def _device_info(sn="TESTSN0000", **overrides):
    info = {
        "device_sn": sn,
        "device_pn": "A1763",
        "type": "pps",
        "mqtt_supported": True,
    }
    info.update(overrides)
    return info


class AnkerClientAdapterTest(unittest.TestCase):
    def setUp(self):
        self._saved_modules = {}
        pkg = types.ModuleType("anker_solix_api")
        api_mod = types.ModuleType("anker_solix_api.api")
        api_mod.AnkerSolixApi = _FakeAnkerSolixApi
        factory_mod = types.ModuleType("anker_solix_api.mqtt_factory")
        factory_mod.SolixMqttDeviceFactory = _FakeDeviceFactory
        errors_mod = types.ModuleType("anker_solix_api.errors")
        errors_mod.AnkerSolixError = Exception
        errors_mod.AuthorizationError = _FakeAuthorizationError
        errors_mod.InvalidCredentialsError = _FakeInvalidCredentialsError
        errors_mod.RequestLimitError = Exception
        aiohttp_mod = types.ModuleType("aiohttp")
        aiohttp_mod.ClientSession = _FakeClientSession
        pkg.api = api_mod
        pkg.mqtt_factory = factory_mod
        pkg.errors = errors_mod
        for name, mod in {
            "anker_solix_api": pkg,
            "anker_solix_api.api": api_mod,
            "anker_solix_api.mqtt_factory": factory_mod,
            "anker_solix_api.errors": errors_mod,
            "aiohttp": aiohttp_mod,
        }.items():
            self._saved_modules[name] = sys.modules.get(name, None)
            sys.modules[name] = mod
        _FakeAnkerSolixApi.instances = []
        _FakeAnkerSolixApi.preset_devices = {
            "TESTSN0000": _device_info(),
        }
        _FakeAnkerSolixApi.preset_update_sites_error = None
        _FakeAnkerSolixApi.preset_session_result = "session"
        _FakeDeviceFactory.created = []

    def tearDown(self):
        for name, mod in self._saved_modules.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod

    def _config(self):
        return Config(anker_email="fake@example.invalid",
                      anker_password="fake",
                      anker_country="SG",
                      device_sn="TESTSN0000")

    async def _run_until_subscribed(self, adapter, stop_event):
        task = asyncio.create_task(adapter.start())
        for _ in range(100):
            if _FakeAnkerSolixApi.instances:
                api = _FakeAnkerSolixApi.instances[0]
                if api.mqttsession is not None and api.mqttsession.subscribe_calls:
                    break
            await asyncio.sleep(0.01)
        else:
            self.fail("adapter did not subscribe")
        return task, api

    def test_subscribe_and_deliver_readings(self):
        async def scenario():
            received = []
            stop_event = asyncio.Event()
            adapter = AnkerClientAdapter(self._config(), received.append,
                                         stop_event)
            task, api = await self._run_until_subscribed(adapter, stop_event)
            # No custom message callback: default extraction must run.
            self.assertIsNone(api.message_callback_arg)
            self.assertEqual(api.update_sites_calls, 1)
            self.assertEqual(api.get_bind_devices_calls, 1)
            session = api.mqttsession
            self.assertEqual(session.subscribe_calls,
                             ["dt/fakeapp/A1763/TESTSN0000/#"])
            session.deliver("TESTSN0000", {
                "battery_soc": 62, "ac_input_power": 0,
                "ac_output_power": 150, "working_status": 1})
            self.assertEqual(received, [{
                "battery_soc": 62, "ac_input_power": 0,
                "ac_output_power": 150, "working_status": 1}])
            # Messages for other serials are ignored.
            session.deliver("OTHERSN0000", {"battery_soc": 99})
            self.assertEqual(len(received), 1)
            device = api.created_device
            self.assertEqual(device.control_calls, [])
            self.assertEqual(session.publish_calls, [])
            stop_event.set()
            await asyncio.wait_for(task, timeout=5)
            self.assertEqual(api.stop_calls, 1)
            self.assertFalse(session.is_connected())

        asyncio.run(scenario())

    def _config_with_trigger(self, interval):
        config = self._config()
        config.trigger_interval_seconds = interval
        return config

    async def _wait_for_trigger(self, api, timeout=1.0):
        for _ in range(100):
            session = api.mqttsession
            if session is not None and session.trigger_calls:
                return session
            await asyncio.sleep(timeout / 100)
        self.fail("adapter did not send a realtime trigger")

    def test_trigger_fires_immediately_then_repeats(self):
        async def scenario():
            received = []
            stop_event = asyncio.Event()
            adapter = AnkerClientAdapter(
                self._config_with_trigger(1), received.append, stop_event)
            task, api = await self._run_until_subscribed(adapter, stop_event)
            session = await self._wait_for_trigger(api)
            await asyncio.sleep(2.2)
            # Immediate fire + repeats every 1s; timeout clamped to
            # the 30s command minimum. No other publish of any kind.
            self.assertGreaterEqual(len(session.trigger_calls), 2)
            for call in session.trigger_calls:
                self.assertEqual(call["device_sn"], "TESTSN0000")
                self.assertEqual(call["timeout"], 30)
            self.assertEqual(session.publish_calls, [])
            self.assertEqual(session.status_request_calls, [])
            count = len(session.trigger_calls)
            stop_event.set()
            await asyncio.wait_for(task, timeout=5)
            await asyncio.sleep(0.2)
            self.assertEqual(len(session.trigger_calls), count)
            self.assertEqual(api.stop_calls, 1)

        asyncio.run(scenario())

    def test_trigger_timeout_clamped_to_command_range(self):
        async def scenario():
            stop_event = asyncio.Event()
            adapter = AnkerClientAdapter(
                self._config_with_trigger(900), lambda raw: None,
                stop_event)
            task, api = await self._run_until_subscribed(adapter, stop_event)
            session = await self._wait_for_trigger(api)
            # Re-send cadence stays 900s, but the timeout sent is
            # clamped to the library's 600s command maximum.
            self.assertEqual(session.trigger_calls[0]["timeout"], 600)
            stop_event.set()
            await asyncio.wait_for(task, timeout=5)

        asyncio.run(scenario())

    def test_trigger_disabled_when_interval_zero(self):
        async def scenario():
            stop_event = asyncio.Event()
            adapter = AnkerClientAdapter(
                self._config_with_trigger(0), lambda raw: None, stop_event)
            task, api = await self._run_until_subscribed(adapter, stop_event)
            await asyncio.sleep(0.3)
            self.assertEqual(api.mqttsession.trigger_calls, [])
            stop_event.set()
            await asyncio.wait_for(task, timeout=5)

        asyncio.run(scenario())

    def test_trigger_interval_comes_from_each_adapter_config(self):
        # Per-iteration config refresh builds a new adapter from each
        # fresh Config: every adapter must read the cadence from its
        # OWN config object, with no shared or global state leaking
        # between adapters. The stale-config fix must not change this.
        off = AnkerClientAdapter(self._config_with_trigger(0),
                                 lambda raw: None)
        fast = AnkerClientAdapter(self._config_with_trigger(1),
                                  lambda raw: None)
        default = AnkerClientAdapter(self._config(), lambda raw: None)
        self.assertEqual(off._trigger_interval(), 0)
        self.assertEqual(fast._trigger_interval(), 1)
        self.assertEqual(default._trigger_interval(), 240)
        self.assertEqual(fast._trigger_timeout(1), 30)

    def test_trigger_failure_does_not_kill_stream(self):
        async def scenario():
            orig = _FakeMqttSession.realtime_trigger

            def boom(self, deviceDict=None, timeout=300, wait_for_publish=0):
                raise RuntimeError("trigger boom")

            _FakeMqttSession.realtime_trigger = boom
            try:
                received = []
                stop_event = asyncio.Event()
                adapter = AnkerClientAdapter(
                    self._config_with_trigger(1), received.append,
                    stop_event)
                task, api = await self._run_until_subscribed(
                    adapter, stop_event)
                await asyncio.sleep(1.5)
                # Stream survives repeated trigger failures: readings
                # still arrive and the task is still blocked on stop.
                api.mqttsession.deliver("TESTSN0000", {
                    "battery_soc": 62, "ac_input_power": 0,
                    "ac_output_power": 150, "working_status": 1})
                self.assertEqual(len(received), 1)
                self.assertFalse(task.done())
                stop_event.set()
                await asyncio.wait_for(task, timeout=5)
            finally:
                _FakeMqttSession.realtime_trigger = orig

        asyncio.run(scenario())

    def test_device_not_found_raises(self):
        async def scenario():
            _FakeAnkerSolixApi.preset_devices = {}
            adapter = AnkerClientAdapter(self._config(), lambda raw: None)
            with self.assertRaises(AnkerAdapterError):
                await adapter.start()
            self.assertEqual(_FakeAnkerSolixApi.instances[0].stop_calls, 1)

        asyncio.run(scenario())

    def test_passive_device_raises(self):
        async def scenario():
            _FakeAnkerSolixApi.preset_devices = {
                "TESTSN0000": _device_info(is_passive=True),
            }
            adapter = AnkerClientAdapter(self._config(), lambda raw: None)
            with self.assertRaises(AnkerAdapterError):
                await adapter.start()

        asyncio.run(scenario())

    def test_mqtt_unsupported_device_raises(self):
        async def scenario():
            _FakeAnkerSolixApi.preset_devices = {
                "TESTSN0000": _device_info(mqtt_supported=False),
            }
            adapter = AnkerClientAdapter(self._config(), lambda raw: None)
            with self.assertRaises(AnkerAdapterError):
                await adapter.start()

        asyncio.run(scenario())

    def test_auth_failure_raises_without_subscribing(self):
        async def scenario():
            _FakeAnkerSolixApi.preset_update_sites_error = \
                _FakeAuthorizationError("401 login failed")
            adapter = AnkerClientAdapter(self._config(), lambda raw: None)
            with self.assertRaises(AnkerAdapterError):
                await adapter.start()
            api = _FakeAnkerSolixApi.instances[0]
            self.assertIsNone(api.mqttsession)

        asyncio.run(scenario())

    def test_session_start_failure_raises(self):
        async def scenario():
            _FakeAnkerSolixApi.preset_session_result = None
            adapter = AnkerClientAdapter(self._config(), lambda raw: None)
            with self.assertRaises(AnkerAdapterError):
                await adapter.start()

        asyncio.run(scenario())

    def test_subscribe_error_raises(self):
        async def scenario():
            received = []
            stop_event = asyncio.Event()
            adapter = AnkerClientAdapter(self._config(), received.append,
                                         stop_event)

            orig_start = _FakeAnkerSolixApi.startMqttSession

            async def failing_start(self, message_callback=None,
                                    fromFile=False):
                session = await orig_start(self, message_callback, fromFile)
                session.subscribe_error = 7
                return session

            _FakeAnkerSolixApi.startMqttSession = failing_start
            try:
                with self.assertRaises(AnkerAdapterError):
                    await adapter.start()
            finally:
                _FakeAnkerSolixApi.startMqttSession = orig_start
            self.assertEqual(received, [])

        asyncio.run(scenario())

    def test_factory_returns_none_raises(self):
        async def scenario():
            api = _FakeAnkerSolixApi
            orig_create = _FakeDeviceFactory.create_device

            def none_create(self):
                return None

            _FakeDeviceFactory.create_device = none_create
            try:
                adapter = AnkerClientAdapter(self._config(),
                                             lambda raw: None)
                with self.assertRaises(AnkerAdapterError):
                    await adapter.start()
            finally:
                _FakeDeviceFactory.create_device = orig_create

        asyncio.run(scenario())

    def test_missing_library_waits_for_stop(self):
        # The api submodule exists but exports no AnkerSolixApi: the
        # from-import raises ImportError and the adapter waits instead
        # of crashing or hammering.
        sys.modules["anker_solix_api.api"] = types.ModuleType(
            "anker_solix_api.api")

        async def scenario():
            stop_event = asyncio.Event()
            adapter = AnkerClientAdapter(self._config(), lambda raw: None, stop_event)
            task = asyncio.create_task(adapter.start())
            await asyncio.sleep(0.05)
            self.assertFalse(task.done())
            stop_event.set()
            await asyncio.wait_for(task, timeout=5)

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
