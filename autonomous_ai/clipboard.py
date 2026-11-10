"""One-shot, permission-bounded Windows plain-text clipboard set and readback.

This module is a low-level adapter only. It is not registered as a runtime tool and
does not provide confirmation UI or lifecycle/approval integration. Tests inject a
fake native API; the production boundary is a small ctypes wrapper over Win32.
"""

from __future__ import annotations

import ctypes
import hashlib
import math
import os
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Protocol
from uuid import UUID

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
MAX_CONTENT_CHARS = 2_000
MAX_CONTENT_UTF8_BYTES = 8_000
MAX_CLIPBOARD_BYTES = 8_002  # 4,000 UTF-16 code units plus one NUL terminator.
MAX_NATIVE_BLOCK_BYTES = 16_384  # Allows allocator rounding; readback copy stays capped.
MAX_OPERATION_SECONDS = 3.0
OPEN_RETRY_DELAYS = (0.025, 0.05, 0.1, 0.2)
READBACK_RETRY_DELAYS = (0.025, 0.05, 0.1)

_ERROR_CODES = frozenset({
    "clipboard_invalid_request", "clipboard_confirmation_required",
    "clipboard_non_sensitive_attestation_required", "clipboard_cancelled_before_write",
    "clipboard_busy", "clipboard_unavailable", "clipboard_timeout_before_write",
    "platform_unsupported", "clipboard_empty_failed", "clipboard_set_failed",
    "clipboard_close_failed", "clipboard_readback_busy", "clipboard_readback_unavailable",
    "clipboard_readback_mismatch", "clipboard_owner_changed", "clipboard_sequence_changed",
    "clipboard_timeout", "clipboard_cancelled", "clipboard_protocol_invalid",
    "clipboard_unknown",
})
_PHASES = frozenset({
    "validation", "owner_window", "allocate", "open_write", "pre_write",
    "empty", "set", "close_write", "open_readback", "readback",
    "close_readback", "complete", "cancelled", "timeout",
})
_OPERATION_LOCK = threading.Lock()


class ClipboardOperationError(RuntimeError):
    """Fixed-code failure carrying metadata only; never includes clipboard text."""

    def __init__(self, error_code: str, *, action_id: str | None = None,
                 status: str = "unexecutable", execution_started: bool = False,
                 phase: str = "validation", attempt_count: int = 0, open_attempts: int = 0,
                 content_sha256: str | None = None, content_chars: int | None = None,
                 content_utf8_bytes: int | None = None, occurred_at: str | None = None):
        if error_code not in _ERROR_CODES:
            error_code = "clipboard_unknown"
        if status not in {"unexecutable", "uncertain"}:
            status = "uncertain" if execution_started else "unexecutable"
        if phase not in _PHASES:
            phase = "validation"
        self.error_code = error_code
        self.action_id = action_id
        self.status = status
        self.execution_started = bool(execution_started)
        self.phase = phase
        self.attempt_count = int(attempt_count)
        self.open_attempts = int(open_attempts)
        self.content_sha256 = content_sha256
        self.content_chars = content_chars
        self.content_utf8_bytes = content_utf8_bytes
        self.occurred_at = occurred_at
        super().__init__(error_code)


class ClipboardNativeError(RuntimeError):
    """Internal fixed-code native failure. Native error prose is never surfaced."""

    def __init__(self, error_code: str = "clipboard_unavailable"):
        self.error_code = error_code if error_code in _ERROR_CODES else "clipboard_unavailable"
        super().__init__(self.error_code)


@dataclass(frozen=True, slots=True)
class ClipboardResult:
    action_id: str
    status: str
    verified: bool
    content_sha256: str
    content_chars: int
    content_utf8_bytes: int
    attempt_count: int
    open_attempts: int
    phase: str
    started_at: str
    verified_at: str


@dataclass(frozen=True, slots=True)
class _PreparedText:
    logical_text: str
    logical_utf8: bytes
    clipboard_bytes: bytes
    content_sha256: str
    content_chars: int
    content_utf8_bytes: int


class _Clock(Protocol):
    def monotonic(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...
    def utcnow(self) -> datetime: ...


class _NativeClipboard(Protocol):
    def create_owner_window(self) -> int: ...
    def destroy_owner_window(self, hwnd: int) -> None: ...
    def allocate_unicode_text(self, data: bytes) -> object: ...
    def free_global(self, handle: object) -> None: ...
    def open_clipboard(self, hwnd: int) -> bool: ...
    def close_clipboard(self) -> bool: ...
    def empty_clipboard(self) -> bool: ...
    def set_clipboard_data(self, format_id: int, handle: object) -> bool: ...
    def clipboard_owner(self) -> int | None: ...
    def sequence_number(self) -> int | None: ...
    def is_format_available(self, format_id: int) -> bool: ...
    def read_unicode_text(self, max_bytes: int) -> bytes: ...


class _SystemClock:
    @staticmethod
    def monotonic() -> float:
        return time.monotonic()

    @staticmethod
    def sleep(seconds: float) -> None:
        time.sleep(seconds)

    @staticmethod
    def utcnow() -> datetime:
        return datetime.now(timezone.utc)


def _prepare_text(text: object) -> _PreparedText:
    if not isinstance(text, str):
        raise ValueError("clipboard_invalid_request")
    # Canonical logical form is LF. Normalize only line endings; do not trim or
    # Unicode-normalize, and reject malformed surrogate sequences at UTF-8 encode.
    logical = text.replace("\r\n", "\n").replace("\r", "\n")
    if not logical or "\x00" in logical:
        raise ValueError("clipboard_invalid_request")
    if any(unicodedata.category(char) == "Cc" and char not in "\n\t" for char in logical):
        raise ValueError("clipboard_invalid_request")
    if not 1 <= len(logical) <= MAX_CONTENT_CHARS:
        raise ValueError("clipboard_invalid_request")
    try:
        logical_utf8 = logical.encode("utf-8", errors="strict")
        clipboard_body = logical.replace("\n", "\r\n").encode("utf-16-le", errors="strict")
    except UnicodeError:
        raise ValueError("clipboard_invalid_request") from None
    if len(logical_utf8) > MAX_CONTENT_UTF8_BYTES:
        raise ValueError("clipboard_invalid_request")
    clipboard_bytes = clipboard_body + b"\x00\x00"
    if len(clipboard_bytes) > MAX_CLIPBOARD_BYTES:
        raise ValueError("clipboard_invalid_request")
    return _PreparedText(logical, logical_utf8, clipboard_bytes,
                         hashlib.sha256(logical_utf8).hexdigest(), len(logical), len(logical_utf8))


def _canonical_action_id(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("clipboard_invalid_request")
    try:
        if str(UUID(value)) != value:
            raise ValueError
    except (ValueError, AttributeError):
        raise ValueError("clipboard_invalid_request") from None
    return value


@dataclass(slots=True)
class _WorkerState:
    lock: threading.Lock
    cancel_event: threading.Event
    execution_started: bool = False
    phase: str = "owner_window"
    attempt_count: int = 0
    open_attempts: int = 0
    result: ClipboardResult | None = None
    error: ClipboardOperationError | None = None
    done: threading.Event | None = None


class WindowsClipboardAdapter:
    """One confirmed clipboard replacement plus an independent exact readback.

    Supplying ``native_api`` is intended for deterministic tests only. A production
    instance uses ctypes on Windows and fails closed on other platforms. This class
    is not connected to runtime, Dashboard, approval persistence, or an action tool.
    """

    def __init__(self, *, native_api: _NativeClipboard | None = None,
                 clock: _Clock | None = None,
                 timeout_seconds: float = MAX_OPERATION_SECONDS):
        if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= MAX_OPERATION_SECONDS):
            raise ValueError("clipboard_invalid_request")
        self._injected_native = native_api
        self._clock = clock or _SystemClock()
        self._timeout_seconds = float(timeout_seconds)

    def set_text(self, text: str, *, action_id: str, confirmed: bool,
                 non_sensitive_attested: bool,
                 cancel_check: Callable[[], bool] | None = None) -> ClipboardResult:
        """Set canonical text once. Returned values and failures contain metadata only."""
        try:
            canonical_id = _canonical_action_id(action_id)
            prepared = _prepare_text(text)
        except ValueError:
            raise ClipboardOperationError("clipboard_invalid_request") from None
        if confirmed is not True:
            raise self._failure("clipboard_confirmation_required", canonical_id, prepared,
                                phase="validation", started=False)
        if non_sensitive_attested is not True:
            raise self._failure("clipboard_non_sensitive_attestation_required", canonical_id, prepared,
                                phase="validation", started=False)
        if self._is_cancelled(cancel_check):
            raise self._failure("clipboard_cancelled_before_write", canonical_id, prepared,
                                phase="cancelled", started=False)
        if self._injected_native is None and os.name != "nt":
            raise self._failure("platform_unsupported", canonical_id, prepared,
                                phase="validation", started=False)
        native = self._injected_native
        deadline = self._clock.monotonic() + self._timeout_seconds
        state = _WorkerState(threading.Lock(), threading.Event(), done=threading.Event())
        started_at = self._timestamp()
        if not _OPERATION_LOCK.acquire(blocking=False):
            raise self._failure("clipboard_busy", canonical_id, prepared,
                                phase="validation", started=False)

        def run_worker() -> None:
            try:
                selected_native = native if native is not None else _WindowsClipboardNative()
                state.result = self._execute(selected_native, canonical_id, prepared,
                                             state, deadline, started_at)
            except ClipboardOperationError as error:
                state.error = error
            except BaseException:
                state.error = self._failure("clipboard_unknown", canonical_id, prepared,
                    phase=state.phase, started=state.execution_started,
                    attempts=state.attempt_count, open_attempts=state.open_attempts)
            finally:
                state.done.set()
                _OPERATION_LOCK.release()

        worker = threading.Thread(target=run_worker, name="clipboard-one-shot", daemon=True)
        try:
            worker.start()
        except BaseException:
            _OPERATION_LOCK.release()
            raise self._failure("clipboard_unavailable", canonical_id, prepared,
                                phase="owner_window", started=False) from None

        wall_deadline = time.monotonic() + self._timeout_seconds
        cancel_reason = False
        while worker.is_alive():
            if self._is_cancelled(cancel_check):
                cancel_reason = True
                state.cancel_event.set()
                break
            remaining = min(deadline - self._clock.monotonic(), wall_deadline - time.monotonic())
            if remaining <= 0:
                state.cancel_event.set()
                break
            worker.join(min(0.02, remaining))

        if worker.is_alive():
            with state.lock:
                started = state.execution_started
                phase = state.phase
                attempts = state.attempt_count
                opens = state.open_attempts
            if started:
                code = "clipboard_cancelled" if cancel_reason else "clipboard_timeout"
                raise self._failure(code, canonical_id, prepared, phase=phase,
                                    started=True, attempts=attempts, open_attempts=opens)
            code = "clipboard_cancelled_before_write" if cancel_reason else "clipboard_timeout_before_write"
            raise self._failure(code, canonical_id, prepared, phase=phase,
                                started=False, attempts=attempts, open_attempts=opens)
        if state.error is not None:
            raise state.error
        if state.result is None:
            started = state.execution_started
            code = "clipboard_unknown" if started else "clipboard_unavailable"
            raise self._failure(code, canonical_id, prepared, phase=state.phase,
                                started=started, attempts=state.attempt_count,
                                open_attempts=state.open_attempts)
        return state.result

    def _execute(self, native: _NativeClipboard, action_id: str, prepared: _PreparedText,
                 state: _WorkerState, deadline: float, started_at: str) -> ClipboardResult:
        owner: int | None = None
        allocation: object | None = None
        allocation_owned = False
        clipboard_open = False
        primary_error: ClipboardOperationError | None = None
        result: ClipboardResult | None = None
        try:
            self._set_phase(state, "owner_window")
            owner = native.create_owner_window()
            if not owner:
                raise self._failure("clipboard_unavailable", action_id, prepared,
                                    phase="owner_window", started=False)
            self._check_prewrite(state, action_id, prepared, deadline, "allocate")
            self._set_phase(state, "allocate")
            allocation = native.allocate_unicode_text(prepared.clipboard_bytes)
            if allocation is None:
                raise self._failure("clipboard_unavailable", action_id, prepared,
                                    phase="allocate", started=False)
            allocation_owned = True

            self._set_phase(state, "open_write")
            opened = False
            for attempt in range(len(OPEN_RETRY_DELAYS) + 1):
                self._check_prewrite(state, action_id, prepared, deadline, "open_write")
                with state.lock:
                    state.open_attempts += 1
                try:
                    opened = native.open_clipboard(owner)
                except BaseException:
                    opened = False
                if opened:
                    clipboard_open = True
                    break
                if attempt == len(OPEN_RETRY_DELAYS):
                    raise self._failure("clipboard_busy", action_id, prepared,
                        phase="open_write", started=False, attempts=0,
                        open_attempts=state.open_attempts)
                self._sleep_prewrite(state, action_id, prepared, deadline, OPEN_RETRY_DELAYS[attempt])

            self._check_prewrite(state, action_id, prepared, deadline, "pre_write")
            # This synchronized transition is the no-replay boundary. It happens
            # immediately before the first EmptyClipboard attempt.
            with state.lock:
                if state.cancel_event.is_set() or self._clock.monotonic() >= deadline:
                    code = "clipboard_cancelled_before_write" if state.cancel_event.is_set() else "clipboard_timeout_before_write"
                    raise self._failure(code, action_id, prepared, phase="pre_write",
                                        started=False, attempts=0, open_attempts=state.open_attempts)
                state.execution_started = True
                state.attempt_count = 1
                state.phase = "empty"

            if not native.empty_clipboard():
                raise self._failure("clipboard_empty_failed", action_id, prepared,
                    phase="empty", started=True, attempts=1, open_attempts=state.open_attempts)
            if self._cancelled_or_expired(state, deadline):
                code = "clipboard_cancelled" if state.cancel_event.is_set() else "clipboard_timeout"
                raise self._failure(code, action_id, prepared, phase="empty",
                    started=True, attempts=1, open_attempts=state.open_attempts)
            self._set_phase(state, "set")
            try:
                set_ok = native.set_clipboard_data(CF_UNICODETEXT, allocation)
            except BaseException:
                set_ok = False
            if not set_ok:
                raise self._failure("clipboard_set_failed", action_id, prepared,
                    phase="set", started=True, attempts=1, open_attempts=state.open_attempts)
            allocation_owned = False  # SetClipboardData transferred HGLOBAL ownership.
        except ClipboardOperationError as error:
            primary_error = error
        except ClipboardNativeError as error:
            primary_error = self._failure(error.error_code, action_id, prepared,
                phase=state.phase, started=state.execution_started,
                attempts=state.attempt_count, open_attempts=state.open_attempts)
        except BaseException:
            primary_error = self._failure("clipboard_unknown", action_id, prepared,
                phase=state.phase, started=state.execution_started,
                attempts=state.attempt_count, open_attempts=state.open_attempts)
        if clipboard_open:
            self._set_phase(state, "close_write")
            try:
                close_ok = native.close_clipboard()
            except BaseException:
                close_ok = False
            if close_ok:
                clipboard_open = False
            if not close_ok and primary_error is None:
                primary_error = self._failure("clipboard_close_failed", action_id, prepared,
                    phase="close_write", started=state.execution_started,
                    attempts=state.attempt_count, open_attempts=state.open_attempts)

        # Keep the owner HWND alive across this separate open/read/close sequence.
        if primary_error is None:
            try:
                expected_sequence = native.sequence_number()
                if expected_sequence is None or expected_sequence == 0:
                    raise self._failure("clipboard_readback_unavailable", action_id, prepared,
                        phase="open_readback", started=True, attempts=1, open_attempts=state.open_attempts)
                self._set_phase(state, "open_readback")
                read_open = False
                for attempt in range(len(READBACK_RETRY_DELAYS) + 1):
                    self._check_postwrite(state, action_id, prepared, deadline, "open_readback")
                    with state.lock:
                        state.open_attempts += 1
                    try:
                        read_open = native.open_clipboard(owner if owner is not None else 0)
                    except BaseException:
                        read_open = False
                    if read_open:
                        clipboard_open = True
                        break
                    if attempt == len(READBACK_RETRY_DELAYS):
                        raise self._failure("clipboard_readback_busy", action_id, prepared,
                            phase="open_readback", started=True, attempts=1, open_attempts=state.open_attempts)
                    self._sleep_postwrite(state, action_id, prepared, deadline, READBACK_RETRY_DELAYS[attempt])
                mismatch_code: str | None = None
                try:
                    if native.clipboard_owner() != owner:
                        mismatch_code = "clipboard_owner_changed"
                    elif native.sequence_number() != expected_sequence:
                        mismatch_code = "clipboard_sequence_changed"
                    elif not native.is_format_available(CF_UNICODETEXT):
                        mismatch_code = "clipboard_readback_unavailable"
                    else:
                        self._set_phase(state, "readback")
                        observed = native.read_unicode_text(len(prepared.clipboard_bytes))
                        if not isinstance(observed, bytes) or len(observed) > MAX_CLIPBOARD_BYTES:
                            mismatch_code = "clipboard_protocol_invalid"
                        elif observed != prepared.clipboard_bytes:
                            mismatch_code = "clipboard_readback_mismatch"
                    if self._cancelled_or_expired(state, deadline):
                        mismatch_code = "clipboard_cancelled" if state.cancel_event.is_set() else "clipboard_timeout"
                except ClipboardNativeError as error:
                    mismatch_code = error.error_code
                except BaseException:
                    mismatch_code = "clipboard_readback_unavailable"
                finally:
                    self._set_phase(state, "close_readback")
                    try:
                        close_ok = native.close_clipboard()
                    except BaseException:
                        close_ok = False
                    if close_ok:
                        clipboard_open = False
                    if not close_ok:
                        mismatch_code = "clipboard_close_failed"
                if mismatch_code is not None:
                    raise self._failure(mismatch_code, action_id, prepared,
                        phase="readback", started=True, attempts=1, open_attempts=state.open_attempts)
                self._set_phase(state, "complete")
                result = ClipboardResult(action_id, "verified", True, prepared.content_sha256,
                    prepared.content_chars, prepared.content_utf8_bytes, 1, state.open_attempts,
                    "complete", started_at, self._timestamp())
            except ClipboardOperationError as error:
                primary_error = error
            except ClipboardNativeError as error:
                primary_error = self._failure(error.error_code, action_id, prepared,
                    phase=state.phase, started=True, attempts=1, open_attempts=state.open_attempts)
            except BaseException:
                primary_error = self._failure("clipboard_readback_unavailable", action_id, prepared,
                    phase=state.phase, started=True, attempts=1, open_attempts=state.open_attempts)

        # Final cleanup applies on every failure. A successful SetClipboardData
        # transfers the allocation, so it is never freed by this process.
        if clipboard_open:
            try:
                close_ok = native.close_clipboard()
            except BaseException:
                close_ok = False
            if close_ok:
                clipboard_open = False
        if allocation_owned and allocation is not None:
            try:
                native.free_global(allocation)
            except BaseException:
                if primary_error is None:
                    primary_error = self._failure("clipboard_unavailable", action_id, prepared,
                        phase=state.phase, started=state.execution_started,
                        attempts=state.attempt_count, open_attempts=state.open_attempts)
        if owner is not None:
            try:
                native.destroy_owner_window(owner)
            except BaseException:
                if primary_error is None:
                    primary_error = self._failure("clipboard_unavailable", action_id, prepared,
                        phase=state.phase, started=state.execution_started,
                        attempts=state.attempt_count, open_attempts=state.open_attempts)
        if primary_error is not None:
            raise primary_error
        if result is None:
            raise self._failure("clipboard_unknown", action_id, prepared,
                phase=state.phase, started=state.execution_started,
                attempts=state.attempt_count, open_attempts=state.open_attempts)
        return result

    def _check_prewrite(self, state: _WorkerState, action_id: str, prepared: _PreparedText,
                        deadline: float, phase: str) -> None:
        self._set_phase(state, phase)
        if state.cancel_event.is_set():
            raise self._failure("clipboard_cancelled_before_write", action_id, prepared,
                                phase="cancelled", started=False, attempts=0,
                                open_attempts=state.open_attempts)
        if self._clock.monotonic() >= deadline:
            raise self._failure("clipboard_timeout_before_write", action_id, prepared,
                                phase="timeout", started=False, attempts=0,
                                open_attempts=state.open_attempts)

    def _check_postwrite(self, state: _WorkerState, action_id: str, prepared: _PreparedText,
                         deadline: float, phase: str) -> None:
        self._set_phase(state, phase)
        if self._cancelled_or_expired(state, deadline):
            code = "clipboard_cancelled" if state.cancel_event.is_set() else "clipboard_timeout"
            raise self._failure(code, action_id, prepared, phase=phase,
                started=True, attempts=1, open_attempts=state.open_attempts)

    def _sleep_prewrite(self, state: _WorkerState, action_id: str, prepared: _PreparedText,
                        deadline: float, delay: float) -> None:
        remaining = deadline - self._clock.monotonic()
        if remaining <= 0:
            self._check_prewrite(state, action_id, prepared, deadline, "timeout")
        self._clock.sleep(min(delay, remaining))

    def _sleep_postwrite(self, state: _WorkerState, action_id: str, prepared: _PreparedText,
                         deadline: float, delay: float) -> None:
        remaining = deadline - self._clock.monotonic()
        if remaining <= 0:
            self._check_postwrite(state, action_id, prepared, deadline, "timeout")
        self._clock.sleep(min(delay, remaining))

    def _cancelled_or_expired(self, state: _WorkerState, deadline: float) -> bool:
        return state.cancel_event.is_set() or self._clock.monotonic() >= deadline

    @staticmethod
    def _set_phase(state: _WorkerState, phase: str) -> None:
        with state.lock:
            state.phase = phase if phase in _PHASES else "validation"

    def _timestamp(self) -> str:
        value = self._clock.utcnow()
        if not isinstance(value, datetime) or value.tzinfo is None:
            value = datetime.now(timezone.utc)
        return value.astimezone(timezone.utc).isoformat()

    def _failure(self, code: str, action_id: str | None, prepared: _PreparedText | None,
                 *, phase: str, started: bool, attempts: int = 0,
                 open_attempts: int = 0) -> ClipboardOperationError:
        return ClipboardOperationError(code, action_id=action_id,
            status="uncertain" if started else "unexecutable", execution_started=started,
            phase=phase, attempt_count=attempts, open_attempts=open_attempts,
            content_sha256=prepared.content_sha256 if prepared else None,
            content_chars=prepared.content_chars if prepared else None,
            content_utf8_bytes=prepared.content_utf8_bytes if prepared else None,
            occurred_at=self._timestamp())

    @staticmethod
    def _is_cancelled(cancel_check: Callable[[], bool] | None) -> bool:
        if cancel_check is None:
            return False
        try:
            return bool(cancel_check())
        except BaseException:
            return True


class _WindowsClipboardNative:
    """Minimal ctypes production boundary. Construct/call only on Windows."""

    def __init__(self) -> None:
        if os.name != "nt":
            raise ClipboardNativeError("platform_unsupported")
        try:
            self._user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._bind_functions()
        except BaseException:
            raise ClipboardNativeError("clipboard_unavailable") from None
        self._owner_hwnd: int | None = None

    def _bind_functions(self) -> None:
        void_p = ctypes.c_void_p
        uint = ctypes.c_uint
        size_t = ctypes.c_size_t
        self._user32.CreateWindowExW.argtypes = (uint, ctypes.c_wchar_p, ctypes.c_wchar_p,
            uint, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            void_p, void_p, void_p, void_p)
        self._user32.CreateWindowExW.restype = void_p
        self._user32.DestroyWindow.argtypes = (void_p,)
        self._user32.DestroyWindow.restype = ctypes.c_int
        self._user32.GetClipboardOwner.argtypes = ()
        self._user32.GetClipboardOwner.restype = void_p
        self._user32.OpenClipboard.argtypes = (void_p,)
        self._user32.OpenClipboard.restype = ctypes.c_int
        self._user32.CloseClipboard.argtypes = ()
        self._user32.CloseClipboard.restype = ctypes.c_int
        self._user32.EmptyClipboard.argtypes = ()
        self._user32.EmptyClipboard.restype = ctypes.c_int
        self._user32.SetClipboardData.argtypes = (uint, void_p)
        self._user32.SetClipboardData.restype = void_p
        self._user32.IsClipboardFormatAvailable.argtypes = (uint,)
        self._user32.IsClipboardFormatAvailable.restype = ctypes.c_int
        self._user32.GetClipboardData.argtypes = (uint,)
        self._user32.GetClipboardData.restype = void_p
        self._user32.GetClipboardSequenceNumber.argtypes = ()
        self._user32.GetClipboardSequenceNumber.restype = uint
        self._kernel32.GetModuleHandleW.argtypes = (ctypes.c_wchar_p,)
        self._kernel32.GetModuleHandleW.restype = void_p
        self._kernel32.GlobalAlloc.argtypes = (uint, size_t)
        self._kernel32.GlobalAlloc.restype = void_p
        self._kernel32.GlobalLock.argtypes = (void_p,)
        self._kernel32.GlobalLock.restype = void_p
        self._kernel32.GlobalUnlock.argtypes = (void_p,)
        self._kernel32.GlobalUnlock.restype = ctypes.c_int
        self._kernel32.GlobalSize.argtypes = (void_p,)
        self._kernel32.GlobalSize.restype = size_t
        self._kernel32.GlobalFree.argtypes = (void_p,)
        self._kernel32.GlobalFree.restype = void_p

    def create_owner_window(self) -> int:
        # A non-visible static HWND is only an owner token; no show/activate/focus.
        instance = self._kernel32.GetModuleHandleW(None)
        hwnd = self._user32.CreateWindowExW(0, "STATIC", "", 0,
            0, 0, 0, 0, None, None, instance, None)
        if not hwnd:
            raise ClipboardNativeError("clipboard_unavailable")
        self._owner_hwnd = int(hwnd)
        return self._owner_hwnd

    def destroy_owner_window(self, hwnd: int) -> None:
        if self._user32.DestroyWindow(ctypes.c_void_p(hwnd)) == 0:
            raise ClipboardNativeError("clipboard_unavailable")
        self._owner_hwnd = None

    def allocate_unicode_text(self, data: bytes) -> object:
        if not isinstance(data, bytes) or not 2 <= len(data) <= MAX_CLIPBOARD_BYTES or len(data) % 2:
            raise ClipboardNativeError("clipboard_invalid_request")
        handle = self._kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            raise ClipboardNativeError("clipboard_unavailable")
        pointer = self._kernel32.GlobalLock(handle)
        if not pointer:
            self._kernel32.GlobalFree(handle)
            raise ClipboardNativeError("clipboard_unavailable")
        try:
            ctypes.memmove(pointer, data, len(data))
        except BaseException:
            self._kernel32.GlobalUnlock(handle)
            self._kernel32.GlobalFree(handle)
            raise ClipboardNativeError("clipboard_unavailable") from None
        ctypes.set_last_error(0)
        unlocked = self._kernel32.GlobalUnlock(handle)
        error = ctypes.get_last_error()
        if unlocked == 0 and error != 0:
            self._kernel32.GlobalFree(handle)
            raise ClipboardNativeError("clipboard_unavailable")
        return handle

    def free_global(self, handle: object) -> None:
        result = self._kernel32.GlobalFree(handle)
        if result:
            raise ClipboardNativeError("clipboard_unavailable")

    def open_clipboard(self, hwnd: int) -> bool:
        return bool(self._user32.OpenClipboard(ctypes.c_void_p(hwnd)))

    def close_clipboard(self) -> bool:
        return bool(self._user32.CloseClipboard())

    def empty_clipboard(self) -> bool:
        return bool(self._user32.EmptyClipboard())

    def set_clipboard_data(self, format_id: int, handle: object) -> bool:
        result = self._user32.SetClipboardData(format_id, handle)
        return bool(result)

    def clipboard_owner(self) -> int | None:
        value = self._user32.GetClipboardOwner()
        return int(value) if value else None

    def sequence_number(self) -> int | None:
        value = int(self._user32.GetClipboardSequenceNumber())
        return value if value else None

    def is_format_available(self, format_id: int) -> bool:
        return bool(self._user32.IsClipboardFormatAvailable(format_id))

    def read_unicode_text(self, max_bytes: int) -> bytes:
        if not 2 <= max_bytes <= MAX_CLIPBOARD_BYTES:
            raise ClipboardNativeError("clipboard_protocol_invalid")
        handle = self._user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            raise ClipboardNativeError("clipboard_readback_unavailable")
        allocated = int(self._kernel32.GlobalSize(handle))
        if allocated < 2 or allocated > MAX_NATIVE_BLOCK_BYTES or allocated < max_bytes:
            raise ClipboardNativeError("clipboard_protocol_invalid")
        pointer = self._kernel32.GlobalLock(handle)
        if not pointer:
            raise ClipboardNativeError("clipboard_readback_unavailable")
        try:
            # Copy only the approved maximum; never retain the clipboard-owned HGLOBAL.
            raw = ctypes.string_at(pointer, max_bytes)
        finally:
            ctypes.set_last_error(0)
            unlocked = self._kernel32.GlobalUnlock(handle)
            error = ctypes.get_last_error()
            if unlocked == 0 and error != 0:
                raise ClipboardNativeError("clipboard_readback_unavailable")
        if len(raw) % 2:
            raise ClipboardNativeError("clipboard_protocol_invalid")
        terminator = next((offset for offset in range(0, len(raw) - 1, 2)
                           if raw[offset:offset + 2] == b"\x00\x00"), None)
        if terminator is None:
            raise ClipboardNativeError("clipboard_protocol_invalid")
        return raw[:terminator + 2]
