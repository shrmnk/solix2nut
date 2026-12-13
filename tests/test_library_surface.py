"""Smoke checks against the REAL installed anker-solix-api package.

No network, no credentials: import + signature checks only. Skipped
where the library is not installed (it is a pinned git dependency, so
it is present in the production image and in a full dev install).

These checks exist because the 0.1.0 adapter was written against a
remembered surface that did not match v3.9.2. If upstream moves a
class or a method, this file -- not a live credential -- is what
catches it first.
"""
import importlib.util
import inspect
import unittest

HAS_LIBRARY = importlib.util.find_spec("anker_solix_api") is not None


@unittest.skipUnless(HAS_LIBRARY, "anker-solix-api is not installed")
class LibrarySurfaceTest(unittest.TestCase):
    def test_top_level_exports_no_api_class(self):
        # The package __init__ only re-exports submodules; the class
        # must NOT be importable from the package root. (The 0.1.0
        # adapter imported it from there and always failed.)
        import anker_solix_api

        self.assertFalse(hasattr(anker_solix_api, "AnkerSolixApi"))
        with self.assertRaises(ImportError):
            from anker_solix_api import AnkerSolixApi  # noqa: F401

    def test_api_class_import_path_and_signature(self):
        from anker_solix_api.api import AnkerSolixApi

        params = list(inspect.signature(AnkerSolixApi.__init__).parameters)
        self.assertEqual(params[:5],
                         ["self", "email", "password", "countryId",
                          "websession"])
        for name in ("update_sites", "get_bind_devices", "startMqttSession",
                     "stopMqttSession", "mqtt_update_callback",
                     "register_device_callback", "update_device_mqtt"):
            self.assertTrue(callable(getattr(AnkerSolixApi, name, None)),
                            name)
        self.assertTrue(inspect.iscoroutinefunction(
            AnkerSolixApi.startMqttSession))
        start_params = inspect.signature(
            AnkerSolixApi.startMqttSession).parameters
        self.assertIn("message_callback", start_params)

    def test_factory_import_path(self):
        from anker_solix_api.mqtt_factory import SolixMqttDeviceFactory

        self.assertEqual(
            list(inspect.signature(
                SolixMqttDeviceFactory.__init__).parameters),
            ["self", "api_instance", "device_sn"])
        self.assertTrue(callable(
            getattr(SolixMqttDeviceFactory, "create_device", None)))
        with self.assertRaises(ImportError):
            from anker_solix_api.mqtt_device import (  # noqa: F401
                SolixMqttDeviceFactory)

    def test_device_surface(self):
        from anker_solix_api.mqtt_device import SolixMqttDevice
        from anker_solix_api.mqtt_pps import MODELS, SolixMqttDevicePps

        self.assertIn("A1763", MODELS)
        for name in ("get_status", "get_combined_cache", "is_subscribed",
                     "is_connected", "is_passive"):
            self.assertTrue(callable(getattr(SolixMqttDevice, name, None)),
                            name)
        # There is no device-level subscribe or message callback in
        # v3.9.2; subscription and delivery are session/API level.
        for name in ("subscribe", "message_callback",
                     "set_message_callback"):
            self.assertFalse(hasattr(SolixMqttDevice, name), name)
        self.assertTrue(issubclass(SolixMqttDevicePps, SolixMqttDevice))

    def test_session_surface(self):
        from anker_solix_api.mqtt import AnkerSolixMqttSession

        for name in ("subscribe", "get_topic_prefix", "is_connected",
                     "cleanup", "message_callback"):
            self.assertTrue(
                callable(getattr(AnkerSolixMqttSession, name, None)), name)

    def test_error_classes(self):
        from anker_solix_api import errors

        for name in ("AnkerSolixError", "AuthorizationError",
                     "InvalidCredentialsError", "RequestLimitError",
                     "ConnectError", "NetworkError", "ServerError"):
            self.assertTrue(hasattr(errors, name), name)


if __name__ == "__main__":
    unittest.main()
