"""Tests for persistent priority dispatch without implicit resumption."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from autonomous_ai.goals import GoalKind, GoalManager, GoalStatus
from autonomous_ai.note_workflows import NoteWorkflowRepository
from autonomous_ai.notes import WorkspaceCreateNoteTool
from autonomous_ai.runtime import RuntimeResult
from autonomous_ai.scheduler import (PersistentGoalScheduler, SchedulerLeaseHeld,
                                     request_scheduler_control, scheduler_status)
from autonomous_ai.store import SQLiteStore


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "scheduler.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def result(goals, goal_id, reason="dispatch_cycle_limit"):
        goal = goals.get(goal_id)
        if goal.status == GoalStatus.PENDING:
            goal = goals.transition(goal_id, GoalStatus.IN_PROGRESS,
                                    command_id=f"runner-start-{goal.version}")
        goal = goals.consume_cycle(goal_id, command_id=f"runner-cycle-{goal.cycles_used + 1}")
        return RuntimeResult(goal_id, goal.status.value, goal.cycles_used,
                             goal.tool_calls_used, termination_reason=reason)

    def test_dispatches_highest_priority_eligible_goal_only(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("explore", "Explore", kind=GoalKind.EXPLORATION)
            goals.create("commit", "Commitment", kind=GoalKind.COMMITMENT)
            calls = []

            def runner(goal_id, *, cancel_check):
                calls.append(goal_id)
                self.assertFalse(cancel_check())
                return self.result(goals, goal_id)

            result = PersistentGoalScheduler(store, goals, runner).run(
                wait=False, max_dispatches=1)
            self.assertEqual(["commit"], calls)
            self.assertEqual(1, result["dispatches"])
            self.assertEqual("commit", scheduler_status(store)["checkpoint"]["goal_id"])

    def test_scheduler_dispatches_authorized_note_workflow_goal(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            notes_root = Path(self.temp.name) / "notes"
            note_tool = WorkspaceCreateNoteTool(store, notes_root)
            source_id = str(uuid4())
            source_args = {"filename": "source.md", "content": "Authorized source for summary."}
            written = note_tool.execute(source_args, action_id=source_id,
                                        cancel_check=lambda: False)
            self.assertTrue(note_tool.verify(source_args, written))
            workflows = NoteWorkflowRepository(store, notes_root)
            workflow_id = str(uuid4())
            selected = workflows.select_source_checked(
                workflow_id, source_id, request_id=str(uuid4()))["workflow"]
            workflows.authorize_source_checked(workflow_id, request_id=str(uuid4()),
                expected_version=selected["version"], source_sha256=selected["source_sha256"],
                local_model="fixture", confirmed=True)
            goal_id = "note-workflow:" + workflow_id
            dispatched = []

            def runner(dispatched_goal_id, *, cancel_check):
                self.assertEqual(goal_id, dispatched_goal_id)
                self.assertEqual("source_authorized", workflows.get(workflow_id)["state"])
                dispatched.append(dispatched_goal_id)
                return self.result(goals, dispatched_goal_id)

            result = PersistentGoalScheduler(store, goals, runner).run(
                wait=False, max_dispatches=1)
            self.assertEqual([goal_id], dispatched)
            self.assertEqual(1, result["dispatches"])
            self.assertEqual(goal_id, scheduler_status(store)["checkpoint"]["goal_id"])

    def test_paused_failed_and_approval_gated_goals_are_never_auto_resumed(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            for goal_id, status in (("paused", GoalStatus.PAUSED),
                                    ("failed", GoalStatus.FAILED),
                                    ("approval", GoalStatus.AWAITING_CONFIRMATION)):
                goals.create(goal_id, goal_id)
                if status == GoalStatus.PAUSED:
                    goals.transition(goal_id, status, command_id=f"{goal_id}-status")
                else:
                    goals.transition(goal_id, GoalStatus.IN_PROGRESS,
                                     command_id=f"{goal_id}-start")
                    goals.transition(goal_id, status, command_id=f"{goal_id}-status")
            calls = []
            result = PersistentGoalScheduler(store, goals,
                lambda goal_id, *, cancel_check: calls.append(goal_id)).run(wait=False)
            self.assertEqual([], calls)
            self.assertEqual("idle", result["status"])
            self.assertCountEqual(["paused", "failed", "approval"],
                                  scheduler_status(store)["blocked_goal_ids"])

    def test_only_unexecutable_unclaimed_approval_is_requeued_for_fresh_proposal(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            unexec = goals.create("unexec", "Needs a fresh proposal")
            goals.transition(unexec.goal_id, GoalStatus.IN_PROGRESS, command_id="unexec-start")
            goals.transition(unexec.goal_id, GoalStatus.AWAITING_CONFIRMATION, command_id="unexec-wait")
            claimed = goals.create("claimed", "Must remain for review")
            goals.transition(claimed.goal_id, GoalStatus.IN_PROGRESS, command_id="claimed-start")
            goals.transition(claimed.goal_id, GoalStatus.AWAITING_CONFIRMATION, command_id="claimed-wait")
            for goal_id, action_id, state in (("unexec", "action-unexec", "unexecutable"),
                                               ("claimed", "action-claimed", "uncertain")):
                store.update_state(f"runtime:{goal_id}", {"goal_id": goal_id,
                    "last_action": {"action_id": action_id,
                                    "status": "approval_unexecutable" if state == "unexecutable" else "uncertain"}},
                    event_type="test.runtime_action", event_payload={})
                store.update_state(f"action-approval:{action_id}", {"action_id": action_id,
                    "status": state}, event_type="test.approval", event_payload={})
            scheduler = PersistentGoalScheduler(store, goals,
                lambda goal_id, *, cancel_check: self.result(goals, goal_id), poll_interval=0.001)
            selected, _ = scheduler._select_runnable()
            self.assertEqual("unexec", selected.goal_id)
            self.assertEqual(GoalStatus.IN_PROGRESS, goals.get("unexec").status)
            self.assertEqual(GoalStatus.AWAITING_CONFIRMATION, goals.get("claimed").status)

    def test_due_waiting_goal_is_woken_but_future_wait_does_not_block_other_work(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("future", "Future high priority", priority=100)
            goals.transition("future", GoalStatus.IN_PROGRESS, command_id="future-start")
            goals.wait_until("future", datetime.now(timezone.utc) + timedelta(minutes=5),
                             command_id="future-wait")
            goals.create("ready", "Ready lower priority", priority=50)
            calls = []

            def runner(goal_id, *, cancel_check):
                calls.append(goal_id)
                return self.result(goals, goal_id)

            PersistentGoalScheduler(store, goals, runner).run(wait=False, max_dispatches=1)
            self.assertEqual(["ready"], calls)
            self.assertEqual(GoalStatus.WAITING, goals.get("future").status)

            goals.wake("future", command_id="force-due", force=True)
            calls.clear()
            PersistentGoalScheduler(store, goals, runner).run(wait=False, max_dispatches=1)
            self.assertEqual(["future"], calls)

    def test_scheduler_restart_continues_persistent_in_progress_goal(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("restart", "Continue after scheduler restart", max_cycles=3)
            calls = []

            def runner(goal_id, *, cancel_check):
                calls.append(goal_id)
                return self.result(goals, goal_id)

            PersistentGoalScheduler(store, goals, runner).run(wait=False, max_dispatches=1)
            PersistentGoalScheduler(store, goals, runner).run(wait=False, max_dispatches=1)
            self.assertEqual(["restart", "restart"], calls)
            self.assertEqual(2, goals.get("restart").cycles_used)

    def test_unexpired_lease_prevents_a_second_scheduler(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            now = datetime.now(timezone.utc)
            store.update_state(PersistentGoalScheduler.LEASE_KEY,
                {"owner_id": "other", "run_id": "other-run", "heartbeat_at": now.isoformat(),
                 "expires_at": now.timestamp() + 60},
                event_type="test.lease", event_payload={"owner_id": "other"},
                expected_version=0)
            with self.assertRaises(SchedulerLeaseHeld):
                PersistentGoalScheduler(store, goals, lambda *_args, **_kwargs: None).run(wait=False)

    def test_new_parent_lifecycle_reclaims_orphaned_child_lease(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            old = PersistentGoalScheduler(store, goals, lambda *_args, **_kwargs: None,
                                           parent_run_id="old-parent")
            old._acquire_lease()
            store.update_state("autonomy:lease",
                {"owner": "new-owner", "run_id": "new-parent",
                 "expires_at": datetime.now(timezone.utc).timestamp() + 60},
                event_type="test.new_parent_acquired", event_payload={})
            new = PersistentGoalScheduler(store, goals, lambda *_args, **_kwargs: None,
                                           parent_run_id="new-parent")
            new._acquire_lease()
            try:
                lease = scheduler_status(store)["lease"]
                self.assertEqual("new-parent", lease["parent_run_id"])
                self.assertEqual(new._owner_id, lease["owner_id"])
            finally:
                new._release_lease()

    def test_stop_requested_during_dispatch_reaches_runtime_callback(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("stop", "Stop safely")
            callback_values = []

            def runner(goal_id, *, cancel_check):
                request_scheduler_control(store, "stop")
                callback_values.append(cancel_check())
                goal = goals.get(goal_id)
                return RuntimeResult(goal_id, goal.status.value, goal.cycles_used,
                                     goal.tool_calls_used, termination_reason="external_stop")

            result = PersistentGoalScheduler(store, goals, runner).run(wait=False)
            self.assertEqual([True], callback_values)
            self.assertEqual("requested", result["reason"])

    def test_idle_hook_can_create_work_before_scheduler_sleeps(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            calls = []
            hook_calls = []

            def idle_hook():
                hook_calls.append(True)
                goals.create("reflected", "Read-only reflected work", max_tool_calls=0)
                return True

            def runner(goal_id, *, cancel_check):
                calls.append(goal_id)
                return self.result(goals, goal_id)

            result = PersistentGoalScheduler(store, goals, runner,
                idle_hook=idle_hook, idle_hook_interval=0.001).run(
                    wait=False, max_dispatches=1)
            self.assertEqual([True], hook_calls)
            self.assertEqual(["reflected"], calls)
            self.assertEqual(1, result["dispatches"])

    def test_zero_tool_scope_skips_higher_priority_tool_capable_goals(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("tool-capable", "Must not dispatch", priority=100,
                         max_tool_calls=1)
            goals.create("cognitive", "Safe cognition", priority=50,
                         max_tool_calls=0)
            calls = []

            def runner(goal_id, *, cancel_check):
                calls.append(goal_id)
                return self.result(goals, goal_id)

            result = PersistentGoalScheduler(store, goals, runner,
                zero_tool_only=True).run(wait=False, max_dispatches=1)
            self.assertEqual(["cognitive"], calls)
            self.assertEqual("zero_tool_only", result["dispatch_scope"])
            self.assertEqual(GoalStatus.PENDING, goals.get("tool-capable").status)
            self.assertEqual("zero_tool_only",
                             scheduler_status(store)["run"]["dispatch_scope"])

    def test_zero_tool_scope_does_not_wake_or_mutate_tool_capable_goal(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goal = goals.create("tool-waiting", "Tool wait", priority=100,
                                max_tool_calls=1)
            goals.transition(goal.goal_id, GoalStatus.IN_PROGRESS,
                             command_id="tool-wait-start")
            waiting = goals.wait_until(goal.goal_id,
                datetime.now(timezone.utc) - timedelta(seconds=1),
                command_id="tool-wait-due")
            calls = []
            result = PersistentGoalScheduler(store, goals,
                lambda goal_id, *, cancel_check: calls.append(goal_id),
                zero_tool_only=True).run(wait=False)
            self.assertEqual([], calls)
            self.assertEqual("idle", result["status"])
            current = goals.get(goal.goal_id)
            self.assertEqual((GoalStatus.WAITING, waiting.version),
                             (current.status, current.version))

    def test_zero_tool_scope_requires_real_boolean(self):
        with SQLiteStore(self.db_path) as store:
            with self.assertRaises(ValueError):
                PersistentGoalScheduler(store, GoalManager(store),
                    lambda *_args, **_kwargs: None, zero_tool_only=1)

    def test_manual_actions_scope_never_dispatches_or_wakes_goals(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            pending = goals.create("pending-manual", "Do not dispatch", priority=100,
                                   max_tool_calls=0)
            waiting = goals.create("waiting-manual", "Do not wake", priority=90,
                                   max_tool_calls=1)
            goals.transition(waiting.goal_id, GoalStatus.IN_PROGRESS,
                             command_id="manual-wait-start")
            waiting = goals.wait_until(waiting.goal_id,
                datetime.now(timezone.utc) - timedelta(seconds=1),
                command_id="manual-wait-due")
            calls = []
            result = PersistentGoalScheduler(store, goals,
                lambda goal_id, *, cancel_check: calls.append(goal_id),
                manual_actions_only=True).run(wait=False)
            self.assertEqual([], calls)
            self.assertEqual(("idle", "manual_actions_only", 0),
                             (result["status"], result["dispatch_scope"],
                              result["dispatches"]))
            self.assertEqual((GoalStatus.PENDING, pending.version),
                             (goals.get(pending.goal_id).status,
                              goals.get(pending.goal_id).version))
            self.assertEqual((GoalStatus.WAITING, waiting.version),
                             (goals.get(waiting.goal_id).status,
                              goals.get(waiting.goal_id).version))
            self.assertEqual("manual_actions_only",
                             scheduler_status(store)["run"]["dispatch_scope"])

    def test_manual_actions_scope_uses_cooperative_sleep_without_dispatch(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("pending-manual", "Do not dispatch", max_tool_calls=0)
            runner_calls = []
            sleep_calls = []

            def cooperative_sleep(seconds):
                sleep_calls.append(seconds)
                request_scheduler_control(store, "stop")

            result = PersistentGoalScheduler(store, goals,
                lambda goal_id, *, cancel_check: runner_calls.append(goal_id),
                poll_interval=0.1, lease_seconds=1.0,
                manual_actions_only=True, sleep=cooperative_sleep).run(wait=True)
            self.assertEqual([], runner_calls)
            self.assertEqual([0.1], sleep_calls)
            self.assertEqual("manual_actions_only", result["dispatch_scope"])

    def test_manual_actions_scope_is_strict_and_mutually_exclusive(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            runner = lambda *_args, **_kwargs: None
            with self.assertRaises(ValueError):
                PersistentGoalScheduler(store, goals, runner,
                    manual_actions_only=1)
            with self.assertRaises(ValueError):
                PersistentGoalScheduler(store, goals, runner,
                    zero_tool_only=True, manual_actions_only=True)
            with self.assertRaises(ValueError):
                PersistentGoalScheduler(store, goals, runner,
                    manual_actions_only=True, idle_hook=lambda: False)


if __name__ == "__main__":
    unittest.main()
