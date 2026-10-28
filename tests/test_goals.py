"""Goal lifecycle and restart-resume acceptance tests."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from autonomous_ai.goals import DemoGoalRunner, GoalManager, GoalStatus, InvalidGoalTransition
from autonomous_ai.store import SQLiteStore


class GoalManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "agent.sqlite3"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_goal_transition_rules_and_idempotent_creation(self) -> None:
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            created = goals.create("g1", "Simulated task")
            self.assertEqual(GoalStatus.PENDING, created.status)
            self.assertEqual(created, goals.create("g1", "Simulated task"))
            with self.assertRaises(InvalidGoalTransition):
                goals.transition("g1", GoalStatus.COMPLETED, command_id="invalid")
            self.assertEqual(1, len(store.list_events()))

    def test_restarting_runner_does_not_repeat_completed_step(self) -> None:
        calls: list[str] = []
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("g1", "Simulated task")
            goals.transition("g1", GoalStatus.IN_PROGRESS, command_id="start")
            calls.append("step-a")  # Simulate side effect before process crash.
            goals.complete_step("g1", "step-a", command_id="step-step-a")

        with SQLiteStore(self.db_path) as reopened:
            result = DemoGoalRunner(GoalManager(reopened)).run("g1", ("step-a", "step-b"), calls.append)
            self.assertEqual(GoalStatus.COMPLETED, result.status)
            self.assertEqual(("step-a", "step-b"), result.completed_steps)
            self.assertEqual(1, calls.count("step-a"))
            self.assertEqual(1, calls.count("step-b"))

    def test_backup_recovers_goal_state_and_event_provenance(self) -> None:
        backup_path = Path(self.temp_dir.name) / "goal-backup.sqlite3"
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("g1", "Persist me")
            goals.transition("g1", GoalStatus.IN_PROGRESS, command_id="start")
            store.backup_to(backup_path)
        with SQLiteStore(backup_path) as restored:
            self.assertEqual(GoalStatus.IN_PROGRESS, GoalManager(restored).get("g1").status)
            self.assertEqual(["goal.created", "goal.in_progress"], [event.event_type for event in restored.list_events()])

    def test_goal_deadline_and_resource_budgets_survive_state_updates(self) -> None:
        deadline = datetime.now(timezone.utc) + timedelta(minutes=5)
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            created = goals.create("budgeted", "Deadline goal", max_cycles=3, max_tool_calls=1,
                                   deadline_at=deadline)
            goals.transition("budgeted", GoalStatus.IN_PROGRESS, command_id="start")
            updated = goals.consume_cycle("budgeted", command_id="cycle-1")
            self.assertEqual(deadline.isoformat(), updated.deadline_at)
            self.assertEqual(3, updated.max_cycles)
            self.assertEqual(1, updated.cycles_used)
            self.assertEqual(created.priority, updated.priority)
            with self.assertRaisesRegex(ValueError, "timezone"):
                goals.create("naive", "Naive deadline", deadline_at=datetime.now())

    def test_crash_after_side_effect_is_verified_without_reexecution(self) -> None:
        side_effects: set[str] = set()
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("g2", "Crash-window task")
            goals.transition("g2", GoalStatus.IN_PROGRESS, command_id="start")
            store.update_state("goal:g2:step:step-a", {"status": "prepared"},
                               event_type="step.prepared", event_payload={"step_id": "step-a"},
                               expected_version=0, event_id="goal:g2:step:step-a:prepared")
            side_effects.add("step-a")  # Process crashes before persisting success.

        with SQLiteStore(self.db_path) as reopened:
            def execute(step_id: str) -> None:
                self.assertNotIn(step_id, side_effects, "uncertain completed action was replayed")
                side_effects.add(step_id)

            result = DemoGoalRunner(GoalManager(reopened)).run(
                "g2", ("step-a", "step-b"), execute, verify=lambda step_id: step_id in side_effects)
            self.assertEqual(GoalStatus.COMPLETED, result.status)
            self.assertEqual({"step-a", "step-b"}, side_effects)
            event_types = [event.event_type for event in reopened.list_events()]
            self.assertIn("step.recovered_verified", event_types)

    def test_uncertain_action_is_retried_only_after_negative_verification(self) -> None:
        attempts: list[str] = []
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("g3", "Retry task")
            goals.transition("g3", GoalStatus.IN_PROGRESS, command_id="start")
            store.update_state("goal:g3:step:step-a", {"status": "prepared"},
                               event_type="step.prepared", event_payload={"step_id": "step-a"},
                               expected_version=0, event_id="goal:g3:step:step-a:prepared")
        with SQLiteStore(self.db_path) as reopened:
            result = DemoGoalRunner(GoalManager(reopened)).run("g3", ("step-a",), attempts.append, verify=lambda _: False)
            self.assertEqual(GoalStatus.COMPLETED, result.status)
            self.assertEqual(["step-a"], attempts)


if __name__ == "__main__":
    unittest.main()
