from __future__ import annotations

import hashlib
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from autonomous_ai.clipboard import ClipboardResult
from autonomous_ai.clipboard_bridge import ClipboardBridge, ClipboardBridgeError
from autonomous_ai.clipboard_coordinator import (
    ClipboardCoordinator, ClipboardConfirmIn, ClipboardProposalIn, OPERATION,
)
from autonomous_ai.goals import GoalManager, GoalStatus
from autonomous_ai.store import SQLiteStore


NOW = datetime.now(timezone.utc)
LIFE, SCHED, GOAL, OWNER = str(uuid4()), str(uuid4()), "bridge-test-goal", "bridge-owner"


class FakeAdapter:
    def __init__(self): self.calls = []
    def set_text(self, text, *, action_id, confirmed, non_sensitive_attested, cancel_check=None):
        self.calls.append(text)
        digest = hashlib.sha256(text.encode()).hexdigest()
        return ClipboardResult(action_id, "verified", True, digest, len(text),
            len(text.encode()), 1, 1, "complete", NOW.isoformat(), NOW.isoformat())


class ClipboardBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = SQLiteStore(Path(self.temp.name) / "bridge.db")
        self.addCleanup(self.store.close)
        def put(key, value, event):
            self.store.update_state(key, value, event_type="fixture", event_payload={},
                expected_version=0, event_id=event)
        put("autonomy:run", {"run_id": LIFE, "status": "running", "owner": "life-owner"}, "bridge:life")
        put("autonomy:lease", {"run_id": LIFE, "owner": "life-owner", "expires_at": NOW.timestamp()+600}, "bridge:life-lease")
        put("autonomy:control", {"command": "run"}, "bridge:life-control")
        put("scheduler:run", {"run_id": SCHED, "status": "idle"}, "bridge:scheduler")
        put("scheduler:lease", {"run_id": SCHED, "owner_id": OWNER, "parent_run_id": LIFE,
            "expires_at": NOW.timestamp()+600}, "bridge:scheduler-lease")
        put("scheduler:control", {"command": "run"}, "bridge:scheduler-control")
        GoalManager(self.store).create(GOAL, "Explicit bridge test goal", max_tool_calls=2)
        GoalManager(self.store).transition(GOAL, GoalStatus.IN_PROGRESS, command_id="bridge:goal-start")
        self.adapter = FakeAdapter()
        self.bridge = ClipboardBridge(timeout_seconds=0.25)
        self.coordinator = ClipboardCoordinator(self.store, lifecycle_run_id=LIFE,
            scheduler_identity=lambda: {"run_id": SCHED, "owner_id": OWNER, "parent_run_id": LIFE},
            adapter=self.adapter, host_epoch=self.bridge.generation,
            current_host_epoch=self.bridge.current_generation, utcnow=lambda: NOW)
        self.bridge.bind(self.coordinator)
        self.capability = self.bridge.capability()

    def _submit_and_drain(self, callback):
        result, errors = [], []
        def caller():
            try: result.append(callback())
            except BaseException as error: errors.append(error)
        thread = threading.Thread(target=caller)
        thread.start()
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            with self.bridge._lock:
                queued = self.bridge._queued is not None
            if queued: break
            time.sleep(0.001)
        self.assertTrue(queued)
        self.bridge.drain(self.coordinator)
        thread.join(1)
        self.assertFalse(thread.is_alive())
        return result, errors

    def test_handler_capability_marshals_proposal_and_confirm_to_actor(self):
        proposal, errors = self._submit_and_drain(lambda: self.capability.propose(
            ClipboardProposalIn(str(uuid4()), OPERATION, GOAL, "bridge sentinel")))
        self.assertFalse(errors)
        preview = proposal[0]
        confirmation = ClipboardConfirmIn(preview.request_id, preview.action_id, GOAL,
            OPERATION, preview.content_sha256, preview.content_chars,
            preview.content_utf8_bytes, True, True)
        result, errors = self._submit_and_drain(lambda: self.capability.confirm(confirmation))
        self.assertFalse(errors)
        self.assertEqual(result[0].status, "verified")
        self.assertEqual(self.adapter.calls, ["bridge sentinel"])

    def test_single_slot_rejects_competing_handler_call(self):
        done, errors = threading.Event(), []
        def first():
            try:
                self.capability.propose(ClipboardProposalIn(str(uuid4()), OPERATION, GOAL, "one"))
            except BaseException as error: errors.append(error)
            finally: done.set()
        thread = threading.Thread(target=first); thread.start()
        deadline = time.monotonic()+1
        while time.monotonic() < deadline:
            with self.bridge._lock:
                if self.bridge._queued is not None: break
            time.sleep(.001)
        with self.assertRaises(ClipboardBridgeError) as context:
            self.capability.propose(ClipboardProposalIn(str(uuid4()), OPERATION, GOAL, "two"))
        self.assertEqual(context.exception.code, "clipboard_busy")
        self.bridge.drain(self.coordinator); thread.join(1)
        self.assertTrue(done.is_set()); self.assertFalse(errors)

    def test_revoked_queued_generation_has_zero_state_mutation_and_adapter_calls(self):
        errors = []
        request = ClipboardProposalIn(str(uuid4()), OPERATION, GOAL, "private sentinel")
        thread = threading.Thread(target=lambda: self._capture_error(
            lambda: self.capability.propose(request), errors))
        thread.start()
        deadline = time.monotonic()+1
        while time.monotonic() < deadline:
            with self.bridge._lock:
                if self.bridge._queued is not None: break
            time.sleep(.001)
        self.bridge.revoke(); thread.join(1)
        self.assertEqual(errors[0].code, "clipboard_host_stopping")
        self.assertFalse(self.bridge.drain(self.coordinator))
        self.assertIsNone(self.store.get_state(f"clipboard:request:{request.request_id}"))
        self.assertFalse(self.adapter.calls)
        self.assertNotIn("private sentinel", repr(errors[0]))

    def test_generation_gate_is_released_before_adapter_call(self):
        entered, release = threading.Event(), threading.Event()
        class BlockingAdapter(FakeAdapter):
            def set_text(inner_self, *args, **kwargs):
                entered.set()
                release.wait(1)
                return super(BlockingAdapter, inner_self).set_text(*args, **kwargs)
        self.coordinator.adapter = BlockingAdapter()
        proposal, errors = self._submit_and_drain(lambda: self.capability.propose(
            ClipboardProposalIn(str(uuid4()), OPERATION, GOAL, "bounded body")))
        self.assertFalse(errors)
        preview = proposal[0]
        confirmation = ClipboardConfirmIn(preview.request_id, preview.action_id, GOAL,
            OPERATION, preview.content_sha256, preview.content_chars,
            preview.content_utf8_bytes, True, True)
        result, caller_errors = [], []
        def confirm_call():
            try: result.append(self.capability.confirm(confirmation))
            except BaseException as error: caller_errors.append(error)
        caller = threading.Thread(target=confirm_call); caller.start()
        deadline = time.monotonic()+1
        while time.monotonic() < deadline:
            with self.bridge._lock:
                if self.bridge._queued is not None: break
            time.sleep(.001)
        # Drain must run on its bound actor, so use the calling test thread and
        # have a separate thread verify revocation does not wait on the adapter.
        revoked = threading.Event()
        def revoke_during_adapter():
            entered.wait(1)
            self.bridge.revoke()
            revoked.set()
            release.set()
        revoke_thread = threading.Thread(target=revoke_during_adapter)
        revoke_thread.start()
        self.assertTrue(self.bridge._queued is not None)
        self.bridge.drain(self.coordinator)
        caller.join(1); revoke_thread.join(1)
        self.assertTrue(entered.is_set())
        self.assertTrue(revoked.is_set())
        self.assertFalse(caller_errors)
        self.assertEqual(result[0].status, "verified")

    @staticmethod
    def _capture_error(callback, errors):
        try: callback()
        except BaseException as error: errors.append(error)

    def test_unserviced_request_times_out_and_is_removed(self):
        errors = []
        thread = threading.Thread(target=lambda: self._capture_error(
            lambda: self.capability.propose(ClipboardProposalIn(str(uuid4()), OPERATION, GOAL, "body")), errors))
        thread.start(); thread.join(1)
        self.assertEqual(errors[0].code, "clipboard_timeout")
        self.assertFalse(self.bridge.drain(self.coordinator))
        self.assertEqual(self.store.list_states(prefix="clipboard:request:"), [])


if __name__ == "__main__":
    unittest.main()
