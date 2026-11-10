"""Focused continuity projection tests against real disposable SQLite state."""

from dataclasses import asdict
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from autonomous_ai.continuity import GoalContinuityService, project_goal_continuity
from autonomous_ai.goals import GoalKind, GoalManager, GoalStatus
from autonomous_ai.store import SQLiteStore


class GoalContinuityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "continuity.sqlite"
        self.store = SQLiteStore(self.database)
        self.goals = GoalManager(self.store)
        self.goal_id = "continuity-" + str(uuid4())
        self.goals.create(self.goal_id, "Private task title secret")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def reopen(self):
        self.store.close()
        self.store = SQLiteStore(self.database)
        self.goals = GoalManager(self.store)

    def test_projection_uses_real_state_and_is_identical_after_reopen(self):
        self.goals.transition(self.goal_id, GoalStatus.IN_PROGRESS, command_id="begin")
        self.goals.complete_step(self.goal_id, "internal-step-id", command_id="step")
        before = project_goal_continuity(self.store, self.goal_id)
        self.assertEqual("in_progress", before.status)
        self.assertEqual("goal_step_recorded", before.last_completed)
        self.assertEqual("continue_goal", before.next_required_action)
        self.assertTrue(any(item.source == "event" for item in before.evidence))
        raw_before = (self.store.latest_event_sequence(), self.store.list_states())
        self.reopen()
        after = project_goal_continuity(self.store, self.goal_id)
        self.assertEqual(before, after)
        self.assertEqual(raw_before, (self.store.latest_event_sequence(), self.store.list_states()))
        rendered = json.dumps(asdict(after), sort_keys=True)
        self.assertNotIn("Private task title secret", rendered)
        self.assertNotIn("internal-step-id", rendered)
        self.assertNotIn("payload", rendered)

    def test_missing_and_conflicting_sources_are_unknown(self):
        missing = GoalContinuityService(self.store).project("absent-goal")
        self.assertEqual("unknown", missing.status)
        self.assertIn("goal_state_missing_or_invalid", missing.unknown)

        runtime_key = f"runtime:{self.goal_id}"
        self.store.update_state(runtime_key, {"goal_id": "other", "last_action": {"status": "verified"}},
            event_type="runtime.test", event_payload={"secret": "never-return"}, expected_version=0)
        conflict = project_goal_continuity(self.store, self.goal_id)
        self.assertIn("runtime_checkpoint_conflict", conflict.unknown)
        self.assertEqual("none_recorded", conflict.last_completed)
        self.assertNotIn("never-return", json.dumps(asdict(conflict)))

    def test_approval_state_projects_fixed_confirmation_without_action_arguments(self):
        self.goals.transition(self.goal_id, GoalStatus.IN_PROGRESS, command_id="begin")
        self.goals.transition(self.goal_id, GoalStatus.AWAITING_CONFIRMATION, command_id="await")
        action_id = str(uuid4())
        self.store.update_state(f"runtime:{self.goal_id}", {"goal_id": self.goal_id,
            "last_action": {"action_id": action_id, "tool": "private-tool-name", "status": "awaiting_confirmation"}},
            event_type="runtime.action_awaiting_confirmation",
            event_payload={"goal_id": self.goal_id, "arguments": {"secret": "payload-secret"}}, expected_version=0)
        self.store.update_state(f"action-approval:{action_id}", {"action_id": action_id,
            "status": "pending", "binding": {"goal_id": self.goal_id},
            "arguments_json": "payload-secret", "created_at": "2026-11-04T00:00:00+00:00"},
            event_type="approval.test", event_payload={}, expected_version=0)
        view = project_goal_continuity(self.store, self.goal_id)
        self.assertEqual(("action_confirmation", "user_confirmation_required", "review_action"),
            (view.pending, view.blocker, view.next_required_action))
        rendered = json.dumps(asdict(view))
        self.assertNotIn("private-tool-name", rendered)
        self.assertNotIn("payload-secret", rendered)

    def test_note_workflow_is_read_from_persisted_descriptor_and_conflicts_fail_unknown(self):
        workflow_id = str(uuid4())
        goal_id = f"note-workflow:{workflow_id}"
        self.goals.create(goal_id, "Private workflow", kind=GoalKind.NOTE_WORKFLOW)
        self.store.update_state(f"note-workflow:{workflow_id}", {"workflow_id": workflow_id,
            "goal_id": goal_id, "state": "source_authorized", "source_content": "workflow-secret",
            "updated_at": "2026-11-04T00:00:00+00:00"}, event_type="test.workflow",
            event_payload={"workflow_id": workflow_id, "goal_id": goal_id, "secret": "event-secret"},
            expected_version=0)
        projected = project_goal_continuity(self.store, goal_id)
        self.assertEqual(("pending", "goal_start"), (projected.status, projected.pending))
        self.assertIn("note_workflow", {item.source for item in projected.evidence})
        self.assertNotIn("workflow-secret", json.dumps(asdict(projected)))
        self.assertNotIn("event-secret", json.dumps(asdict(projected)))

        current_goal, version = self.store.get_state(f"goal:{goal_id}")
        self.store.update_state(f"goal:{goal_id}", {**current_goal, "status": "in_progress"},
            event_type="test.conflict", event_payload={"goal_id": goal_id}, expected_version=version)
        conflicted = project_goal_continuity(self.store, goal_id)
        self.assertEqual("unknown", conflicted.status)
        self.assertIn("goal_workflow_status_conflict", conflicted.unknown)

    def test_event_scan_overflow_is_explicit_and_evidence_is_bounded(self):
        for index in range(4):
            self.store.append_event("goal.step_completed", {"goal_id": self.goal_id, "step_id": f"s{index}"},
                event_id=f"continuity-event-{index}")
        view = GoalContinuityService(self.store, max_event_scan=2, max_evidence=2).project(self.goal_id)
        self.assertIn("event_evidence_scan_limit", view.unknown)
        self.assertEqual("unknown", view.updated_at)
        self.assertLessEqual(len(view.evidence), 2)

    def test_terminal_and_waiting_statuses_map_to_fixed_actions(self):
        self.goals.transition(self.goal_id, GoalStatus.IN_PROGRESS, command_id="begin")
        from datetime import datetime, timedelta, timezone
        self.goals.wait_until(self.goal_id, datetime.now(timezone.utc) + timedelta(hours=1), command_id="wait")
        waiting = project_goal_continuity(self.store, self.goal_id)
        self.assertEqual(("wake_time", "wait_until_wake_time"), (waiting.pending, waiting.next_required_action))
        self.goals.transition(self.goal_id, GoalStatus.CANCELLED, command_id="cancel")
        terminal = project_goal_continuity(self.store, self.goal_id)
        self.assertEqual(("cancelled", "none", "none"),
            (terminal.status, terminal.pending, terminal.next_required_action))

    def test_invalid_goal_ids_and_limits_are_rejected(self):
        for invalid in ("", "bad goal", "x" * 129, "../../state"):
            with self.assertRaises(ValueError):
                GoalContinuityService(self.store).project(invalid)
        for kwargs in ({"max_event_scan": 0}, {"max_event_scan": True}, {"max_evidence": 13}):
            with self.assertRaises(ValueError):
                GoalContinuityService(self.store, **kwargs)


if __name__ == "__main__":
    unittest.main()
