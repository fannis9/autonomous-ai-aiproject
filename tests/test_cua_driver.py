"""Focused fake-process tests for the read-only upstream observer."""

import json
import hashlib
import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from autonomous_ai.cua_driver import (CUA_DRIVER_VERSION, CuaDriverObserver,
                                      CuaDriverSetValueAdapter,
                                      CuaDriverSetValueTool)
from autonomous_ai.desktop import (DesktopActionResult, DesktopControl,
                                   DesktopObservation, ForegroundWindowIdentity,
                                   ObservationError, SetValueRequest,
                                   WindowsRuntimeObserver)
from autonomous_ai.__main__ import _runtime_desktop_components, main


class CuaDriverObserverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.executable = Path(self.temp.name) / "cua-driver.exe"
        self.executable.write_bytes(b"fixture")
        self.identity = ForegroundWindowIdentity(42, 1001, "Fixture", "fixture.exe")

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def completed(arguments, stdout, returncode=0):
        return subprocess.CompletedProcess(arguments, returncode, stdout, b"private stderr")

    def test_exact_foreground_tree_is_read_without_screenshot_or_legacy_action_targets(self):
        calls = []
        response = {"pid": 42, "window_id": 1001, "element_count": 2,
            "truncated": False, "tree_markdown": "- [0] Window Fixture\n  - [1] Text hello",
            "elements": [{"element_index": 0, "role": "Window", "label": "Fixture"}]}

        def run(arguments, **kwargs):
            calls.append((arguments, kwargs))
            if arguments[-1] == "--version":
                return self.completed(arguments, f"cua-driver {CUA_DRIVER_VERSION}\n".encode())
            return self.completed(arguments, json.dumps(response).encode())

        observer = CuaDriverObserver(self.executable, socket=r"\\.\pipe\fixture",
            process_runner=run, identity_provider=lambda: self.identity)
        result = observer.observe_foreground(max_elements=40, max_chars=30,
                                             expected_identity=self.identity)
        self.assertEqual((42, 1001, "Fixture", 2, True, ()),
            (result.process_id, result.window_handle, result.window_title,
             result.element_count, result.truncated, result.controls))
        command, options = calls[1]
        self.assertEqual([str(self.executable.resolve()), "call", "get_window_state",
                          "--socket", r"\\.\pipe\fixture"], command)
        payload = json.loads(options["input"])
        self.assertEqual({"pid": 42, "window_id": 1001,
            "include_accessibility_tree": True, "include_screenshot": False,
            "tree_format": "both", "max_elements": 40, "timeout_ms": 8000}, payload)
        self.assertFalse(any(key in options["env"] for key in
                             ("AUTONOMOUS_AI_MODEL_API_KEY", "HTTPS_PROXY", "HTTP_PROXY")))

    def test_version_mismatch_and_private_driver_error_fail_with_fixed_codes(self):
        mismatch = CuaDriverObserver(self.executable,
            process_runner=lambda arguments, **_kwargs:
                self.completed(arguments, b"cua-driver 9.9.9\n"),
            identity_provider=lambda: self.identity)
        with self.assertRaises(ObservationError) as version_error:
            mismatch.observe_foreground()
        self.assertEqual("helper_protocol_invalid", version_error.exception.error_code)

        def unavailable(arguments, **_kwargs):
            if arguments[-1] == "--version":
                return self.completed(arguments, f"cua-driver {CUA_DRIVER_VERSION}\n".encode())
            return self.completed(arguments, b"private stdout", returncode=1)

        failed = CuaDriverObserver(self.executable, process_runner=unavailable,
            identity_provider=lambda: self.identity)
        with self.assertRaises(ObservationError) as driver_error:
            failed.observe_foreground()
        self.assertEqual("helper_start_failed", driver_error.exception.error_code)
        self.assertNotIn("private", str(driver_error.exception))

    def test_changed_foreground_fails_before_cua_tree_call(self):
        calls = []
        changed = ForegroundWindowIdentity(42, 1002, "Other", "fixture.exe")

        def run(arguments, **_kwargs):
            calls.append(arguments)
            return self.completed(arguments, f"cua-driver {CUA_DRIVER_VERSION}\n".encode())

        observer = CuaDriverObserver(self.executable, process_runner=run,
            identity_provider=lambda: changed)
        with self.assertRaises(ObservationError) as error:
            observer.observe_foreground(expected_identity=self.identity)
        self.assertEqual("foreground_mismatch", error.exception.error_code)
        self.assertEqual(1, len(calls), "tree read must not start after identity mismatch")

    def test_action_snapshot_exposes_only_complete_native_edit_tokens(self):
        response = {"pid": 42, "window_id": 1001, "snapshot_id": "s0000002a",
            "element_count": 3, "elements_complete": True, "truncated": False,
            "tree_markdown": "tree", "elements": [
                {"element_index": 1, "role": "Edit", "label": "Safe field",
                 "enabled": True, "actions": ["set_value"],
                 "element_token": "s0000002a:1"},
                {"element_index": 2, "role": "Edit", "label": "Web field",
                 "enabled": True, "in_web_content": True, "actions": ["set_value"],
                 "element_token": "s0000002a:2"},
                {"element_index": 3, "role": "Button", "label": "Submit",
                 "enabled": True, "actions": ["invoke"],
                 "element_token": "s0000002a:3"}]}

        def run(arguments, **_kwargs):
            output = (f"cua-driver {CUA_DRIVER_VERSION}\n".encode()
                      if arguments[-1] == "--version" else json.dumps(response).encode())
            return self.completed(arguments, output)

        observer = CuaDriverObserver(self.executable, process_runner=run,
            identity_provider=lambda: self.identity, expose_action_targets=True)
        result = observer.observe_foreground()
        self.assertEqual(1, len(result.controls))
        self.assertEqual(("ControlType.Edit", "s0000002a:1", "Safe field"),
            (result.controls[0].control_type, result.controls[0].automation_id,
             result.controls[0].name))

    def test_set_value_uses_fresh_token_background_delivery_and_verify_state(self):
        calls = []
        verification = {"status": "satisfied", "stable": True,
            "elapsed_ms": 2, "samples": 2,
            "predicates": [{"index": 0, "status": "satisfied",
                            "unknown_reason": None, "observed_json": None}]}

        def run(arguments, **kwargs):
            calls.append((arguments, kwargs))
            if arguments[-1] == "--version":
                return self.completed(arguments, f"cua-driver {CUA_DRIVER_VERSION}\n".encode())
            if "set_value" in arguments:
                return self.completed(arguments, b"value write accepted")
            return self.completed(arguments, json.dumps(verification).encode())

        adapter = CuaDriverSetValueAdapter(self.executable, socket=r"\\.\pipe\act",
            process_runner=run, identity_provider=lambda: self.identity)
        request = SetValueRequest(self.identity.window_fingerprint,
                                  "s0000002a:1", "Safe field", "hello")
        action_id = "11111111-1111-4111-8111-111111111111"
        result = adapter.set_value(request, confirmed=True, action_id=action_id)
        self.assertTrue(result.verified)
        set_payload = json.loads(calls[1][1]["input"])
        self.assertEqual({"pid": 42, "window_id": 1001,
            "element_token": "s0000002a:1", "value": "hello",
            "delivery_mode": "background"}, set_payload)
        verify_payload = json.loads(calls[2][1]["input"])
        self.assertFalse(verify_payload["include_screenshot"])
        self.assertEqual("hello", verify_payload["expect"][0]["element"]["value_equals"])
        self.assertEqual("Safe field",
            verify_payload["expect"][0]["element"]["selector"]["label_contains"])

        verification["status"] = "unknown"
        verification["stable"] = False
        verification["predicates"][0]["status"] = "unknown"
        verification["predicates"][0]["unknown_reason"] = "multi_match"
        with self.assertRaises(ObservationError) as error:
            adapter.set_value(request, confirmed=True,
                action_id="22222222-2222-4222-8222-222222222222")
        self.assertEqual("readback_mismatch", error.exception.error_code)

    def test_runtime_selects_matched_cua_observer_and_tool_only_when_enabled(self):
        settings = SimpleNamespace(cua_driver_set_value_enabled=True,
            cua_driver_executable=self.executable,
            cua_driver_action_socket=r"\\.\pipe\act")
        observer, tool = _runtime_desktop_components(settings, object())
        self.assertIsInstance(observer, WindowsRuntimeObserver)
        self.assertIsInstance(observer.observer, CuaDriverObserver)
        self.assertTrue(observer.observer.expose_action_targets)
        self.assertIsInstance(tool, CuaDriverSetValueTool)
        self.assertEqual(r"\\.\pipe\act", tool.adapter.socket)

    def test_explicit_cli_observe_then_write_routes_to_enabled_cua_backend(self):
        database = Path(self.temp.name) / "acceptance.sqlite3"
        settings = SimpleNamespace(database_path=database,
            cua_driver_set_value_enabled=True,
            cua_driver_executable=self.executable,
            cua_driver_action_socket=r"\\.\pipe\act")
        observation = DesktopObservation("2026-11-05T00:00:00+00:00", 42,
            "Fixture", "fixture tree", 1, False,
            (DesktopControl("ControlType.Edit", "s0000002a:1",
                            "Safe field", True, False),), 1001)

        class FakeObserver:
            def __init__(self, *_args, **kwargs):
                self.kwargs = kwargs

            def observe_foreground(self, **_kwargs):
                return observation

        output = io.StringIO()
        with patch("autonomous_ai.__main__.Settings.from_env", return_value=settings), \
                patch("autonomous_ai.__main__.CuaDriverObserver", FakeObserver), \
                redirect_stdout(output):
            self.assertEqual(0, main(["observe-foreground", "--confirm-readonly"]))
        observed = json.loads(output.getvalue())
        self.assertEqual("s0000002a:1", observed["controls"][0]["automation_id"])

        class FakeAdapter:
            def set_value(self, request, *, confirmed, action_id):
                self.request = request
                return DesktopActionResult(action_id, confirmed, len(request.value),
                    hashlib.sha256(request.value.encode()).hexdigest(),
                    "2026-11-05T00:00:01+00:00")

        adapter = FakeAdapter()
        output = io.StringIO()
        with patch("autonomous_ai.__main__.Settings.from_env", return_value=settings), \
                patch("autonomous_ai.__main__._runtime_desktop_components",
                      return_value=(None, SimpleNamespace(adapter=adapter))), \
                redirect_stdout(output):
            result = main(["desktop-set-value", "--confirm-action",
                "--window-fingerprint", observation.window_fingerprint,
                "--automation-id", "s0000002a:1", "--name", "Safe field",
                "--value", "synthetic m41 value"])
        self.assertEqual(0, result)
        self.assertEqual("s0000002a:1", adapter.request.automation_id)
        self.assertNotIn("synthetic m41 value", output.getvalue())


if __name__ == "__main__":
    unittest.main()
