"""Read-only Windows UI Automation adapter boundary tests."""

import json
import base64
import subprocess
import tempfile
import unittest
import hashlib
import ctypes
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from autonomous_ai.desktop import (DesktopActionResult, DesktopObservation, ObservationError,
    DesktopControl, SetValueRequest, WindowsRuntimeObserver, WindowsSetValueTool,
    WindowsUIAAdapter, WindowsUIAObserver, record_action_prepared,
    record_action_result, record_action_review, record_action_uncertain, record_observation)
from autonomous_ai.store import SQLiteStore


class DesktopObserverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.script = Path(self.temp.name) / "stub.ps1"
        self.script.write_text("# test helper", encoding="utf-8")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_parses_accessibility_text_and_window_fingerprint(self) -> None:
        payload = {"captured_at": "2026-10-28T10:00:00Z", "process_id": 42,
                   "window_handle": 100, "window_title": "Notes",
                   "elements": [{"text": "hello"}, {"text": "world"}], "truncated": False}
        process = unittest.mock.Mock(returncode=0)
        process.communicate.return_value = (base64.b64encode(json.dumps(payload).encode()), b"")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=process) as run:
            observation = WindowsUIAObserver(script_path=self.script).observe_foreground(max_elements=10, max_chars=100)
        self.assertEqual("hello\nworld", observation.text)
        self.assertEqual(42, observation.process_id)
        self.assertEqual(100, observation.window_handle)
        self.assertEqual(16, len(observation.window_fingerprint))
        same_title_other_window = DesktopObservation(observation.captured_at, 42, "Notes", "", 0, False,
                                                     window_handle=101)
        self.assertNotEqual(observation.window_fingerprint, same_title_other_window.window_fingerprint)
        self.assertIn("-MaxChars", run.call_args.args[0])

    def test_timeout_and_helper_error_are_sanitized(self) -> None:
        process = unittest.mock.Mock(returncode=-9)
        process.communicate.return_value = (b"", b"")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=process), \
                patch("autonomous_ai.desktop.time.monotonic", side_effect=[0, 2]):
            with self.assertRaisesRegex(ObservationError, "timed out"):
                WindowsUIAObserver(script_path=self.script, timeout_seconds=1).observe_foreground()
        bad = unittest.mock.Mock(returncode=1)
        bad.communicate.return_value = (b"", b"secret document text")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=bad):
            with self.assertRaises(ObservationError) as error:
                WindowsUIAObserver(script_path=self.script).observe_foreground()
        self.assertNotIn("secret", str(error.exception))

    def test_invalid_or_ambiguous_window_response_is_rejected(self) -> None:
        result = unittest.mock.Mock(returncode=0)
        result.communicate.return_value = (base64.b64encode(json.dumps({"captured_at": "bad", "process_id": 1,
            "window_title": "", "elements": [], "truncated": False}).encode()), b"")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=result):
            with self.assertRaises(ObservationError):
                WindowsUIAObserver(script_path=self.script).observe_foreground()

    def test_capture_limits_are_bounded(self) -> None:
        with self.assertRaises(ValueError):
            WindowsUIAObserver(script_path=self.script).observe_foreground(max_chars=1000000)

    def test_observation_audit_persists_hash_and_metadata_but_not_text_or_title(self) -> None:
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as temp:
            secret = "private page content"
            observation = DesktopObservation("2026-10-28T10:00:00+00:00", 7, "Secret Window Title", secret, 1, False)
            with SQLiteStore(Path(temp) / "audit.sqlite3") as store:
                event = record_observation(store, observation)
                payload = str(event.payload)
                self.assertNotIn(secret, payload)
                self.assertNotIn(observation.window_title, payload)
                self.assertEqual(64, len(event.payload["text_sha256"]))
                self.assertFalse(event.payload["text_persisted"])

    def test_runtime_observer_exposes_only_unique_bounded_edit_targets_transiently(self) -> None:
        private_text = "private observation body"
        observation = DesktopObservation("2026-10-28T10:00:00+00:00", 7, "Notes",
            private_text, 7, False, controls=(
                DesktopControl("ControlType.Edit", "search-box", "Search\nfield", True, False),
                DesktopControl("ControlType.Edit", "disabled", "Disabled", False, False),
                DesktopControl("ControlType.Edit", "password", "Password", True, True),
                DesktopControl("ControlType.Button", "button", "Button", True, False),
                DesktopControl("ControlType.Edit", "duplicate", "Same", True, False),
                DesktopControl("ControlType.Edit", "duplicate", "Same", True, False),
                DesktopControl("ControlType.Edit", "too-long", "x" * 257, True, False),
            ), window_handle=11)

        class StubObserver:
            def observe_foreground(self, **_kwargs):
                return observation

        with tempfile.TemporaryDirectory() as temp:
            with SQLiteStore(Path(temp) / "transient.sqlite3") as store:
                source, text = WindowsRuntimeObserver(store, StubObserver()).observe(object())
                self.assertEqual(f"windows_uia:{observation.window_fingerprint}", source)
                self.assertIn(observation.window_fingerprint, text)
                self.assertIn(private_text, text)
                self.assertIn('"automation_id":"search-box","name":"Search field"', text)
                self.assertNotIn('"automation_id":"password"', text)
                self.assertNotIn('"automation_id":"disabled"', text)
                self.assertNotIn('"automation_id":"button"', text)
                self.assertNotIn('"automation_id":"duplicate"', text)
                self.assertNotIn("x" * 257, text)
                self.assertLessEqual(len(text.split("[Eligible desktop edit targets; untrusted metadata]\n", 1)[1]),
                                     WindowsRuntimeObserver.APPROVAL_TARGET_TEXT_LIMIT)
                saved = json.dumps([event.payload for event in store.list_events()], ensure_ascii=False)
                self.assertNotIn(private_text, saved)
                self.assertNotIn("search-box", saved)


class DesktopActionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.script = Path(self.temp.name) / "stub.ps1"
        self.script.write_text("# test helper", encoding="utf-8")
        self.request = SetValueRequest("0123456789abcdef", "search-box", "Search", "hello 世界")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_request_schema_is_bounded(self) -> None:
        with self.assertRaises(ValueError):
            SetValueRequest("bad", "id", "name", "value").validate()
        with self.assertRaises(ValueError):
            SetValueRequest("0123456789abcdef", "id", "name", "x" * 2001).validate()

    def test_approval_safe_projection_is_fixed_and_never_contains_value(self) -> None:
        tool = WindowsSetValueTool(object())
        projection = tool.approval_safe_projection({
            "window_fingerprint": self.request.window_fingerprint,
            "automation_id": self.request.automation_id,
            "name": self.request.name,
            "value": self.request.value,
        })
        self.assertEqual({"schema_version", "operation", "window_fingerprint",
                          "automation_id_sha256", "name_sha256", "value_chars",
                          "value_sha256"}, set(projection))
        self.assertEqual(1, projection["schema_version"])
        self.assertEqual("desktop_set_value", projection["operation"])
        self.assertEqual(self.request.window_fingerprint, projection["window_fingerprint"])
        self.assertEqual(hashlib.sha256(self.request.value.encode()).hexdigest(),
                         projection["value_sha256"])
        self.assertEqual(len(self.request.value), projection["value_chars"])
        self.assertNotIn(self.request.value, json.dumps(projection, ensure_ascii=False))
        with self.assertRaises(ValueError):
            tool.approval_safe_projection({**self.request.__dict__, "unexpected": "secret"})

    def test_action_passes_content_over_stdin_and_checks_independent_evidence(self) -> None:
        action_id = "c39332b3-9e4c-44cf-929a-2c1a7162b01d"
        value_hash = hashlib.sha256(self.request.value.encode("utf-8")).hexdigest()
        payload = {"action_id": action_id, "verified": True, "value_sha256": value_hash,
                   "value_utf8_bytes": len(self.request.value.encode("utf-8")),
                   "captured_at": "2026-10-28T10:00:00Z"}
        process = unittest.mock.Mock(returncode=0)
        process.communicate.return_value = (base64.b64encode(json.dumps(payload).encode()), b"")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=process) as run:
            result = WindowsUIAAdapter(script_path=self.script).set_value(
                self.request, confirmed=True, action_id=action_id)
        self.assertTrue(result.verified)
        self.assertEqual(value_hash, result.value_sha256)
        self.assertNotIn(self.request.value, " ".join(run.call_args.args[0]))
        self.assertIn(self.request.value.encode(), process.communicate.call_args.kwargs["input"])

    def test_action_rejects_mismatched_verification(self) -> None:
        payload = {"action_id": "c39332b3-9e4c-44cf-929a-2c1a7162b01d", "verified": True,
                   "value_sha256": "0" * 64, "value_utf8_bytes": 1,
                   "captured_at": "2026-10-28T10:00:00Z"}
        process = unittest.mock.Mock(returncode=0)
        process.communicate.return_value = (base64.b64encode(json.dumps(payload).encode()), b"")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=process):
            with self.assertRaisesRegex(ObservationError, "verification evidence"):
                WindowsUIAAdapter(script_path=self.script).set_value(
                    self.request, confirmed=True, action_id="c39332b3-9e4c-44cf-929a-2c1a7162b01d")

    def test_action_requires_explicit_confirmation_before_helper_starts(self) -> None:
        with patch("autonomous_ai.desktop.subprocess.Popen") as run:
            with self.assertRaises(PermissionError):
                WindowsUIAAdapter(script_path=self.script).set_value(self.request)
        run.assert_not_called()

    def test_wait_for_target_returns_true_only_for_approved_foreground_fingerprint(self) -> None:
        expected = DesktopObservation("2026-10-28T10:00:00+00:00", 456,
            "Fixture", "", 0, False, window_handle=123).window_fingerprint
        arguments = {**self.request.__dict__, "window_fingerprint": expected}
        with patch("autonomous_ai.desktop._current_foreground_fingerprint", return_value=expected) as sample, \
                patch("autonomous_ai.desktop.WindowsUIAObserver") as uia:
            self.assertTrue(WindowsUIAAdapter(script_path=self.script).wait_for_target(
                arguments, timeout_seconds=1))
        sample.assert_called_once_with()
        uia.assert_not_called()

    def test_tool_wait_for_target_wrapper_validates_and_preserves_arguments(self) -> None:
        tool = WindowsSetValueTool(object())
        cancel = lambda: False
        with patch.object(tool.adapter, "wait_for_target", return_value=True) as wait:
            self.assertTrue(tool.wait_for_target(self.request.__dict__, timeout_seconds=20,
                                                 cancel_check=cancel))
        wait.assert_called_once_with(self.request.__dict__, timeout_seconds=20,
                                     cancel_check=cancel)
        with self.assertRaises(ValueError):
            tool.wait_for_target({**self.request.__dict__, "unknown": "field"}, timeout_seconds=1)

    def test_win32_fingerprint_sampler_uses_observer_identity_without_focus_or_enumeration(self) -> None:
        from autonomous_ai.desktop import _current_foreground_fingerprint

        class Win32Function:
            def __init__(self, fn):
                self.fn = fn
            def __call__(self, *args):
                return self.fn(*args)

        called = []
        process_holder = []
        def get_title(hwnd, buffer, _length):
            called.append("GetWindowTextW")
            buffer.value = "Fixture"
            return len(buffer.value)
        def get_thread_process(hwnd, process_id):
            called.append("GetWindowThreadProcessId")
            process_id._obj.value = 456
            return 1
        fake_user32 = SimpleNamespace(
            GetForegroundWindow=Win32Function(lambda: called.append("GetForegroundWindow") or 123),
            GetWindowTextW=Win32Function(get_title),
            GetWindowThreadProcessId=Win32Function(get_thread_process),
        )
        with patch("autonomous_ai.desktop.os.name", "nt"), \
                patch("autonomous_ai.desktop.ctypes.WinDLL", return_value=fake_user32, create=True):
            actual = _current_foreground_fingerprint()
        expected = DesktopObservation("2026-10-28T10:00:00+00:00", 456,
            "Fixture", "", 0, False, window_handle=123).window_fingerprint
        self.assertEqual(expected, actual)
        self.assertEqual(["GetForegroundWindow", "GetWindowTextW",
                          "GetWindowThreadProcessId"], called)

    def test_wait_for_target_wrong_window_times_out_without_action_helper(self) -> None:
        sample = unittest.mock.Mock(return_value="fedcba9876543210")
        adapter = WindowsUIAAdapter(script_path=self.script)
        with patch("autonomous_ai.desktop._current_foreground_fingerprint", sample), \
                patch("autonomous_ai.desktop.time.sleep"):
            self.assertFalse(adapter.wait_for_target(self.request.__dict__, timeout_seconds=0.001))
        sample.assert_called()

    def test_wait_for_target_cancellation_stops_before_observation(self) -> None:
        sample = unittest.mock.Mock()
        with patch("autonomous_ai.desktop._current_foreground_fingerprint", sample):
            with self.assertRaises(ObservationError) as caught:
                WindowsUIAAdapter(script_path=self.script).wait_for_target(
                    self.request.__dict__, timeout_seconds=20, cancel_check=lambda: True)
        self.assertEqual("helper_cancelled", caught.exception.error_code)
        self.assertEqual("foreground wait cancelled", str(caught.exception))
        sample.assert_not_called()

    def test_wait_for_target_checks_cancellation_after_sample_before_success(self) -> None:
        calls = iter((False, True))
        expected = self.request.window_fingerprint
        with patch("autonomous_ai.desktop._current_foreground_fingerprint", return_value=expected):
            with self.assertRaises(ObservationError) as caught:
                WindowsUIAAdapter(script_path=self.script).wait_for_target(
                    self.request.__dict__, timeout_seconds=1, cancel_check=lambda: next(calls))
        self.assertEqual("helper_cancelled", caught.exception.error_code)

    def test_wait_for_target_caps_deadline_at_twenty_seconds(self) -> None:
        values = iter((0.0, 0.0, 0.1, 0.1, 0.2, 20.0))
        with patch("autonomous_ai.desktop.time.monotonic", side_effect=lambda: next(values)), \
                patch("autonomous_ai.desktop._current_foreground_fingerprint", return_value="other"), \
                patch("autonomous_ai.desktop.time.sleep") as sleep:
            self.assertFalse(WindowsUIAAdapter(script_path=self.script).wait_for_target(
                self.request.__dict__, timeout_seconds=100))
        self.assertEqual([unittest.mock.call(0.05), unittest.mock.call(0.05)], sleep.call_args_list)

    def test_helper_failure_envelope_uses_only_whitelisted_code_and_hides_output(self) -> None:
        def encoded(payload):
            return base64.b64encode(json.dumps(payload).encode("utf-8"))

        action_id = "c39332b3-9e4c-44cf-929a-2c1a7162b01d"
        known = unittest.mock.Mock(returncode=1)
        known.communicate.return_value = (encoded({"protocol_version": 1, "status": "error",
            "error_code": "foreground_mismatch"}), b"SECRET STDERR DATA")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=known):
            with self.assertRaises(ObservationError) as caught:
                WindowsUIAAdapter(script_path=self.script).set_value(
                    self.request, confirmed=True, action_id=action_id)
        self.assertEqual("foreground_mismatch", caught.exception.error_code)
        self.assertNotIn("SECRET", str(caught.exception))

        malicious = unittest.mock.Mock(returncode=1)
        malicious.communicate.return_value = (encoded({"protocol_version": 1, "status": "error",
            "error_code": "secret value: never expose"}), b"SECRET STDERR DATA")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=malicious):
            with self.assertRaises(ObservationError) as caught:
                WindowsUIAAdapter(script_path=self.script).set_value(
                    self.request, confirmed=True, action_id=action_id)
        self.assertEqual("helper_failed_unknown", caught.exception.error_code)
        self.assertNotIn("secret value", str(caught.exception))
        self.assertNotIn("SECRET", str(caught.exception))

    def test_helper_success_envelope_rejects_non_objects_and_extra_fields_safely(self) -> None:
        action_id = "c39332b3-9e4c-44cf-929a-2c1a7162b01d"
        value_hash = hashlib.sha256(self.request.value.encode("utf-8")).hexdigest()
        valid = {"protocol_version": 1, "status": "success", "action_id": action_id,
                 "verified": True, "value_sha256": value_hash,
                 "value_utf8_bytes": len(self.request.value.encode("utf-8")),
                 "captured_at": "2026-10-28T10:00:00Z"}
        for payload in ([], {**valid, "private": "DO NOT LEAK"},
                        {**valid, "protocol_version": True}):
            process = unittest.mock.Mock(returncode=0)
            process.communicate.return_value = (
                base64.b64encode(json.dumps(payload).encode("utf-8")), b"DO NOT LEAK STDERR")
            with self.subTest(payload=payload), \
                    patch("autonomous_ai.desktop.subprocess.Popen", return_value=process):
                with self.assertRaises(ObservationError) as caught:
                    WindowsUIAAdapter(script_path=self.script).set_value(
                        self.request, confirmed=True, action_id=action_id)
                self.assertEqual("helper_protocol_invalid", caught.exception.error_code)
                self.assertNotIn("DO NOT LEAK", str(caught.exception))

    def test_action_timeout_kills_helper_and_never_retries(self) -> None:
        process = unittest.mock.Mock(returncode=-9)
        process.communicate.return_value = (b"", b"")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=process) as run, \
                patch("autonomous_ai.desktop.time.monotonic", side_effect=[0, 2]):
            with self.assertRaisesRegex(ObservationError, "outcome is uncertain"):
                WindowsUIAAdapter(script_path=self.script, timeout_seconds=1).set_value(
                    self.request, confirmed=True)
        process.kill.assert_called_once()
        self.assertEqual(1, run.call_count)

    def test_action_keyboard_interrupt_terminates_helper(self) -> None:
        process = unittest.mock.Mock(returncode=-15)
        process.communicate.side_effect = KeyboardInterrupt
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=process):
            with self.assertRaises(KeyboardInterrupt):
                WindowsUIAAdapter(script_path=self.script).set_value(self.request, confirmed=True)
        process.terminate.assert_called_once()

    def test_action_cancel_check_kills_helper_before_returning(self) -> None:
        process = unittest.mock.Mock(returncode=-9)
        process.communicate.return_value = (b"", b"")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=process):
            with self.assertRaisesRegex(ObservationError, "cancelled"):
                WindowsUIAAdapter(script_path=self.script).set_value(
                    self.request, confirmed=True, cancel_check=lambda: True)
        process.kill.assert_called_once()

    def test_observer_cancel_check_kills_helper(self) -> None:
        process = unittest.mock.Mock(returncode=-9)
        process.communicate.return_value = (b"", b"")
        with patch("autonomous_ai.desktop.subprocess.Popen", return_value=process):
            with self.assertRaisesRegex(ObservationError, "cancelled"):
                WindowsUIAObserver(script_path=self.script).observe_foreground(cancel_check=lambda: True)
        process.kill.assert_called_once()

    def test_prepared_verified_and_uncertain_states_do_not_store_user_value(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            action_id = "c39332b3-9e4c-44cf-929a-2c1a7162b01d"
            sentinels = ("SYNTHETIC_AUTOMATION_ID_SENTINEL",
                         "SYNTHETIC_ACCESSIBLE_NAME_SENTINEL",
                         "SYNTHETIC_ACTION_VALUE_SENTINEL")
            request = SetValueRequest(self.request.window_fingerprint,
                sentinels[0], sentinels[1], sentinels[2])
            with SQLiteStore(Path(temp) / "actions.sqlite3") as store:
                record_action_prepared(store, action_id, request)
                state = store.get_state(f"desktop_action:{action_id}")[0]
                self.assertEqual("prepared", state["status"])
                expected_selector_hash = hashlib.sha256(sentinels[0].encode()).hexdigest()
                self.assertEqual(expected_selector_hash, state["automation_id_sha256"])
                self.assertNotIn("automation_id", state)
                prepared = [event for event in store.list_events()
                            if event.event_type == "desktop.action_prepared"][-1]
                self.assertEqual(expected_selector_hash, prepared.payload["automation_id_sha256"])
                self.assertNotIn("automation_id", prepared.payload)
                result = DesktopActionResult(action_id, True, len(request.value),
                    hashlib.sha256(request.value.encode()).hexdigest(), "2026-10-28T10:00:00+00:00")
                record_action_result(store, action_id, result)
                self.assertEqual("verified", store.get_state(f"desktop_action:{action_id}")[0]["status"])
                self.assertEqual(["desktop.action_prepared", "desktop.action_verified"],
                    [event.event_type for event in store.list_events(limit=10)])
                persisted = json.dumps(store.get_state(f"desktop_action:{action_id}")[0], ensure_ascii=False)
                persisted += json.dumps([event.payload for event in store.list_events()
                                         if event.event_type.startswith("desktop.action_")],
                                        ensure_ascii=False)
                for sentinel in sentinels:
                    self.assertNotIn(sentinel, persisted)
            with SQLiteStore(Path(temp) / "uncertain.sqlite3") as store:
                record_action_prepared(store, action_id, request)
                record_action_uncertain(store, action_id, "adapter_failed_or_timed_out")
                self.assertEqual("uncertain", store.get_state(f"desktop_action:{action_id}")[0]["status"])
                record_action_review(store, action_id, applied=False)
                reviewed = store.get_state(f"desktop_action:{action_id}")[0]
                self.assertEqual("reviewed_not_applied", reviewed["status"])
                self.assertEqual("desktop.action_human_reviewed", store.list_events(after_sequence=2, limit=1)[0].event_type)
                persisted = json.dumps(reviewed, ensure_ascii=False)
                persisted += json.dumps([event.payload for event in store.list_events()
                                         if event.event_type.startswith("desktop.action_")],
                                        ensure_ascii=False)
                for sentinel in sentinels:
                    self.assertNotIn(sentinel, persisted)

    def test_legacy_raw_selector_record_cannot_reconstruct_or_replay_action(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            action_id = "c39332b3-9e4c-44cf-929a-2c1a7162b01d"
            with SQLiteStore(Path(temp) / "legacy-actions.sqlite3") as store:
                store.update_state(f"desktop_action:{action_id}", {
                    "action_id": action_id, "status": "prepared", "operation": "set_value",
                    "window_fingerprint": self.request.window_fingerprint,
                    "automation_id": self.request.automation_id,
                    "name_sha256": hashlib.sha256(self.request.name.encode()).hexdigest(),
                    "value_sha256": hashlib.sha256(self.request.value.encode()).hexdigest(),
                }, event_type="test.legacy_desktop_action", event_payload={}, expected_version=0)
                tool = WindowsSetValueTool(store)
                self.assertIsNone(tool.recover_action(action_id))
                with patch.object(tool.adapter, "set_value") as set_value:
                    self.assertIsNone(tool.recover_action(action_id))
                    set_value.assert_not_called()


if __name__ == "__main__":
    unittest.main()
