"""Explicit goal lifecycle and restart-safe demo runner."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from datetime import datetime, timezone
from typing import Any, Callable

from .store import SQLiteStore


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
    COMMITMENT = "commitment"
    SYSTEM_MAINTENANCE = "system_maintenance"
    EXPLORATION = "exploration"


DEFAULT_PRIORITIES = {
    GoalKind.COMMITMENT: 100,
    GoalKind.USER_TASK: 80,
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
    def __init__(self, store: SQLiteStore):
        self.store = store

    @staticmethod
    def _key(goal_id: str) -> str:
        return f"goal:{goal_id}"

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
        goals = [self._decode(data, version) for _key, data, version in self.store.list_states(prefix="goal:")
                 if isinstance(data, dict) and "goal_id" in data]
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
