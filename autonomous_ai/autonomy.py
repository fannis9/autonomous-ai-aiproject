"""Unified lifecycle supervision for sensor, scheduler and optional workers."""

from __future__ import annotations

import math
import queue
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable
from uuid import UUID, uuid4

from .scheduler import request_scheduler_control, scheduler_status
from .model_health import model_health_status
from .store import (IdempotencyConflict, SQLiteStore, StateSnapshotConflict,
                    StateVersionConflict)
from .supervisor import request_supervisor_control, supervisor_status


Worker = Callable[[threading.Event], dict[str, Any]]


class AutonomyLeaseHeld(RuntimeError):
    pass


def _request_child_control(store: SQLiteStore, command: str) -> None:
    """Retry an optimistic child-control write that raced another controller."""
    for attempt in range(5):
        try:
            request_supervisor_control(store, command)
            break
        except StateVersionConflict:
            if attempt == 4:
                raise
            time.sleep(0.005 * (attempt + 1))
    for attempt in range(5):
        try:
            request_scheduler_control(store, command)
            break
        except StateVersionConflict:
            if attempt == 4:
                raise
            time.sleep(0.005 * (attempt + 1))


class PersistentAutonomyService:
    """Supervise required and optional workers without merging their policies."""

    LEASE_KEY = "autonomy:lease"
    CONTROL_KEY = "autonomy:control"
    RUN_KEY = "autonomy:run"

    def __init__(self, store: SQLiteStore, supervisor_worker: Worker,
                 scheduler_worker: Worker, *, model_guardian_worker: Worker | None = None,
                 reminder_worker: Worker | None = None,
                 heartbeat_seconds: float = 10.0,
                 lease_seconds: float = 60.0, poll_interval: float = 0.25):
        if (not math.isfinite(heartbeat_seconds) or heartbeat_seconds <= 0
                or not math.isfinite(lease_seconds) or lease_seconds <= heartbeat_seconds
                or not math.isfinite(poll_interval) or poll_interval <= 0):
            raise ValueError("autonomy lifecycle timing bounds are invalid")
        self.store = store
        self.supervisor_worker = supervisor_worker
        self.scheduler_worker = scheduler_worker
        self.model_guardian_worker = model_guardian_worker
        self.reminder_worker = reminder_worker
        self.heartbeat_seconds = heartbeat_seconds
        self.lease_seconds = lease_seconds
        self.poll_interval = poll_interval
        self._owner = str(uuid4())
        self._run_id = str(uuid4())

    @property
    def run_id(self) -> str:
        return self._run_id

    def _control(self) -> str:
        found = self.store.get_state(self.CONTROL_KEY)
        command = (found[0] if found else {}).get("command", "run")
        return command if command in {"run", "pause", "stop"} else "stop"

    def _acquire_lease(self) -> None:
        found = self.store.get_state(self.LEASE_KEY)
        current, version = found if found else ({}, 0)
        now = datetime.now(timezone.utc)
        if (current.get("owner") and current.get("owner") != self._owner
                and float(current.get("expires_at", 0)) > now.timestamp()):
            raise AutonomyLeaseHeld("another autonomy lifecycle is active")
        try:
            self.store.update_state(self.LEASE_KEY,
                {"owner": self._owner, "run_id": self._run_id,
                 "heartbeat_at": now.isoformat(),
                 "expires_at": now.timestamp() + self.lease_seconds},
                event_type="autonomy.lease_acquired",
                event_payload={"owner": self._owner, "run_id": self._run_id},
                expected_version=version)
        except StateVersionConflict as exc:
            raise AutonomyLeaseHeld("another autonomy lifecycle acquired the lease") from exc

    def _renew_lease(self) -> None:
        found = self.store.get_state(self.LEASE_KEY)
        if not found or found[0].get("owner") != self._owner:
            raise AutonomyLeaseHeld("autonomy lifecycle lease ownership was lost")
        now = datetime.now(timezone.utc)
        try:
            self.store.update_state(self.LEASE_KEY,
                {**found[0], "heartbeat_at": now.isoformat(),
                 "expires_at": now.timestamp() + self.lease_seconds},
                event_type="autonomy.heartbeat",
                event_payload={"owner": self._owner, "run_id": self._run_id},
                expected_version=found[1])
        except StateVersionConflict as exc:
            raise AutonomyLeaseHeld("autonomy lifecycle lease ownership was lost") from exc

    def _release_lease(self) -> None:
        found = self.store.get_state(self.LEASE_KEY)
        if not found or found[0].get("owner") != self._owner:
            return
        self.store.update_state(self.LEASE_KEY,
            {**found[0], "owner": None, "expires_at": 0,
             "released_at": datetime.now(timezone.utc).isoformat()},
            event_type="autonomy.lease_released",
            event_payload={"owner": self._owner, "run_id": self._run_id},
            expected_version=found[1])

    def _set_run_state(self, status: str, *, reason: str | None = None,
                       workers: dict[str, Any] | None = None) -> None:
        found = self.store.get_state(self.RUN_KEY)
        current, version = found if found else ({}, 0)
        value = {**current, "run_id": self._run_id, "owner": self._owner,
                 "status": status, "reason": reason,
                 "updated_at": datetime.now(timezone.utc).isoformat()}
        if workers is not None:
            value["workers"] = workers
        self.store.update_state(self.RUN_KEY, value,
            event_type=f"autonomy.run_{status}",
            event_payload={"run_id": self._run_id, "status": status,
                           "reason": reason, "workers": workers},
            expected_version=version)

    def _initialize_run_state(self, initial_control: str,
                              workers: dict[str, Any]) -> None:
        """Atomically publish the initial run snapshot and a missing run control.

        An existing pause/stop request is part of the durable controller state;
        startup must not overwrite it. If the control row is absent, initialize
        it to run in the same transaction as the initial run snapshot.
        """
        control_found = self.store.get_state(self.CONTROL_KEY)
        run_found = self.store.get_state(self.RUN_KEY)
        control, control_version = control_found if control_found else (None, 0)
        run, run_version = run_found if run_found else (None, 0)
        now = datetime.now(timezone.utc).isoformat()
        run_value = {**(run or {}), "run_id": self._run_id, "owner": self._owner,
                     "status": "paused" if initial_control == "pause" else "running",
                     "reason": "requested" if initial_control == "pause" else None,
                     "workers": workers, "updated_at": now}
        expected_states = {
            self.RUN_KEY: (run, run_version),
            self.CONTROL_KEY: (control, control_version),
        }
        state_updates = {self.RUN_KEY: run_value}
        if control is None:
            control_value = {"command": "run", "requested_at": now,
                             "source": "autonomy_start"}
            state_updates[self.CONTROL_KEY] = control_value
        event_id = f"autonomy-start:{self._run_id}"
        payload = {"run_id": self._run_id, "control_initialized": control is None,
                   "initial_control": initial_control, "status": run_value["status"]}
        try:
            self.store.update_states_with_idempotent_event(
                event_id=event_id,
                event_type="autonomy.run_starting",
                event_payload=payload,
                idempotency_payload=payload,
                correlation_id=self._run_id,
                expected_states=expected_states,
                state_updates=state_updates,
                receipt_state_key=self.RUN_KEY,
                fresh_lease=(self.LEASE_KEY, self._run_id),
            )
        except BaseException:
            # The transaction is all-or-nothing. Drop only the lease this run
            # acquired so a failed initialization cannot strand ownership.
            try:
                self._release_lease()
            except StateVersionConflict:
                pass
            raise

    def run(self, *, stop_event: threading.Event | None = None) -> dict[str, Any]:
        self._acquire_lease()
        initial_control = self._control()
        external_stop = stop_event or threading.Event()
        worker_stop = threading.Event()
        results: queue.Queue[tuple[str, str, Any]] = queue.Queue()

        def invoke(name: str, worker: Worker) -> None:
            try:
                results.put((name, "returned", worker(worker_stop)))
            except BaseException as exc:  # recorded as a type only; worker details stay in its own log
                results.put((name, "faulted", type(exc).__name__))

        threads = {
            "supervisor": threading.Thread(target=invoke,
                args=("supervisor", self.supervisor_worker),
                name="autonomous-ai-supervisor", daemon=True),
            "scheduler": threading.Thread(target=invoke,
                args=("scheduler", self.scheduler_worker),
                name="autonomous-ai-scheduler", daemon=True),
        }
        if self.model_guardian_worker is not None:
            threads["model_guardian"] = threading.Thread(target=invoke,
                args=("model_guardian", self.model_guardian_worker),
                name="autonomous-ai-model-guardian", daemon=True)
        if self.reminder_worker is not None:
            threads["reminders"] = threading.Thread(target=invoke,
                args=("reminders", self.reminder_worker),
                name="autonomous-ai-reminders", daemon=True)
        worker_states: dict[str, Any] = {name: "starting" for name in threads}
        self._initialize_run_state(initial_control, worker_states)
        last_heartbeat = time.monotonic()
        status = "paused" if initial_control == "pause" else "running"
        reason = "requested" if initial_control == "pause" else None
        last_control = initial_control
        try:
            _request_child_control(self.store, initial_control)
            for name, thread in threads.items():
                thread.start()
                worker_states[name] = "running"
            self._set_run_state(status, reason=reason, workers=worker_states)
            while not external_stop.is_set():
                control = self._control()
                if control != last_control:
                    _request_child_control(self.store, control)
                    last_control = control
                if control == "stop":
                    status, reason = "stopped", "requested"
                    break
                if control == "pause":
                    if status != "paused":
                        status, reason = "paused", "requested"
                        self._set_run_state("paused", reason=reason, workers=worker_states)
                elif status == "paused":
                    status, reason = "running", "resumed"
                    self._set_run_state("running", reason=reason, workers=worker_states)
                try:
                    name, outcome, detail = results.get(timeout=self.poll_interval)
                except queue.Empty:
                    name = outcome = detail = None
                if name:
                    worker_states[name] = {"outcome": outcome, "detail": detail}
                    if self._control() == "run":
                        status, reason = "faulted", f"{name}_{outcome}"
                        self._set_run_state("faulted", reason=reason, workers=worker_states)
                        worker_stop.set()
                        _request_child_control(self.store, "stop")
                        break
                if time.monotonic() - last_heartbeat >= self.heartbeat_seconds:
                    self._renew_lease()
                    self._set_run_state(status if status == "paused" else "running",
                                        reason=reason, workers=worker_states)
                    last_heartbeat = time.monotonic()
            if external_stop.is_set():
                status, reason = "stopped", "external_stop"
        except KeyboardInterrupt:
            status, reason = "paused", "keyboard_interrupt"
            request_autonomy_control(self.store, "pause", source="keyboard_interrupt")
            raise
        except BaseException as exc:
            status, reason = "faulted", f"startup_or_runtime_{type(exc).__name__}"
            worker_stop.set()
            try:
                _request_child_control(self.store, "stop")
            except BaseException:
                pass
            raise
        finally:
            worker_stop.set()
            if status != "paused":
                try:
                    _request_child_control(self.store, "stop")
                except BaseException:
                    if status != "faulted":
                        status, reason = "faulted", "child_stop_request_failed"
            for thread in threads.values():
                if thread.ident is not None:
                    thread.join(timeout=max(5.0, self.poll_interval * 4))
            while True:
                try:
                    name, outcome, detail = results.get_nowait()
                except queue.Empty:
                    break
                worker_states[name] = {"outcome": outcome, "detail": detail}
            for name, thread in threads.items():
                if thread.is_alive():
                    worker_states[name] = {"outcome": "join_timeout"}
                    status, reason = "faulted", f"{name}_join_timeout"
            self._set_run_state(status, reason=reason, workers=worker_states)
            try:
                self._release_lease()
            except StateVersionConflict:
                pass
        return {"run_id": self._run_id, "status": status,
                "reason": reason, "workers": worker_states}


def request_autonomy_control(store: SQLiteStore, command: str, *,
                             source: str = "cli") -> dict[str, Any]:
    if command not in {"run", "pause", "stop"}:
        raise ValueError("command must be run, pause, or stop")
    # Child controls are written first so a controller crash cannot advertise a
    # state that the workers have not yet received.
    _request_child_control(store, command)
    value = {"command": command, "requested_at": datetime.now(timezone.utc).isoformat(),
             "source": source}
    for attempt in range(5):
        found = store.get_state(PersistentAutonomyService.CONTROL_KEY)
        _current, version = found if found else ({}, 0)
        try:
            store.update_state(PersistentAutonomyService.CONTROL_KEY, value,
                event_type=f"autonomy.{command}_requested", event_payload=value,
                expected_version=version)
            break
        except StateVersionConflict:
            if attempt == 4:
                raise
            time.sleep(0.005 * (attempt + 1))
    return value


class AutonomyControlRequestError(RuntimeError):
    """Base class for rejected checked lifecycle-control requests."""


class AutonomyControlInvalidRequest(AutonomyControlRequestError):
    pass


class AutonomyControlPreconditionFailed(AutonomyControlRequestError):
    pass


class AutonomyControlInvalidTransition(AutonomyControlRequestError):
    pass


class AutonomyControlIdempotencyConflict(AutonomyControlRequestError):
    pass


_DASHBOARD_CONTROL_RECEIPT_PREFIX = "autonomy:dashboard-control-receipt:"


def request_autonomy_control_checked(store: SQLiteStore, action: str, *, request_id: str,
                                     expected_run_id: str,
                                     expected_status: str) -> dict[str, Any]:
    """Apply a dashboard lifecycle intent with durable preconditions/replay.

    Accepted requests change only the lifecycle control state; the lifecycle
    worker owns propagation and completion. A deterministic event/receipt key
    makes retries safe after process restarts.
    """
    if action not in {"pause", "resume", "stop"}:
        raise AutonomyControlInvalidRequest("action must be pause, resume, or stop")
    try:
        parsed_request = UUID(request_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise AutonomyControlInvalidRequest("request_id must be a lowercase canonical UUID") from exc
    if str(parsed_request) != request_id:
        raise AutonomyControlInvalidRequest("request_id must be a lowercase canonical UUID")
    if not isinstance(expected_run_id, str) or not expected_run_id:
        raise AutonomyControlInvalidRequest("expected_run_id is required")
    if not isinstance(expected_status, str) or expected_status not in {
            "running", "paused", "stopped", "faulted"}:
        raise AutonomyControlInvalidRequest("expected_status is invalid")

    run_key = PersistentAutonomyService.RUN_KEY
    lease_key = PersistentAutonomyService.LEASE_KEY
    control_key = PersistentAutonomyService.CONTROL_KEY
    receipt_key = f"{_DASHBOARD_CONTROL_RECEIPT_PREFIX}{request_id}"

    def snapshot(key: str) -> tuple[Any | None, int]:
        found = store.get_state(key)
        return found if found else (None, 0)

    run, run_version = snapshot(run_key)
    lease, lease_version = snapshot(lease_key)
    control, control_version = snapshot(control_key)

    request_payload = {
        "request_id": request_id,
        "action": action,
        "expected_run_id": expected_run_id,
        "expected_status": expected_status,
    }
    # Replay is resolved before state preconditions: a retry describes the
    # original accepted request, even if the lifecycle has since advanced.
    try:
        replay = store.get_idempotent_event_receipt(
            event_id=request_id, idempotency_payload=request_payload,
            correlation_id=request_id, receipt_state_key=receipt_key)
    except IdempotencyConflict as exc:
        raise AutonomyControlIdempotencyConflict("request_id was used with a different payload") from exc
    if replay is not None:
        event, durable_receipt = replay
        if (not isinstance(durable_receipt, dict)
                or durable_receipt.get("event_id") != event.event_id
                or durable_receipt.get("request_id") != request_id
                or event.correlation_id != request_id):
            raise AutonomyControlIdempotencyConflict("durable request receipt is inconsistent")
        return {
            "request_id": request_id,
            "action": durable_receipt["action"],
            "status": "replayed",
            "target_id": durable_receipt["target_id"],
            "state": durable_receipt["state"],
            "event_id": event.event_id,
            "receipt_id": durable_receipt.get("receipt_id", event.event_id),
            "receipt": durable_receipt,
        }

    existing_receipt, receipt_version = snapshot(receipt_key)
    if existing_receipt is not None or receipt_version != 0:
        raise AutonomyControlIdempotencyConflict("request_id receipt exists without its durable event")
    if not run:
        raise AutonomyControlPreconditionFailed("lifecycle run does not exist")
    if run.get("run_id") != expected_run_id or run.get("status") != expected_status:
        raise AutonomyControlPreconditionFailed("lifecycle run precondition is stale")

    actual_status = run.get("status")
    if actual_status not in {"running", "paused", "stopped", "faulted"}:
        raise AutonomyControlPreconditionFailed("lifecycle run state is unavailable")
    desired_control = {"pause": "pause", "resume": "run", "stop": "stop"}[action]
    if (action in {"pause", "resume"} and control
            and control.get("command") == "stop"
            and control.get("run_id") == expected_run_id):
        raise AutonomyControlInvalidTransition("a pending stop request cannot be superseded")
    same_control = bool(control and control.get("command") == desired_control
                        and control.get("run_id") == expected_run_id)
    opposing_pending = bool(control and control.get("command") in {"pause", "run", "stop"}
                            and control.get("run_id") == expected_run_id
                            and control.get("command") != desired_control)
    desired_status = {"pause": "paused", "resume": "running", "stop": "stopped"}[action]
    is_no_op = (same_control or (actual_status == desired_status and not opposing_pending))

    if action == "pause" and not is_no_op and actual_status != "running" \
            and not (actual_status == "paused" and opposing_pending):
        raise AutonomyControlInvalidTransition("pause is valid only while the lifecycle is running")
    if action == "resume" and not is_no_op and actual_status != "paused" \
            and not (actual_status == "running" and opposing_pending):
        raise AutonomyControlInvalidTransition("resume is valid only while the lifecycle is paused")
    if action == "stop" and not is_no_op and actual_status not in {"running", "paused"} \
            and not (actual_status == "stopped" and opposing_pending):
        raise AutonomyControlInvalidTransition("stop is valid only while the lifecycle is active")

    now = datetime.now(timezone.utc)
    lease_is_active = bool(lease and lease.get("owner")
                           and lease.get("run_id") == expected_run_id
                           and float(lease.get("expires_at", 0)) > now.timestamp())
    if not (action == "stop" and actual_status == "stopped") and not lease_is_active:
        raise AutonomyControlPreconditionFailed("active lifecycle lease is required")

    receipt = {
        "request_id": request_id,
        "action": f"autonomy_{action}",
        "status": "no_op" if is_no_op else "accepted",
        "target_id": expected_run_id,
        "state": ("stop_requested" if action == "stop" else desired_status)
                 if is_no_op and actual_status == desired_status
                 else f"{desired_control}_requested",
        "event_id": request_id,
        "receipt_id": request_id,
        "source": "dashboard",
    }
    audit = {
        "request_id": request_id,
        "action": f"autonomy_{action}",
        "command": desired_control,
        "target_run_id": expected_run_id,
        "expected_status": expected_status,
        "result": receipt["status"],
        "source": "dashboard",
        "state": receipt["state"],
    }
    event_type = "autonomy.dashboard_control_noop" if is_no_op else f"autonomy.{desired_control}_requested"
    event_payload = audit
    expected_states = {
        run_key: (run, run_version),
        lease_key: (lease, lease_version),
        control_key: (control, control_version),
        receipt_key: (None, 0),
    }
    updates: dict[str, Any] = {receipt_key: receipt}
    if not is_no_op:
        updates[control_key] = {
            "command": desired_control,
            "requested_at": now.isoformat(),
            "source": "dashboard",
            "request_id": request_id,
            "run_id": expected_run_id,
        }
    try:
        event, created, durable_receipt = store.update_states_with_idempotent_event(
            event_id=request_id, event_type=event_type, event_payload=event_payload,
            idempotency_payload=request_payload, correlation_id=request_id,
            expected_states=expected_states, state_updates=updates,
            receipt_state_key=receipt_key,
            fresh_lease=(lease_key, expected_run_id)
            if not (action == "stop" and actual_status == "stopped") else None)
    except IdempotencyConflict as exc:
        raise AutonomyControlIdempotencyConflict("request_id was used with a different payload") from exc
    except (StateVersionConflict, StateSnapshotConflict) as exc:
        raise AutonomyControlPreconditionFailed("lifecycle state changed while committing the request") from exc

    if not isinstance(durable_receipt, dict) or durable_receipt.get("event_id") != event.event_id:
        raise AutonomyControlIdempotencyConflict("durable request receipt is inconsistent")
    if created:
        return {**durable_receipt, "status": durable_receipt["status"], "receipt": durable_receipt}
    return {
        "request_id": request_id,
        "action": durable_receipt["action"],
        "status": "replayed",
        "target_id": durable_receipt["target_id"],
        "state": durable_receipt["state"],
        "event_id": event.event_id,
        "receipt_id": event.event_id,
        "receipt": durable_receipt,
    }


def autonomy_status(store: SQLiteStore) -> dict[str, Any]:
    def value(key: str) -> Any:
        found = store.get_state(key)
        return found[0] if found else None
    return {"run": value(PersistentAutonomyService.RUN_KEY),
            "control": value(PersistentAutonomyService.CONTROL_KEY),
            "lease": value(PersistentAutonomyService.LEASE_KEY),
            "model_health": model_health_status(store),
            "supervisor": supervisor_status(store),
            "scheduler": scheduler_status(store)}
