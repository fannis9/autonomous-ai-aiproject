"""Read-only Windows UI Automation adapter boundary tests."""

import json
import base64
import subprocess
import tempfile
import unittest
import hashlib
from pathlib import Path
from unittest.mock import patch

from autonomous_ai.desktop import (DesktopActionResult, DesktopObservation, ObservationError,
    SetValueRequest, WindowsUIAAdapter, WindowsUIAObserver, record_action_prepared,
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
            with SQLiteStore(Path(temp) / "actions.sqlite3") as store:
                record_action_prepared(store, action_id, self.request)
                state = store.get_state(f"desktop_action:{action_id}")[0]
                self.assertEqual("prepared", state["status"])
                self.assertNotIn(self.request.value, json.dumps(state, ensure_ascii=False))
                result = DesktopActionResult(action_id, True, len(self.request.value),
                    hashlib.sha256(self.request.value.encode()).hexdigest(), "2026-10-28T10:00:00+00:00")
                record_action_result(store, action_id, result)
                self.assertEqual("verified", store.get_state(f"desktop_action:{action_id}")[0]["status"])
                self.assertEqual(["desktop.action_prepared", "desktop.action_verified"],
                    [event.event_type for event in store.list_events(limit=10)])
            with SQLiteStore(Path(temp) / "uncertain.sqlite3") as store:
                record_action_prepared(store, action_id, self.request)
                record_action_uncertain(store, action_id, "adapter_failed_or_timed_out")
                self.assertEqual("uncertain", store.get_state(f"desktop_action:{action_id}")[0]["status"])
                record_action_review(store, action_id, applied=False)
                reviewed = store.get_state(f"desktop_action:{action_id}")[0]
                self.assertEqual("reviewed_not_applied", reviewed["status"])
                self.assertEqual("desktop.action_human_reviewed", store.list_events(after_sequence=2, limit=1)[0].event_type)


if __name__ == "__main__":
    unittest.main()
