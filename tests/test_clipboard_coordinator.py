from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from autonomous_ai.clipboard import ClipboardOperationError, ClipboardResult, _ERROR_CODES
from autonomous_ai.clipboard_coordinator import (
    ClipboardConfirmIn, ClipboardCoordinator, ClipboardCoordinatorError,
    ClipboardGoalIn, ClipboardProposalIn, OPERATION,
)
from autonomous_ai.goals import GoalManager, GoalStatus
from autonomous_ai.store import SQLiteStore


# Lease validation compares against the real system clock inside the store
# transaction, so a fixed calendar instant eventually makes every fixture stale.
NOW = datetime.now(timezone.utc)
LIFE = str(uuid4())
SCHED = str(uuid4())
OWNER = "scheduler-test-owner"
GOAL = "coordinator-test-goal"
SENTINEL = "clipboard-body-SENTINEL-秘密"


class FakeAdapter:
    def __init__(self):
        self.calls = []

    def set_text(self, text, *, action_id, confirmed, non_sensitive_attested, cancel_check=None):
        self.calls.append((text, action_id))
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return ClipboardResult(action_id, "verified", True, digest, len(text),
            len(text.encode("utf-8")), 1, 1, "complete", NOW.isoformat(), NOW.isoformat())


def seed(store):
    def put(key, value, event):
        store.update_state(key, value, event_type="fixture.seed",
            event_payload={"key": key}, expected_version=0, event_id=event)
    put("autonomy:run", {"run_id": LIFE, "status": "running", "owner": "life-owner"}, "fixture:life")
    put("autonomy:lease", {"run_id": LIFE, "owner": "life-owner", "expires_at": NOW.timestamp()+600}, "fixture:life-lease")
    put("autonomy:control", {"command": "run"}, "fixture:life-control")
    put("scheduler:run", {"run_id": SCHED, "status": "running"}, "fixture:scheduler")
    put("scheduler:lease", {"run_id": SCHED, "owner_id": OWNER, "parent_run_id": LIFE,
        "expires_at": NOW.timestamp()+600}, "fixture:sched-lease")
    put("scheduler:control", {"command": "run"}, "fixture:sched-control")
    GoalManager(store).create(GOAL, "Explicit clipboard test goal", max_tool_calls=2)
    GoalManager(store).transition(GOAL, GoalStatus.IN_PROGRESS, command_id="fixture:goal-start")


def confirm(preview):
    return ClipboardConfirmIn(preview.request_id, preview.action_id, preview.goal_id,
        OPERATION, preview.content_sha256, preview.content_chars,
        preview.content_utf8_bytes, True, True)


_PRE_PHASE = {
    "clipboard_invalid_request": "validation", "clipboard_confirmation_required": "validation",
    "clipboard_non_sensitive_attestation_required": "validation", "clipboard_cancelled_before_write": "pre_write",
    "clipboard_busy": "validation", "clipboard_unavailable": "owner_window",
    "clipboard_timeout_before_write": "pre_write", "platform_unsupported": "validation",
    "clipboard_unknown": "validation",
}
_POST_PHASE = {
    "clipboard_unavailable": "readback", "clipboard_empty_failed": "empty",
    "clipboard_set_failed": "set", "clipboard_close_failed": "close_write",
    "clipboard_readback_busy": "open_readback", "clipboard_readback_unavailable": "readback",
    "clipboard_readback_mismatch": "readback", "clipboard_owner_changed": "readback",
    "clipboard_sequence_changed": "readback", "clipboard_timeout": "timeout",
    "clipboard_cancelled": "cancelled", "clipboard_protocol_invalid": "readback",
    "clipboard_unknown": "complete",
}


class ClipboardCoordinatorTests(unittest.TestCase):
    def make(self, adapter=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = SQLiteStore(Path(temp.name) / "clipboard.db")
        self.addCleanup(self._close_store, store)
        seed(store)
        adapter = adapter or FakeAdapter()
        coordinator = ClipboardCoordinator(store, lifecycle_run_id=LIFE,
            scheduler_identity=lambda: {"run_id": SCHED, "owner_id": OWNER, "parent_run_id": LIFE},
            adapter=adapter, current_host_epoch=lambda: 0, utcnow=lambda: NOW)
        return store, coordinator, adapter

    @staticmethod
    def _close_store(store):
        try:
            store.close()
        except Exception:
            pass

    @staticmethod
    def propose(coordinator, text=SENTINEL):
        return coordinator.propose(ClipboardProposalIn(str(uuid4()), OPERATION, GOAL, text))

    def test_verified_atomic_budget_and_plaintext_absent(self):
        store, coordinator, adapter = self.make()
        preview = self.propose(coordinator)
        self.assertEqual(coordinator.confirm(confirm(preview)).status, "verified")
        self.assertEqual(len(adapter.calls), 1)
        self.assertEqual(GoalManager(store).get(GOAL).tool_calls_used, 1)
        self.assertIsNone(store.get_state(f"runtime-lease:{GOAL}")[0]["owner"])
        self.assertIsNotNone(store.get_state(f"clipboard:prepared-receipt:{preview.action_id}"))
        serialized = json.dumps([store.list_states(), [e.payload for e in store.list_events()]], ensure_ascii=False)
        self.assertNotIn(SENTINEL, serialized)
        self.assertNotIn(SENTINEL, repr(coordinator.status(request_id=preview.request_id)))

    def test_dedicated_goal_is_paused_until_preview_then_completes_once(self):
        store, coordinator, adapter = self.make()
        goal_id = f"clipboard-action-{uuid4()}"
        goal_request = str(uuid4())
        prepared = coordinator.prepare_goal(ClipboardGoalIn(goal_request, goal_id))
        self.assertEqual("paused", prepared.status)
        self.assertEqual(1, prepared.max_tool_calls)
        self.assertEqual(prepared, coordinator.prepare_goal(ClipboardGoalIn(goal_request, goal_id)))
        self.assertEqual(GoalStatus.PAUSED, GoalManager(store).get(goal_id).status)

        preview = coordinator.propose(ClipboardProposalIn(
            str(uuid4()), OPERATION, goal_id, SENTINEL))
        self.assertEqual(GoalStatus.IN_PROGRESS, GoalManager(store).get(goal_id).status)
        lease = store.get_state(f"runtime-lease:{goal_id}")[0]
        self.assertEqual(f"clipboard-preview:{preview.action_id}", lease["owner"])

        result = coordinator.confirm(confirm(preview))
        self.assertEqual("verified", result.status)
        goal = GoalManager(store).get(goal_id)
        self.assertEqual(GoalStatus.COMPLETED, goal.status)
        self.assertEqual(1, goal.tool_calls_used)
        self.assertIsNone(store.get_state(f"runtime-lease:{goal_id}")[0]["owner"])
        self.assertEqual(1, len(adapter.calls))

    def test_terminal_replay_never_calls_adapter_again(self):
        _store, coordinator, adapter = self.make()
        preview = self.propose(coordinator)
        self.assertEqual(coordinator.confirm(confirm(preview)).status, "verified")
        self.assertEqual(coordinator.confirm(confirm(preview)).status, "verified")
        self.assertEqual(len(adapter.calls), 1)

    def test_concurrent_confirmation_has_one_winner(self):
        coordinator_ref, rejected = {}, []

        class Reentrant(FakeAdapter):
            def set_text(inner_self, *args, **kwargs):
                preview = coordinator_ref["preview"]
                try:
                    coordinator_ref["coordinator"].confirm(confirm(preview))
                except ClipboardCoordinatorError as error:
                    rejected.append(error.code)
                return super(Reentrant, inner_self).set_text(*args, **kwargs)

        _store, coordinator, adapter = self.make(Reentrant())
        coordinator_ref["coordinator"] = coordinator
        preview = self.propose(coordinator)
        coordinator_ref["preview"] = preview
        self.assertEqual(coordinator.confirm(confirm(preview)).status, "verified")
        self.assertEqual(rejected, ["clipboard_busy"])
        self.assertEqual(len(adapter.calls), 1)

    def test_old_generation_rejected_after_stop(self):
        _store, coordinator, adapter = self.make()
        capability = coordinator.capability()
        coordinator.stop()
        with self.assertRaises(ClipboardCoordinatorError) as context:
            capability["propose"](ClipboardProposalIn(str(uuid4()), OPERATION, GOAL, SENTINEL))
        self.assertEqual(context.exception.code, "clipboard_host_stopping")
        self.assertFalse(adapter.calls)

    def test_goal_version_race_consumes_no_budget(self):
        store, coordinator, adapter = self.make()
        preview = self.propose(coordinator)
        goal = GoalManager(store).get(GOAL)
        GoalManager(store)._save(goal, {"priority": goal.priority + 1},
            "fixture.goal_mutated", f"fixture:goal-race:{uuid4()}")
        status = coordinator.confirm(confirm(preview))
        self.assertEqual(status.status, "unexecutable")
        self.assertEqual(GoalManager(store).get(GOAL).tool_calls_used, 0)
        self.assertFalse(adapter.calls)

    def test_active_runtime_goal_lease_blocks_proposal(self):
        store, coordinator, adapter = self.make()
        store.update_state(f"runtime-lease:{GOAL}", {"goal_id": GOAL, "owner": "runtime-worker",
            "acquired_at": NOW.isoformat(), "expires_at": NOW.timestamp()+120},
            event_type="fixture.lease", event_payload={}, expected_version=0,
            event_id="fixture:runtime-lease")
        with self.assertRaises(ClipboardCoordinatorError) as context:
            self.propose(coordinator)
        self.assertEqual(context.exception.code, "clipboard_busy")
        self.assertFalse(adapter.calls)

    def test_prepared_recovery_uncertain_and_no_replay(self):
        store, coordinator, adapter = self.make()
        preview = self.propose(coordinator)

        class Lost(FakeAdapter):
            def set_text(self, *args, **kwargs):
                raise RuntimeError(SENTINEL)

        coordinator.adapter = Lost()
        status = coordinator.confirm(confirm(preview))
        self.assertEqual(status.status, "uncertain")
        store.close()
        reopened = SQLiteStore(Path(store.path))
        self.addCleanup(self._close_store, reopened)
        second = ClipboardCoordinator(reopened, lifecycle_run_id=LIFE,
            scheduler_identity=lambda: {"run_id": SCHED, "owner_id": OWNER, "parent_run_id": LIFE},
            adapter=adapter, current_host_epoch=lambda: 0, utcnow=lambda: NOW)
        self.assertEqual(second.status(request_id=preview.request_id).status, "uncertain")
        self.assertEqual(second.confirm(confirm(preview)).status, "uncertain")
        self.assertFalse(adapter.calls)

    def test_core_error_mapper_total_for_each_execution_phase(self):
        for code in sorted(_ERROR_CODES):
            with self.subTest(code=code):
                if code in _PRE_PHASE:
                    error = ClipboardOperationError(code, action_id="a", status="unexecutable",
                        execution_started=False, phase=_PRE_PHASE[code], attempt_count=0,
                        content_sha256="0"*64, content_chars=1, content_utf8_bytes=1)
                    status, outward = ClipboardCoordinator._map_adapter_error(error)
                    self.assertEqual(status, "unexecutable")
                    self.assertTrue(outward.startswith("clipboard_"))
                if code in _POST_PHASE:
                    outward = {"clipboard_empty_failed": "clipboard_write_failed",
                        "clipboard_set_failed": "clipboard_write_failed",
                        "clipboard_close_failed": "clipboard_write_failed",
                        "clipboard_readback_busy": "clipboard_readback_failed",
                        "clipboard_readback_unavailable": "clipboard_readback_failed",
                        "clipboard_readback_mismatch": "clipboard_readback_mismatch",
                        "clipboard_owner_changed": "clipboard_readback_mismatch",
                        "clipboard_sequence_changed": "clipboard_readback_mismatch"}.get(code, code)
                    error = ClipboardOperationError(code, action_id="a", status="uncertain",
                        execution_started=True, phase=_POST_PHASE[code], attempt_count=1,
                        content_sha256="0"*64, content_chars=1, content_utf8_bytes=1)
                    self.assertEqual(ClipboardCoordinator._map_adapter_error(error), ("uncertain", outward))
                bad = ClipboardOperationError(code, action_id="a", status="uncertain",
                    execution_started=True, phase="not-a-core-phase", attempt_count=1,
                    content_sha256="0"*64, content_chars=1, content_utf8_bytes=1)
                self.assertEqual(ClipboardCoordinator._map_adapter_error(bad),
                                 ("uncertain", "clipboard_unknown"))

    def test_adapter_is_mandatory_and_repr_redacts_body(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = SQLiteStore(Path(temp.name) / "empty.db")
        self.addCleanup(self._close_store, store)
        with self.assertRaises(TypeError):
            ClipboardCoordinator(store, lifecycle_run_id=LIFE,
                scheduler_identity=lambda: {}, current_host_epoch=lambda: 0)
        dto = ClipboardProposalIn(str(uuid4()), OPERATION, GOAL, SENTINEL)
        self.assertNotIn(SENTINEL, repr(dto))


if __name__ == "__main__":
    unittest.main()
