"""Persistent priority scheduler for bounded goal-runtime dispatches.

The scheduler deliberately owns no planning or action policy.  It selects one
eligible goal, delegates one bounded cognition cycle, checkpoints the outcome,
then returns to the durable priority queue.  Suspended and approval-gated goals
are never resumed implicitly.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Callable, Protocol
from uuid import uuid4

from .goals import Goal, GoalManager, GoalStatus
from .runtime import RuntimeResult
from .store import SQLiteStore, StateVersionConflict


class SchedulerLeaseHeld(RuntimeError):
    """Raised when another live scheduler owns the SQLite lease."""


class ScheduledGoalRunner(Protocol):
    def __call__(self, goal_id: str, *, cancel_check: Callable[[], bool]) -> RuntimeResult: ...


class PersistentGoalScheduler:
    """Restart-safe, single-owner scheduler for persistent goals."""

    LEASE_KEY = "scheduler:lease"
    CONTROL_KEY = "scheduler:control"
    RUN_KEY = "scheduler:run"
    CHECKPOINT_KEY = "scheduler:checkpoint"

    def __init__(self, store: SQLiteStore, goals: GoalManager, runner: ScheduledGoalRunner, *,
                 poll_interval: float = 1.0, lease_seconds: float = 600.0,
                 idle_hook: Callable[[], bool] | None = None,
                 idle_hook_interval: float = 30.0,
                 zero_tool_only: bool = False,
                 manual_actions_only: bool = False,
                 parent_run_id: str | None = None,
                 now: Callable[[], datetime] | None = None,
                 sleep: Callable[[float], None] | None = None):
        if (type(zero_tool_only) is not bool
                or type(manual_actions_only) is not bool
                or (zero_tool_only and manual_actions_only)
                or (manual_actions_only and idle_hook is not None)
                or not math.isfinite(poll_interval) or poll_interval <= 0
                or not math.isfinite(lease_seconds) or lease_seconds <= poll_interval
                or not math.isfinite(idle_hook_interval) or idle_hook_interval <= 0):
            raise ValueError("poll_interval must be positive and lease_seconds must be larger")
        self.store = store
        self.goals = goals
        self.runner = runner
        self.poll_interval = poll_interval
        self.lease_seconds = lease_seconds
        self.idle_hook = idle_hook
        self.idle_hook_interval = idle_hook_interval
        self.zero_tool_only = zero_tool_only
        self.manual_actions_only = manual_actions_only
        self.parent_run_id = parent_run_id
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._sleep = sleep or time.sleep
        self._run_id = str(uuid4())
        self._owner_id = str(uuid4())
        self._lease_version: int | None = None

    @property
    def dispatch_scope(self) -> str:
        if self.manual_actions_only:
            return "manual_actions_only"
        return "zero_tool_only" if self.zero_tool_only else "all_goals"

    def _control(self) -> str:
        found = self.store.get_state(self.CONTROL_KEY)
        command = (found[0] if found else {}).get("command", "run")
        return command if command in {"run", "pause", "stop"} else "stop"

    def _write_control(self, command: str, source: str) -> None:
        found = self.store.get_state(self.CONTROL_KEY)
        _current, version = found if found else ({}, 0)
        value = {"command": command, "requested_at": self._now().isoformat(), "source": source}
        self.store.update_state(self.CONTROL_KEY, value,
            event_type=f"scheduler.{command}_requested", event_payload=value,
            expected_version=version)

    def _acquire_lease(self) -> None:
        now = self._now()
        found = self.store.get_state(self.LEASE_KEY)
        current, version = found if found else ({}, 0)
        foreign_live = (current.get("owner_id") and current.get("owner_id") != self._owner_id
                        and float(current.get("expires_at", 0)) > now.timestamp())
        if foreign_live:
            old_parent = current.get("parent_run_id")
            parent = self.store.get_state("autonomy:lease") if old_parent else None
            parent_value = parent[0] if parent else {}
            old_parent_active = bool(
                parent_value.get("owner")
                and parent_value.get("run_id") == old_parent
                and float(parent_value.get("expires_at", 0)) > now.timestamp()
            )
            if not old_parent or old_parent == self.parent_run_id or old_parent_active:
                raise SchedulerLeaseHeld("another scheduler holds the unexpired SQLite lease")
        value = {"owner_id": self._owner_id, "run_id": self._run_id,
                 "parent_run_id": self.parent_run_id,
                 "heartbeat_at": now.isoformat(),
                 "expires_at": now.timestamp() + self.lease_seconds}
        try:
            self._lease_version = self.store.update_state(self.LEASE_KEY, value,
                event_type="scheduler.lease_acquired",
                event_payload={"run_id": self._run_id, "owner_id": self._owner_id,
                               "parent_run_id": self.parent_run_id},
                expected_version=version)
        except StateVersionConflict as exc:
            raise SchedulerLeaseHeld("another scheduler acquired the SQLite lease concurrently") from exc

    def _renew_lease(self) -> None:
        if self._lease_version is None:
            raise SchedulerLeaseHeld("scheduler lease is not owned")
        found = self.store.get_state(self.LEASE_KEY)
        if not found or found[0].get("owner_id") != self._owner_id:
            raise SchedulerLeaseHeld("scheduler lease ownership was lost")
        now = self._now()
        value = {**found[0], "heartbeat_at": now.isoformat(),
                 "expires_at": now.timestamp() + self.lease_seconds}
        try:
            self._lease_version = self.store.update_state(self.LEASE_KEY, value,
                event_type="scheduler.lease_renewed",
                event_payload={"run_id": self._run_id, "owner_id": self._owner_id},
                expected_version=found[1])
        except StateVersionConflict as exc:
            raise SchedulerLeaseHeld("scheduler lease ownership was lost") from exc

    def _release_lease(self) -> None:
        found = self.store.get_state(self.LEASE_KEY)
        if not found or found[0].get("owner_id") != self._owner_id:
            self._lease_version = None
            return
        value = {**found[0], "owner_id": None, "expires_at": 0,
                 "released_at": self._now().isoformat()}
        self.store.update_state(self.LEASE_KEY, value,
            event_type="scheduler.lease_released",
            event_payload={"run_id": self._run_id, "owner_id": self._owner_id},
            expected_version=found[1])
        self._lease_version = None

    def _set_run_state(self, status: str, *, reason: str | None = None,
                       goal_id: str | None = None, dispatches: int | None = None) -> None:
        found = self.store.get_state(self.RUN_KEY)
        current, version = found if found else ({}, 0)
        value = {**current, "run_id": self._run_id, "status": status,
                 "updated_at": self._now().isoformat(), "reason": reason,
                 "current_goal_id": goal_id,
                  "dispatch_scope": self.dispatch_scope}
        if dispatches is not None:
            value["dispatches"] = dispatches
        self.store.update_state(self.RUN_KEY, value,
            event_type=f"scheduler.run_{status}",
            event_payload={"run_id": self._run_id, "status": status,
                           "reason": reason, "goal_id": goal_id,
                           "dispatches": dispatches,
                           "dispatch_scope": value["dispatch_scope"]},
            expected_version=version)

    def _should_stop_dispatch(self) -> bool:
        return self._control() != "run"

    def action_approval_identity(self) -> dict[str, str | None]:
        """Identity captured by domain approval proposals; never an authority source."""
        return {"run_id": self._run_id, "owner_id": self._owner_id,
                "parent_run_id": self.parent_run_id}

    def _select_runnable(self) -> tuple[Goal | None, float | None]:
        if self.manual_actions_only:
            return None, None
        now = self._now().astimezone(timezone.utc)
        next_wake_seconds: float | None = None
        for goal in self.goals.list():
            if self.zero_tool_only and goal.max_tool_calls != 0:
                continue
            if goal.status in {GoalStatus.PENDING, GoalStatus.IN_PROGRESS}:
                return goal, next_wake_seconds
            if goal.status is GoalStatus.AWAITING_CONFIRMATION:
                runtime = self.store.get_state(f"runtime:{goal.goal_id}")
                last_action = (runtime[0].get("last_action") or {}) if runtime else {}
                action_id = last_action.get("action_id")
                approval = self.store.get_state(f"action-approval:{action_id}") if action_id else None
                if (last_action.get("status") == "approval_unexecutable" and approval
                        and approval[0].get("status") == "unexecutable"):
                    # Lost, never-claimed in-memory parameters require a fresh
                    # cognition/proposal cycle. This is a later dispatch, after
                    # the failed continuation has returned; claimed actions do
                    # not satisfy this predicate and remain manual-review only.
                    return self.goals.transition(goal.goal_id, GoalStatus.IN_PROGRESS,
                        command_id=f"scheduler-reproposal-{goal.version}"), next_wake_seconds
            if goal.status != GoalStatus.WAITING:
                continue
            if not goal.wake_at:
                return self.goals.wake(goal.goal_id,
                    command_id=f"scheduler-wake-{goal.version}", now=now), next_wake_seconds
            wake_at = datetime.fromisoformat(goal.wake_at).astimezone(timezone.utc)
            seconds = (wake_at - now).total_seconds()
            if seconds <= 0:
                return self.goals.wake(goal.goal_id,
                    command_id=f"scheduler-wake-{goal.version}", now=now), next_wake_seconds
            next_wake_seconds = seconds if next_wake_seconds is None else min(next_wake_seconds, seconds)
        return None, next_wake_seconds

    def _checkpoint_dispatch(self, goal: Goal, result: RuntimeResult) -> None:
        found = self.store.get_state(self.CHECKPOINT_KEY)
        current, version = found if found else ({}, 0)
        value = {**current, "run_id": self._run_id, "goal_id": goal.goal_id,
                 "goal_priority": goal.priority, "result": asdict(result),
                 "completed_at": self._now().isoformat()}
        self.store.update_state(self.CHECKPOINT_KEY, value,
            event_type="scheduler.goal_dispatched",
            event_payload={"run_id": self._run_id, "goal_id": goal.goal_id,
                           "goal_priority": goal.priority, "result_status": result.status,
                           "termination_reason": result.termination_reason,
                           "cycles_used": result.cycles_used,
                           "tool_calls_used": result.tool_calls_used},
            expected_version=version)

    def run(self, *, wait: bool = True, max_dispatches: int | None = None,
            stop_event: threading.Event | None = None) -> dict[str, object]:
        if (max_dispatches is not None
                and (isinstance(max_dispatches, bool) or not isinstance(max_dispatches, int)
                     or max_dispatches < 0)):
            raise ValueError("max_dispatches must be a non-negative integer")
        self._acquire_lease()
        if self._control() == "stop":
            self._write_control("run", "scheduler_start")
        external_stop = stop_event or threading.Event()
        dispatches = 0
        last_idle_hook = float("-inf")
        status, reason = "stopped", "requested"
        self._set_run_state("running", dispatches=dispatches)
        try:
            while not external_stop.is_set():
                control = self._control()
                if control == "stop":
                    reason = "requested"
                    break
                if control == "pause":
                    self._set_run_state("paused", reason="requested", dispatches=dispatches)
                    while not external_stop.is_set() and self._control() == "pause":
                        self._renew_lease()
                        self._sleep(min(self.poll_interval, self.lease_seconds / 3))
                    if external_stop.is_set() or self._control() == "stop":
                        reason = "external_stop" if external_stop.is_set() else "requested"
                        break
                    self._set_run_state("running", reason="resumed", dispatches=dispatches)
                if max_dispatches is not None and dispatches >= max_dispatches:
                    reason = "max_dispatches"
                    break
                goal, next_wake = self._select_runnable()
                if goal is None:
                    if (self.idle_hook is not None
                            and time.monotonic() - last_idle_hook >= self.idle_hook_interval):
                        self._set_run_state("resting", reason="idle_reflection",
                                            dispatches=dispatches)
                        reflected = self.idle_hook()
                        last_idle_hook = time.monotonic()
                        self._renew_lease()
                        if reflected:
                            self._set_run_state("running", reason="reflection_completed",
                                                dispatches=dispatches)
                            continue
                    if not wait:
                        status, reason = "idle", "no_runnable_goals"
                        break
                    self._set_run_state("idle", reason="no_runnable_goals", dispatches=dispatches)
                    self._renew_lease()
                    delay = self.poll_interval if next_wake is None else min(self.poll_interval, max(0.01, next_wake))
                    self._sleep(delay)
                    continue
                self._set_run_state("dispatching", goal_id=goal.goal_id, dispatches=dispatches)
                result = self.runner(goal.goal_id, cancel_check=self._should_stop_dispatch)
                self._checkpoint_dispatch(goal, result)
                dispatches += 1
                self._renew_lease()
                self._set_run_state("running", reason=result.termination_reason,
                                    dispatches=dispatches)
            else:
                reason = "external_stop"
            if status != "idle":
                status = "paused" if self._control() == "pause" else "stopped"
            return {"run_id": self._run_id, "status": status,
                    "dispatches": dispatches, "reason": reason,
                    "dispatch_scope": self.dispatch_scope}
        except Exception:
            status, reason = "faulted", "exception"
            raise
        finally:
            try:
                self._set_run_state(status, reason=reason, dispatches=dispatches)
                self._release_lease()
            except (StateVersionConflict, SchedulerLeaseHeld):
                pass


def request_scheduler_control(store: SQLiteStore, command: str) -> dict[str, object]:
    if command not in {"run", "pause", "stop"}:
        raise ValueError("command must be run, pause, or stop")
    found = store.get_state(PersistentGoalScheduler.CONTROL_KEY)
    _current, version = found if found else ({}, 0)
    value = {"command": command, "requested_at": datetime.now(timezone.utc).isoformat(),
             "source": "cli"}
    store.update_state(PersistentGoalScheduler.CONTROL_KEY, value,
        event_type=f"scheduler.{command}_requested", event_payload=value,
        expected_version=version)
    return value


def scheduler_status(store: SQLiteStore) -> dict[str, object]:
    def value(key: str) -> object | None:
        found = store.get_state(key)
        return found[0] if found else None

    goals = GoalManager(store).list()
    return {"run": value(PersistentGoalScheduler.RUN_KEY),
            "control": value(PersistentGoalScheduler.CONTROL_KEY),
            "lease": value(PersistentGoalScheduler.LEASE_KEY),
            "checkpoint": value(PersistentGoalScheduler.CHECKPOINT_KEY),
            "eligible_goal_ids": [goal.goal_id for goal in goals
                                  if goal.status in {GoalStatus.PENDING, GoalStatus.IN_PROGRESS,
                                                     GoalStatus.WAITING}],
            "blocked_goal_ids": [goal.goal_id for goal in goals
                                 if goal.status in {GoalStatus.PAUSED, GoalStatus.FAILED,
                                                    GoalStatus.AWAITING_CONFIRMATION}]}
