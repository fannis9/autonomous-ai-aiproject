"""Goal lifecycle and restart-resume acceptance tests."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from autonomous_ai.goals import (DemoGoalRunner, GoalControlGoalIdConflict,
    GoalControlIdempotencyConflict, GoalControlInvalidRequest,
    GoalControlInvalidTransition, GoalControlPreconditionFailed,
    GoalKind, GoalManager, GoalStatus, InvalidGoalTransition)
from autonomous_ai.store import SQLiteStore


class GoalManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "agent.sqlite3"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_note_kind_priority_survives_reopen(self):
        with SQLiteStore(self.db_path) as store:
            goal = GoalManager(store).create("note", "Create one note", kind=GoalKind.NOTE)
            self.assertEqual(80, goal.priority)
        with SQLiteStore(self.db_path) as store:
            restored = GoalManager(store).get("note")
            self.assertEqual(GoalKind.NOTE, restored.kind)
            self.assertEqual(80, restored.priority)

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

    def test_checked_create_is_durable_idempotent_and_keeps_original_result(self) -> None:
        request_id = str(uuid4())
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            first = goals.create_checked("dashboard-goal", "Dashboard task",
                request_id=request_id, max_cycles=2, max_tool_calls=0)
            self.assertEqual("accepted", first["status"])
            self.assertEqual(1, first["version"])
            self.assertEqual(0, first["max_tool_calls"])
            self.assertEqual(request_id, first["event_id"])

            goals.transition("dashboard-goal", GoalStatus.IN_PROGRESS,
                             command_id="later-change")

        with SQLiteStore(self.db_path) as reopened:
            goals = GoalManager(reopened)
            replay = goals.create_checked("dashboard-goal", "Dashboard task",
                request_id=request_id, max_cycles=2, max_tool_calls=0)
            self.assertEqual("replayed", replay["status"])
            self.assertEqual("accepted", replay["original_status"])
            self.assertEqual(1, replay["version"])
            self.assertEqual(2, len(reopened.list_events()))

            with self.assertRaises(GoalControlIdempotencyConflict):
                goals.create_checked("different-goal", "Dashboard task",
                    request_id=request_id, max_cycles=2, max_tool_calls=0)
            with self.assertRaises(GoalControlIdempotencyConflict):
                goals.create_checked("dashboard-goal", "Changed payload",
                    request_id=request_id, max_cycles=2, max_tool_calls=0)
            with self.assertRaises(GoalControlGoalIdConflict):
                goals.create_checked("dashboard-goal", "Changed payload",
                    request_id=str(uuid4()), max_cycles=2, max_tool_calls=0)

    def test_goal_list_ignores_dashboard_receipt_namespace(self) -> None:
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create_checked("listed-goal", "Listed task",
                request_id=str(uuid4()), max_cycles=2, max_tool_calls=0)
            self.assertEqual(["listed-goal"], [goal.goal_id for goal in goals.list()])

    def test_goal_list_includes_only_canonical_note_workflow_aggregates(self) -> None:
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            workflow_id = str(uuid4())
            workflow_goal_id, workflow_record = goals.build_note_workflow_state(workflow_id)
            store.update_state(f"goal:{workflow_goal_id}", workflow_record,
                event_type="test.authorized_note_workflow", event_payload={})
            for key, goal_id, kind in (
                ("goal:note-workflow:not-a-uuid", "note-workflow:not-a-uuid", "note_workflow"),
                (f"goal:note-workflow:{str(uuid4()).upper()}", "note-workflow:mismatch", "note_workflow"),
                (f"goal:note-workflow:{str(uuid4())}:child", "note-workflow:child", "note_workflow"),
                (f"goal:dashboard-control-receipt:{uuid4()}", "receipt-correlation", "note_workflow"),
            ):
                store.update_state(key, {**workflow_record, "goal_id": goal_id, "kind": kind},
                    event_type="test.nested_goal_namespace", event_payload={})
            listed = goals.list()
            self.assertEqual([workflow_goal_id], [goal.goal_id for goal in listed])
            self.assertEqual(GoalKind.NOTE_WORKFLOW, listed[0].kind)

    def test_checked_create_noop_and_request_id_validation(self) -> None:
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("existing", "Same goal")
            no_op = goals.create_checked("existing", "Same goal",
                request_id=str(uuid4()))
            self.assertEqual("no_op", no_op["status"])
            self.assertEqual(1, no_op["version"])
            for invalid in ("", "NOT-A-UUID", str(uuid4()).upper()):
                with self.subTest(request_id=invalid), self.assertRaises(GoalControlInvalidRequest):
                    goals.create_checked("new-goal", "Task", request_id=invalid)
            with self.assertRaises(GoalControlInvalidRequest):
                goals.create_checked("contains space", "Task", request_id=str(uuid4()))

    def test_checked_pause_cancel_preconditions_noops_and_replay(self) -> None:
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            created = goals.create("controlled", "Control me")
            request_id = str(uuid4())
            paused = goals.pause_checked("controlled", request_id=request_id,
                expected_version=created.version, expected_status=GoalStatus.PENDING)
            self.assertEqual("accepted", paused["status"])
            self.assertEqual(GoalStatus.PAUSED.value, paused["goal_status"])
            replay = goals.pause_checked("controlled", request_id=request_id,
                expected_version=created.version, expected_status=GoalStatus.PENDING)
            self.assertEqual("replayed", replay["status"])
            self.assertEqual(paused["version"], replay["version"])

            paused_goal = goals.get("controlled")
            no_op = goals.pause_checked("controlled", request_id=str(uuid4()),
                expected_version=paused_goal.version, expected_status=GoalStatus.PAUSED)
            self.assertEqual("no_op", no_op["status"])
            self.assertEqual(paused_goal.version, no_op["version"])

            cancelled = goals.cancel_checked("controlled", request_id=str(uuid4()),
                expected_version=paused_goal.version, expected_status=GoalStatus.PAUSED)
            self.assertEqual("accepted", cancelled["status"])
            cancelled_again = goals.cancel_checked("controlled", request_id=str(uuid4()),
                expected_version=cancelled["version"], expected_status=GoalStatus.CANCELLED)
            self.assertEqual("no_op", cancelled_again["status"])
            with self.assertRaises(GoalControlPreconditionFailed):
                goals.pause_checked("controlled", request_id=str(uuid4()),
                    expected_version=paused_goal.version, expected_status=GoalStatus.PAUSED)

    def test_checked_wake_requires_due_waiting_goal_and_uses_woken_event(self) -> None:
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("wakeable", "Wake me")
            goals.transition("wakeable", GoalStatus.IN_PROGRESS, command_id="start")
            future = goals.wait_until("wakeable", datetime.now(timezone.utc) + timedelta(minutes=5),
                                      command_id="future-wait")
            event_count = len(store.list_events())
            with self.assertRaises(GoalControlInvalidTransition):
                goals.wake_checked("wakeable", request_id=str(uuid4()),
                    expected_version=future.version, expected_status=GoalStatus.WAITING)
            self.assertEqual(event_count, len(store.list_events()))

            goals.wake("wakeable", command_id="test-force-ready", force=True)
            due = goals.wait_until("wakeable", datetime.now(timezone.utc) - timedelta(seconds=1),
                                   command_id="due-wait")
            result = goals.wake_checked("wakeable", request_id=str(uuid4()),
                expected_version=due.version, expected_status=GoalStatus.WAITING)
            self.assertEqual("accepted", result["status"])
            self.assertEqual(GoalStatus.IN_PROGRESS.value, result["goal_status"])
            self.assertEqual("goal.woken", store.list_events()[-1].event_type)
            with self.assertRaises(GoalControlInvalidTransition):
                goals.wake_checked("wakeable", request_id=str(uuid4()),
                    expected_version=result["version"], expected_status=GoalStatus.IN_PROGRESS)


if __name__ == "__main__":
    unittest.main()
