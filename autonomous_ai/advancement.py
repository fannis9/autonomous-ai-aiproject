"""Privacy-safe projection of whether durable goals can advance right now."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from .goals import Goal, GoalStatus


_TERMINAL = {GoalStatus.COMPLETED, GoalStatus.CANCELLED,
             GoalStatus.BUDGET_EXHAUSTED}


def _utc(value: str | None) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _goal_view(goal: Goal, now: datetime) -> dict[str, Any]:
    cycle_remaining = max(0, goal.max_cycles - goal.cycles_used)
    tool_remaining = max(0, goal.max_tool_calls - goal.tool_calls_used)
    wake_at = _utc(goal.wake_at)
    deadline_at = _utc(goal.deadline_at)
    invalid_time = ((goal.wake_at is not None and wake_at is None)
                    or (goal.deadline_at is not None and deadline_at is None))
    deadline_expired = deadline_at is not None and deadline_at <= now
    if goal.status in {GoalStatus.COMPLETED, GoalStatus.CANCELLED}:
        readiness = "terminal"
    elif invalid_time or (goal.status == GoalStatus.WAITING and wake_at is None):
        readiness = "invalid"
    elif goal.status == GoalStatus.BUDGET_EXHAUSTED or cycle_remaining == 0:
        readiness = "budget_exhausted"
    elif deadline_expired:
        readiness = "deadline_expired"
    elif goal.status == GoalStatus.AWAITING_CONFIRMATION:
        readiness = "requires_confirmation"
    elif goal.status == GoalStatus.PAUSED:
        readiness = "paused"
    elif goal.status == GoalStatus.FAILED:
        readiness = "failed"
    elif goal.status == GoalStatus.WAITING and wake_at is not None and wake_at > now:
        readiness = "waiting_until"
    elif goal.status in {GoalStatus.PENDING, GoalStatus.IN_PROGRESS, GoalStatus.WAITING}:
        readiness = "runnable"
    else:
        readiness = "invalid"
    return {
        "goal_id": goal.goal_id,
        "status": goal.status.value,
        "kind": goal.kind.value,
        "version": goal.version,
        "priority": goal.priority,
        "readiness": readiness,
        "cycles": {"used": goal.cycles_used, "limit": goal.max_cycles,
                   "remaining": cycle_remaining},
        "tool_calls": {"used": goal.tool_calls_used,
                       "limit": goal.max_tool_calls,
                       "remaining": tool_remaining},
        "wake_at": wake_at.isoformat() if wake_at else None,
        "deadline_at": deadline_at.isoformat() if deadline_at else None,
    }


def project_goal_advancement(goals: Iterable[Goal], lifecycle: dict[str, Any], *,
                             now: datetime | None = None) -> dict[str, Any]:
    """Return a closed, content-free explanation of current advancement readiness."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    current = current.astimezone(timezone.utc)
    views = [_goal_view(goal, current) for goal in goals]
    views.sort(key=lambda item: (-item["priority"], item["goal_id"]))
    active_views = [item for item in views
                    if GoalStatus(item["status"]) not in _TERMINAL]
    runnable = [item for item in active_views if item["readiness"] == "runnable"]
    waiting = [item for item in active_views if item["readiness"] == "waiting_until"]
    counts = {name: sum(item["readiness"] == name for item in active_views)
              for name in ("runnable", "waiting_until", "requires_confirmation",
                           "paused", "failed", "deadline_expired",
                           "budget_exhausted", "invalid")}

    lifecycle_run = lifecycle.get("run") if isinstance(lifecycle.get("run"), dict) else {}
    lifecycle_control = (lifecycle.get("control")
                         if isinstance(lifecycle.get("control"), dict) else {})
    lifecycle_lease = (lifecycle.get("lease")
                       if isinstance(lifecycle.get("lease"), dict) else {})
    scheduler = lifecycle.get("scheduler") if isinstance(lifecycle.get("scheduler"), dict) else {}
    scheduler_run = scheduler.get("run") if isinstance(scheduler.get("run"), dict) else {}
    scheduler_control = (scheduler.get("control")
                         if isinstance(scheduler.get("control"), dict) else {})
    scheduler_lease = (scheduler.get("lease")
                       if isinstance(scheduler.get("lease"), dict) else {})
    lifecycle_active = lifecycle_lease.get("active") is True
    scheduler_active = scheduler_lease.get("active") is True
    dispatch_scope = (scheduler_run.get("dispatch_scope")
                      if scheduler_run.get("dispatch_scope")
                      in {"all_goals", "zero_tool_only", "manual_actions_only"}
                      else None)
    if dispatch_scope == "manual_actions_only":
        dispatchable = []
        dispatchable_waiting = []
    elif dispatch_scope == "zero_tool_only":
        dispatchable = [item for item in runnable
                        if item["tool_calls"]["limit"] == 0]
        dispatchable_waiting = [item for item in waiting
                                if item["tool_calls"]["limit"] == 0]
    else:
        dispatchable = runnable
        dispatchable_waiting = waiting

    if lifecycle_control.get("command") == "stop" or lifecycle_run.get("status") == "stopped":
        state, reason = "stopped", "lifecycle_stopped"
    elif lifecycle_control.get("command") == "pause" or lifecycle_run.get("status") == "paused":
        state, reason = "paused", "lifecycle_paused"
    elif not lifecycle_active:
        state, reason = "offline", "lifecycle_lease_inactive"
    elif scheduler_control.get("command") == "stop" or scheduler_run.get("status") == "stopped":
        state, reason = "stopped", "scheduler_stopped"
    elif scheduler_control.get("command") == "pause" or scheduler_run.get("status") == "paused":
        state, reason = "paused", "scheduler_paused"
    elif not scheduler_active:
        state, reason = "offline", "scheduler_lease_inactive"
    elif dispatch_scope == "manual_actions_only":
        state, reason = "idle", "automatic_dispatch_disabled"
    elif dispatchable:
        state, reason = "ready", "runnable_goal_available"
    elif dispatchable_waiting:
        state, reason = "waiting", "waiting_for_wake_time"
    elif counts["requires_confirmation"]:
        state, reason = "blocked", "confirmation_required"
    elif counts["paused"]:
        state, reason = "blocked", "goals_paused"
    elif counts["failed"]:
        state, reason = "blocked", "goals_failed"
    else:
        state, reason = "idle", "no_runnable_goals"

    next_wake = min((item["wake_at"] for item in dispatchable_waiting if item["wake_at"]),
                    default=None)
    return {
        "schema_version": 1,
        "state": state,
        "reason": reason,
        "lifecycle_active": lifecycle_active,
        "scheduler_active": scheduler_active,
        "dispatch_scope": dispatch_scope,
        "runnable_count": len(dispatchable),
        "active_goal_count": len(active_views),
        "blocked_counts": counts,
        "next_wake_at": next_wake,
        "focus_goal": (dispatchable[0] if dispatchable else active_views[0]
                       if active_views else None),
        "boundaries": {
            "priority_ordering": True,
            "cycle_budget_enforced": True,
            "tool_budget_enforced": True,
            "tool_budget_is_permission": False,
            "action_confirmation_required": True,
            "waiting_is_not_runnable_before_due": True,
            "pause_and_stop_gate_dispatch": True,
            "automatic_goal_dispatch": dispatch_scope != "manual_actions_only",
        },
    }
