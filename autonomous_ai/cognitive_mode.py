"""Desktop-free observation boundary for cognitive-only goal advancement."""

from __future__ import annotations

import json
from typing import Callable

from .goals import Goal


class CognitiveOnlyCancelled(RuntimeError):
    """Raised before observation when cognitive-only dispatch has been cancelled."""


class DurableGoalMetadataObserver:
    """Expose bounded durable goal metadata without reading the screen or filesystem."""

    def observe(self, goal: Goal, *,
                cancel_check: Callable[[], bool] | None = None) -> tuple[str, str]:
        if cancel_check is not None and cancel_check():
            raise CognitiveOnlyCancelled("cognitive-only observation cancelled")
        document = {
            "schema_version": 1,
            "goal_id": goal.goal_id,
            "status": goal.status.value,
            "kind": goal.kind.value,
            "priority": goal.priority,
            "version": goal.version,
            "completed_step_count": len(goal.completed_steps),
            "cycles": {"used": goal.cycles_used, "limit": goal.max_cycles,
                       "remaining": max(0, goal.max_cycles - goal.cycles_used)},
            "tool_calls": {"used": goal.tool_calls_used,
                           "limit": goal.max_tool_calls,
                           "remaining": max(0, goal.max_tool_calls - goal.tool_calls_used)},
            "wake_at": goal.wake_at,
            "deadline_at": goal.deadline_at,
            "desktop_observation": False,
            "available_tools": 0,
        }
        return ("durable_goal_metadata",
                "[Durable goal metadata; no desktop observation or tool access]\n"
                + json.dumps(document, ensure_ascii=False,
                             sort_keys=True, separators=(",", ":")))
