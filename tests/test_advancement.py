from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from autonomous_ai.advancement import project_goal_advancement
from autonomous_ai.goals import Goal, GoalKind, GoalStatus


class GoalAdvancementProjectionTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)

    def _goal(self, goal_id: str, status: GoalStatus, *, priority: int = 80,
              cycles_used: int = 0, max_cycles: int = 5,
              tool_calls_used: int = 0, max_tool_calls: int = 1,
              wake_at: str | None = None, deadline_at: str | None = None) -> Goal:
        return Goal(goal_id, "PRIVATE GOAL TITLE", status, (), 1,
                    GoalKind.USER_TASK, priority, max_cycles, max_tool_calls,
                    cycles_used, tool_calls_used, self.now.isoformat(),
                    wake_at, deadline_at)

    @staticmethod
    def _lifecycle(*, lifecycle_active=True, scheduler_active=True,
                   lifecycle_status="running", scheduler_status="idle",
                   lifecycle_command="run", scheduler_command="run",
                   dispatch_scope=None):
        return {"run": {"status": lifecycle_status},
                "control": {"command": lifecycle_command},
                "lease": {"active": lifecycle_active},
                "scheduler": {"run": {"status": scheduler_status,
                                        "dispatch_scope": dispatch_scope},
                              "control": {"command": scheduler_command},
                              "lease": {"active": scheduler_active}}}

    def test_priority_budget_and_permission_projection_is_content_free(self):
        goals = [self._goal("low", GoalStatus.PENDING, priority=20),
                 self._goal("high", GoalStatus.IN_PROGRESS, priority=90,
                            cycles_used=2, max_cycles=5,
                            tool_calls_used=1, max_tool_calls=1),
                 self._goal("confirm", GoalStatus.AWAITING_CONFIRMATION,
                            priority=100)]
        result = project_goal_advancement(goals, self._lifecycle(), now=self.now)
        self.assertEqual(("ready", "runnable_goal_available", 2),
                         (result["state"], result["reason"], result["runnable_count"]))
        self.assertEqual("high", result["focus_goal"]["goal_id"])
        self.assertEqual({"used": 2, "limit": 5, "remaining": 3},
                         result["focus_goal"]["cycles"])
        self.assertEqual({"used": 1, "limit": 1, "remaining": 0},
                         result["focus_goal"]["tool_calls"])
        self.assertFalse(result["boundaries"]["tool_budget_is_permission"])
        self.assertTrue(result["boundaries"]["action_confirmation_required"])
        self.assertNotIn("PRIVATE", repr(result))

    def test_inactive_lease_overrides_stale_running_status(self):
        result = project_goal_advancement(
            [self._goal("ready", GoalStatus.PENDING)],
            self._lifecycle(lifecycle_active=False), now=self.now)
        self.assertEqual(("offline", "lifecycle_lease_inactive", 1),
                         (result["state"], result["reason"], result["runnable_count"]))

    def test_wait_confirmation_pause_failure_deadline_and_budget_are_distinct(self):
        future = (self.now + timedelta(hours=2)).isoformat()
        past = (self.now - timedelta(seconds=1)).isoformat()
        goals = [self._goal("wait", GoalStatus.WAITING, wake_at=future),
                 self._goal("confirm", GoalStatus.AWAITING_CONFIRMATION),
                 self._goal("pause", GoalStatus.PAUSED),
                 self._goal("failed", GoalStatus.FAILED),
                 self._goal("deadline", GoalStatus.PENDING, deadline_at=past),
                 self._goal("budget", GoalStatus.IN_PROGRESS,
                            cycles_used=2, max_cycles=2)]
        result = project_goal_advancement(goals, self._lifecycle(), now=self.now)
        self.assertEqual(("waiting", "waiting_for_wake_time", future),
                         (result["state"], result["reason"], result["next_wake_at"]))
        counts = result["blocked_counts"]
        self.assertEqual((1, 1, 1, 1, 1, 1),
                         (counts["waiting_until"], counts["requires_confirmation"],
                          counts["paused"], counts["failed"],
                          counts["deadline_expired"], counts["budget_exhausted"]))

    def test_pause_and_stop_controls_override_runnable_goals(self):
        goal = self._goal("ready", GoalStatus.PENDING)
        paused = project_goal_advancement(
            [goal], self._lifecycle(lifecycle_command="pause"), now=self.now)
        stopped = project_goal_advancement(
            [goal], self._lifecycle(scheduler_command="stop"), now=self.now)
        self.assertEqual(("paused", "lifecycle_paused"),
                         (paused["state"], paused["reason"]))
        self.assertEqual(("stopped", "scheduler_stopped"),
                         (stopped["state"], stopped["reason"]))

    def test_malformed_or_missing_wait_time_fails_closed(self):
        goals = [self._goal("missing", GoalStatus.WAITING),
                 self._goal("malformed", GoalStatus.WAITING,
                            wake_at="not-a-timestamp")]
        result = project_goal_advancement(goals, self._lifecycle(), now=self.now)
        self.assertEqual((0, 2, "idle"),
                         (result["runnable_count"],
                          result["blocked_counts"]["invalid"], result["state"]))

    def test_manual_actions_scope_never_reports_automatic_readiness(self):
        goals = [self._goal("ready", GoalStatus.PENDING, max_tool_calls=0),
                 self._goal("due", GoalStatus.WAITING, max_tool_calls=1,
                            wake_at=(self.now - timedelta(seconds=1)).isoformat())]
        result = project_goal_advancement(goals,
            self._lifecycle(dispatch_scope="manual_actions_only"), now=self.now)
        self.assertEqual(("idle", "automatic_dispatch_disabled", 0,
                          "manual_actions_only"),
                         (result["state"], result["reason"],
                          result["runnable_count"], result["dispatch_scope"]))
        self.assertFalse(result["boundaries"]["automatic_goal_dispatch"])

    def test_zero_tool_scope_counts_only_zero_tool_goals_as_runnable(self):
        goals = [self._goal("tool", GoalStatus.PENDING, priority=100,
                            max_tool_calls=1),
                 self._goal("cognitive", GoalStatus.PENDING, priority=50,
                            max_tool_calls=0)]
        result = project_goal_advancement(goals,
            self._lifecycle(dispatch_scope="zero_tool_only"), now=self.now)
        self.assertEqual(("ready", 1, "cognitive"),
                         (result["state"], result["runnable_count"],
                          result["focus_goal"]["goal_id"]))


if __name__ == "__main__":
    unittest.main()
