"""Bounded observation and explicitly enabled value writes through Cua Driver."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import UUID, uuid4

from .desktop import (DesktopActionResult, DesktopControl, DesktopObservation,
                      ForegroundWindowIdentity, ObservationError, SetValueRequest,
                      WindowsSetValueTool, WindowsUIAObserver)


CUA_DRIVER_VERSION = "0.38.0"
_MAX_RESPONSE_BYTES = 1024 * 1024


ProcessRunner = Callable[..., subprocess.CompletedProcess[bytes]]
IdentityProvider = Callable[[], ForegroundWindowIdentity]


class CuaDriverObserver:
    """Observe one exact foreground window through a pinned external driver."""

    def __init__(self, executable: str | Path, *, socket: str | None = None,
                 timeout_seconds: float = 8.0,
                 expected_version: str = CUA_DRIVER_VERSION,
                 process_runner: ProcessRunner = subprocess.run,
                 identity_provider: IdentityProvider | None = None,
                 expose_action_targets: bool = False):
        path = Path(executable).resolve()
        if (not path.is_file() or not math.isfinite(timeout_seconds)
                or timeout_seconds <= 0 or not expected_version
                or (socket is not None and (not isinstance(socket, str)
                    or not 1 <= len(socket) <= 240
                    or any(ord(character) < 32 for character in socket)))):
            raise ValueError("invalid Cua Driver observer configuration")
        self.executable = path
        self.socket = socket
        self.timeout_seconds = timeout_seconds
        self.expected_version = expected_version
        self._process_runner = process_runner
        self._identity_provider = identity_provider or WindowsUIAObserver().inspect_foreground
        self.expose_action_targets = bool(expose_action_targets)
        self._version_checked = False

    @staticmethod
    def _environment() -> dict[str, str]:
        # The proxy needs the current-user profile to find its local pipe/config.
        # API keys and proxy variables are deliberately not inherited.
        return {key: os.environ[key] for key in (
            "SystemRoot", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
            "TEMP", "TMP", "PATH", "PATHEXT") if os.environ.get(key)}

    def _run(self, arguments: list[str], *, payload: bytes | None = None,
             timeout: float | None = None) -> subprocess.CompletedProcess[bytes]:
        try:
            completed = self._process_runner(
                [str(self.executable), *arguments], input=payload,
                stdin=None if payload is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=str(self.executable.parent), env=self._environment(),
                timeout=timeout or self.timeout_seconds,
                check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise ObservationError("Cua Driver request timed out",
                                   error_code="helper_timeout") from None
        except OSError:
            raise ObservationError("Cua Driver could not be started",
                                   error_code="helper_start_failed") from None
        if completed.returncode != 0:
            # stdout/stderr may contain observed content or private host details.
            raise ObservationError("Cua Driver request is unavailable",
                                   error_code="helper_start_failed")
        if len(completed.stdout) > _MAX_RESPONSE_BYTES:
            raise ObservationError("Cua Driver returned an oversized response",
                                   error_code="helper_protocol_invalid")
        return completed

    def _ensure_version(self) -> None:
        if self._version_checked:
            return
        completed = self._run(["--version"])
        try:
            version = completed.stdout.decode("utf-8", errors="strict").strip()
        except UnicodeError:
            version = ""
        if version != f"cua-driver {self.expected_version}":
            raise ObservationError("Cua Driver version does not match the approved release",
                                   error_code="helper_protocol_invalid")
        self._version_checked = True

    def inspect_foreground(self) -> ForegroundWindowIdentity:
        """Use the existing minimal Win32 identity read; no Cua tree is touched."""
        return self._identity_provider()

    def observe_foreground(self, *, max_elements: int = 120,
                           max_chars: int = 12000,
                           cancel_check: Callable[[], bool] | None = None,
                           expected_identity: ForegroundWindowIdentity | None = None
                           ) -> DesktopObservation:
        if max_elements < 1 or max_elements > 500 or max_chars < 1 or max_chars > 50000:
            raise ValueError("max_elements must be 1..500 and max_chars 1..50000")
        if cancel_check is not None and cancel_check():
            raise ObservationError("Cua Driver observation cancelled",
                                   error_code="helper_cancelled")
        self._ensure_version()
        identity = self.inspect_foreground()
        if (expected_identity is not None
                and identity.window_fingerprint != expected_identity.window_fingerprint):
            raise ObservationError("foreground window changed before observation completed",
                                   error_code="foreground_mismatch")
        arguments: dict[str, object] = {
            "pid": identity.process_id,
            "window_id": identity.window_handle,
            "include_accessibility_tree": True,
            "include_screenshot": False,
            "tree_format": "both",
            "max_elements": max_elements,
            "timeout_ms": min(8000, max(100, int(self.timeout_seconds * 1000))),
        }
        command = ["call", "get_window_state"]
        if self.socket is not None:
            command.extend(["--socket", self.socket])
        completed = self._run(command,
            payload=json.dumps(arguments, ensure_ascii=False,
                               separators=(",", ":")).encode("utf-8"),
            timeout=self.timeout_seconds + 2.0)
        if cancel_check is not None and cancel_check():
            raise ObservationError("Cua Driver observation cancelled",
                                   error_code="helper_cancelled")
        try:
            value = json.loads(completed.stdout.decode("utf-8", errors="strict"))
            text = value["tree_markdown"]
            elements = value["elements"]
            process_id = value["pid"]
            window_handle = value["window_id"]
            element_count = value["element_count"]
            truncated = value.get("truncated", False)
            snapshot_id = value.get("snapshot_id")
            elements_complete = value.get("elements_complete")
        except (UnicodeError, json.JSONDecodeError, KeyError, TypeError):
            raise ObservationError("Cua Driver returned an invalid observation",
                                   error_code="helper_protocol_invalid") from None
        if (type(value) is not dict or type(text) is not str
                or not isinstance(elements, list)
                or type(process_id) is not int or type(window_handle) is not int
                or type(element_count) is not int or type(truncated) is not bool
                or process_id != identity.process_id
                or window_handle != identity.window_handle
                or element_count < 0 or element_count > 5000
                or any(key == "capture_id" or key.startswith("screenshot_")
                       for key in value)):
            raise ObservationError("Cua Driver returned an invalid observation",
                                   error_code="helper_protocol_invalid")
        clipped = text[:max_chars]
        truncated = truncated or len(clipped) != len(text)
        controls: tuple[DesktopControl, ...] = ()
        if self.expose_action_targets and not truncated and elements_complete is True:
            if type(snapshot_id) is not str or not re.fullmatch(r"s[0-9a-f]{8}", snapshot_id):
                raise ObservationError("Cua Driver returned an invalid action snapshot",
                                       error_code="helper_protocol_invalid")
            eligible = []
            for element in elements:
                if type(element) is not dict:
                    continue
                token = element.get("element_token")
                label = element.get("label")
                current_value = element.get("value")
                actions = element.get("actions")
                if (element.get("role") == "Edit" and element.get("enabled") is True
                        and element.get("in_web_content") is not True
                        and type(token) is str
                        and re.fullmatch(re.escape(snapshot_id) + r":[0-9]+", token)
                        and type(label) is str and 1 <= len(label.strip()) <= 256
                        and not (type(current_value) is str and label == current_value)
                        and type(actions) is list and "set_value" in actions):
                    eligible.append(DesktopControl("ControlType.Edit", token,
                                                   label.strip(), True, False))
            controls = tuple(eligible)
        return DesktopObservation(
            datetime.now(timezone.utc).isoformat(), process_id,
            identity.window_title, clipped, element_count, truncated, controls,
            window_handle)


class CuaDriverSetValueAdapter(CuaDriverObserver):
    """One background ValuePattern write followed by independent verify_state."""

    def wait_for_target(self, arguments: dict[str, object], *, timeout_seconds: float,
                        cancel_check: Callable[[], bool] | None = None) -> bool:
        request = WindowsSetValueTool._request(arguments)
        if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
                or not math.isfinite(timeout_seconds) or timeout_seconds < 0):
            raise ValueError("timeout_seconds must be finite and non-negative")
        deadline = time.monotonic() + min(float(timeout_seconds), 20.0)
        while True:
            if cancel_check is not None and cancel_check():
                raise ObservationError("foreground wait cancelled",
                                       error_code="helper_cancelled")
            try:
                identity = self.inspect_foreground()
            except ObservationError:
                identity = None
            if identity is not None and identity.window_fingerprint == request.window_fingerprint:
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
        if not re.fullmatch(r"s[0-9a-f]{8}:[0-9]+", request.automation_id):
            raise ObservationError("Cua Driver target token is invalid",
                                   error_code="target_not_found_or_ambiguous")
        action_id = action_id or str(uuid4())
        try:
            action_id = str(UUID(action_id))
        except ValueError as exc:
            raise ValueError("action_id must be a UUID") from exc
        if cancel_check is not None and cancel_check():
            raise ObservationError("Cua Driver action cancelled",
                                   error_code="helper_cancelled")
        self._ensure_version()
        identity = self.inspect_foreground()
        if identity.window_fingerprint != request.window_fingerprint:
            raise ObservationError("foreground window changed before action",
                                   error_code="foreground_mismatch")
        action = {
            "pid": identity.process_id,
            "window_id": identity.window_handle,
            "element_token": request.automation_id,
            "value": request.value,
            "delivery_mode": "background",
        }
        command = ["call", "set_value"]
        if self.socket is not None:
            command.extend(["--socket", self.socket])
        self._run(command, payload=json.dumps(action, ensure_ascii=False,
            separators=(",", ":")).encode("utf-8"), timeout=self.timeout_seconds + 2.0)
        if cancel_check is not None and cancel_check():
            raise ObservationError("Cua Driver action outcome requires review",
                                   error_code="helper_cancelled")
        verify = {
            "pid": identity.process_id,
            "window_id": identity.window_handle,
            "expect": [{"element": {"selector": {"role": "Edit",
                "label_contains": request.name}, "value_equals": request.value}}],
            "include_screenshot": False,
            "stable_samples": 2,
            "timeout_ms": min(8000, max(100, int(self.timeout_seconds * 1000))),
        }
        command = ["call", "verify_state"]
        if self.socket is not None:
            command.extend(["--socket", self.socket])
        completed = self._run(command, payload=json.dumps(verify, ensure_ascii=False,
            separators=(",", ":")).encode("utf-8"), timeout=self.timeout_seconds + 2.0)
        try:
            evidence = json.loads(completed.stdout.decode("utf-8", errors="strict"))
            predicates = evidence["predicates"]
            verified = (evidence.get("status") == "satisfied"
                        and evidence.get("stable") is True
                        and type(evidence.get("samples")) is int
                        and evidence["samples"] >= 2
                        and type(predicates) is list and len(predicates) == 1
                        and type(predicates[0]) is dict
                        and predicates[0].get("index") == 0
                        and predicates[0].get("status") == "satisfied"
                        and predicates[0].get("unknown_reason") is None)
        except (UnicodeError, json.JSONDecodeError, KeyError, TypeError):
            verified = False
        if not verified:
            raise ObservationError("Cua Driver independent readback did not match",
                                   error_code="readback_mismatch")
        value_hash = hashlib.sha256(request.value.encode("utf-8")).hexdigest()
        return DesktopActionResult(action_id, True, len(request.value), value_hash,
                                   datetime.now(timezone.utc).isoformat())


class CuaDriverSetValueTool(WindowsSetValueTool):
    """Existing approved desktop_set_value contract backed by Cua Driver."""

    def __init__(self, store: object, executable: str | Path, *, socket: str,
                 timeout_seconds: float = 8.0,
                 process_runner: ProcessRunner = subprocess.run,
                 identity_provider: IdentityProvider | None = None):
        super().__init__(store, timeout_seconds=timeout_seconds)
        self.adapter = CuaDriverSetValueAdapter(executable, socket=socket,
            timeout_seconds=timeout_seconds, process_runner=process_runner,
            identity_provider=identity_provider)


@dataclass(frozen=True)
class LaunchAppRequest:
    """One app identifier; paths, arguments and URLs are intentionally excluded."""

    target_kind: str
    target: str

    def validate(self) -> None:
        if self.target_kind not in {"name", "aumid"} or type(self.target) is not str:
            raise ValueError("desktop_launch_app requires a name or AUMID")
        if self.target != self.target.strip() or not 1 <= len(self.target) <= 200:
            raise ValueError("application identifier must contain 1..200 trimmed characters")
        if any(unicodedata.category(character).startswith("C") for character in self.target):
            raise ValueError("application identifier contains control characters")
        if self.target_kind == "name":
            if any(character in self.target for character in "\\/:\"'"):
                raise ValueError("application name must not contain a path or quoting syntax")
        elif not re.fullmatch(r"[A-Za-z0-9._-]{1,160}![A-Za-z0-9._-]{1,39}", self.target):
            raise ValueError("application AUMID is invalid")

    @property
    def target_sha256(self) -> str:
        return hashlib.sha256(self.target.encode("utf-8")).hexdigest()


class CuaDriverLaunchAppAdapter(CuaDriverObserver):
    """Launch through upstream Cua Driver and independently list its windows."""

    SESSION = "aiproject-m42"

    def launch_app(self, request: LaunchAppRequest, *, confirmed: bool = False,
                   action_id: str | None = None,
                   cancel_check: Callable[[], bool] | None = None) -> dict[str, Any]:
        if not confirmed:
            raise PermissionError("application launch requires explicit confirmation")
        request.validate()
        action_id = action_id or str(uuid4())
        try:
            action_id = str(UUID(action_id))
        except ValueError as exc:
            raise ValueError("action_id must be a UUID") from exc
        if cancel_check is not None and cancel_check():
            raise ObservationError("Cua Driver action cancelled",
                                   error_code="helper_cancelled")
        self._ensure_version()
        payload = {request.target_kind: request.target, "start_minimized": True,
                   "session": self.SESSION}
        command = ["call", "launch_app"]
        if self.socket is not None:
            command.extend(["--socket", self.socket])
        completed = self._run(command, payload=json.dumps(payload, ensure_ascii=False,
            separators=(",", ":")).encode("utf-8"), timeout=self.timeout_seconds + 4.0)
        try:
            launched = json.loads(completed.stdout.decode("utf-8", errors="strict"))
            pid = launched["pid"]
        except (UnicodeError, json.JSONDecodeError, KeyError, TypeError):
            raise ObservationError("Cua Driver returned an invalid launch result",
                                   error_code="helper_protocol_invalid") from None
        if type(launched) is not dict or type(pid) is not int or not 1 <= pid <= 0xFFFFFFFF:
            raise ObservationError("Cua Driver returned an invalid launch result",
                                   error_code="helper_protocol_invalid")

        windows: list[dict[str, Any]] = []
        for attempt in range(4):
            if cancel_check is not None and cancel_check():
                raise ObservationError("Cua Driver launch outcome requires review",
                                       error_code="helper_cancelled")
            list_payload = {"pid": pid, "on_screen_only": False, "session": self.SESSION}
            command = ["call", "list_windows"]
            if self.socket is not None:
                command.extend(["--socket", self.socket])
            listed = self._run(command, payload=json.dumps(list_payload,
                separators=(",", ":")).encode("utf-8"), timeout=self.timeout_seconds + 2.0)
            try:
                evidence = json.loads(listed.stdout.decode("utf-8", errors="strict"))
                candidate_windows = evidence["windows"]
            except (UnicodeError, json.JSONDecodeError, KeyError, TypeError):
                raise ObservationError("Cua Driver returned invalid window evidence",
                                       error_code="helper_protocol_invalid") from None
            if type(evidence) is not dict or type(candidate_windows) is not list:
                raise ObservationError("Cua Driver returned invalid window evidence",
                                       error_code="helper_protocol_invalid")
            windows = [window for window in candidate_windows
                if type(window) is dict and type(window.get("window_id")) is int
                and window["window_id"] > 0 and type(window.get("app_name")) is str
                and type(window.get("title")) is str
                and type(window.get("is_on_screen")) is bool
                and type(window.get("bounds")) is dict]
            if windows:
                break
            if attempt < 3:
                time.sleep(0.25)
        if not windows:
            raise ObservationError("launched application has no independently observed window",
                                   error_code="readback_mismatch")
        window_ids = ",".join(str(window["window_id"]) for window in
                              sorted(windows, key=lambda item: item["window_id"]))
        return {"action_id": action_id, "verified": True, "pid": pid,
                "window_count": len(windows),
                "window_ids_sha256": hashlib.sha256(window_ids.encode("ascii")).hexdigest(),
                "target_sha256": request.target_sha256,
                "verified_at": datetime.now(timezone.utc).isoformat()}


class CuaDriverLaunchAppTool:
    """Confirmed app launch using the existing durable approval/no-replay runtime."""

    name = "desktop_launch_app"
    description = ("Launch one named or AUMID Windows application in the background and "
                   "independently verify that it has a window; no path, arguments or URL.")
    arguments_schema = {"oneOf": [
        {"type": "object", "additionalProperties": False,
         "properties": {"name": {"type": "string", "minLength": 1, "maxLength": 200}},
         "required": ["name"]},
        {"type": "object", "additionalProperties": False,
         "properties": {"aumid": {"type": "string", "minLength": 3, "maxLength": 200}},
         "required": ["aumid"]},
    ]}

    def __init__(self, store: object, executable: str | Path, *, socket: str,
                 timeout_seconds: float = 8.0,
                 process_runner: ProcessRunner = subprocess.run):
        self.store = store
        self.timeout_seconds = timeout_seconds
        self.adapter = CuaDriverLaunchAppAdapter(executable, socket=socket,
            timeout_seconds=timeout_seconds, process_runner=process_runner)

    @staticmethod
    def _request(arguments: dict[str, object]) -> LaunchAppRequest:
        if type(arguments) is not dict or len(arguments) != 1:
            raise ValueError("desktop_launch_app requires exactly name or aumid")
        target_kind = next(iter(arguments), "")
        request = LaunchAppRequest(target_kind, arguments.get(target_kind))
        request.validate()
        return request

    def validate_arguments(self, arguments: dict[str, object]) -> None:
        self._request(arguments)

    def approval_safe_projection(self, arguments: dict[str, object]) -> dict[str, object]:
        request = self._request(arguments)
        return {"schema_version": 1, "operation": self.name,
                "target_kind": request.target_kind, "target": request.target,
                "target_sha256": request.target_sha256}

    def execute(self, arguments: dict[str, object], *, action_id: str,
                cancel_check: Callable[[], bool] | None = None) -> dict[str, Any]:
        request = self._request(arguments)
        key = f"desktop_launch:{action_id}"
        prepared = {"action_id": action_id, "operation": "launch_app",
                    "status": "prepared", "target_kind": request.target_kind,
                    "target_sha256": request.target_sha256}
        self.store.update_state(key, prepared, event_type="desktop.launch_prepared",
            event_payload={**prepared, "requires_confirmation": True,
                           "target_persisted": False}, expected_version=0,
            event_id=f"desktop-launch:{action_id}:prepared")
        try:
            result = self.adapter.launch_app(request, confirmed=True, action_id=action_id,
                                             cancel_check=cancel_check)
        except BaseException:
            found = self.store.get_state(key)
            if found and found[0].get("status") == "prepared":
                self.store.update_state(key, {**found[0], "status": "uncertain"},
                    event_type="desktop.launch_uncertain",
                    event_payload={"action_id": action_id, "status": "uncertain",
                                   "automatic_retry": False}, expected_version=found[1],
                    event_id=f"desktop-launch:{action_id}:uncertain")
            raise
        found = self.store.get_state(key)
        if not found or found[0].get("status") != "prepared":
            raise RuntimeError("desktop launch is not in prepared state")
        verified = {**found[0], "status": "verified", "pid": result["pid"],
                    "window_count": result["window_count"],
                    "window_ids_sha256": result["window_ids_sha256"],
                    "verified_at": result["verified_at"]}
        self.store.update_state(key, verified, event_type="desktop.launch_verified",
            event_payload={"action_id": action_id, "verified": True,
                           "pid": result["pid"], "window_count": result["window_count"],
                           "window_ids_sha256": result["window_ids_sha256"]},
            expected_version=found[1], event_id=f"desktop-launch:{action_id}:verified")
        return result

    def verify(self, arguments: dict[str, object], result: dict[str, Any]) -> bool:
        request = self._request(arguments)
        return (type(result) is dict and result.get("verified") is True
                and result.get("target_sha256") == request.target_sha256
                and type(result.get("pid")) is int and result["pid"] > 0
                and type(result.get("window_count")) is int and result["window_count"] > 0
                and type(result.get("window_ids_sha256")) is str
                and re.fullmatch(r"[0-9a-f]{64}", result["window_ids_sha256"]) is not None)

    def recover_action(self, action_id: str) -> bool | str | None:
        found = self.store.get_state(f"desktop_launch:{action_id}")
        if not found:
            return None
        status = found[0].get("status")
        return "verified" if status == "verified" else None

    def review_action(self, action_id: str, *, outcome: str) -> None:
        if outcome not in {"applied", "not-applied"}:
            raise ValueError("outcome must be applied or not-applied")
        found = self.store.get_state(f"desktop_launch:{action_id}")
        if not found or found[0].get("status") != "uncertain":
            return
        status = "reviewed_applied" if outcome == "applied" else "reviewed_not_applied"
        self.store.update_state(f"desktop_launch:{action_id}", {**found[0], "status": status},
            event_type="desktop.launch_reviewed",
            event_payload={"action_id": action_id, "outcome": outcome,
                           "automatic_retry": False}, expected_version=found[1],
            event_id=f"desktop-launch:{action_id}:reviewed:{outcome}")
