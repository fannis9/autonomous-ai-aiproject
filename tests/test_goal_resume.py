import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from autonomous_ai.goals import (
    DemoGoalRunner, GoalControlInvalidRequest, GoalControlInvalidTransition,
    GoalControlPreconditionFailed, GoalManager, GoalStatus,
)
from autonomous_ai.store import SQLiteStore


class CheckedGoalResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "agent.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def test_reopen_resume_preserves_progress_and_does_not_repeat_step(self):
        calls = ["step-a"]
        with SQLiteStore(self.database) as store:
            goals = GoalManager(store)
            goals.create("long-goal", "Long goal", max_cycles=4, max_tool_calls=2)
            goals.transition("long-goal", GoalStatus.IN_PROGRESS, command_id="start")
            goals.complete_step("long-goal", "step-a", command_id="step-a")
            goals.consume_cycle("long-goal", command_id="cycle-one")
            goals.consume_tool_call("long-goal", command_id="tool-one")
            paused = goals.transition("long-goal", GoalStatus.PAUSED, command_id="pause")
            version = paused.version

        request_id = str(uuid4())
        with SQLiteStore(self.database) as reopened:
            goals = GoalManager(reopened)
            receipt = goals.resume_checked("long-goal", request_id=request_id,
                expected_version=version, expected_status="paused", human_confirmed=True)
            self.assertEqual(("accepted", "in_progress"),
                             (receipt["status"], receipt["goal_status"]))
            resumed = goals.get("long-goal")
            self.assertEqual((1, 1, ("step-a",)),
                (resumed.cycles_used, resumed.tool_calls_used, resumed.completed_steps))
            completed = DemoGoalRunner(goals).run(
                "long-goal", ("step-a", "step-b"), calls.append)
            self.assertEqual(GoalStatus.COMPLETED, completed.status)
            self.assertEqual(1, calls.count("step-a"))
            self.assertEqual(1, calls.count("step-b"))
            replay = goals.resume_checked("long-goal", request_id=request_id,
                expected_version=version, expected_status="paused", human_confirmed=True)
            self.assertEqual("replayed", replay["status"])

    def test_stale_and_unconfirmed_resume_fail_without_state_change(self):
        with SQLiteStore(self.database) as store:
            goals = GoalManager(store)
            goals.create("paused", "Paused")
            goals.transition("paused", GoalStatus.IN_PROGRESS, command_id="start")
            paused = goals.transition("paused", GoalStatus.PAUSED, command_id="pause")
            with self.assertRaises(GoalControlInvalidRequest):
                goals.resume_checked("paused", request_id=str(uuid4()),
                    expected_version=paused.version, expected_status="paused",
                    human_confirmed=False)
            with self.assertRaises(GoalControlPreconditionFailed):
                goals.resume_checked("paused", request_id=str(uuid4()),
                    expected_version=paused.version - 1, expected_status="paused",
                    human_confirmed=True)
            self.assertEqual(GoalStatus.PAUSED, goals.get("paused").status)

    def test_uncertain_action_and_live_runtime_lease_block_resume(self):
        with SQLiteStore(self.database) as store:
            goals = GoalManager(store)
            goals.create("failed", "Failed")
            goals.transition("failed", GoalStatus.IN_PROGRESS, command_id="start")
            failed = goals.transition("failed", GoalStatus.FAILED, command_id="fail")
            store.update_state("runtime:failed", {"goal_id": "failed",
                "last_action": {"action_id": str(uuid4()), "status": "uncertain"}},
                event_type="test.runtime", event_payload={"goal_id": "failed"},
                expected_version=0)
            with self.assertRaises(GoalControlInvalidTransition):
                goals.resume_checked("failed", request_id=str(uuid4()),
                    expected_version=failed.version, expected_status="failed",
                    human_confirmed=True)

            goals.create("leased", "Leased")
            goals.transition("leased", GoalStatus.IN_PROGRESS, command_id="start")
            paused = goals.transition("leased", GoalStatus.PAUSED, command_id="pause")
            import time
            store.update_state("runtime-lease:leased", {"goal_id": "leased",
                "owner": "runtime-worker", "expires_at": time.time() + 60},
                event_type="test.lease", event_payload={"goal_id": "leased"},
                expected_version=0)
            with self.assertRaises(GoalControlPreconditionFailed):
                goals.resume_checked("leased", request_id=str(uuid4()),
                    expected_version=paused.version, expected_status="paused",
                    human_confirmed=True)

    def test_only_paused_or_failed_are_resumable(self):
        with SQLiteStore(self.database) as store:
            goals = GoalManager(store)
            goal = goals.create("pending", "Pending")
            with self.assertRaises(GoalControlInvalidTransition):
                goals.resume_checked("pending", request_id=str(uuid4()),
                    expected_version=goal.version, expected_status="pending",
                    human_confirmed=True)


if __name__ == "__main__":
    unittest.main()
