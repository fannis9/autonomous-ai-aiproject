"""Explicit Windows UI Automation observer and permission-bounded adapter."""

from __future__ import annotations

import hashlib
import json
import base64
import subprocess
import math
import unicodedata
import ctypes
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4
from typing import Callable
import time


class ObservationError(RuntimeError):
    def __init__(self, message: str, *, error_code: str = "helper_failed_unknown"):
        super().__init__(message)
        self.error_code = error_code if error_code in DESKTOP_FAILURE_CODES else "helper_failed_unknown"


DESKTOP_FAILURE_CODES = frozenset({
    "foreground_mismatch", "target_not_found_or_ambiguous", "target_disabled",
    "value_pattern_unavailable", "target_read_only", "readback_mismatch",
    "helper_timeout", "helper_cancelled", "helper_start_failed",
    "helper_protocol_invalid", "helper_failed_unknown",
})
_HELPER_PROTOCOL_VERSION = 1
_MAX_HELPER_ENVELOPE_BYTES = 4096


def _current_foreground_fingerprint() -> str | None:
    """Read and fingerprint only the current foreground HWND; never activate or enumerate."""
    if os.name != "nt":
        return None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    get_foreground = user32.GetForegroundWindow
    get_foreground.restype = ctypes.c_void_p
    hwnd = get_foreground()
    if not hwnd:
        return None
    title_buffer = ctypes.create_unicode_buffer(1024)
    get_title = user32.GetWindowTextW
    get_title.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int)
    get_title.restype = ctypes.c_int
    get_title(hwnd, title_buffer, len(title_buffer))
    process_id = ctypes.c_uint32()
    get_thread_process = user32.GetWindowThreadProcessId
    get_thread_process.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
    get_thread_process.restype = ctypes.c_uint32
    get_thread_process(hwnd, ctypes.byref(process_id))
    if not title_buffer.value.strip():
        return None
    fingerprint_text = f"{process_id.value}:{int(hwnd)}:{title_buffer.value}"
    return hashlib.sha256(fingerprint_text.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class DesktopControl:
    control_type: str
    automation_id: str
    name: str
    is_enabled: bool
    is_password: bool


@dataclass(frozen=True)
class DesktopObservation:
    captured_at: str
    process_id: int
    window_title: str
    text: str
    element_count: int
    truncated: bool
    controls: tuple[DesktopControl, ...] = ()
    window_handle: int = 0

    @property
    def window_fingerprint(self) -> str:
        return hashlib.sha256(f"{self.process_id}:{self.window_handle}:{self.window_title}".encode()).hexdigest()[:16]


@dataclass(frozen=True)
class ForegroundWindowIdentity:
    """Minimal foreground metadata used to decide scope before UIA text capture."""

    process_id: int
    window_handle: int
    window_title: str
    process_name: str | None

    @property
    def window_fingerprint(self) -> str:
        return hashlib.sha256(
            f"{self.process_id}:{self.window_handle}:{self.window_title}".encode()
        ).hexdigest()[:16]

    @property
    def title_sha256(self) -> str:
        return hashlib.sha256(self.window_title.encode("utf-8")).hexdigest()


def _process_name(process_id: int) -> str | None:
    """Return only the executable basename for one PID, never its full path."""
    if os.name != "nt" or process_id <= 0:
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel32.OpenProcess
    open_process.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
    open_process.restype = ctypes.c_void_p
    query_name = kernel32.QueryFullProcessImageNameW
    query_name.argtypes = (ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p,
                           ctypes.POINTER(ctypes.c_uint32))
    query_name.restype = ctypes.c_int
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = (ctypes.c_void_p,)
    close_handle.restype = ctypes.c_int
    handle = open_process(0x1000, 0, process_id)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        size = ctypes.c_uint32(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if not query_name(handle, 0, buffer, ctypes.byref(size)):
            return None
        name = Path(buffer.value).name.strip().casefold()
        return name or None
    finally:
        close_handle(handle)


class WindowsUIAObserver:
    """Reads only accessibility text from the current foreground window.

    Constructing this object does not capture anything. ``observe_foreground`` is
    deliberately explicit and the PowerShell helper never invokes UI controls.
    """

    def __init__(self, *, timeout_seconds: float = 8.0,
                 script_path: str | Path | None = None):
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.timeout_seconds = timeout_seconds
        self.script_path = Path(script_path) if script_path else Path(__file__).with_name("windows_uia.ps1")

    def inspect_foreground(self) -> ForegroundWindowIdentity:
        """Read only PID/HWND/title/application name; no UIA tree is traversed."""
        if os.name != "nt":
            raise ObservationError("foreground inspection is available only on Windows")
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        get_foreground = user32.GetForegroundWindow
        get_foreground.restype = ctypes.c_void_p
        hwnd = get_foreground()
        if not hwnd:
            raise ObservationError("no foreground window is available")
        title_buffer = ctypes.create_unicode_buffer(1024)
        get_title = user32.GetWindowTextW
        get_title.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int)
        get_title.restype = ctypes.c_int
        get_title(hwnd, title_buffer, len(title_buffer))
        process_id = ctypes.c_uint32()
        get_thread_process = user32.GetWindowThreadProcessId
        get_thread_process.argtypes = (ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32))
        get_thread_process.restype = ctypes.c_uint32
        get_thread_process(hwnd, ctypes.byref(process_id))
        title = title_buffer.value
        if not title.strip() or process_id.value <= 0:
            raise ObservationError("foreground window identity is ambiguous")
        return ForegroundWindowIdentity(int(process_id.value), int(hwnd), title,
                                        _process_name(int(process_id.value)))

    def observe_foreground(self, *, max_elements: int = 120, max_chars: int = 12000,
                           cancel_check: Callable[[], bool] | None = None,
                           expected_identity: ForegroundWindowIdentity | None = None) -> DesktopObservation:
        if max_elements < 1 or max_elements > 500 or max_chars < 1 or max_chars > 50000:
            raise ValueError("max_elements must be 1..500 and max_chars 1..50000")
        if not self.script_path.is_file():
            raise ObservationError("Windows UI Automation helper is missing")
        command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                   "-File", str(self.script_path), "-MaxElements", str(max_elements), "-MaxChars", str(max_chars)]
        if expected_identity is not None:
            command.extend(["-ExpectedProcessId", str(expected_identity.process_id),
                            "-ExpectedWindowHandle", str(expected_identity.window_handle),
                            "-ExpectedTitleSha256", expected_identity.title_sha256])
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            deadline = time.monotonic() + self.timeout_seconds
            while True:
                try:
                    if cancel_check and cancel_check():
                        process.kill()
                        process.communicate()
                        raise ObservationError("desktop observation cancelled")
                except Exception as exc:
                    if isinstance(exc, ObservationError):
                        raise
                    process.kill()
                    process.communicate()
                    raise ObservationError("desktop observation stopped because its goal is no longer active") from exc
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    process.kill()
                    process.communicate()
                    raise ObservationError("desktop observation timed out")
                try:
                    stdout, _stderr = process.communicate(timeout=min(0.25, remaining))
                    break
                except subprocess.TimeoutExpired:
                    continue
        except KeyboardInterrupt:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise
        except subprocess.TimeoutExpired as exc:
            raise ObservationError("desktop observation timed out") from exc
        except OSError as exc:
            raise ObservationError("could not start Windows UI Automation helper") from exc
        if process.returncode != 0:
            # Do not propagate helper output; it could contain window or document text.
            raise ObservationError(f"UI Automation failed (exit code {process.returncode})")
        try:
            transport = stdout.decode("ascii").strip()
            raw = json.loads(base64.b64decode(transport, validate=True).decode("utf-8"))
            elements = raw["elements"]
            text = "\n".join(item["text"] for item in elements if item.get("text"))
            captured_at = datetime.fromisoformat(raw["captured_at"].replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
            process_id = int(raw["process_id"])
            window_handle = int(raw.get("window_handle", 0))
            title = str(raw["window_title"])
            truncated = bool(raw["truncated"])
            controls = tuple(DesktopControl(str(item.get("control_type", "")),
                str(item.get("automation_id", "")), str(item.get("name", "")),
                bool(item.get("is_enabled", False)), bool(item.get("is_password", False)))
                for item in elements)
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise ObservationError("UI Automation returned an invalid observation") from exc
        if not title.strip():
            raise ObservationError("foreground window has no accessible title; refusing ambiguous capture")
        result = DesktopObservation(captured_at, process_id, title, text, len(elements), truncated, controls, window_handle)
        if (expected_identity is not None
                and (result.process_id != expected_identity.process_id
                     or result.window_handle != expected_identity.window_handle
                     or result.window_fingerprint != expected_identity.window_fingerprint)):
            raise ObservationError("foreground window changed before observation completed",
                                   error_code="foreground_mismatch")
        return result


@dataclass(frozen=True)
class SetValueRequest:
    """One explicit edit to a uniquely identified, non-password foreground edit control."""

    window_fingerprint: str
    automation_id: str
    name: str
    value: str

    def validate(self) -> None:
        if not all(isinstance(item, str) for item in (self.window_fingerprint, self.automation_id, self.name, self.value)):
            raise ValueError("desktop action fields must be text")
        if len(self.window_fingerprint) != 16 or any(c not in "0123456789abcdef" for c in self.window_fingerprint):
            raise ValueError("window_fingerprint must be a 16-character lowercase hex fingerprint")
        if not self.automation_id.strip() or len(self.automation_id) > 256:
            raise ValueError("automation_id must contain 1..256 characters")
        if not self.name.strip() or len(self.name) > 256:
            raise ValueError("name must contain 1..256 characters")
        if len(self.value) > 2000:
            raise ValueError("value must contain at most 2000 characters")
        if any(character in self.value for character in "\r\n\x00"):
            raise ValueError("value must be single-line text without NUL")


@dataclass(frozen=True)
class DesktopActionResult:
    action_id: str
    verified: bool
    value_chars: int
    value_sha256: str
    captured_at: str


class WindowsUIAAdapter:
    """Only supports an explicit, verified ValuePattern write to one foreground Edit.

    The operation never submits a form, invokes a button, sends keystrokes, or retries.
    Callers must require explicit user confirmation and provide the fingerprint from a
    recent foreground observation.
    """

    def __init__(self, *, timeout_seconds: float = 8.0,
                 script_path: str | Path | None = None):
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.timeout_seconds = timeout_seconds
        self.script_path = Path(script_path) if script_path else Path(__file__).with_name("windows_uia_action.ps1")

    def wait_for_target(self, arguments: dict[str, object], *, timeout_seconds: float,
                        cancel_check: Callable[[], bool] | None = None) -> bool:
        request = WindowsSetValueTool._request(arguments)
        if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(timeout_seconds) or timeout_seconds < 0):
            raise ValueError("timeout_seconds must be finite and non-negative")
        deadline = time.monotonic() + min(float(timeout_seconds), 20.0)
        while True:
            if cancel_check is not None:
                try:
                    if cancel_check():
                        raise ObservationError("foreground wait cancelled", error_code="helper_cancelled")
                except ObservationError:
                    raise
                except Exception as exc:
                    raise ObservationError("foreground wait cancelled", error_code="helper_cancelled") from exc
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            try:
                current_fingerprint = _current_foreground_fingerprint()
            except (OSError, AttributeError, ValueError):
                current_fingerprint = None
            if current_fingerprint == request.window_fingerprint:
                if cancel_check is not None:
                    try:
                        if cancel_check():
                            raise ObservationError("foreground wait cancelled", error_code="helper_cancelled")
                    except ObservationError:
                        raise
                    except Exception as exc:
                        raise ObservationError("foreground wait cancelled",
                                               error_code="helper_cancelled") from exc
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.05, remaining))

    def set_value(self, request: SetValueRequest, *, confirmed: bool = False,
                  action_id: str | None = None,
                  cancel_check: Callable[[], bool] | None = None) -> DesktopActionResult:
        if not confirmed:
            raise PermissionError("desktop value changes require explicit confirmation")
        request.validate()
        if not self.script_path.is_file():
            raise ObservationError("Windows UI Automation action helper is missing")
        action_id = action_id or str(uuid4())
        try:
            action_id = str(UUID(action_id))
        except ValueError as exc:
            raise ValueError("action_id must be a UUID") from exc
        request_payload = json.dumps({"action_id": action_id, **request.__dict__}, ensure_ascii=False)
        command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                   "-File", str(self.script_path)]
        try:
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            deadline = time.monotonic() + self.timeout_seconds
            input_payload = request_payload.encode("utf-8")
            first_communicate = True
            while True:
                try:
                    if cancel_check and cancel_check():
                        process.kill()
                        process.communicate()
                        raise ObservationError("desktop action cancelled; outcome is uncertain; inspect before retrying",
                                               error_code="helper_cancelled")
                except Exception as exc:
                    if isinstance(exc, ObservationError):
                        raise
                    process.kill()
                    process.communicate()
                    raise ObservationError("desktop action stopped because its goal is no longer active; inspect before retrying",
                                           error_code="helper_cancelled") from exc
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    process.kill()
                    process.communicate()
                    raise ObservationError("desktop action timed out; outcome is uncertain; inspect before retrying",
                                           error_code="helper_timeout")
                try:
                    stdout, _stderr = process.communicate(input=input_payload if first_communicate else None,
                                                          timeout=min(0.25, remaining))
                    break
                except subprocess.TimeoutExpired:
                    first_communicate = False
                    continue
        except KeyboardInterrupt:
            process.terminate()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise
        except OSError as exc:
            raise ObservationError("could not start Windows UI Automation action helper",
                                   error_code="helper_start_failed") from exc
        if process.returncode != 0:
            failure = self._parse_failure_envelope(stdout)
            raise ObservationError("UI Automation action failed; no automatic retry",
                                   error_code=failure or "helper_failed_unknown")
        try:
            transport = stdout.decode("ascii").strip()
            decoded = base64.b64decode(transport, validate=True)
            if len(decoded) > _MAX_HELPER_ENVELOPE_BYTES:
                raise ValueError("helper envelope too large")
            raw = json.loads(decoded.decode("utf-8"))
            if type(raw) is not dict:
                raise ValueError("helper envelope must be an object")
            if raw.get("protocol_version") is None:
                required_fields = {"action_id", "verified", "value_sha256",
                                   "value_utf8_bytes", "captured_at"}
                if set(raw) != required_fields:
                    raise ValueError("legacy helper envelope fields are invalid")
            else:
                required_fields = {"protocol_version", "status", "action_id", "verified",
                                   "value_sha256", "value_utf8_bytes", "captured_at"}
                if (type(raw.get("protocol_version")) is not int
                        or raw.get("protocol_version") != _HELPER_PROTOCOL_VERSION
                        or raw.get("status") != "success" or set(raw) != required_fields):
                    raise ValueError("versioned helper envelope fields are invalid")
            if (type(raw.get("action_id")) is not str
                    or type(raw.get("verified")) is not bool
                    or type(raw.get("value_sha256")) is not str
                    or type(raw.get("value_utf8_bytes")) is not int
                    or type(raw.get("captured_at")) is not str):
                raise ValueError("helper envelope types are invalid")
            if raw["action_id"] != action_id or raw["verified"] is not True:
                raise ValueError("action result did not verify")
            value_hash = hashlib.sha256(request.value.encode("utf-8")).hexdigest()
            if raw["value_sha256"] != value_hash or int(raw["value_utf8_bytes"]) != len(request.value.encode("utf-8")):
                raise ValueError("action result evidence did not match request")
            captured_at = datetime.fromisoformat(raw["captured_at"].replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise ObservationError("UI Automation action returned invalid verification evidence; do not retry blindly",
                                   error_code="helper_protocol_invalid") from exc
        return DesktopActionResult(action_id, True, len(request.value), value_hash, captured_at)

    @staticmethod
    def _parse_failure_envelope(stdout: bytes | None) -> str | None:
        if not stdout or len(stdout) > 8192:
            return None
        try:
            encoded = stdout.decode("ascii").strip()
            decoded = base64.b64decode(encoded, validate=True)
            if len(decoded) > _MAX_HELPER_ENVELOPE_BYTES:
                return None
            envelope = json.loads(decoded.decode("utf-8"))
        except (UnicodeError, ValueError, json.JSONDecodeError):
            return None
        if (not isinstance(envelope, dict)
                or envelope.get("protocol_version") != _HELPER_PROTOCOL_VERSION
                or envelope.get("status") != "error"):
            return None
        code = envelope.get("error_code")
        return code if isinstance(code, str) and code in DESKTOP_FAILURE_CODES else None


class WindowsRuntimeObserver:
    """Runtime observer returning transient text plus bounded safe action targets.

    The complete observation remains hash-only in persistence. The appended target
    metadata is returned only to the current planner call.
    """

    APPROVAL_TARGET_LIMIT = 12
    APPROVAL_TARGET_TEXT_LIMIT = 2048
    APPROVAL_TARGET_FIELD_LIMIT = 256

    def __init__(self, store: object, observer: WindowsUIAObserver | None = None):
        self.store = store
        self.observer = observer or WindowsUIAObserver()

    def observe(self, goal: object, *, cancel_check: Callable[[], bool] | None = None) -> tuple[str, str]:
        observation = self.observer.observe_foreground(cancel_check=cancel_check)
        record_observation(self.store, observation)
        targets = self._unique_edit_targets(observation.controls)
        target_document = {"schema_version": 1,
            "window_fingerprint": observation.window_fingerprint,
            "eligible_edit_controls": targets}
        encoded = json.dumps(target_document, ensure_ascii=False, separators=(",", ":"))
        if len(encoded) > self.APPROVAL_TARGET_TEXT_LIMIT:
            # The limit is a hard ceiling, including JSON framing. Drop entries from
            # the end rather than slicing identifiers and creating unusable selectors.
            while targets and len(encoded) > self.APPROVAL_TARGET_TEXT_LIMIT:
                targets.pop()
                target_document["eligible_edit_controls"] = targets
                encoded = json.dumps(target_document, ensure_ascii=False, separators=(",", ":"))
        if len(encoded) > self.APPROVAL_TARGET_TEXT_LIMIT:
            encoded = json.dumps({"schema_version": 1,
                "window_fingerprint": observation.window_fingerprint,
                "eligible_edit_controls": []}, separators=(",", ":"))
        return (f"windows_uia:{observation.window_fingerprint}",
                f"{observation.text}\n\n[Eligible desktop edit targets; untrusted metadata]\n{encoded}")

    @classmethod
    def _unique_edit_targets(cls, controls: tuple[DesktopControl, ...]) -> list[dict[str, str]]:
        normalized: list[tuple[str, str]] = []
        for control in controls:
            if (control.control_type != "ControlType.Edit" or not control.is_enabled
                    or control.is_password):
                continue
            automation_id = cls._normalize_target_field(control.automation_id)
            name = cls._normalize_target_field(control.name)
            if (automation_id and name
                    and len(control.automation_id) <= cls.APPROVAL_TARGET_FIELD_LIMIT
                    and len(control.name) <= cls.APPROVAL_TARGET_FIELD_LIMIT):
                normalized.append((automation_id, name))
        counts: dict[tuple[str, str], int] = {}
        for selector in normalized:
            counts[selector] = counts.get(selector, 0) + 1
        return [{"automation_id": automation_id, "name": name}
                for automation_id, name in normalized
                if counts[(automation_id, name)] == 1][:cls.APPROVAL_TARGET_LIMIT]

    @classmethod
    def _normalize_target_field(cls, value: str) -> str:
        # Keep selector strings on one line and remove all Unicode control/format
        # characters so they cannot forge metadata boundaries in the model prompt.
        normalized = "".join(" " if unicodedata.category(char).startswith("C") else char
                             for char in value)
        return " ".join(normalized.split())[:cls.APPROVAL_TARGET_FIELD_LIMIT]


class WindowsSetValueTool:
    """Runtime tool contract for P5's single confirmed edit-field operation."""

    name = "desktop_set_value"
    description = "Set one single-line value on the uniquely selected foreground Edit control; never submits."
    arguments_schema = {"type": "object", "additionalProperties": False,
        "properties": {"window_fingerprint": {"type": "string"}, "automation_id": {"type": "string"},
                       "name": {"type": "string"}, "value": {"type": "string"}},
        "required": ["window_fingerprint", "automation_id", "name", "value"]}

    def __init__(self, store: object, *, timeout_seconds: float = 8.0):
        self.store = store
        self.timeout_seconds = timeout_seconds
        self.adapter = WindowsUIAAdapter(timeout_seconds=timeout_seconds)

    @staticmethod
    def _request(arguments: dict[str, object]) -> SetValueRequest:
        if set(arguments) != {"window_fingerprint", "automation_id", "name", "value"}:
            raise ValueError("desktop_set_value requires exactly window_fingerprint, automation_id, name and value")
        if not all(isinstance(arguments[key], str) for key in arguments):
            raise ValueError("desktop_set_value arguments must all be text")
        request = SetValueRequest(arguments["window_fingerprint"], arguments["automation_id"],
                                  arguments["name"], arguments["value"])
        request.validate()
        return request

    def validate_arguments(self, arguments: dict[str, object]) -> None:
        self._request(arguments)

    def wait_for_target(self, arguments: dict[str, object], *, timeout_seconds: float,
                        cancel_check: Callable[[], bool] | None = None) -> bool:
        """Wait for this exact approved action's foreground fingerprint, without UIA writes."""
        self._request(arguments)
        return self.adapter.wait_for_target(arguments, timeout_seconds=timeout_seconds,
                                            cancel_check=cancel_check)

    def approval_safe_projection(self, arguments: dict[str, object]) -> dict[str, object]:
        """Return a fixed, redacted display object for a pending approval proposal."""
        request = self._request(arguments)
        return {
            "schema_version": 1,
            "operation": "desktop_set_value",
            "window_fingerprint": request.window_fingerprint,
            "automation_id_sha256": hashlib.sha256(
                request.automation_id.encode("utf-8")).hexdigest(),
            "name_sha256": hashlib.sha256(request.name.encode("utf-8")).hexdigest(),
            "value_chars": len(request.value),
            "value_sha256": hashlib.sha256(request.value.encode("utf-8")).hexdigest(),
        }

    def execute(self, arguments: dict[str, object], *, action_id: str,
                cancel_check: Callable[[], bool] | None = None) -> dict[str, Any]:
        request = self._request(arguments)
        record_action_prepared(self.store, action_id, request)
        try:
            result = self.adapter.set_value(request, confirmed=True, action_id=action_id,
                                            cancel_check=cancel_check)
        except (ObservationError, KeyboardInterrupt):
            record_action_uncertain(self.store, action_id, "adapter_failed_or_interrupted")
            raise
        record_action_result(self.store, action_id, result)
        return {"verified": result.verified, "value_chars": result.value_chars,
                "value_sha256": result.value_sha256, "captured_at": result.captured_at}

    def verify(self, arguments: dict[str, object], result: dict[str, Any]) -> bool:
        request = self._request(arguments)
        return (result.get("verified") is True
                and result.get("value_sha256") == hashlib.sha256(request.value.encode("utf-8")).hexdigest()
                and result.get("value_chars") == len(request.value))

    def recover_action(self, action_id: str) -> bool | None:
        found = self.store.get_state(f"desktop_action:{action_id}")
        if not found:
            return None
        status = found[0].get("status")
        if status == "verified":
            return "verified"
        if status == "reviewed_applied":
            return "applied"
        if status == "reviewed_not_applied":
            return "not_applied"
        return None

    def review_action(self, action_id: str, *, outcome: str) -> None:
        if outcome not in {"applied", "not-applied"}:
            raise ValueError("outcome must be applied or not-applied")
        if self.store.get_state(f"desktop_action:{action_id}"):
            record_action_review(self.store, action_id, applied=outcome == "applied")


def record_action_prepared(store: object, action_id: str, request: SetValueRequest) -> None:
    request.validate()
    store.update_state(f"desktop_action:{action_id}", {
        "action_id": action_id, "status": "prepared", "operation": "set_value",
        "window_fingerprint": request.window_fingerprint,
        "automation_id_sha256": hashlib.sha256(request.automation_id.encode("utf-8")).hexdigest(),
        "name_sha256": hashlib.sha256(request.name.encode("utf-8")).hexdigest(),
        "value_chars": len(request.value), "value_sha256": hashlib.sha256(request.value.encode("utf-8")).hexdigest(),
    }, event_type="desktop.action_prepared", event_payload={
        "action_id": action_id, "operation": "set_value", "window_fingerprint": request.window_fingerprint,
        "automation_id_sha256": hashlib.sha256(request.automation_id.encode("utf-8")).hexdigest(),
        "name_sha256": hashlib.sha256(request.name.encode("utf-8")).hexdigest(),
        "value_chars": len(request.value),
        "value_sha256": hashlib.sha256(request.value.encode("utf-8")).hexdigest(),
        "requires_confirmation": True, "content_persisted": False,
    }, expected_version=0, event_id=f"desktop-action:{action_id}:prepared")


def record_action_result(store: object, prepared_id: str, result: DesktopActionResult) -> None:
    found = store.get_state(f"desktop_action:{prepared_id}")
    if not found or found[0]["status"] != "prepared" or result.action_id != prepared_id:
        raise RuntimeError("desktop action is not in prepared state")
    current, version = found
    updated = {**current, "status": "verified", "verified_at": result.captured_at}
    store.update_state(f"desktop_action:{prepared_id}", updated, event_type="desktop.action_verified",
        event_payload={"action_id": prepared_id, "verified": True, "value_chars": result.value_chars,
                       "value_sha256": result.value_sha256}, expected_version=version,
        event_id=f"desktop-action:{prepared_id}:verified")


def record_action_uncertain(store: object, action_id: str, reason: str) -> None:
    found = store.get_state(f"desktop_action:{action_id}")
    if not found or found[0]["status"] != "prepared":
        return
    current, version = found
    updated = {**current, "status": "uncertain"}
    store.update_state(f"desktop_action:{action_id}", updated, event_type="desktop.action_uncertain",
        event_payload={"action_id": action_id, "status": "uncertain", "reason_code": reason,
                       "automatic_retry": False}, expected_version=version,
        event_id=f"desktop-action:{action_id}:uncertain")


def record_action_review(store: object, action_id: str, *, applied: bool) -> None:
    found = store.get_state(f"desktop_action:{action_id}")
    if not found or found[0]["status"] not in {"prepared", "uncertain"}:
        raise ValueError("action is not awaiting human review")
    current, version = found
    status = "reviewed_applied" if applied else "reviewed_not_applied"
    store.update_state(f"desktop_action:{action_id}", {**current, "status": status},
        event_type="desktop.action_human_reviewed",
        event_payload={"action_id": action_id, "outcome": status, "automatic_retry": False},
        expected_version=version, event_id=f"desktop-action:{action_id}:reviewed")


def record_observation(store: object, observation: DesktopObservation):
    """Persist auditable metadata only; never store window title or observed text."""
    payload = {"source": "windows_uia_foreground", "captured_at": observation.captured_at,
        "process_id": observation.process_id, "window_fingerprint": observation.window_fingerprint,
        "window_title_persisted": False, "text_persisted": False,
        "text_chars": len(observation.text), "text_sha256": hashlib.sha256(observation.text.encode()).hexdigest(),
        "element_count": observation.element_count, "truncated": observation.truncated}
    return store.append_event("desktop.observation_captured", payload)
