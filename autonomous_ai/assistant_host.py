"""Single-process composition for the autonomy lifecycle and local Dashboard."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol


class DashboardHandle(Protocol):
    def start(self) -> None: ...
    def wait(self, timeout: float) -> bool: ...
    def shutdown(self) -> None: ...
    def drain(self, timeout: float) -> bool: ...
    def abort_handlers(self) -> None: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class AssistantHostResult:
    status: str
    reason: str | None
    autonomy_result: Any = None


class AssistantApplication:
    """Order Dashboard admission around an injected authoritative runtime."""

    def __init__(self, *, autonomy_runner: Callable[[threading.Event], Any],
                 readiness_probe: Callable[[], bool],
                 dashboard_factory: Callable[[], DashboardHandle],
                 clipboard_bridge: Any | None = None,
                 readiness_timeout: float = 15.0, join_timeout: float = 10.0,
                 poll_interval: float = 0.025, handler_drain_timeout: float = 6.0,
                 handler_abort_grace: float = 0.25):
        if (readiness_timeout <= 0 or join_timeout <= 0 or poll_interval <= 0
                or handler_drain_timeout <= 0 or handler_abort_grace < 0):
            raise ValueError("assistant host timing bounds must be positive")
        self.autonomy_runner = autonomy_runner
        self.readiness_probe = readiness_probe
        self.dashboard_factory = dashboard_factory
        self.clipboard_bridge = clipboard_bridge
        self.readiness_timeout = readiness_timeout
        self.join_timeout = join_timeout
        self.poll_interval = poll_interval
        self.handler_drain_timeout = handler_drain_timeout
        self.handler_abort_grace = handler_abort_grace

    def _revoke_clipboard(self) -> None:
        bridge = self.clipboard_bridge
        if bridge is not None:
            try:
                bridge.revoke()
            except BaseException:
                pass

    @staticmethod
    def _safe_result(value: Any) -> AssistantHostResult:
        if isinstance(value, dict) and value.get("status") == "stopped":
            return AssistantHostResult("stopped", "autonomy_stopped", value)
        if isinstance(value, dict) and value.get("status") == "paused":
            return AssistantHostResult("paused", "autonomy_paused", value)
        return AssistantHostResult("faulted", "autonomy_unexpected_exit", value)

    def run(self, *, stop_event: threading.Event | None = None) -> AssistantHostResult:
        external_stop = stop_event or threading.Event()
        autonomy_stop = threading.Event()
        finished = threading.Event()
        outcome: dict[str, Any] = {}

        def run_autonomy() -> None:
            try:
                outcome["value"] = self.autonomy_runner(autonomy_stop)
            except BaseException as exc:
                outcome["error"] = type(exc).__name__
            finally:
                finished.set()

        autonomy_thread = threading.Thread(target=run_autonomy,
            name="autonomous-ai-integrated-lifecycle", daemon=True)
        autonomy_thread.start()
        deadline = time.monotonic() + self.readiness_timeout
        ready = False
        try:
            while time.monotonic() < deadline and not external_stop.is_set():
                if finished.is_set():
                    break
                try:
                    if self.readiness_probe():
                        ready = True
                        break
                except BaseException:
                    break
                external_stop.wait(min(self.poll_interval, max(0.0, deadline - time.monotonic())))
        except KeyboardInterrupt:
            self._revoke_clipboard()
            autonomy_stop.set()
            autonomy_thread.join(self.join_timeout)
            if autonomy_thread.is_alive():
                return AssistantHostResult("faulted", "autonomy_join_timeout")
            return AssistantHostResult("paused", "keyboard_interrupt")

        if not ready:
            self._revoke_clipboard()
            autonomy_stop.set()
            autonomy_thread.join(self.join_timeout)
            if autonomy_thread.is_alive():
                return AssistantHostResult("faulted", "autonomy_join_timeout")
            if external_stop.is_set():
                return self._safe_result(outcome.get("value")) if "value" in outcome else AssistantHostResult(
                    "faulted", "autonomy_start_failed")
            if "error" in outcome:
                return AssistantHostResult("faulted", "autonomy_start_failed")
            return AssistantHostResult("faulted", "autonomy_not_ready")

        if external_stop.is_set() or finished.is_set():
            self._revoke_clipboard()
            autonomy_stop.set()
            autonomy_thread.join(self.join_timeout)
            if autonomy_thread.is_alive():
                return AssistantHostResult("faulted", "autonomy_join_timeout")
            return AssistantHostResult("faulted", "autonomy_exited_before_dashboard")

        dashboard: DashboardHandle | None = None
        try:
            dashboard = self.dashboard_factory()
            if self.clipboard_bridge is not None:
                install = getattr(dashboard, "set_clipboard_capability", None)
                if callable(install):
                    install(self.clipboard_bridge.capability())
            dashboard.start()
        except BaseException:
            cleanup_reason = None
            if dashboard is not None:
                cleanup_reason = self._close_dashboard(dashboard)
            else:
                self._revoke_clipboard()
            autonomy_stop.set()
            autonomy_thread.join(self.join_timeout)
            if autonomy_thread.is_alive():
                return AssistantHostResult("faulted", "autonomy_join_timeout")
            return AssistantHostResult("faulted", cleanup_reason or "dashboard_start_failed")

        reason = "external_stop"
        status = "stopped"
        try:
            while not external_stop.wait(self.poll_interval):
                if finished.is_set():
                    result = outcome.get("value")
                    if "value" not in outcome or (isinstance(result, dict)
                            and result.get("status") == "faulted"):
                        reason = "autonomy_runtime_failed"
                    else:
                        reason = "autonomy_exited"
                    status = "faulted"
                    break
                if dashboard.wait(0):
                    status, reason = "faulted", "dashboard_exited"
                    break
        except KeyboardInterrupt:
            reason = "keyboard_interrupt"
        finally:
            close_reason = self._close_dashboard(dashboard)
            if close_reason is not None:
                status, reason = "faulted", close_reason
            autonomy_stop.set()
            autonomy_thread.join(self.join_timeout)
            if autonomy_thread.is_alive():
                status, reason = "faulted", "autonomy_join_timeout"

        autonomy_result = outcome.get("value")
        if "error" in outcome and status != "faulted":
            status, reason = "faulted", "autonomy_runtime_failed"
        elif status == "stopped" and isinstance(autonomy_result, dict):
            if autonomy_result.get("status") not in {"stopped", "paused"}:
                status, reason = "faulted", "autonomy_cleanup_failed"
            elif autonomy_result.get("status") == "faulted":
                status, reason = "faulted", "autonomy_cleanup_failed"
        return AssistantHostResult(status, reason, autonomy_result)

    def _close_dashboard(self, dashboard: DashboardHandle) -> str | None:
        self._revoke_clipboard()
        shutdown_failed = False
        try:
            dashboard.shutdown()
        except BaseException:
            shutdown_failed = True
        drained = False
        try:
            drained = dashboard.drain(self.handler_drain_timeout)
        except BaseException:
            shutdown_failed = True
        try:
            if not drained:
                try:
                    dashboard.abort_handlers()
                except BaseException:
                    shutdown_failed = True
                # Closing client sockets usually releases a blocked handler. Keep
                # this second wait bounded; a handler stuck in application code
                # is reported as a drain fault, never orderly shutdown.
                try:
                    dashboard.drain(self.handler_abort_grace)
                except BaseException:
                    shutdown_failed = True
        finally:
            try:
                dashboard.close()
            except BaseException:
                shutdown_failed = True
        if not drained:
            return "dashboard_drain_timeout"
        if shutdown_failed:
            return "dashboard_shutdown_failed"
        return None
