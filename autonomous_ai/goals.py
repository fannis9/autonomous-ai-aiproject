"""Explicit goal lifecycle and restart-safe demo runner."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Callable
from uuid import UUID

from .store import (IdempotencyConflict, SQLiteStore, StateSnapshotConflict,
                    StateVersionConflict)


class GoalStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    WAITING = "waiting"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"
    BUDGET_EXHAUSTED = "budget_exhausted"


class GoalKind(StrEnum):
    USER_TASK = "user_task"
    NOTE = "note"
    NOTE_WORKFLOW = "note_workflow"
    COMMITMENT = "commitment"
    SYSTEM_MAINTENANCE = "system_maintenance"
    EXPLORATION = "exploration"


DEFAULT_PRIORITIES = {
    GoalKind.COMMITMENT: 100,
    GoalKind.USER_TASK: 80,
    GoalKind.NOTE: 80,
    GoalKind.NOTE_WORKFLOW: 80,
    GoalKind.SYSTEM_MAINTENANCE: 50,
    GoalKind.EXPLORATION: 20,
}


TRANSITIONS = {
    GoalStatus.PENDING: {GoalStatus.IN_PROGRESS, GoalStatus.PAUSED, GoalStatus.CANCELLED},
    GoalStatus.IN_PROGRESS: {GoalStatus.WAITING, GoalStatus.AWAITING_CONFIRMATION, GoalStatus.PAUSED,
        GoalStatus.COMPLETED, GoalStatus.CANCELLED, GoalStatus.FAILED, GoalStatus.BUDGET_EXHAUSTED},
    GoalStatus.WAITING: {GoalStatus.IN_PROGRESS, GoalStatus.PAUSED, GoalStatus.CANCELLED,
        GoalStatus.FAILED, GoalStatus.BUDGET_EXHAUSTED},
    GoalStatus.AWAITING_CONFIRMATION: {GoalStatus.IN_PROGRESS, GoalStatus.PAUSED,
        GoalStatus.CANCELLED, GoalStatus.FAILED},
    GoalStatus.PAUSED: {GoalStatus.IN_PROGRESS, GoalStatus.CANCELLED},
    GoalStatus.COMPLETED: set(),
    GoalStatus.CANCELLED: set(),
    GoalStatus.FAILED: {GoalStatus.IN_PROGRESS, GoalStatus.CANCELLED},
    GoalStatus.BUDGET_EXHAUSTED: set(),
}


class InvalidGoalTransition(ValueError):
    pass


class GoalControlError(ValueError):
    """Base error for the checked dashboard goal-control seam."""


class GoalControlInvalidRequest(GoalControlError):
    pass


class GoalControlPreconditionFailed(GoalControlError):
    pass


class GoalControlInvalidTransition(GoalControlError):
    pass


class GoalControlIdempotencyConflict(GoalControlError):
    pass


class GoalControlGoalIdConflict(GoalControlError):
    pass


_GOAL_CONTROL_RECEIPT_PREFIX = "goal:dashboard-control-receipt:"
_STRICT_GOAL_ID = re.compile(r"[A-Za-z0-9._-]{1,128}\Z")


def _canonical_request_id(request_id: str) -> str:
    try:
        parsed = UUID(request_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise GoalControlInvalidRequest(
            "request_id must be a lowercase canonical UUID") from exc
    if str(parsed) != request_id:
        raise GoalControlInvalidRequest(
            "request_id must be a lowercase canonical UUID")
    return request_id


def _request_fingerprint(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Goal:
    goal_id: str
    title: str
    status: GoalStatus
    completed_steps: tuple[str, ...]
    version: int
    kind: GoalKind = GoalKind.USER_TASK
    priority: int = 80
    max_cycles: int = 5
    max_tool_calls: int = 3
    cycles_used: int = 0
    tool_calls_used: int = 0
    created_at: str = ""
    wake_at: str | None = None
    deadline_at: str | None = None


class GoalManager:
    @staticmethod
    def build_note_workflow_state(workflow_id: str) -> tuple[str, dict[str, Any]]:
        """Pure initial goal record for the repository's atomic workflow commit."""
        if type(workflow_id) is not str or str(UUID(workflow_id)) != workflow_id:
            raise ValueError("workflow_id must be a canonical UUID")
        goal_id = "note-workflow:" + workflow_id
        return goal_id, {"goal_id": goal_id, "title": "Summarize one selected project note",
            "status": GoalStatus.PENDING.value, "completed_steps": [],
            "kind": GoalKind.NOTE_WORKFLOW.value, "priority": 80,
            "max_cycles": 4, "max_tool_calls": 1, "cycles_used": 0,
            "tool_calls_used": 0, "created_at": datetime.now(timezone.utc).isoformat(),
            "deadline_at": None}

    def __init__(self, store: SQLiteStore):
        self.store = store

    @staticmethod
    def _key(goal_id: str) -> str:
        return f"goal:{goal_id}"

    @staticmethod
    def _snapshot(store: SQLiteStore, key: str) -> tuple[Any | None, int]:
        found = store.get_state(key)
        return found if found else (None, 0)

    @staticmethod
    def _control_result(goal: Goal, *, request_id: str, action: str,
                        outcome: str, event_id: str) -> dict[str, Any]:
        return {
            "request_id": request_id,
            "action": action,
            "status": outcome,
            "original_status": None,
            "goal_id": goal.goal_id,
            "target_id": goal.goal_id,
            "goal_status": goal.status.value,
            "version": goal.version,
            "priority": goal.priority,
            "max_cycles": goal.max_cycles,
            "cycles_used": goal.cycles_used,
            "max_tool_calls": goal.max_tool_calls,
            "tool_calls_used": goal.tool_calls_used,
            "event_id": event_id,
            "receipt_id": event_id,
        }

    def _commit_checked_request(self, *, request_id: str, action: str,
                                goal_id: str, payload: dict[str, Any],
                                event_type: str, event_payload: dict[str, Any],
                                expected_states: dict[str, tuple[Any | None, int]],
                                state_updates: dict[str, Any],
                                result_goal: Goal, outcome: str) -> dict[str, Any]:
        receipt_key = f"{_GOAL_CONTROL_RECEIPT_PREFIX}{request_id}"
        receipt = self._control_result(result_goal, request_id=request_id,
                                       action=action, outcome=outcome,
                                       event_id=request_id)
        receipt["result"] = outcome
        if receipt_key in expected_states or receipt_key in state_updates:
            raise GoalControlIdempotencyConflict("request receipt key collision")
        expected_states[receipt_key] = (None, 0)
        state_updates[receipt_key] = receipt
        idempotency_payload = {
            "request_id": request_id,
            "action": action,
            "payload_sha256": _request_fingerprint(payload),
        }
        try:
            event, created, stored_receipt = self.store.update_states_with_idempotent_event(
                event_id=request_id,
                event_type=event_type,
                event_payload={**event_payload, "request_id": request_id,
                               "action": action, "source": "dashboard"},
                idempotency_payload=idempotency_payload,
                correlation_id=request_id,
                expected_states=expected_states,
                state_updates=state_updates,
                receipt_state_key=receipt_key,
            )
        except IdempotencyConflict as exc:
            raise GoalControlIdempotencyConflict(
                "request_id was used with a different payload") from exc
        except (StateVersionConflict, StateSnapshotConflict) as exc:
            raise GoalControlPreconditionFailed(
                "goal state changed while committing the request") from exc
        if (not isinstance(stored_receipt, dict)
                or stored_receipt.get("request_id") != request_id
                or stored_receipt.get("event_id") != event.event_id
                or stored_receipt.get("target_id") != goal_id):
            raise GoalControlIdempotencyConflict("durable goal receipt is inconsistent")
        if created:
            return stored_receipt
        return {**stored_receipt, "status": "replayed",
                "original_status": stored_receipt.get("result")}

    def _replay_checked_request(self, *, request_id: str, action: str,
                                goal_id: str,
                                payload: dict[str, Any]) -> dict[str, Any] | None:
        """Return the durable prior result before validating a now-stale target."""
        receipt_key = f"{_GOAL_CONTROL_RECEIPT_PREFIX}{request_id}"
        existing_receipt = self.store.get_state(receipt_key)
        if existing_receipt is None:
            return None
        receipt_value, receipt_version = existing_receipt
        try:
            event, created, receipt = self.store.update_states_with_idempotent_event(
                event_id=request_id,
                event_type="goal.dashboard_replay_lookup",
                event_payload={},
                idempotency_payload={
                    "request_id": request_id,
                    "action": action,
                    "payload_sha256": _request_fingerprint(payload),
                },
                correlation_id=request_id,
                expected_states={receipt_key: (receipt_value, receipt_version)},
                state_updates={receipt_key: receipt_value},
                receipt_state_key=receipt_key,
            )
        except IdempotencyConflict as exc:
            raise GoalControlIdempotencyConflict(
                "request_id was used with a different payload") from exc
        if created or not isinstance(receipt, dict) or receipt.get("target_id") != goal_id:
            raise GoalControlIdempotencyConflict("durable goal receipt is inconsistent")
        return {**receipt, "status": "replayed",
                "original_status": receipt.get("result"),
                "event_id": event.event_id, "receipt_id": event.event_id}

    @staticmethod
    def _validate_checked_goal_id(goal_id: str) -> None:
        if not isinstance(goal_id, str) or not _STRICT_GOAL_ID.fullmatch(goal_id):
            raise GoalControlInvalidRequest(
                "goal_id must contain 1..128 ASCII letters, digits, dot, underscore, or hyphen")

    def create_checked(self, goal_id: str, title: str, *, request_id: str,
                       kind: GoalKind = GoalKind.USER_TASK,
                       priority: int | None = None, max_cycles: int = 5,
                       max_tool_calls: int = 3,
                       deadline_at: datetime | None = None) -> dict[str, Any]:
        """Create a goal through the durable, replayable dashboard control seam."""
        request_id = _canonical_request_id(request_id)
        self._validate_checked_goal_id(goal_id)
        if not isinstance(title, str) or not title.strip() or len(title) > 500:
            raise GoalControlInvalidRequest("title must contain 1..500 characters")
        try:
            if not isinstance(kind, GoalKind):
                kind = GoalKind(kind)
        except (TypeError, ValueError) as exc:
            raise GoalControlInvalidRequest("kind is invalid") from exc
        selected_priority = DEFAULT_PRIORITIES[kind] if priority is None else priority
        if (isinstance(selected_priority, bool) or not isinstance(selected_priority, int)
                or not 0 <= selected_priority <= 100):
            raise GoalControlInvalidRequest("priority must be an integer from 0 to 100")
        if (isinstance(max_cycles, bool) or not isinstance(max_cycles, int)
                or max_cycles < 1 or isinstance(max_tool_calls, bool)
                or not isinstance(max_tool_calls, int) or max_tool_calls < 0):
            raise GoalControlInvalidRequest("cycle and tool budgets are invalid")
        if (deadline_at is not None
                and (deadline_at.tzinfo is None or deadline_at.utcoffset() is None)):
            raise GoalControlInvalidRequest("deadline_at must include a timezone")
        normalized_deadline = (deadline_at.astimezone(timezone.utc).isoformat()
                               if deadline_at else None)
        payload = {
            "goal_id": goal_id, "title": title, "kind": kind.value,
            "priority": selected_priority, "max_cycles": max_cycles,
            "max_tool_calls": max_tool_calls,
            "deadline_at": normalized_deadline,
        }
        replay = self._replay_checked_request(
            request_id=request_id, action="goal_create", goal_id=goal_id,
            payload=payload)
        if replay is not None:
            return replay
        goal_key = self._key(goal_id)
        existing_data, existing_version = self._snapshot(self.store, goal_key)
        if existing_data is not None:
            existing = self._decode(existing_data, existing_version)
            if (existing.title != title or existing.kind != kind
                    or existing.priority != selected_priority
                    or existing.max_cycles != max_cycles
                    or existing.max_tool_calls != max_tool_calls
                    or existing.deadline_at != normalized_deadline):
                raise GoalControlGoalIdConflict(
                    f"goal id {goal_id!r} already exists with different content")
            result_goal, outcome = existing, "no_op"
            event_type = "goal.dashboard_create_noop"
            event_payload = {"goal_id": goal_id, "result": outcome,
                             "goal_status": existing.status.value,
                             "goal_version": existing.version}
            expected_states = {goal_key: (existing_data, existing_version)}
            state_updates: dict[str, Any] = {}
        else:
            now = datetime.now(timezone.utc).isoformat()
            data = {
                "goal_id": goal_id, "title": title,
                "status": GoalStatus.PENDING.value, "completed_steps": [],
                "kind": kind.value, "priority": selected_priority,
                "max_cycles": max_cycles, "max_tool_calls": max_tool_calls,
                "cycles_used": 0, "tool_calls_used": 0,
                "created_at": now, "wake_at": None,
                "deadline_at": normalized_deadline,
            }
            result_goal = self._decode(data, 1)
            outcome = "accepted"
            event_type = "goal.created"
            event_payload = {
                "goal_id": goal_id, "title": title, "kind": kind.value,
                "priority": selected_priority, "max_cycles": max_cycles,
                "max_tool_calls": max_tool_calls,
                "deadline_at": normalized_deadline,
                "request_id": request_id, "source": "dashboard",
            }
            expected_states = {goal_key: (None, 0)}
            state_updates = {goal_key: data}
        return self._commit_checked_request(
            request_id=request_id, action="goal_create", goal_id=goal_id,
            payload=payload, event_type=event_type, event_payload=event_payload,
            expected_states=expected_states, state_updates=state_updates,
            result_goal=result_goal, outcome=outcome)

    def _checked_transition(self, goal_id: str, *, request_id: str,
                            action: str, expected_version: int,
                            expected_status: GoalStatus | str,
                            new_status: GoalStatus,
                            due_only: bool = False) -> dict[str, Any]:
        request_id = _canonical_request_id(request_id)
        self._validate_checked_goal_id(goal_id)
        if (isinstance(expected_version, bool) or not isinstance(expected_version, int)
                or expected_version < 1):
            raise GoalControlInvalidRequest("expected_version must be a positive integer")
        try:
            expected = (expected_status if isinstance(expected_status, GoalStatus)
                        else GoalStatus(expected_status))
        except (TypeError, ValueError) as exc:
            raise GoalControlInvalidRequest("expected_status is invalid") from exc

        payload = {
            "goal_id": goal_id, "expected_version": expected_version,
            "expected_status": expected.value,
        }
        replay = self._replay_checked_request(
            request_id=request_id, action=action, goal_id=goal_id,
            payload=payload)
        if replay is not None:
            return replay

        goal_key = self._key(goal_id)
        current_data, current_version = self._snapshot(self.store, goal_key)
        if current_data is None:
            raise KeyError(goal_id)
        current = self._decode(current_data, current_version)
        if current.version != expected_version or current.status != expected:
            raise GoalControlPreconditionFailed("goal version or status is stale")

        if action == "goal_pause" and current.status == GoalStatus.PAUSED:
            no_op = True
        elif action == "goal_cancel" and current.status == GoalStatus.CANCELLED:
            no_op = True
        else:
            no_op = False
            if new_status not in TRANSITIONS[current.status]:
                raise GoalControlInvalidTransition(
                    f"cannot {action.removeprefix('goal_')} a goal from {current.status.value}")
        if due_only:
            if current.status != GoalStatus.WAITING:
                raise GoalControlInvalidTransition("only a waiting goal can be woken")
            if not current.wake_at:
                raise GoalControlInvalidTransition("waiting goal has no scheduled wake time")
            now = datetime.now(timezone.utc)
            wake_time = datetime.fromisoformat(current.wake_at)
            if now < wake_time.astimezone(timezone.utc):
                raise GoalControlInvalidTransition("goal wake time has not arrived")

        outcome = "no_op" if no_op else "accepted"
        next_data = dict(current_data)
        if no_op:
            result_goal = current
            event_type = f"goal.dashboard_{action.removeprefix('goal_')}_noop"
            result_status = current.status.value
        else:
            next_data["status"] = new_status.value
            if new_status == GoalStatus.IN_PROGRESS:
                next_data["wake_at"] = None
            result_goal = self._decode(next_data, current.version + 1)
            event_type = ("goal.woken" if action == "goal_wake"
                          else f"goal.{new_status.value}")
            result_status = new_status.value
        event_payload = {
            "goal_id": goal_id, "expected_version": expected_version,
            "expected_status": expected.value, "result": outcome,
            "goal_status": result_status,
            "goal_version": result_goal.version,
        }
        expected_states = {goal_key: (current_data, current_version)}
        state_updates = {} if no_op else {goal_key: next_data}
        return self._commit_checked_request(
            request_id=request_id, action=action, goal_id=goal_id,
            payload=payload, event_type=event_type, event_payload=event_payload,
            expected_states=expected_states, state_updates=state_updates,
            result_goal=result_goal, outcome=outcome)

    def pause_checked(self, goal_id: str, *, request_id: str,
                      expected_version: int,
                      expected_status: GoalStatus | str) -> dict[str, Any]:
        return self._checked_transition(
            goal_id, request_id=request_id, action="goal_pause",
            expected_version=expected_version, expected_status=expected_status,
            new_status=GoalStatus.PAUSED)

    def cancel_checked(self, goal_id: str, *, request_id: str,
                       expected_version: int,
                       expected_status: GoalStatus | str) -> dict[str, Any]:
        return self._checked_transition(
            goal_id, request_id=request_id, action="goal_cancel",
            expected_version=expected_version, expected_status=expected_status,
            new_status=GoalStatus.CANCELLED)

    def wake_checked(self, goal_id: str, *, request_id: str,
                     expected_version: int,
                     expected_status: GoalStatus | str) -> dict[str, Any]:
        return self._checked_transition(
            goal_id, request_id=request_id, action="goal_wake",
            expected_version=expected_version, expected_status=expected_status,
            new_status=GoalStatus.IN_PROGRESS, due_only=True)

    def resume_checked(self, goal_id: str, *, request_id: str,
                       expected_version: int,
                       expected_status: GoalStatus | str,
                       human_confirmed: bool) -> dict[str, Any]:
        """Resume a paused/failed goal without resetting durable progress.

        The resume commit snapshots runtime/action state so an uncertain or
        still-active action cannot be bypassed by racing a dashboard request.
        """
        request_id = _canonical_request_id(request_id)
        self._validate_checked_goal_id(goal_id)
        if human_confirmed is not True:
            raise GoalControlInvalidRequest("goal resume requires explicit human confirmation")
        if (isinstance(expected_version, bool) or not isinstance(expected_version, int)
                or expected_version < 1):
            raise GoalControlInvalidRequest("expected_version must be a positive integer")
        try:
            expected = (expected_status if isinstance(expected_status, GoalStatus)
                        else GoalStatus(expected_status))
        except (TypeError, ValueError) as exc:
            raise GoalControlInvalidRequest("expected_status is invalid") from exc
        if expected not in {GoalStatus.PAUSED, GoalStatus.FAILED}:
            raise GoalControlInvalidTransition("only paused or failed goals can be resumed")

        payload = {"goal_id": goal_id, "expected_version": expected_version,
                   "expected_status": expected.value, "human_confirmed": True}
        replay = self._replay_checked_request(
            request_id=request_id, action="goal_resume", goal_id=goal_id,
            payload=payload)
        if replay is not None:
            return replay

        goal_key = self._key(goal_id)
        current_data, current_version = self._snapshot(self.store, goal_key)
        if current_data is None:
            raise KeyError(goal_id)
        current = self._decode(current_data, current_version)
        if current.version != expected_version or current.status != expected:
            raise GoalControlPreconditionFailed("goal version or status is stale")

        runtime_key = f"runtime:{goal_id}"
        runtime_data, runtime_version = self._snapshot(self.store, runtime_key)
        lease_key = f"runtime-lease:{goal_id}"
        lease_data, lease_version = self._snapshot(self.store, lease_key)
        if isinstance(lease_data, dict) and lease_data.get("owner"):
            try:
                lease_live = float(lease_data.get("expires_at", 0)) > datetime.now(timezone.utc).timestamp()
            except (TypeError, ValueError, OverflowError):
                lease_live = True
            if lease_live:
                raise GoalControlPreconditionFailed("goal runtime is still active")

        last_action = runtime_data.get("last_action") if isinstance(runtime_data, dict) else None
        unsafe_action_states = {"awaiting_confirmation", "prepared", "waiting_for_target", "uncertain"}
        if isinstance(last_action, dict) and last_action.get("status") in unsafe_action_states:
            raise GoalControlInvalidTransition("goal action requires review before resume")

        expected_states = {
            goal_key: (current_data, current_version),
            runtime_key: (runtime_data, runtime_version),
            lease_key: (lease_data, lease_version),
        }
        action_id = last_action.get("action_id") if isinstance(last_action, dict) else None
        if isinstance(action_id, str) and action_id:
            approval_key = f"action-approval:{action_id}"
            approval_data, approval_version = self._snapshot(self.store, approval_key)
            expected_states[approval_key] = (approval_data, approval_version)
            if (isinstance(approval_data, dict)
                    and approval_data.get("status") in {
                        "pending", "accepted", "claimed", "executing", "uncertain",
                    }):
                raise GoalControlInvalidTransition("goal action approval requires review before resume")

        next_data = dict(current_data)
        next_data["status"] = GoalStatus.IN_PROGRESS.value
        next_data["wake_at"] = None
        result_goal = self._decode(next_data, current.version + 1)
        return self._commit_checked_request(
            request_id=request_id, action="goal_resume", goal_id=goal_id,
            payload=payload, event_type="goal.resumed",
            event_payload={"goal_id": goal_id,
                           "expected_version": expected_version,
                           "expected_status": expected.value,
                           "result": "accepted",
                           "goal_status": GoalStatus.IN_PROGRESS.value,
                           "goal_version": result_goal.version,
                           "completed_step_count": len(current.completed_steps),
                           "cycles_used": current.cycles_used,
                           "tool_calls_used": current.tool_calls_used},
            expected_states=expected_states,
            state_updates={goal_key: next_data},
            result_goal=result_goal, outcome="accepted")

    def create(self, goal_id: str, title: str, *, kind: GoalKind = GoalKind.USER_TASK,
               priority: int | None = None, max_cycles: int = 5,
               max_tool_calls: int = 3, deadline_at: datetime | None = None) -> Goal:
        if not goal_id.strip() or len(goal_id) > 128 or not title.strip() or len(title) > 500:
            raise ValueError("goal_id must contain 1..128 characters and title 1..500 characters")
        if not isinstance(kind, GoalKind):
            kind = GoalKind(kind)
        selected_priority = DEFAULT_PRIORITIES[kind] if priority is None else priority
        if isinstance(selected_priority, bool) or not isinstance(selected_priority, int) or not 0 <= selected_priority <= 100:
            raise ValueError("priority must be between 0 and 100")
        if (isinstance(max_cycles, bool) or not isinstance(max_cycles, int) or max_cycles < 1
                or isinstance(max_tool_calls, bool) or not isinstance(max_tool_calls, int) or max_tool_calls < 0):
            raise ValueError("max_cycles must be positive and max_tool_calls non-negative")
        if deadline_at is not None and deadline_at.tzinfo is None:
            raise ValueError("deadline_at must include a timezone")
        key = self._key(goal_id)
        existing = self.store.get_state(key)
        if existing:
            data, version = existing
            if data["title"] != title:
                raise ValueError(f"goal id {goal_id!r} already exists with a different title")
            existing_deadline = data.get("deadline_at")
            requested_deadline = deadline_at.astimezone(timezone.utc).isoformat() if deadline_at else None
            if (data.get("kind", GoalKind.USER_TASK.value) != kind.value
                    or int(data.get("priority", DEFAULT_PRIORITIES[kind])) != selected_priority
                    or int(data.get("max_cycles", 5)) != max_cycles
                    or int(data.get("max_tool_calls", 3)) != max_tool_calls
                    or existing_deadline != requested_deadline):
                raise ValueError(f"goal id {goal_id!r} already exists with different scheduling or budget settings")
            return self._decode(data, version)
        version = self.store.update_state(
            key, {"goal_id": goal_id, "title": title, "status": GoalStatus.PENDING.value, "completed_steps": [],
                  "kind": kind.value, "priority": selected_priority, "max_cycles": max_cycles,
                  "max_tool_calls": max_tool_calls, "cycles_used": 0, "tool_calls_used": 0,
                  "created_at": datetime.now(timezone.utc).isoformat(),
                  "deadline_at": deadline_at.astimezone(timezone.utc).isoformat() if deadline_at else None},
            event_type="goal.created", event_payload={"goal_id": goal_id, "title": title, "kind": kind.value,
                "priority": selected_priority, "max_cycles": max_cycles, "max_tool_calls": max_tool_calls,
                "deadline_at": deadline_at.astimezone(timezone.utc).isoformat() if deadline_at else None},
            expected_version=0, event_id=f"goal:{goal_id}:created",
        )
        return self.get(goal_id)

    def get(self, goal_id: str) -> Goal:
        found = self.store.get_state(self._key(goal_id))
        if not found:
            raise KeyError(goal_id)
        data, version = found
        return self._decode(data, version)

    def _decode(self, data: dict[str, Any], version: int) -> Goal:
        kind = GoalKind(data.get("kind", GoalKind.USER_TASK.value))
        return Goal(data["goal_id"], data["title"], GoalStatus(data["status"]), tuple(data["completed_steps"]), version,
                    kind, int(data.get("priority", DEFAULT_PRIORITIES[kind])), int(data.get("max_cycles", 5)),
                    int(data.get("max_tool_calls", 3)), int(data.get("cycles_used", 0)),
                    int(data.get("tool_calls_used", 0)), data.get("created_at", ""), data.get("wake_at"),
                    data.get("deadline_at"))

    def transition(self, goal_id: str, status: GoalStatus, *, command_id: str) -> Goal:
        current = self.get(goal_id)
        if status not in TRANSITIONS[current.status]:
            raise InvalidGoalTransition(f"cannot transition goal from {current.status} to {status}")
        changes = {"status": status.value}
        if status == GoalStatus.IN_PROGRESS and current.status in {GoalStatus.WAITING, GoalStatus.AWAITING_CONFIRMATION}:
            changes["wake_at"] = None
        return self._save(current, changes, f"goal.{status.value}", command_id)

    def list(self) -> list[Goal]:
        # The checked Dashboard seam stores receipts under
        # ``goal:dashboard-control-receipt:<request_id>``.  They deliberately
        # contain a goal_id for audit correlation, but they are not goal
        # aggregates and must never enter scheduling/decoding.
        goals = []
        for key, data, version in self.store.list_states(prefix="goal:"):
            if not isinstance(data, dict) or "goal_id" not in data:
                continue
            if key.count(":") == 1:
                goals.append(self._decode(data, version))
                continue
            # NOTE_WORKFLOW aggregates are keyed by their typed goal ID, whose
            # canonical UUID adds one namespace segment. Do not generalize this
            # exception to arbitrary nested goal state or control receipts.
            prefix = "goal:note-workflow:"
            if not key.startswith(prefix) or key.count(":") != 2:
                continue
            workflow_id = key[len(prefix):]
            try:
                if str(UUID(workflow_id)) != workflow_id:
                    continue
            except (ValueError, TypeError, AttributeError):
                continue
            expected_goal_id = "note-workflow:" + workflow_id
            if (data.get("kind") != GoalKind.NOTE_WORKFLOW.value
                    or data.get("goal_id") != expected_goal_id):
                continue
            goals.append(self._decode(data, version))
        return sorted(goals, key=lambda goal: (-goal.priority, goal.created_at, goal.goal_id))

    def consume_cycle(self, goal_id: str, *, command_id: str) -> Goal:
        goal = self.get(goal_id)
        if goal.status != GoalStatus.IN_PROGRESS:
            raise InvalidGoalTransition("cycles can only be consumed by an in-progress goal")
        if goal.cycles_used >= goal.max_cycles:
            return self.transition(goal_id, GoalStatus.BUDGET_EXHAUSTED, command_id=f"{command_id}-budget")
        return self._save(goal, {"cycles_used": goal.cycles_used + 1}, "goal.cycle_reserved", command_id,
                          extra={"cycle": goal.cycles_used + 1, "cycle_budget": goal.max_cycles})

    def consume_tool_call(self, goal_id: str, *, command_id: str) -> Goal:
        goal = self.get(goal_id)
        if goal.status != GoalStatus.IN_PROGRESS:
            raise InvalidGoalTransition("tools can only run for an in-progress goal")
        if goal.tool_calls_used >= goal.max_tool_calls:
            return self.transition(goal_id, GoalStatus.BUDGET_EXHAUSTED, command_id=f"{command_id}-budget")
        return self._save(goal, {"tool_calls_used": goal.tool_calls_used + 1}, "goal.tool_call_reserved", command_id,
                          extra={"tool_call": goal.tool_calls_used + 1, "tool_budget": goal.max_tool_calls})

    def wait_until(self, goal_id: str, wake_at: datetime, *, command_id: str) -> Goal:
        if wake_at.tzinfo is None:
            raise ValueError("wake_at must include a timezone")
        current = self.get(goal_id)
        if current.status != GoalStatus.IN_PROGRESS:
            raise InvalidGoalTransition("only an in-progress goal can wait")
        when = wake_at.astimezone(timezone.utc).isoformat()
        return self._save(current, {"status": GoalStatus.WAITING.value, "wake_at": when},
                          "goal.waiting", command_id, extra={"wake_at": when})

    def wake(self, goal_id: str, *, command_id: str, force: bool = False,
             now: datetime | None = None) -> Goal:
        current = self.get(goal_id)
        if current.status != GoalStatus.WAITING:
            raise InvalidGoalTransition("only a waiting goal can be woken")
        if now is not None and now.tzinfo is None:
            raise ValueError("now must include a timezone")
        current_time = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        wake_time = datetime.fromisoformat(current.wake_at) if current.wake_at else current_time
        if not force and current_time < wake_time:
            raise InvalidGoalTransition("goal wake time has not arrived")
        return self._save(current, {"status": GoalStatus.IN_PROGRESS.value, "wake_at": None},
                          "goal.woken", command_id, extra={"forced": force})

    def complete_step(self, goal_id: str, step_id: str, *, command_id: str) -> Goal:
        if not step_id.strip():
            raise ValueError("step_id must not be empty")
        current = self.get(goal_id)
        if current.status != GoalStatus.IN_PROGRESS:
            raise InvalidGoalTransition("steps can only be completed while a goal is in progress")
        if step_id in current.completed_steps:
            return current
        return self._save(current, {"completed_steps": [*current.completed_steps, step_id]}, "goal.step_completed", command_id,
                          extra={"step_id": step_id})

    def _save(self, current: Goal, changes: dict[str, Any], event_type: str, command_id: str,
              *, extra: dict[str, Any] | None = None) -> Goal:
        if not command_id.strip():
            raise ValueError("command_id must not be empty")
        data = {"goal_id": current.goal_id, "title": current.title, "status": current.status.value,
                "completed_steps": list(current.completed_steps), "kind": current.kind.value,
                "priority": current.priority, "max_cycles": current.max_cycles,
                "max_tool_calls": current.max_tool_calls, "cycles_used": current.cycles_used,
                "tool_calls_used": current.tool_calls_used, "created_at": current.created_at,
                "wake_at": current.wake_at, "deadline_at": current.deadline_at}
        data.update(changes)
        payload = {"goal_id": current.goal_id, **changes, **(extra or {})}
        self.store.update_state(self._key(current.goal_id), data, event_type=event_type, event_payload=payload,
                                expected_version=current.version, event_id=f"goal:{current.goal_id}:{command_id}")
        return self.get(current.goal_id)


class DemoGoalRunner:
    """Resumes work using prepare/execute/verify/commit and uncertainty recovery."""

    def __init__(self, manager: GoalManager):
        self.manager = manager

    def run(self, goal_id: str, steps: tuple[str, ...], execute: Callable[[str], None],
            verify: Callable[[str], bool] | None = None) -> Goal:
        verify = verify or (lambda _step_id: False)
        goal = self.manager.get(goal_id)
        if goal.status in {GoalStatus.PENDING, GoalStatus.PAUSED, GoalStatus.FAILED}:
            goal = self.manager.transition(goal_id, GoalStatus.IN_PROGRESS, command_id="resume")
        if goal.status != GoalStatus.IN_PROGRESS:
            return goal
        for step_id in steps:
            goal = self.manager.get(goal_id)
            if step_id in goal.completed_steps:
                continue
            key = f"goal:{goal_id}:step:{step_id}"
            step_state = self.manager.store.get_state(key)
            if step_state is None:
                self.manager.store.update_state(
                    key, {"status": "prepared"}, event_type="step.prepared",
                    event_payload={"goal_id": goal_id, "step_id": step_id},
                    expected_version=0, event_id=f"goal:{goal_id}:step:{step_id}:prepared",
                )
            else:
                status = step_state[0]["status"]
                if status == "completed":
                    self.manager.complete_step(goal_id, step_id, command_id=f"step-{step_id}")
                    continue
                if status == "prepared" and verify(step_id):
                    self.manager.store.update_state(
                        key, {"status": "verified"}, event_type="step.recovered_verified",
                        event_payload={"goal_id": goal_id, "step_id": step_id},
                        expected_version=step_state[1], event_id=f"goal:{goal_id}:step:{step_id}:verified",
                    )
                    self.manager.complete_step(goal_id, step_id, command_id=f"step-{step_id}")
                    continue
            execute(step_id)
            step_state = self.manager.store.get_state(key)
            assert step_state is not None
            self.manager.store.update_state(
                key, {"status": "completed"}, event_type="step.completed",
                event_payload={"goal_id": goal_id, "step_id": step_id},
                expected_version=step_state[1], event_id=f"goal:{goal_id}:step:{step_id}:completed",
            )
            goal = self.manager.complete_step(goal_id, step_id, command_id=f"step-{step_id}")
        return self.manager.transition(goal_id, GoalStatus.COMPLETED, command_id="complete")
