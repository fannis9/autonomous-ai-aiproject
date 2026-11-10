from __future__ import annotations

import hashlib
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from autonomous_ai.clipboard import (
    CF_UNICODETEXT,
    MAX_CLIPBOARD_BYTES,
    MAX_CONTENT_CHARS,
    MAX_CONTENT_UTF8_BYTES,
    OPEN_RETRY_DELAYS,
    ClipboardNativeError,
    ClipboardOperationError,
    WindowsClipboardAdapter,
    _prepare_text,
)


ACTION_ID = "11111111-2222-4333-8444-555555555555"
SENTINEL = "PRIVATE-CLIPBOARD-SENTINEL"


class FakeClock:
    def __init__(self):
        self.value = 100.0
        self.sleeps = []

    def monotonic(self):
        return self.value

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.value += seconds

    def utcnow(self):
        return datetime(2026, 11, 3, tzinfo=timezone.utc) + timedelta(seconds=self.value - 100)


class FakeNative:
    """In-memory API fake. It never calls the host clipboard APIs."""

    def __init__(self):
        self.log = []
        self.open_plan = []
        self.opened = False
        self.owner_hwnd = 4321
        self.owner = None
        self.sequence = 10
        self.data = None
        self.allocated = {}
        self.freed = []
        self.transferred = []
        self.empty_result = True
        self.set_result = True
        self.close_result = True
        self.close_plan = []
        self.format_available = True
        self.read_override = None
        self.owner_override = None
        self.sequence_override = None
        self.sequence_override_calls = 0
        self.fail_at = None
        self.block_at = None
        self.block_entered = threading.Event()
        self.block_release = threading.Event()
        self.cleaned = threading.Event()

    def _call(self, name):
        self.log.append(name)
        if self.block_at == name:
            self.block_entered.set()
            self.block_release.wait(2)
        if self.fail_at == name:
            raise ClipboardNativeError("clipboard_unavailable")

    def create_owner_window(self):
        self._call("create_owner_window")
        return self.owner_hwnd

    def destroy_owner_window(self, hwnd):
        self._call("destroy_owner_window")
        self.cleaned.set()

    def allocate_unicode_text(self, data):
        self._call("allocate_unicode_text")
        handle = object()
        self.allocated[handle] = bytes(data)
        return handle

    def free_global(self, handle):
        self._call("free_global")
        self.freed.append(handle)

    def open_clipboard(self, hwnd):
        self._call("open_clipboard")
        if self.open_plan:
            answer = self.open_plan.pop(0)
        else:
            answer = True
        if answer:
            if self.opened:
                raise AssertionError("clipboard opened twice without a close")
            self.opened = True
        return answer

    def close_clipboard(self):
        self._call("close_clipboard")
        was_open = self.opened
        answer = self.close_plan.pop(0) if self.close_plan else self.close_result
        succeeded = answer and was_open
        if succeeded:
            self.opened = False
        return succeeded

    def empty_clipboard(self):
        self._call("empty_clipboard")
        if self.empty_result:
            self.data = None
            self.owner = self.owner_hwnd
            self.sequence += 1
        return self.empty_result

    def set_clipboard_data(self, format_id, handle):
        self._call("set_clipboard_data")
        if format_id != CF_UNICODETEXT:
            raise AssertionError("unexpected clipboard format")
        if self.set_result:
            self.data = self.allocated[handle]
            self.owner = self.owner_hwnd
            self.sequence += 1
            self.transferred.append(handle)
        return self.set_result

    def clipboard_owner(self):
        self._call("clipboard_owner")
        return self.owner if self.owner_override is None else self.owner_override

    def sequence_number(self):
        self._call("sequence_number")
        if self.sequence_override is None:
            return self.sequence
        if isinstance(self.sequence_override, list):
            value = self.sequence_override[min(self.sequence_override_calls,
                                               len(self.sequence_override) - 1)]
            self.sequence_override_calls += 1
            return value
        return self.sequence_override

    def is_format_available(self, format_id):
        self._call("is_format_available")
        return self.format_available and format_id == CF_UNICODETEXT and self.data is not None

    def read_unicode_text(self, max_bytes):
        self._call("read_unicode_text")
        if self.read_override is not None:
            raw = self.read_override
        else:
            raw = self.data
        if raw is None:
            raise ClipboardNativeError("clipboard_readback_unavailable")
        if not isinstance(raw, bytes) or len(raw) > max_bytes:
            raise ClipboardNativeError("clipboard_protocol_invalid")
        terminator = next((offset for offset in range(0, len(raw) - 1, 2)
                           if raw[offset:offset + 2] == b"\x00\x00"), None)
        if terminator is None:
            raise ClipboardNativeError("clipboard_protocol_invalid")
        return raw[:terminator + 2]


class ClipboardPreparationTests(unittest.TestCase):
    def test_canonicalizes_line_endings_and_builds_cf_unicode_text(self):
        prepared = _prepare_text("a\r\nb\rc\nd\t🙂")
        self.assertEqual("a\nb\nc\nd\t🙂", prepared.logical_text)
        self.assertEqual(b"a\nb\nc\nd\t\xf0\x9f\x99\x82", prepared.logical_utf8)
        self.assertEqual("a\r\nb\r\nc\r\nd\t🙂\x00", prepared.clipboard_bytes.decode("utf-16-le"))
        self.assertEqual(hashlib.sha256(prepared.logical_utf8).hexdigest(), prepared.content_sha256)
        self.assertEqual(len(prepared.logical_text), prepared.content_chars)
        self.assertEqual(len(prepared.logical_utf8), prepared.content_utf8_bytes)

    def test_scalar_and_utf8_byte_limits_at_boundary(self):
        exactly_2000 = _prepare_text("x" * MAX_CONTENT_CHARS)
        self.assertEqual(MAX_CONTENT_CHARS, exactly_2000.content_chars)
        exactly_8000 = _prepare_text("🙂" * 2_000)
        self.assertEqual(MAX_CONTENT_UTF8_BYTES, exactly_8000.content_utf8_bytes)
        self.assertEqual(MAX_CLIPBOARD_BYTES, len(exactly_8000.clipboard_bytes))
        with self.assertRaisesRegex(ValueError, "clipboard_invalid_request"):
            _prepare_text("x" * (MAX_CONTENT_CHARS + 1))
        with self.assertRaisesRegex(ValueError, "clipboard_invalid_request"):
            _prepare_text("🙂" * (MAX_CONTENT_CHARS + 1))

    def test_rejects_nul_c0_c1_and_unpaired_surrogates(self):
        for value in ("a\x00b", "a\x01b", "a\x7fb", "a\x85b", "\ud800"):
            with self.subTest(value=repr(value)):
                with self.assertRaisesRegex(ValueError, "clipboard_invalid_request"):
                    _prepare_text(value)

    def test_requires_nonempty_string(self):
        for value in ("", None, 1):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "clipboard_invalid_request"):
                    _prepare_text(value)


class ClipboardAdapterTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.native = FakeNative()
        self.adapter = WindowsClipboardAdapter(native_api=self.native, clock=self.clock)

    def call(self, text="hello", **overrides):
        args = {"action_id": ACTION_ID, "confirmed": True,
                "non_sensitive_attested": True, "cancel_check": None}
        args.update(overrides)
        return self.adapter.set_text(text, **args)

    def assert_private_failure(self, error):
        self.assertNotIn(SENTINEL, str(error))
        self.assertNotIn(SENTINEL, repr(error.__dict__))
        for field in ("content_sha256", "content_chars", "content_utf8_bytes"):
            self.assertIsNotNone(getattr(error, field))

    def test_success_is_metadata_only_and_uses_independent_reopen(self):
        result = self.call(SENTINEL)
        self.assertEqual("verified", result.status)
        self.assertTrue(result.verified)
        self.assertEqual(hashlib.sha256(SENTINEL.encode()).hexdigest(), result.content_sha256)
        self.assertEqual(len(SENTINEL), result.content_chars)
        self.assertEqual(len(SENTINEL.encode()), result.content_utf8_bytes)
        self.assertEqual(1, result.attempt_count)
        self.assertEqual(2, result.open_attempts)
        self.assertEqual(1, self.native.log.count("empty_clipboard"))
        self.assertEqual(1, self.native.log.count("set_clipboard_data"))
        self.assertEqual(2, self.native.log.count("open_clipboard"))
        self.assertEqual(2, self.native.log.count("close_clipboard"))
        self.assertLess(self.native.log.index("close_clipboard"), self.native.log.index("sequence_number"))
        self.assertLess(self.native.log.index("open_clipboard", self.native.log.index("close_clipboard")),
                        self.native.log.index("read_unicode_text"))
        self.assertEqual([], self.native.freed)
        self.assertEqual(1, len(self.native.transferred))
        self.assertNotIn(SENTINEL, repr(result))
        self.assertNotIn("read_clipboard", self.native.log)

    def test_confirmation_and_attestation_gate_with_zero_clipboard_calls(self):
        for field, value, code in (
            ("confirmed", False, "clipboard_confirmation_required"),
            ("non_sensitive_attested", False, "clipboard_non_sensitive_attestation_required"),
        ):
            fresh = FakeNative()
            adapter = WindowsClipboardAdapter(native_api=fresh, clock=FakeClock())
            kwargs = {"action_id": ACTION_ID, "confirmed": True,
                      "non_sensitive_attested": True, field: value}
            with self.assertRaises(ClipboardOperationError) as caught:
                adapter.set_text(SENTINEL, **kwargs)
            self.assertEqual(code, caught.exception.error_code)
            self.assertEqual("unexecutable", caught.exception.status)
            self.assertEqual([], fresh.log)
            self.assert_private_failure(caught.exception)

    def test_invalid_request_and_action_id_fail_before_native_access(self):
        for text, action_id in (("\x00", ACTION_ID),
                                ("x", "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee".upper()),
                                ("\ud800", ACTION_ID)):
            fresh = FakeNative()
            adapter = WindowsClipboardAdapter(native_api=fresh, clock=FakeClock())
            with self.assertRaises(ClipboardOperationError) as caught:
                adapter.set_text(text, action_id=action_id, confirmed=True,
                                 non_sensitive_attested=True)
            self.assertEqual("clipboard_invalid_request", caught.exception.error_code)
            self.assertEqual([], fresh.log)

    def test_prewrite_open_contention_uses_bounded_backoff_and_never_mutates(self):
        self.native.open_plan = [False] * (len(OPEN_RETRY_DELAYS) + 1)
        with self.assertRaises(ClipboardOperationError) as caught:
            self.call(SENTINEL)
        error = caught.exception
        self.assertEqual("clipboard_busy", error.error_code)
        self.assertEqual("unexecutable", error.status)
        self.assertFalse(error.execution_started)
        self.assertEqual(len(OPEN_RETRY_DELAYS) + 1, error.open_attempts)
        self.assertEqual(list(OPEN_RETRY_DELAYS), self.clock.sleeps)
        self.assertEqual(0, self.native.log.count("empty_clipboard"))
        self.assertEqual(0, self.native.log.count("set_clipboard_data"))
        self.assertEqual(1, len(self.native.freed))
        self.assertEqual(0, self.native.log.count("close_clipboard"))
        self.assert_private_failure(error)

    def test_cancel_before_open_has_no_clipboard_calls(self):
        with self.assertRaises(ClipboardOperationError) as caught:
            self.call(SENTINEL, cancel_check=lambda: True)
        self.assertEqual("clipboard_cancelled_before_write", caught.exception.error_code)
        self.assertFalse(caught.exception.execution_started)
        self.assertEqual([], self.native.log)

    def test_empty_failure_is_uncertain_and_never_retried(self):
        self.native.empty_result = False
        with self.assertRaises(ClipboardOperationError) as caught:
            self.call(SENTINEL)
        error = caught.exception
        self.assertEqual("clipboard_empty_failed", error.error_code)
        self.assertEqual("uncertain", error.status)
        self.assertTrue(error.execution_started)
        self.assertEqual(1, self.native.log.count("empty_clipboard"))
        self.assertEqual(0, self.native.log.count("set_clipboard_data"))
        self.assertEqual(1, self.native.log.count("close_clipboard"))
        self.assertEqual(1, len(self.native.freed))

    def test_set_failure_after_empty_is_uncertain_and_frees_untransferred_memory(self):
        self.native.set_result = False
        with self.assertRaises(ClipboardOperationError) as caught:
            self.call(SENTINEL)
        error = caught.exception
        self.assertEqual("clipboard_set_failed", error.error_code)
        self.assertEqual("uncertain", error.status)
        self.assertEqual(1, self.native.log.count("empty_clipboard"))
        self.assertEqual(1, self.native.log.count("set_clipboard_data"))
        self.assertEqual(1, len(self.native.freed))
        self.assertEqual([], self.native.transferred)

    def test_native_exception_at_empty_is_uncertain_without_retry(self):
        self.native.fail_at = "empty_clipboard"
        with self.assertRaises(ClipboardOperationError) as caught:
            self.call(SENTINEL)
        self.assertEqual("clipboard_unavailable", caught.exception.error_code)
        self.assertEqual("uncertain", caught.exception.status)
        self.assertEqual(1, self.native.log.count("empty_clipboard"))
        self.assertEqual(0, self.native.log.count("set_clipboard_data"))

    def test_readback_mismatch_is_uncertain_and_write_is_not_repeated(self):
        self.native.read_override = "wrong\x00".encode("utf-16-le")
        with self.assertRaises(ClipboardOperationError) as caught:
            self.call(SENTINEL)
        self.assertEqual("clipboard_readback_mismatch", caught.exception.error_code)
        self.assertEqual("uncertain", caught.exception.status)
        self.assertEqual(1, self.native.log.count("empty_clipboard"))
        self.assertEqual(1, self.native.log.count("set_clipboard_data"))
        self.assertEqual(2, self.native.log.count("close_clipboard"))
        self.assertEqual([], self.native.freed)

    def test_owner_change_and_sequence_change_fail_closed(self):
        for attribute, value, code in (
            ("owner_override", 9999, "clipboard_owner_changed"),
            ("sequence_override", [self.native.sequence + 2, self.native.sequence + 3],
             "clipboard_sequence_changed"),
        ):
            with self.subTest(code=code):
                fresh = FakeNative()
                setattr(fresh, attribute, value)
                adapter = WindowsClipboardAdapter(native_api=fresh, clock=FakeClock())
                with self.assertRaises(ClipboardOperationError) as caught:
                    adapter.set_text(SENTINEL, action_id=ACTION_ID, confirmed=True,
                                     non_sensitive_attested=True)
                self.assertEqual(code, caught.exception.error_code)
                self.assertEqual("uncertain", caught.exception.status)
                self.assertEqual(0, fresh.log.count("read_unicode_text"))

    def test_missing_format_and_unterminated_or_oversized_readback_fail_closed(self):
        cases = (("format_available", False, "clipboard_readback_unavailable", None),
                 ("read_override", b"x" * (MAX_CLIPBOARD_BYTES + 1), "clipboard_protocol_invalid", None),
                 ("read_override", b"unterminated", "clipboard_protocol_invalid", None),
                 ("read_override", "wrong\x00".encode("utf-16-le"), "clipboard_readback_mismatch", None))
        for attribute, value, code, _ in cases:
            with self.subTest(code=code, value=value):
                fresh = FakeNative()
                setattr(fresh, attribute, value)
                adapter = WindowsClipboardAdapter(native_api=fresh, clock=FakeClock())
                with self.assertRaises(ClipboardOperationError) as caught:
                    adapter.set_text(SENTINEL, action_id=ACTION_ID, confirmed=True,
                                     non_sensitive_attested=True)
                self.assertEqual(code, caught.exception.error_code)
                self.assertEqual("uncertain", caught.exception.status)

    def test_readback_open_contention_is_bounded_uncertain_and_not_retried_for_write(self):
        self.native.open_plan = [True] + [False] * (len((0.025, 0.05, 0.1)) + 1)
        with self.assertRaises(ClipboardOperationError) as caught:
            self.call(SENTINEL)
        self.assertEqual("clipboard_readback_busy", caught.exception.error_code)
        self.assertEqual("uncertain", caught.exception.status)
        self.assertEqual(1, self.native.log.count("empty_clipboard"))
        self.assertEqual(1, self.native.log.count("set_clipboard_data"))
        self.assertEqual(1, self.native.log.count("close_clipboard"))

    def test_close_failure_after_write_is_uncertain(self):
        self.native.close_result = False
        with self.assertRaises(ClipboardOperationError) as caught:
            self.call(SENTINEL)
        self.assertEqual("clipboard_close_failed", caught.exception.error_code)
        self.assertEqual("uncertain", caught.exception.status)
        self.assertEqual(1, self.native.log.count("empty_clipboard"))
        self.assertEqual(1, self.native.log.count("open_clipboard"))
        self.assertEqual(2, self.native.log.count("close_clipboard"))

    def test_write_close_failure_retries_cleanup_once_and_stays_uncertain(self):
        self.native.close_plan = [False, True]
        with self.assertRaises(ClipboardOperationError) as caught:
            self.call(SENTINEL)
        self.assertEqual("clipboard_close_failed", caught.exception.error_code)
        self.assertEqual("uncertain", caught.exception.status)
        self.assertEqual(1, self.native.log.count("empty_clipboard"))
        self.assertEqual(1, self.native.log.count("set_clipboard_data"))
        self.assertEqual(1, self.native.log.count("open_clipboard"))
        self.assertEqual(2, self.native.log.count("close_clipboard"))
        self.assertNotIn("sequence_number", self.native.log)
        self.assertFalse(self.native.opened)

    def test_readback_close_failure_retries_cleanup_once_and_stays_uncertain(self):
        self.native.close_plan = [True, False, True]
        with self.assertRaises(ClipboardOperationError) as caught:
            self.call(SENTINEL)
        self.assertEqual("clipboard_close_failed", caught.exception.error_code)
        self.assertEqual("uncertain", caught.exception.status)
        self.assertEqual(1, self.native.log.count("empty_clipboard"))
        self.assertEqual(1, self.native.log.count("set_clipboard_data"))
        self.assertEqual(1, self.native.log.count("read_unicode_text"))
        self.assertEqual(3, self.native.log.count("close_clipboard"))
        self.assertFalse(self.native.opened)

    def test_prewrite_worker_timeout_is_unexecutable_and_worker_cleans_up(self):
        self.native.block_at = "open_clipboard"
        adapter = WindowsClipboardAdapter(native_api=self.native, clock=FakeClock(), timeout_seconds=0.08)
        with self.assertRaises(ClipboardOperationError) as caught:
            adapter.set_text(SENTINEL, action_id=ACTION_ID, confirmed=True,
                             non_sensitive_attested=True)
        self.assertEqual("clipboard_timeout_before_write", caught.exception.error_code)
        self.assertEqual("unexecutable", caught.exception.status)
        self.native.block_release.set()
        self.assertTrue(self.native.cleaned.wait(1))
        self.assertEqual(0, self.native.log.count("empty_clipboard"))
        self.assertEqual(0, self.native.log.count("set_clipboard_data"))
        self.assertEqual(1, len(self.native.freed))

    def test_timeout_during_empty_attempt_is_uncertain_and_no_later_set(self):
        self.native.block_at = "empty_clipboard"
        adapter = WindowsClipboardAdapter(native_api=self.native, clock=FakeClock(), timeout_seconds=0.08)
        with self.assertRaises(ClipboardOperationError) as caught:
            adapter.set_text(SENTINEL, action_id=ACTION_ID, confirmed=True,
                             non_sensitive_attested=True)
        self.assertEqual("clipboard_timeout", caught.exception.error_code)
        self.assertEqual("uncertain", caught.exception.status)
        other_native = FakeNative()
        other = WindowsClipboardAdapter(native_api=other_native, clock=FakeClock())
        with self.assertRaises(ClipboardOperationError) as busy:
            other.set_text("another", action_id=ACTION_ID, confirmed=True,
                           non_sensitive_attested=True)
        self.assertEqual("clipboard_busy", busy.exception.error_code)
        self.assertEqual([], other_native.log)
        self.native.block_release.set()
        self.assertTrue(self.native.cleaned.wait(1))
        self.assertEqual(1, self.native.log.count("empty_clipboard"))
        self.assertEqual(0, self.native.log.count("set_clipboard_data"))

    def test_cancel_during_empty_attempt_is_uncertain_and_no_later_set(self):
        self.native.block_at = "empty_clipboard"
        adapter = WindowsClipboardAdapter(native_api=self.native, clock=FakeClock(), timeout_seconds=1.0)
        cancelled = threading.Event()
        cancel_thread = threading.Thread(target=lambda: (
            self.native.block_entered.wait(1), cancelled.set()), daemon=True)
        cancel_thread.start()
        with self.assertRaises(ClipboardOperationError) as caught:
            adapter.set_text(SENTINEL, action_id=ACTION_ID, confirmed=True,
                             non_sensitive_attested=True, cancel_check=cancelled.is_set)
        self.assertEqual("clipboard_cancelled", caught.exception.error_code)
        self.assertEqual("uncertain", caught.exception.status)
        self.native.block_release.set()
        self.assertTrue(self.native.cleaned.wait(1))
        self.assertEqual(1, self.native.log.count("empty_clipboard"))
        self.assertEqual(0, self.native.log.count("set_clipboard_data"))

    def test_non_windows_default_fails_closed_without_api_access(self):
        adapter = WindowsClipboardAdapter(clock=FakeClock())
        with patch("autonomous_ai.clipboard.os.name", "posix"):
            with self.assertRaises(ClipboardOperationError) as caught:
                adapter.set_text(SENTINEL, action_id=ACTION_ID, confirmed=True,
                                 non_sensitive_attested=True)
        self.assertEqual("platform_unsupported", caught.exception.error_code)
        self.assertEqual("unexecutable", caught.exception.status)

    def test_production_wrapper_construction_does_not_open_native_boundary(self):
        with patch("autonomous_ai.clipboard._WindowsClipboardNative") as native:
            WindowsClipboardAdapter()
        native.assert_not_called()


if __name__ == "__main__":
    unittest.main()
