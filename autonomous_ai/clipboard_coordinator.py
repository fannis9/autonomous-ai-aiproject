"""Scheduler-owned volatile confirmation and one-shot clipboard coordinator.

This module accepts only an injected adapter. Store methods are actor-affine: the
integrated scheduler actor must call proposal, confirmation, status, recovery and
stop methods on the thread that owns its SQLiteStore connection.
"""

from __future__ import annotations

import threading
import time
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Protocol
from uuid import UUID, uuid4

from .clipboard import ClipboardOperationError, ClipboardResult, _ERROR_CODES, _prepare_text
from .goals import GoalKind, GoalManager, GoalStatus
from .store import IdempotencyConflict, SQLiteStore, StateSnapshotConflict, StateVersionConflict


OPERATION = "clipboard_set_text"
ACTION_GOAL_TITLE = "Confirmed clipboard action"
ACTION_GOAL_PREFIX = "clipboard-action-"
ACTION_GOAL_PATTERN = re.compile(
    r"clipboard-action-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z",
    re.ASCII)
TTL_SECONDS = 60.0
ENCODING_LABEL = "CF_UNICODETEXT/UTF-16LE/CRLF"
OVERWRITE_WARNING = (
    "This replaces the current clipboard value globally. Other local applications may observe the new text. "
    "The previous value will not be saved or restored."
)
_STATUSES = frozenset({"pending_confirmation", "prepared", "verified", "uncertain",
                       "unexecutable", "denied", "expired"})
_ERRORS = frozenset({
    "clipboard_invalid_request", "clipboard_busy", "clipboard_unavailable",
    "clipboard_confirmation_required", "clipboard_non_sensitive_attestation_required",
    "clipboard_binding_stale", "clipboard_budget_exhausted", "clipboard_expired",
    "clipboard_denied", "clipboard_cancelled_before_write", "clipboard_timeout_before_write",
    "clipboard_write_failed", "clipboard_readback_failed", "clipboard_readback_mismatch",
    "clipboard_protocol_invalid", "clipboard_timeout", "clipboard_cancelled",
    "clipboard_unknown", "clipboard_host_stopping", "clipboard_unavailable_standalone",
})
_AUTONOMY_RUN = "autonomy:run"
_AUTONOMY_LEASE = "autonomy:lease"
_AUTONOMY_CONTROL = "autonomy:control"
_SCHEDULER_RUN = "scheduler:run"
_SCHEDULER_LEASE = "scheduler:lease"
_SCHEDULER_CONTROL = "scheduler:control"


class ClipboardCoordinatorError(ValueError):
    """Closed-code coordinator error. Its message and repr never contain input."""

    def __init__(self, code: str):
        self.code = code if code in _ERRORS else "clipboard_unknown"
        super().__init__(self.code)

    def __repr__(self) -> str:
        return f"ClipboardCoordinatorError({self.code!r})"


@dataclass(frozen=True, slots=True)
class ClipboardProposalIn:
    request_id: str
    operation: str
    goal_id: str
    text: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ClipboardGoalIn:
    request_id: str
    goal_id: str


@dataclass(frozen=True, slots=True)
class ClipboardGoalStatus:
    request_id: str
    goal_id: str
    status: str
    version: int
    max_tool_calls: int


@dataclass(frozen=True, slots=True)
class ClipboardPreview:
    request_id: str
    action_id: str
    goal_id: str
    operation: str
    text: str = field(repr=False)
    content_sha256: str = ""
    content_chars: int = 0
    content_utf8_bytes: int = 0
    encoding: str = ENCODING_LABEL
    warning: str = OVERWRITE_WARNING
    non_sensitive_attestation_required: bool = True
    expires_at: str = ""


@dataclass(frozen=True, slots=True)
class ClipboardConfirmIn:
    request_id: str
    action_id: str
    goal_id: str
    operation: str
    content_sha256: str
    content_chars: int
    content_utf8_bytes: int
    confirmed: bool
    non_sensitive_attested: bool


@dataclass(frozen=True, slots=True)
class ClipboardStatus:
    request_id: str
    action_id: str
    goal_id: str
    operation: str
    status: str
    error_code: str | None
    content_sha256: str
    content_chars: int
    content_utf8_bytes: int
    attempt_count: int
    created_at: str
    expires_at: str
    confirmed_at: str | None = None
    prepared_at: str | None = None
    completed_at: str | None = None
    encoding: str = ENCODING_LABEL
    verification: str | None = None


class ClipboardAdapter(Protocol):
    def set_text(self, text: str, *, action_id: str, confirmed: bool,
                 non_sensitive_attested: bool,
                 cancel_check: Callable[[], bool] | None = None) -> ClipboardResult: ...


class _HostGeneration:
    """Private host revocation authority; capabilities capture one generation."""
    def __init__(self, generation: int = 0):
        self.gate = threading.RLock()
        self.generation = generation
        self.accepting = True

    def revoke(self) -> int:
        with self.gate:
            self.accepting = False
            self.generation += 1
            return self.generation


@dataclass(frozen=True, slots=True)
class _Binding:
    snapshots: dict[str, tuple[Any | None, int]]
    lifecycle_run_id: str
    lifecycle_owner: str
    scheduler_run_id: str
    scheduler_owner_id: str
    scheduler_parent_run_id: str
    goal_id: str
    goal_version: int
    goal_status: str
    goal_max_tool_calls: int
    goal_tool_calls_used: int
    epoch: int

    def identity_tuple(self) -> tuple[Any, ...]:
        return (self.lifecycle_run_id, self.lifecycle_owner, self.scheduler_run_id,
                self.scheduler_owner_id, self.scheduler_parent_run_id, self.goal_id,
                self.goal_version, self.goal_status, self.goal_max_tool_calls,
                self.goal_tool_calls_used, self.epoch)


@dataclass(slots=True)
class _Pending:
    request_id: str
    action_id: str
    goal_id: str
    logical_text: str = field(repr=False)
    content_sha256: str = ""
    content_chars: int = 0
    content_utf8_bytes: int = 0
    created_at: str = ""
    expires_at: str = ""
    expires_monotonic: float = 0.0
    binding: _Binding | None = field(default=None, repr=False)
    claimed: bool = False


class ClipboardCoordinator:
    """Volatile request owner; all persistence transitions are fixed metadata."""

    def __init__(self, store: SQLiteStore, *, lifecycle_run_id: str,
                 scheduler_identity: Callable[[], dict[str, str | None]],
                 adapter: ClipboardAdapter,
                 host_epoch: int = 0,
                 current_host_epoch: Callable[[], int] | None = None,
                 monotonic: Callable[[], float] = time.monotonic,
                 utcnow: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self._canonical_uuid(lifecycle_run_id)
        if (isinstance(host_epoch, bool) or type(host_epoch) is not int or host_epoch < 0
                or not callable(scheduler_identity) or not callable(getattr(adapter, "set_text", None))
                or not callable(monotonic) or not callable(utcnow)):
            raise ClipboardCoordinatorError("clipboard_invalid_request")
        self.store = store
        self._actor_thread = threading.get_ident()
        self.lifecycle_run_id = lifecycle_run_id
        self.scheduler_identity = scheduler_identity
        self.adapter = adapter
        self.host_epoch = host_epoch
        self._generation = _HostGeneration(host_epoch)
        self.current_host_epoch = current_host_epoch or (lambda: host_epoch)
        self.monotonic = monotonic
        self.utcnow = utcnow
        self._state_lock = threading.RLock()
        # Host-generation revocation and the final prepare commit share this gate.
        self._mailbox = threading.Lock()
        self._pending: _Pending | None = None
        self._inflight_action: str | None = None
        self._cancel_event: threading.Event | None = None
        self._stopping = False
        self._recover_after_restart()

    def _assert_actor(self) -> None:
        if threading.get_ident() != self._actor_thread:
            raise ClipboardCoordinatorError("clipboard_host_stopping")

    def _check_generation(self, expected: int) -> None:
        with self._generation.gate:
            if (not self._generation.accepting or expected != self._generation.generation
                    or not self._epoch_is_current(expected)):
                raise ClipboardCoordinatorError("clipboard_host_stopping")

    def capability(self) -> Any:
        """Return an immutable server-side facade; never serialize or persist it."""
        from types import MappingProxyType
        with self._generation.gate:
            generation = self._generation.generation
            if not self._generation.accepting:
                raise ClipboardCoordinatorError("clipboard_host_stopping")
        def invoke(method: str, *args: Any, **kwargs: Any) -> Any:
            self._check_generation(generation)  # HTTP/caller entry
            self._assert_actor()               # actor dequeue/thread affinity
            self._check_generation(generation)
            return getattr(self, method)(*args, **kwargs)
        return MappingProxyType({"propose": lambda value: invoke("propose", value),
            "confirm": lambda value: invoke("confirm", value),
            "status": lambda **kwargs: invoke("status", **kwargs)})

    @staticmethod
    def _canonical_uuid(value: Any) -> str:
        if type(value) is not str:
            raise ClipboardCoordinatorError("clipboard_invalid_request")
        try:
            if str(UUID(value)) != value:
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise ClipboardCoordinatorError("clipboard_invalid_request") from None
        return value

    @staticmethod
    def _request_key(request_id: str) -> str:
        return f"clipboard:request:{request_id}"

    @staticmethod
    def _action_key(action_id: str) -> str:
        return f"clipboard:action:{action_id}"

    @staticmethod
    def _snapshot(store: SQLiteStore, key: str) -> tuple[Any | None, int]:
        found = store.get_state(key)
        return found if found else (None, 0)

    def _timestamp(self) -> str:
        value = self.utcnow()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ClipboardCoordinatorError("clipboard_unavailable")
        return value.astimezone(timezone.utc).isoformat()

    def _epoch_is_current(self, epoch: int) -> bool:
        with self._state_lock:
            if self._stopping or epoch != self.host_epoch:
                return False
        try:
            current = self.current_host_epoch()
            return type(current) is int and current == epoch
        except BaseException:
            return False

    def _capture_binding(self, goal_id: str, *, allowed_goal_lease_owner: str | None = None,
                         allowed_statuses: frozenset[GoalStatus] = frozenset({GoalStatus.IN_PROGRESS})) -> _Binding:
        keys = (_AUTONOMY_RUN, _AUTONOMY_LEASE, _AUTONOMY_CONTROL,
                _SCHEDULER_RUN, _SCHEDULER_LEASE, _SCHEDULER_CONTROL,
                GoalManager._key(goal_id), f"runtime:{goal_id}",
                f"runtime-lease:{goal_id}")
        snapshots = {key: self._snapshot(self.store, key) for key in keys}
        values = {key: pair[0] if pair[0] is not None else {} for key, pair in snapshots.items()}
        autonomy_run = values[_AUTONOMY_RUN]
        autonomy_lease = values[_AUTONOMY_LEASE]
        autonomy_control = values[_AUTONOMY_CONTROL]
        scheduler_run = values[_SCHEDULER_RUN]
        scheduler_lease = values[_SCHEDULER_LEASE]
        scheduler_control = values[_SCHEDULER_CONTROL]
        goal_data = values[GoalManager._key(goal_id)]
        goal_lease = values[f"runtime-lease:{goal_id}"]
        try:
            identity = self.scheduler_identity()
            if type(identity) is not dict or set(identity) != {"run_id", "owner_id", "parent_run_id"}:
                raise ValueError
            run_id, scheduler_owner, parent = (identity["run_id"], identity["owner_id"],
                                               identity["parent_run_id"])
            if not all(type(item) is str and item for item in (run_id, scheduler_owner, parent)):
                raise ValueError
            now = self.utcnow().astimezone(timezone.utc).timestamp()
            lifecycle_owner = autonomy_lease.get("owner")
            goal = GoalManager(self.store).get(goal_id)
            max_calls = goal.max_tool_calls
            used_calls = goal.tool_calls_used
            if (autonomy_run.get("run_id") != self.lifecycle_run_id
                    or autonomy_run.get("status") != "running"
                    or not lifecycle_owner
                    or autonomy_run.get("owner") != lifecycle_owner
                    or autonomy_lease.get("run_id") != self.lifecycle_run_id
                    or float(autonomy_lease.get("expires_at", 0)) <= now
                    or autonomy_control.get("command", "run") != "run"
                    or scheduler_run.get("run_id") != run_id
                    or scheduler_run.get("status") not in {"dispatching", "running", "idle", "resting"}
                    or scheduler_lease.get("run_id") != run_id
                    or scheduler_lease.get("owner_id") != scheduler_owner
                    or scheduler_lease.get("parent_run_id") != self.lifecycle_run_id
                    or parent != self.lifecycle_run_id
                    or float(scheduler_lease.get("expires_at", 0)) <= now
                    or scheduler_control.get("command", "run") != "run"
                    or goal.goal_id != goal_id
                    or goal.kind is not GoalKind.USER_TASK
                    or goal.status not in allowed_statuses
                    or type(max_calls) is not int or type(used_calls) is not int
                    or max_calls < 1 or used_calls < 0):
                raise ValueError
            if (goal_lease.get("owner") and goal_lease.get("owner") != allowed_goal_lease_owner and
                    float(goal_lease.get("expires_at", 0)) > now):
                raise ClipboardCoordinatorError("clipboard_busy")
            if not self._epoch_is_current(self.host_epoch):
                raise ClipboardCoordinatorError("clipboard_host_stopping")
            return _Binding(snapshots, self.lifecycle_run_id, lifecycle_owner,
                run_id, scheduler_owner, parent, goal_id, goal.version,
                goal.status.value, max_calls, used_calls, self.host_epoch)
        except ClipboardCoordinatorError:
            raise
        except BaseException:
            raise ClipboardCoordinatorError("clipboard_binding_stale") from None

    @staticmethod
    def _action_goal_key(goal_id: str) -> str:
        return f"clipboard:goal:{goal_id}"

    @staticmethod
    def _preview_lease_owner(action_id: str) -> str:
        return f"clipboard-preview:{action_id}"

    def prepare_goal(self, request: ClipboardGoalIn) -> ClipboardGoalStatus:
        """Create one paused, action-specific goal on the scheduler actor."""
        self._assert_actor()
        if type(request) is not ClipboardGoalIn:
            raise ClipboardCoordinatorError("clipboard_invalid_request")
        request_id = self._canonical_uuid(request.request_id)
        if (type(request.goal_id) is not str
                or not ACTION_GOAL_PATTERN.fullmatch(request.goal_id)):
            raise ClipboardCoordinatorError("clipboard_invalid_request")
        goals = GoalManager(self.store)
        marker_key = self._action_goal_key(request.goal_id)
        marker = self.store.get_state(marker_key)
        if marker is not None:
            value = marker[0]
            if (type(value) is not dict or value.get("request_id") != request_id
                    or value.get("goal_id") != request.goal_id
                    or value.get("action_goal") is not True):
                raise ClipboardCoordinatorError("clipboard_binding_stale")
            goal = goals.get(request.goal_id)
            return ClipboardGoalStatus(request_id, goal.goal_id, goal.status.value,
                                       goal.version, goal.max_tool_calls)
        try:
            goal = goals.create(request.goal_id, ACTION_GOAL_TITLE,
                kind=GoalKind.USER_TASK, priority=100, max_cycles=1, max_tool_calls=1)
            if goal.status is GoalStatus.PENDING:
                goal = goals.transition(request.goal_id, GoalStatus.PAUSED,
                    command_id=f"clipboard-goal-pause:{request_id}")
            if (goal.status is not GoalStatus.PAUSED or goal.title != ACTION_GOAL_TITLE
                    or goal.kind is not GoalKind.USER_TASK or goal.max_cycles != 1
                    or goal.max_tool_calls != 1 or goal.cycles_used != 0
                    or goal.tool_calls_used != 0):
                raise ClipboardCoordinatorError("clipboard_binding_stale")
            marker_value = {"schema_version": 1, "request_id": request_id,
                "goal_id": request.goal_id, "action_goal": True,
                "created_at": self._timestamp()}
            self.store.update_state(marker_key, marker_value,
                event_type="clipboard.goal_prepared",
                event_payload={"request_id": request_id, "goal_id": request.goal_id},
                expected_version=0, event_id=f"clipboard-goal:{request_id}")
            return ClipboardGoalStatus(request_id, goal.goal_id, goal.status.value,
                                       goal.version, goal.max_tool_calls)
        except ClipboardCoordinatorError:
            raise
        except BaseException:
            raise ClipboardCoordinatorError("clipboard_binding_stale") from None

    def _capture_action_goal_binding(self, goal_id: str, *,
                                     allowed_goal_lease_owner: str | None = None,
                                     allowed_statuses: frozenset[GoalStatus]) -> _Binding:
        binding = self._capture_binding(goal_id,
            allowed_goal_lease_owner=allowed_goal_lease_owner,
            allowed_statuses=allowed_statuses)
        marker_key = self._action_goal_key(goal_id)
        marker = self._snapshot(self.store, marker_key)
        value = marker[0]
        if (type(value) is not dict or value.get("goal_id") != goal_id
                or value.get("action_goal") is not True):
            raise ClipboardCoordinatorError("clipboard_binding_stale")
        binding.snapshots[marker_key] = marker
        return binding

    @staticmethod
    def _identity_matches(left: _Binding, right: _Binding) -> bool:
        return left.identity_tuple() == right.identity_tuple()

    def propose(self, request: ClipboardProposalIn) -> ClipboardPreview:
        self._assert_actor()
        if type(request) is not ClipboardProposalIn:
            raise ClipboardCoordinatorError("clipboard_invalid_request")
        request_id = self._canonical_uuid(request.request_id)
        if (type(request.operation) is not str or request.operation != OPERATION
                or type(request.goal_id) is not str or not 1 <= len(request.goal_id) <= 256
                or any(ord(char) < 32 or ord(char) == 127 for char in request.goal_id)
                or type(request.text) is not str or len(request.text) > 4_000):
            raise ClipboardCoordinatorError("clipboard_invalid_request")
        try:
            prepared = _prepare_text(request.text)
        except (ValueError, TypeError, UnicodeError):
            raise ClipboardCoordinatorError("clipboard_invalid_request") from None
        if not self._mailbox.acquire(blocking=False):
            raise ClipboardCoordinatorError("clipboard_busy")
        try:
            with self._state_lock:
                if self._stopping or self._inflight_action is not None:
                    raise ClipboardCoordinatorError("clipboard_host_stopping" if self._stopping
                                                    else "clipboard_busy")
                previous = self._pending
            if previous is not None:
                if previous.expires_monotonic > self.monotonic():
                    raise ClipboardCoordinatorError("clipboard_busy")
                self._finish_unprepared(previous, "expired", "clipboard_expired")
                with self._state_lock:
                    if self._pending is previous:
                        self._pending = None
            try:
                binding = self._capture_action_goal_binding(request.goal_id,
                    allowed_statuses=frozenset({GoalStatus.PAUSED, GoalStatus.IN_PROGRESS}))
            except ClipboardCoordinatorError:
                # Preserve the reviewed advanced/operator path for an already
                # in-progress user task; only dedicated goals may start paused.
                binding = self._capture_binding(request.goal_id)
            request_key = self._request_key(request_id)
            if self.store.get_state(request_key) is not None:
                raise ClipboardCoordinatorError("clipboard_busy")
            action_id = str(uuid4())
            now = self.utcnow().astimezone(timezone.utc)
            expires_at = (now + timedelta(seconds=TTL_SECONDS)).isoformat()
            pending = _Pending(request_id, action_id, request.goal_id,
                prepared.logical_text, prepared.content_sha256, prepared.content_chars,
                prepared.content_utf8_bytes, now.isoformat(), expires_at,
                self.monotonic() + TTL_SECONDS, binding)
            metadata = self._metadata(pending, status="pending_confirmation", error_code=None,
                                      attempt_count=0)
            request_key = self._request_key(request_id)
            action_key = self._action_key(action_id)
            expected = dict(binding.snapshots)
            expected[request_key] = (None, 0)
            expected[action_key] = (None, 0)
            updates = {request_key: metadata, action_key: metadata}
            try:
                _event, created, _receipt = self.store.update_states_with_idempotent_event(
                    event_id=f"clipboard-proposal:{request_id}", event_type="clipboard.proposed",
                    event_payload=metadata, idempotency_payload={"request_id": request_id,
                        "action_id": action_id, "content_sha256": pending.content_sha256},
                    correlation_id=request_id, expected_states=expected, state_updates=updates,
                    receipt_state_key=request_key,
                    fresh_leases=((_AUTONOMY_LEASE, binding.lifecycle_run_id, "owner", binding.lifecycle_owner),
                                  (_SCHEDULER_LEASE, binding.scheduler_run_id, "owner_id", binding.scheduler_owner_id)))
            except BaseException:
                raise ClipboardCoordinatorError("clipboard_binding_stale") from None
            if not created:
                raise ClipboardCoordinatorError("clipboard_busy")
            binding.snapshots[request_key] = self._snapshot(self.store, request_key)
            binding.snapshots[action_key] = self._snapshot(self.store, action_key)
            if binding.goal_status == GoalStatus.PAUSED.value:
                goal_key = GoalManager._key(request.goal_id)
                lease_key = f"runtime-lease:{request.goal_id}"
                marker_key = self._action_goal_key(request.goal_id)
                goal_raw, _goal_version = binding.snapshots[goal_key]
                lease_raw, _lease_version = binding.snapshots[lease_key]
                marker_raw, _marker_version = binding.snapshots[marker_key]
                preview_owner = self._preview_lease_owner(action_id)
                activated_at = self._timestamp()
                activated_goal = {**goal_raw, "status": GoalStatus.IN_PROGRESS.value,
                                  "wake_at": None}
                preview_lease = {"goal_id": request.goal_id, "owner": preview_owner,
                    "acquired_at": activated_at,
                    "expires_at": self.utcnow().timestamp() + TTL_SECONDS}
                try:
                    self.store.update_states_with_idempotent_event(
                        event_id=f"clipboard-goal-activate:{action_id}",
                        event_type="goal.in_progress",
                        event_payload={"goal_id": request.goal_id,
                            "source": "clipboard_preview", "action_id": action_id},
                        idempotency_payload={"goal_id": request.goal_id,
                            "action_id": action_id, "request_id": request_id},
                        correlation_id=action_id,
                        expected_states={goal_key: binding.snapshots[goal_key],
                            lease_key: binding.snapshots[lease_key],
                            marker_key: binding.snapshots[marker_key]},
                        state_updates={goal_key: activated_goal, lease_key: preview_lease,
                            marker_key: marker_raw}, receipt_state_key=marker_key,
                        fresh_leases=((_AUTONOMY_LEASE, binding.lifecycle_run_id,
                                      "owner", binding.lifecycle_owner),
                                      (_SCHEDULER_LEASE, binding.scheduler_run_id,
                                      "owner_id", binding.scheduler_owner_id)))
                    binding = self._capture_action_goal_binding(request.goal_id,
                        allowed_goal_lease_owner=preview_owner,
                        allowed_statuses=frozenset({GoalStatus.IN_PROGRESS}))
                    binding.snapshots[request_key] = self._snapshot(self.store, request_key)
                    binding.snapshots[action_key] = self._snapshot(self.store, action_key)
                    pending.binding = binding
                except BaseException:
                    self._finish_unprepared(pending, "unexecutable", "clipboard_binding_stale")
                    raise ClipboardCoordinatorError("clipboard_binding_stale") from None
            with self._state_lock:
                if self._stopping or self.host_epoch != binding.epoch:
                    self._finish_unprepared(pending, "unexecutable", "clipboard_host_stopping")
                    raise ClipboardCoordinatorError("clipboard_host_stopping")
                self._pending = pending
            return ClipboardPreview(request_id, action_id, request.goal_id, OPERATION,
                pending.logical_text, pending.content_sha256, pending.content_chars,
                pending.content_utf8_bytes, expires_at=pending.expires_at)
        finally:
            self._mailbox.release()

    @staticmethod
    def _metadata(pending: _Pending, *, status: str, error_code: str | None,
                  attempt_count: int, confirmed_at: str | None = None,
                  prepared_at: str | None = None, completed_at: str | None = None,
                  verification: str | None = None,
                  goal_tool_calls_used: int | None = None) -> dict[str, Any]:
        return {"schema_version": 1, "request_id": pending.request_id,
            "action_id": pending.action_id, "goal_id": pending.goal_id,
            "operation": OPERATION, "status": status, "error_code": error_code,
            "content_sha256": pending.content_sha256,
            "content_chars": pending.content_chars,
            "content_utf8_bytes": pending.content_utf8_bytes,
            "attempt_count": attempt_count, "created_at": pending.created_at,
            "expires_at": pending.expires_at, "confirmed_at": confirmed_at,
            "prepared_at": prepared_at, "completed_at": completed_at,
            "goal_version": pending.binding.goal_version if pending.binding else None,
            "goal_max_tool_calls": pending.binding.goal_max_tool_calls if pending.binding else None,
            "goal_tool_calls_used_before": pending.binding.goal_tool_calls_used if pending.binding else None,
            "goal_tool_calls_used": goal_tool_calls_used,
            "autonomy_run_id": pending.binding.lifecycle_run_id if pending.binding else None,
            "autonomy_lease_owner": pending.binding.lifecycle_owner if pending.binding else None,
            "scheduler_run_id": pending.binding.scheduler_run_id if pending.binding else None,
            "scheduler_owner_id": pending.binding.scheduler_owner_id if pending.binding else None,
            "scheduler_parent_run_id": pending.binding.scheduler_parent_run_id if pending.binding else None,
            "encoding": ENCODING_LABEL, "verification": verification}

    @staticmethod
    def _status(metadata: dict[str, Any]) -> ClipboardStatus:
        values = {name: metadata.get(name) for name in ClipboardStatus.__dataclass_fields__}
        if values.get("status") not in _STATUSES:
            raise ClipboardCoordinatorError("clipboard_unavailable")
        if values.get("error_code") not in _ERRORS and values.get("error_code") is not None:
            values["error_code"] = "clipboard_unknown"
        return ClipboardStatus(**values)

    def _read_status(self, *, request_id: str | None = None,
                     action_id: str | None = None) -> ClipboardStatus | None:
        if request_id is not None:
            found = self.store.get_state(self._request_key(request_id))
        elif action_id is not None:
            found = self.store.get_state(self._action_key(action_id))
        else:
            raise ClipboardCoordinatorError("clipboard_invalid_request")
        if found is None:
            return None
        current = found[0]
        if type(current) is not dict:
            raise ClipboardCoordinatorError("clipboard_unavailable")
        other_key = (self._action_key(current.get("action_id", "")) if request_id is not None
                     else self._request_key(current.get("request_id", "")))
        other = self.store.get_state(other_key)
        if other is None or other[0] != current:
            raise ClipboardCoordinatorError("clipboard_unavailable")
        if (current.get("status") in {"prepared", "verified", "uncertain", "unexecutable"}
                and (current.get("status") == "prepared" or current.get("attempt_count") == 1)):
            permanent = self.store.get_state(f"clipboard:prepared-receipt:{current.get('action_id')}")
            if permanent is None or not self._valid_prepared_receipt(permanent[0], current):
                raise ClipboardCoordinatorError("clipboard_unavailable")
        return self._status(current)

    def status(self, *, request_id: str | None = None,
               action_id: str | None = None) -> ClipboardStatus | None:
        self._assert_actor()
        if request_id is not None:
            request_id = self._canonical_uuid(request_id)
        if action_id is not None:
            action_id = self._canonical_uuid(action_id)
        if request_id is None and action_id is None:
            raise ClipboardCoordinatorError("clipboard_invalid_request")
        if request_id is not None and action_id is not None:
            result = self._read_status(request_id=request_id)
            if result is None or result.action_id != action_id:
                return None
        else:
            result = self._read_status(request_id=request_id, action_id=action_id)
        if result is not None and result.status == "prepared":
            with self._state_lock:
                active = self._inflight_action == result.action_id
            if not active:
                self._finish_durable(result.request_id, result.action_id,
                    "uncertain", "clipboard_unknown", verification=None)
                result = self._read_status(request_id=result.request_id)
        return result

    def confirm(self, confirmation: ClipboardConfirmIn) -> ClipboardStatus:
        self._assert_actor()
        self._validate_confirmation_dto(confirmation)
        with self._state_lock:
            if self._stopping:
                raise ClipboardCoordinatorError("clipboard_host_stopping")
            if self._inflight_action is not None:
                raise ClipboardCoordinatorError("clipboard_busy")
        if not self._mailbox.acquire(blocking=False):
            raise ClipboardCoordinatorError("clipboard_busy")
        pending: _Pending | None = None
        prepared_created = False
        cancel_event = threading.Event()
        try:
            with self._state_lock:
                pending = self._pending
                if pending is None:
                    status = self._read_status(request_id=confirmation.request_id)
                    if status is not None and status.action_id == confirmation.action_id:
                        if status.status == "prepared":
                            self._finish_durable(status.request_id, status.action_id,
                                "uncertain", "clipboard_unknown", verification=None)
                            status = self._read_status(request_id=status.request_id)
                        if status is not None and status.status in _STATUSES - {"pending_confirmation"}:
                            return status
                    raise ClipboardCoordinatorError("clipboard_binding_stale")
                if (pending.request_id != confirmation.request_id
                        or pending.action_id != confirmation.action_id
                        or pending.goal_id != confirmation.goal_id
                        or confirmation.operation != OPERATION
                        or pending.content_sha256 != confirmation.content_sha256
                        or pending.content_chars != confirmation.content_chars
                        or pending.content_utf8_bytes != confirmation.content_utf8_bytes):
                    self._pending = None
                    self._finish_unprepared(pending, "unexecutable", "clipboard_binding_stale")
                    return self._read_status(request_id=pending.request_id)
                if confirmation.confirmed is not True:
                    raise ClipboardCoordinatorError("clipboard_confirmation_required")
                if confirmation.non_sensitive_attested is not True:
                    raise ClipboardCoordinatorError("clipboard_non_sensitive_attestation_required")
                if pending.claimed:
                    raise ClipboardCoordinatorError("clipboard_busy")
                if self.monotonic() >= pending.expires_monotonic:
                    self._pending = None
                    self._finish_unprepared(pending, "expired", "clipboard_expired")
                    return self._read_status(request_id=pending.request_id)
                try:
                    preview_owner = self._preview_lease_owner(pending.action_id)
                    try:
                        current = self._capture_action_goal_binding(pending.goal_id,
                            allowed_goal_lease_owner=preview_owner,
                            allowed_statuses=frozenset({GoalStatus.IN_PROGRESS}))
                    except ClipboardCoordinatorError:
                        current = self._capture_binding(pending.goal_id)
                except ClipboardCoordinatorError as error:
                    code = error.code if error.code in {"clipboard_host_stopping", "clipboard_busy"} else "clipboard_binding_stale"
                    self._pending = None
                    self._finish_unprepared(pending, "unexecutable", code)
                    return self._read_status(request_id=pending.request_id)
                if current.goal_tool_calls_used >= current.goal_max_tool_calls:
                    self._pending = None
                    self._finish_unprepared(pending, "unexecutable", "clipboard_budget_exhausted")
                    return self._read_status(request_id=pending.request_id)
                if not self._identity_matches(pending.binding, current):
                    self._pending = None
                    self._finish_unprepared(pending, "unexecutable", "clipboard_binding_stale")
                    return self._read_status(request_id=pending.request_id)
                pending.claimed = True
                self._pending = None
                confirmed_at = self._timestamp()
                prepared_at = confirmed_at
                receipt = self._metadata(pending, status="prepared", error_code=None,
                    attempt_count=1, confirmed_at=confirmed_at, prepared_at=prepared_at,
                    goal_tool_calls_used=current.goal_tool_calls_used + 1)
                goal_key = GoalManager._key(pending.goal_id)
                goal_raw, goal_version = current.snapshots[goal_key]
                if goal_raw is None or goal_version != current.goal_version:
                    self._finish_unprepared(pending, "unexecutable", "clipboard_binding_stale")
                    return self._read_status(request_id=pending.request_id)
                goal_update = {**goal_raw, "tool_calls_used": current.goal_tool_calls_used + 1}
                runtime_key = f"runtime:{pending.goal_id}"
                runtime_raw, runtime_version = current.snapshots[runtime_key]
                runtime_value = runtime_raw or {"goal_id": pending.goal_id, "revision": 0}
                runtime_update = {**runtime_value, "goal_id": pending.goal_id,
                    "last_action": {"action_id": pending.action_id,
                        "tool": OPERATION, "content_sha256": pending.content_sha256,
                        "status": "prepared"}, "revision": runtime_version + 1}
                request_key = self._request_key(pending.request_id)
                action_key = self._action_key(pending.action_id)
                prepared_key = f"clipboard:prepared-receipt:{pending.action_id}"
                goal_lease_key = f"runtime-lease:{pending.goal_id}"
                goal_lease_snap = current.snapshots[goal_lease_key]
                # _capture_binding rejected any live owner. The exact snapshot CAS
                # prevents a runtime from acquiring or renewing it before commit.
                action_lease = {"goal_id": pending.goal_id,
                    "owner": f"clipboard:{pending.action_id}",
                    "acquired_at": confirmed_at,
                    "expires_at": self.utcnow().timestamp() + 30.0}
                prepared_receipt = {"schema_version": 1,
                    "action_id": pending.action_id, "request_id": pending.request_id,
                    "goal_id": pending.goal_id, "event_id": f"clipboard-prepared:{pending.action_id}",
                    "operation": OPERATION, "content_sha256": pending.content_sha256,
                    "content_chars": pending.content_chars,
                    "content_utf8_bytes": pending.content_utf8_bytes,
                    "prepared_at": prepared_at,
                    "autonomy_run_id": pending.binding.lifecycle_run_id,
                    "autonomy_lease_owner": pending.binding.lifecycle_owner,
                    "scheduler_run_id": pending.binding.scheduler_run_id,
                    "scheduler_owner_id": pending.binding.scheduler_owner_id,
                    "scheduler_parent_run_id": pending.binding.scheduler_parent_run_id,
                    "goal_tool_calls_used_before": current.goal_tool_calls_used,
                    "goal_tool_calls_used": current.goal_tool_calls_used + 1}
                expected = dict(current.snapshots)
                expected[request_key] = pending.binding.snapshots[request_key]
                expected[action_key] = pending.binding.snapshots[action_key]
                expected[prepared_key] = (None, 0)
                updates = {request_key: receipt, action_key: receipt,
                           goal_key: goal_update, runtime_key: runtime_update,
                           prepared_key: prepared_receipt, goal_lease_key: action_lease}
                try:
                    with self._generation.gate:
                        if (not self._generation.accepting
                                or self._generation.generation != pending.binding.epoch
                                or not self._epoch_is_current(pending.binding.epoch)):
                            raise ClipboardCoordinatorError("clipboard_host_stopping")
                        _event, prepared_created, _stored_receipt = self.store.update_states_with_idempotent_event(
                        event_id=f"clipboard-prepared:{pending.action_id}",
                        event_type="clipboard.prepared", event_payload=receipt,
                        idempotency_payload={"action_id": pending.action_id,
                            "request_id": pending.request_id, "phase": "prepared",
                            "content_sha256": pending.content_sha256,
                            "content_chars": pending.content_chars,
                            "content_utf8_bytes": pending.content_utf8_bytes},
                        correlation_id=pending.action_id, expected_states=expected,
                        state_updates=updates, receipt_state_key=prepared_key,
                        fresh_leases=((_AUTONOMY_LEASE, current.lifecycle_run_id, "owner", current.lifecycle_owner),
                                      (_SCHEDULER_LEASE, current.scheduler_run_id, "owner_id", current.scheduler_owner_id)))
                except BaseException:
                    durable = self._read_status(request_id=pending.request_id)
                    if durable is not None and durable.status == "prepared":
                        self._finish_durable(pending.request_id, pending.action_id,
                            "uncertain", "clipboard_unknown", verification=None)
                        return self._read_status(request_id=pending.request_id)
                    self._finish_unprepared(pending, "unexecutable", "clipboard_binding_stale")
                    return self._read_status(request_id=pending.request_id)
                if not prepared_created:
                    durable = self._read_status(request_id=pending.request_id)
                    if durable is not None and durable.status == "prepared":
                        self._finish_durable(pending.request_id, pending.action_id,
                            "uncertain", "clipboard_unknown", verification=None)
                        return self._read_status(request_id=pending.request_id)
                    return durable or self._ephemeral_status(receipt, "unexecutable", "clipboard_unknown")
                with self._state_lock:
                    self._inflight_action = pending.action_id
                    self._cancel_event = cancel_event
                prepared_created = True
        finally:
            self._mailbox.release()

        assert pending is not None and prepared_created
        gate_error = self._adapter_gate_error(pending)
        if gate_error is not None:
            status_name, code = "unexecutable", gate_error
            final = self._finish_durable(pending.request_id, pending.action_id,
                status_name, code, verification=None)
            self._clear_inflight(pending.action_id)
            return final or self._ephemeral_status(receipt, status_name, code)

        try:
            result = self.adapter.set_text(pending.logical_text, action_id=pending.action_id,
                confirmed=True, non_sensitive_attested=True,
                cancel_check=lambda: cancel_event.is_set() or not self._epoch_is_current(pending.binding.epoch))
            if (type(result) is not ClipboardResult or result.action_id != pending.action_id
                    or result.status != "verified" or result.verified is not True
                    or result.content_sha256 != pending.content_sha256
                    or result.content_chars != pending.content_chars
                    or result.content_utf8_bytes != pending.content_utf8_bytes
                    or type(result.attempt_count) is not int or result.attempt_count != 1
                    or result.phase != "complete"):
                final_status, error_code, verification = "uncertain", "clipboard_protocol_invalid", None
            else:
                final_status, error_code, verification = "verified", None, "exact_readback"
        except ClipboardOperationError as error:
            final_status, error_code = self._map_adapter_error(error, pending)
            verification = None
        except BaseException:
            final_status, error_code, verification = "uncertain", "clipboard_unknown", None
        final = self._finish_durable(pending.request_id, pending.action_id,
            final_status, error_code, verification=verification)
        self._clear_inflight(pending.action_id)
        if final is not None:
            return final
        # A failed terminal receipt write leaves durable prepared. The action is
        # never invoked again; expose the conservative metadata-only outcome.
        return self._ephemeral_status(self.store.get_state(self._request_key(pending.request_id))[0],
                                     "uncertain", "clipboard_unknown")

    @staticmethod
    def _validate_confirmation_dto(value: Any) -> None:
        if type(value) is not ClipboardConfirmIn:
            raise ClipboardCoordinatorError("clipboard_invalid_request")
        ClipboardCoordinator._canonical_uuid(value.request_id)
        ClipboardCoordinator._canonical_uuid(value.action_id)
        if (type(value.goal_id) is not str or not 1 <= len(value.goal_id) <= 256
                or value.operation != OPERATION
                or type(value.content_sha256) is not str
                or len(value.content_sha256) != 64
                or any(char not in "0123456789abcdef" for char in value.content_sha256)
                or type(value.content_chars) is not int or not 1 <= value.content_chars <= 2_000
                or type(value.content_utf8_bytes) is not int or not 1 <= value.content_utf8_bytes <= 8_000
                or type(value.confirmed) is not bool or type(value.non_sensitive_attested) is not bool):
            raise ClipboardCoordinatorError("clipboard_invalid_request")

    def _adapter_gate_error(self, pending: _Pending) -> str | None:
        with self._state_lock:
            cancel_event = self._cancel_event
            stopping = self._stopping
        if stopping or cancel_event is None or not self._epoch_is_current(pending.binding.epoch):
            return "clipboard_host_stopping"
        try:
            current = self._capture_binding(pending.goal_id,
                allowed_goal_lease_owner=f"clipboard:{pending.action_id}")
        except ClipboardCoordinatorError:
            return "clipboard_binding_stale"
        if not self._same_runtime_identity(pending.binding, current):
            return "clipboard_binding_stale"
        goal_key = GoalManager._key(pending.goal_id)
        goal_raw, goal_version = current.snapshots[goal_key]
        if (goal_raw is None or goal_version != pending.binding.goal_version + 1
                or goal_raw.get("tool_calls_used") != pending.binding.goal_tool_calls_used + 1):
            return "clipboard_binding_stale"
        runtime = self.store.get_state(f"runtime:{pending.goal_id}")
        last_action = (runtime[0].get("last_action") or {}) if runtime else {}
        if last_action.get("action_id") != pending.action_id or last_action.get("status") != "prepared":
            return "clipboard_binding_stale"
        lease = current.snapshots[f"runtime-lease:{pending.goal_id}"][0] or {}
        if (lease.get("owner") != f"clipboard:{pending.action_id}"
                or float(lease.get("expires_at", 0)) <= self.utcnow().timestamp()):
            return "clipboard_binding_stale"
        return None

    def _clear_inflight(self, action_id: str) -> None:
        with self._state_lock:
            if self._inflight_action == action_id:
                self._inflight_action = None
                self._cancel_event = None

    @staticmethod
    def _same_runtime_identity(left: _Binding, right: _Binding) -> bool:
        return (left.lifecycle_run_id == right.lifecycle_run_id
            and left.lifecycle_owner == right.lifecycle_owner
            and left.scheduler_run_id == right.scheduler_run_id
            and left.scheduler_owner_id == right.scheduler_owner_id
            and left.scheduler_parent_run_id == right.scheduler_parent_run_id
            and left.goal_id == right.goal_id
            and left.goal_status == right.goal_status
            and left.goal_max_tool_calls == right.goal_max_tool_calls
            and left.epoch == right.epoch)

    @staticmethod
    def _map_adapter_error(error: ClipboardOperationError, pending: _Pending | None = None) -> tuple[str, str]:
        """Total, metadata-validated mapping for the core error/phase contract."""
        fallback = ("uncertain", "clipboard_unknown")
        if type(error) is not ClipboardOperationError:
            return fallback
        started = error.execution_started
        if type(started) is not bool:
            return fallback
        if (error.status != ("uncertain" if started else "unexecutable")
                or type(error.attempt_count) is not int
                or error.attempt_count != (1 if started else 0)
                or error.phase not in {"validation", "owner_window", "allocate", "open_write", "pre_write",
                    "empty", "set", "close_write", "open_readback", "readback", "close_readback",
                    "complete", "cancelled", "timeout"}
                or error.error_code not in _ERROR_CODES):
            return fallback
        if pending is not None and (error.action_id != pending.action_id
                or error.content_sha256 != pending.content_sha256
                or error.content_chars != pending.content_chars
                or error.content_utf8_bytes != pending.content_utf8_bytes):
            return fallback
        code, phase = error.error_code, error.phase
        pre = {
            "clipboard_invalid_request": {"validation"},
            "clipboard_confirmation_required": {"validation"},
            "clipboard_non_sensitive_attestation_required": {"validation"},
            "clipboard_cancelled_before_write": {"pre_write", "cancelled", "owner_window", "allocate", "open_write"},
            "clipboard_timeout_before_write": {"pre_write", "timeout", "owner_window", "allocate", "open_write"},
            "clipboard_busy": {"validation", "open_write"},
            "platform_unsupported": {"validation"},
            "clipboard_unavailable": {"owner_window", "allocate"},
            "clipboard_unknown": {"validation", "owner_window", "allocate", "open_write", "pre_write", "cancelled", "timeout"},
        }
        post = {
            "clipboard_unavailable": {"empty", "close_write", "open_readback", "readback", "close_readback", "complete"},
            "clipboard_empty_failed": {"empty"}, "clipboard_set_failed": {"set"},
            "clipboard_close_failed": {"close_write", "readback"},
            "clipboard_readback_busy": {"open_readback"},
            "clipboard_readback_unavailable": {"open_readback", "readback"},
            "clipboard_readback_mismatch": {"readback"}, "clipboard_owner_changed": {"readback"},
            "clipboard_sequence_changed": {"readback"}, "clipboard_protocol_invalid": {"readback"},
            "clipboard_timeout": {"empty", "set", "close_write", "open_readback", "readback", "close_readback", "complete", "timeout", "cancelled"},
            "clipboard_cancelled": {"empty", "set", "close_write", "open_readback", "readback", "close_readback", "complete", "timeout", "cancelled"},
            "clipboard_unknown": {"empty", "set", "close_write", "open_readback", "readback", "close_readback", "complete"},
        }
        if not started:
            outward = {"platform_unsupported": "clipboard_unavailable"}
            return (("unexecutable", outward.get(code, code)) if phase in pre.get(code, set()) else fallback)
        if phase not in post.get(code, set()):
            return fallback
        if code in {"clipboard_empty_failed", "clipboard_set_failed"} or (code == "clipboard_close_failed" and phase == "close_write"):
            return "uncertain", "clipboard_write_failed"
        if code == "clipboard_close_failed" or code in {"clipboard_readback_busy", "clipboard_readback_unavailable"}:
            return "uncertain", "clipboard_readback_failed"
        if code in {"clipboard_readback_mismatch", "clipboard_owner_changed", "clipboard_sequence_changed"}:
            return "uncertain", "clipboard_readback_mismatch"
        return "uncertain", code

    def _finish_unprepared(self, pending: _Pending, status: str, error_code: str) -> ClipboardStatus:
        return self._finish_durable(pending.request_id, pending.action_id, status,
                                    error_code, verification=None) or self._ephemeral_status(
                                        self.store.get_state(self._request_key(pending.request_id))[0],
                                        status, error_code)

    def _finish_durable(self, request_id: str, action_id: str, status: str,
                        error_code: str | None, *, verification: str | None) -> ClipboardStatus | None:
        if status not in _STATUSES or error_code is not None and error_code not in _ERRORS:
            raise ClipboardCoordinatorError("clipboard_invalid_request")
        request_key, action_key = self._request_key(request_id), self._action_key(action_id)
        request_snap = self.store.get_state(request_key)
        action_snap = self.store.get_state(action_key)
        if request_snap is None or action_snap is None:
            return None
        current = request_snap[0]
        if current.get("action_id") != action_id:
            return None
        if action_snap[0] != current:
            return None
        if current.get("status") in {"verified", "uncertain", "unexecutable", "denied", "expired"}:
            return self._status(current)
        prepared = current.get("status") == "prepared"
        completed_at = self._timestamp()
        next_value = {**current, "status": status, "error_code": error_code,
                      "completed_at": completed_at, "verification": verification,
                      "attempt_count": 1 if prepared else current.get("attempt_count", 0)}
        expected = {request_key: request_snap, action_key: action_snap}
        updates = {request_key: next_value, action_key: next_value}
        runtime_key = f"runtime:{current['goal_id']}"
        if prepared:
            runtime_snap = self.store.get_state(runtime_key)
            if runtime_snap is not None:
                runtime_value = runtime_snap[0]
                last_action = runtime_value.get("last_action") or {}
                if last_action.get("action_id") == action_id:
                    updates[runtime_key] = {**runtime_value, "last_action": {
                        **last_action, "status": status, "error_code": error_code},
                        "revision": int(runtime_value.get("revision", 0)) + 1}
                    expected[runtime_key] = runtime_snap
            lease_key = f"runtime-lease:{current['goal_id']}"
            lease_snap = self.store.get_state(lease_key)
            if lease_snap is not None and lease_snap[0].get("owner") == f"clipboard:{action_id}":
                expected[lease_key] = lease_snap
                updates[lease_key] = {**lease_snap[0], "owner": None, "expires_at": 0,
                    "released_at": completed_at}
        marker = self.store.get_state(self._action_goal_key(current["goal_id"]))
        if (marker is not None and type(marker[0]) is dict
                and marker[0].get("action_goal") is True
                and marker[0].get("goal_id") == current["goal_id"]):
            goal_key = GoalManager._key(current["goal_id"])
            goal_snap = self.store.get_state(goal_key)
            if goal_snap is not None and goal_snap[0].get("status") == GoalStatus.IN_PROGRESS.value:
                target_status = ({"verified": GoalStatus.COMPLETED,
                                  "uncertain": GoalStatus.AWAITING_CONFIRMATION,
                                  "expired": GoalStatus.CANCELLED,
                                  "denied": GoalStatus.CANCELLED}
                                 .get(status, GoalStatus.FAILED))
                expected[goal_key] = goal_snap
                updates[goal_key] = {**goal_snap[0], "status": target_status.value}
            lease_key = f"runtime-lease:{current['goal_id']}"
            lease_snap = self.store.get_state(lease_key)
            owners = {self._preview_lease_owner(action_id), f"clipboard:{action_id}"}
            if lease_snap is not None and lease_snap[0].get("owner") in owners:
                expected[lease_key] = lease_snap
                updates[lease_key] = {**lease_snap[0], "owner": None, "expires_at": 0,
                    "released_at": completed_at}
        event_id = f"clipboard-terminal:{action_id}:{status}"
        try:
            self.store.update_states_with_idempotent_event(event_id=event_id,
                event_type=f"clipboard.{status}", event_payload=next_value,
                idempotency_payload={"request_id": request_id, "action_id": action_id,
                    "status": status, "error_code": error_code,
                    "content_sha256": current["content_sha256"]},
                correlation_id=action_id, expected_states=expected,
                state_updates=updates, receipt_state_key=request_key)
        except BaseException:
            return None
        return self._status(next_value)

    @staticmethod
    def _ephemeral_status(metadata: dict[str, Any], status: str,
                          error_code: str | None) -> ClipboardStatus:
        safe = {**metadata, "status": status, "error_code": error_code,
                "completed_at": None, "verification": None}
        return ClipboardCoordinator._status(safe)

    def _recover_after_restart(self) -> None:
        for request_key, metadata, _version in self.store.list_states(prefix="clipboard:request:"):
            if type(metadata) is not dict or metadata.get("status") not in {"pending_confirmation", "prepared"}:
                continue
            request_id, action_id = metadata.get("request_id"), metadata.get("action_id")
            try:
                self._canonical_uuid(request_id)
                self._canonical_uuid(action_id)
            except ClipboardCoordinatorError:
                raise ClipboardCoordinatorError("clipboard_unavailable") from None
            status = "expired" if metadata["status"] == "pending_confirmation" else "uncertain"
            code = "clipboard_expired" if status == "expired" else "clipboard_unknown"
            if status == "uncertain":
                prepared_key = f"clipboard:prepared-receipt:{action_id}"
                permanent = self.store.get_state(prepared_key)
                if permanent is None or not self._valid_prepared_receipt(permanent[0], metadata):
                    # Corrupt/missing immutable evidence is never replayable.
                    status, code = "uncertain", "clipboard_unknown"
            finished = self._finish_durable(request_id, action_id, status, code,
                                            verification=None)
            if finished is None:
                raise ClipboardCoordinatorError("clipboard_unavailable")

    def stop(self) -> None:
        with self._generation.gate:
            self._generation.revoke()
            self.host_epoch = self._generation.generation
        with self._state_lock:
            if self._stopping:
                return
            self._stopping = True
            pending = self._pending
            self._pending = None
            cancel_event = self._cancel_event
            if cancel_event is not None:
                cancel_event.set()
        # Revocation invalidates any pending body in memory. Its durable
        # pending_confirmation row is expired by startup reconciliation.

    @staticmethod
    def _valid_prepared_receipt(receipt: Any, current: Any) -> bool:
        return (type(receipt) is dict and type(current) is dict
            and receipt.get("action_id") == current.get("action_id")
            and receipt.get("request_id") == current.get("request_id")
            and receipt.get("goal_id") == current.get("goal_id")
            and receipt.get("operation") == OPERATION
            and receipt.get("content_sha256") == current.get("content_sha256")
            and receipt.get("content_chars") == current.get("content_chars")
            and receipt.get("content_utf8_bytes") == current.get("content_utf8_bytes")
            and receipt.get("event_id") == f"clipboard-prepared:{receipt.get('action_id')}")

