from __future__ import annotations

import hashlib
import json
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

from autonomous_ai.action_approval import (
    ActionApprovalIdempotencyConflict, ActionApprovalPreconditionFailed,
    ActionApprovalService, ApprovalBinding,
)
from autonomous_ai.goals import GoalKind, GoalManager, GoalStatus
from autonomous_ai.runtime import AgentRuntime, RuntimeAction, RuntimeDecision
from autonomous_ai.store import SQLiteStore


class _Tool:
    name = "desktop_set_value"
    timeout_seconds = 1.0

    def __init__(self, *, wait_result=True, wait_behavior=None, execute_error=None):
        self.calls = []
        self.wait_result = wait_result
        self.wait_behavior = wait_behavior
        self.execute_error = execute_error
        self.wait_calls = []

    def wait_for_target(self, arguments, *, timeout_seconds, cancel_check):
        self.wait_calls.append((dict(arguments), timeout_seconds))
        if self.wait_behavior:
            return self.wait_behavior(cancel_check)
        return self.wait_result

    def validate_arguments(self, arguments):
        if set(arguments) != {"window_fingerprint", "automation_id", "name", "value"}:
            raise ValueError("invalid arguments")

    def approval_safe_projection(self, arguments):
        self.validate_arguments(arguments)
        return {
            "schema_version": 1,
            "operation": self.name,
            "window_fingerprint": arguments["window_fingerprint"],
            "automation_id_sha256": hashlib.sha256(arguments["automation_id"].encode()).hexdigest(),
            "name_sha256": hashlib.sha256(arguments["name"].encode()).hexdigest(),
            "value_chars": len(arguments["value"]),
            "value_sha256": hashlib.sha256(arguments["value"].encode()).hexdigest(),
        }

    def execute(self, arguments, *, action_id, cancel_check):
        self.calls.append((action_id, dict(arguments)))
        if self.execute_error:
            raise self.execute_error
        return {"verified": True, "value_sha256": hashlib.sha256(arguments["value"].encode()).hexdigest()}

    def verify(self, arguments, result):
        return result["verified"] and result["value_sha256"] == hashlib.sha256(arguments["value"].encode()).hexdigest()

    def recover_action(self, _action_id):
        return None


class _Observer:
    def __init__(self):
        self.calls = 0

    def observe(self, _goal, *, cancel_check):
        self.calls += 1
        return "fixture", "synthetic observation"


class _Planner:
    def __init__(self, tool_name, value):
        self.calls = 0
        self.tool_name = tool_name
        self.value = value

    def plan(self, *_args):
        self.calls += 1
        return RuntimeDecision("propose a bounded action", False,
            RuntimeAction(self.tool_name, {
                "window_fingerprint": "window-fixture",
                "automation_id": "id-fixture", "name": "field-fixture",
                "value": self.value,
            }))


class ActionApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "approval.sqlite3"
        self.store = SQLiteStore(self.path)
        self.goals = GoalManager(self.store)
        self.lifecycle_run_id = "lifecycle-run-1"
        self.lifecycle_owner = "lifecycle-owner-1"
        self.scheduler_run_id = "scheduler-run-1"
        self.scheduler_owner = "scheduler-owner-1"
        self._goal_counter = 0
        expires = datetime.now(timezone.utc).timestamp() + 300
        for key, value in (
            ("autonomy:run", {"run_id": self.lifecycle_run_id, "status": "running"}),
            ("autonomy:lease", {"run_id": self.lifecycle_run_id, "owner": self.lifecycle_owner,
                                "expires_at": expires}),
            ("autonomy:control", {"command": "run"}),
            ("scheduler:run", {"run_id": self.scheduler_run_id, "status": "dispatching"}),
            ("scheduler:lease", {"run_id": self.scheduler_run_id, "owner_id": self.scheduler_owner,
                                 "parent_run_id": self.lifecycle_run_id, "expires_at": expires}),
            ("scheduler:control", {"command": "run"}),
        ):
            self.store.update_state(key, value, event_type="test.seed", event_payload={})
        self.identity = lambda: {"run_id": self.scheduler_run_id,
            "owner_id": self.scheduler_owner, "parent_run_id": self.lifecycle_run_id}

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def setup_proposal(self, *, secret="M18B-PRIVATE-VALUE-NEVER-PERSIST"):
        self._goal_counter += 1
        goal = self.goals.create(f"approval-goal-{self._goal_counter}", "Synthetic action",
                                 max_cycles=3, max_tool_calls=1)
        goal = self.goals.transition(goal.goal_id, GoalStatus.IN_PROGRESS, command_id="start")
        tool = _Tool()
        args = {"window_fingerprint": "window-fixture", "automation_id": "id-fixture",
                "name": "field-fixture", "value": secret}
        service = ActionApprovalService(self.store, self.goals, self.identity)
        binding = service.propose(goal, str(uuid4()), tool, args, cycle=1)
        return service, binding, tool, args

    def _setup_note_runtime(self, goal_id="note-approved"):
        from autonomous_ai.notes import WorkspaceCreateNoteTool
        from tests.test_runtime import ScriptedPlanner
        tool = WorkspaceCreateNoteTool(self.store, Path(self.temp.name) / "notes")
        planner = ScriptedPlanner([RuntimeDecision("Create note", False,
            RuntimeAction(tool.name, {"filename": goal_id + ".md", "content": "PRIVATE-NOTE-BODY"}))])
        service = ActionApprovalService(self.store, self.goals, self.identity)
        runtime = AgentRuntime(self.store, self.goals, _Observer(), planner, (tool,),
            action_approval_service=service)
        self.goals.create(goal_id, "Create note", kind=GoalKind.NOTE, max_tool_calls=1)
        proposed = runtime.run(goal_id)
        binding = ApprovalBinding(**service.get_proposal(proposed.action_id)["binding"])
        return runtime, service, tool, proposed, binding

    def test_note_approved_executes_once_without_foreground_wait_and_completes(self):
        runtime, service, tool, proposed, binding = self._setup_note_runtime()
        self.assertFalse(hasattr(tool, "wait_for_target"))
        self.assertFalse((Path(self.temp.name) / "notes").exists())
        service.approve(request_id=str(uuid4()), action_id=proposed.action_id, binding=binding)
        result = runtime.run(binding.goal_id)
        self.assertEqual("goal_completed", result.termination_reason)
        self.assertEqual(GoalStatus.COMPLETED.value, result.status)
        self.assertEqual("verified", service.get_proposal(proposed.action_id)["status"])
        self.assertEqual(1, result.tool_calls_used)
        self.assertEqual("PRIVATE-NOTE-BODY", (Path(self.temp.name) / "notes" / "note-approved.md").read_text())
        self.assertIsNone(service.claim(proposed.action_id, {tool.name: tool}))
        self.assertEqual(GoalStatus.COMPLETED.value, runtime.run(binding.goal_id).status)
        events = self.store.list_events()
        self.assertFalse(any(event.event_type == "runtime.action_waiting_for_target" for event in events))
        durable = json.dumps(list(self.store.list_states()), ensure_ascii=False) + json.dumps([e.payload for e in events])
        self.assertNotIn("PRIVATE-NOTE-BODY", durable)
        self.assertIn("note-approved.md", durable)

    def test_workflow_guard_preserves_m22_context_and_binds_uploaded_source_descriptor(self):
        for source_kind in ("note", "uploaded_file"):
            with self.subTest(source_kind=source_kind):
                workflow_id = str(uuid4())
                goal_id = "note-workflow:" + workflow_id
                goal = self.goals.create(goal_id, "Fixed summary workflow", kind=GoalKind.NOTE_WORKFLOW)
                self.goals.transition(goal_id, GoalStatus.IN_PROGRESS, command_id="workflow-start")
                source_id = str(uuid4())
                args = {"filename": "summary.md", "content": "Bound candidate"}
                args_hash = hashlib.sha256(json.dumps(args, ensure_ascii=False, sort_keys=True,
                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()
                persisted = {"workflow_id": workflow_id, "source_kind": source_kind,
                    "source_id": source_id, "source_revision": 1, "source_sha256": "a" * 64}
                stored = self.store.update_state("note-workflow:" + workflow_id, persisted,
                    event_type="test.workflow_binding", event_payload={})
                snapshot = (persisted, stored)
                current = {"workflow_id": workflow_id, "goal_id": goal_id,
                    "source_kind": source_kind, "source_id": source_id, "source_revision": 1,
                    "source_note_id": source_id if source_kind == "note" else None,
                    "source_sha256": "a" * 64, "candidate_revision": 1,
                    "candidate_sha256": "b" * 64, "filename": args["filename"],
                    "content": args["content"], "_workflow_snapshot": snapshot}

                class WorkflowRepository:
                    def current_save_binding(self, _workflow_id, *, action_id=None, arguments_sha256=None):
                        return current

                service = ActionApprovalService(self.store, self.goals,
                    workflow_repository=WorkflowRepository())
                _context, expected = service._workflow_guard(goal, str(uuid4()), args_hash,
                    proposing=True)
                self.assertEqual(snapshot, expected["note-workflow:" + workflow_id])
                if source_kind == "note":
                    self.assertEqual({"workflow_id", "goal_id", "source_note_id", "source_sha256",
                                      "candidate_revision", "candidate_sha256", "filename"},
                                     set(_context))
                else:
                    self.assertEqual({"workflow_id", "goal_id", "source_kind", "source_id",
                                      "source_revision", "source_sha256", "candidate_revision",
                                      "candidate_sha256", "filename"}, set(_context))

    def test_note_verification_commit_failure_remains_uncertain_and_never_replays(self):
        runtime, service, tool, proposed, binding = self._setup_note_runtime("note-uncertain")
        service.approve(request_id=str(uuid4()), action_id=proposed.action_id, binding=binding)
        with patch.object(service, "mark_execution_verified", side_effect=OSError("storage failure")):
            result = runtime.run(binding.goal_id)
        self.assertEqual("manual_action_review_required", result.termination_reason)
        self.assertEqual(GoalStatus.AWAITING_CONFIRMATION.value, result.status)
        self.assertEqual("uncertain", service.get_proposal(proposed.action_id)["status"])
        self.assertEqual("PRIVATE-NOTE-BODY", (Path(self.temp.name) / "notes" / "note-uncertain.md").read_text())
        result = runtime.run(binding.goal_id)
        self.assertNotEqual(GoalStatus.COMPLETED.value, result.status)
        self.assertEqual(1, result.tool_calls_used)

    def test_shared_projection_rejects_note_extra_fields_unknown_tool_and_invalid_metadata(self):
        from autonomous_ai.action_projections import validate_action_projection
        from autonomous_ai.notes import WorkspaceCreateNoteTool
        tool = WorkspaceCreateNoteTool(self.store, Path(self.temp.name) / "notes")
        projection = tool.approval_safe_projection({"filename": "safe.md", "content": "body"})
        safe = validate_action_projection(tool.name, projection)
        self.assertEqual(projection, safe)
        self.assertIsNot(safe, projection)
        for bad in ({**projection, "content": "secret"}, {**projection, "schema_version": True},
                    {**projection, "content_chars": True}, {**projection, "filename": "../escape.md"},
                    {**projection, "directory_id": "A" * 64}, {**projection, "filename": "NUL.md"}):
            self.assertIsNone(validate_action_projection(tool.name, bad))
        self.assertIsNone(validate_action_projection("unregistered_tool", projection))

    def test_proposal_is_atomic_redacted_and_approval_is_idempotent(self):
        service, binding, _tool, args = self.setup_proposal()
        proposal = service.get_proposal(binding.action_id)
        self.assertEqual("pending", proposal["status"])
        self.assertEqual(GoalStatus.AWAITING_CONFIRMATION, self.goals.get(binding.goal_id).status)
        self.assertEqual(binding.arguments_sha256, proposal["binding"]["arguments_sha256"])
        self.assertEqual(args["value"], args["value"])  # value remains in caller memory only
        durable = json.dumps([self.store.get_state(key) for key, *_ in self.store.list_states()],
                             ensure_ascii=False) + json.dumps(
            [event.payload for event in self.store.list_events()], ensure_ascii=False)
        self.assertNotIn(args["value"], durable)

        external = ActionApprovalService(self.store, self.goals)
        request_id = str(uuid4())
        accepted = external.approve(request_id=request_id, action_id=binding.action_id,
                                    binding=binding)
        replayed = external.approve(request_id=request_id, action_id=binding.action_id,
                                    binding=binding)
        self.assertEqual("accepted", accepted["status"])
        self.assertEqual(accepted, replayed)
        self.assertEqual(GoalStatus.IN_PROGRESS, self.goals.get(binding.goal_id).status)
        self.assertIn("request_fingerprint", accepted)
        self.assertEqual(binding.arguments_sha256, accepted["arguments_sha256"])
        self.assertNotIn(args["value"], json.dumps(accepted))
        with self.assertRaises(ActionApprovalIdempotencyConflict):
            ActionApprovalService(self.store, self.goals).deny(
                request_id=request_id, action_id=binding.action_id, binding=binding)

    def test_deny_is_terminal_and_never_claimable(self):
        service, binding, tool, args = self.setup_proposal()
        result = ActionApprovalService(self.store, self.goals).deny(
            request_id=str(uuid4()), action_id=binding.action_id, binding=binding)
        self.assertEqual("denied", result["status"])
        self.assertEqual(GoalStatus.CANCELLED, self.goals.get(binding.goal_id).status)
        self.assertIsNone(service.claim(binding.action_id, {tool.name: tool}))
        self.assertEqual([], tool.calls)

    def test_every_binding_field_is_checked(self):
        _service, binding, _tool, _args = self.setup_proposal()
        for field in binding.__dataclass_fields__:
            with self.subTest(field=field):
                current = getattr(binding, field)
                tampered = replace(binding, **{field: current + "-tampered"
                    if isinstance(current, str) else current + 1})
                with self.assertRaises(ActionApprovalPreconditionFailed):
                    ActionApprovalService(self.store, self.goals).approve(
                        request_id=str(uuid4()), action_id=binding.action_id,
                        binding=tampered)

    def test_approve_deny_race_has_one_winner(self):
        _service, binding, _tool, _args = self.setup_proposal()
        barrier = threading.Barrier(2)
        outcomes = []

        def decide(decision):
            with SQLiteStore(self.path) as store:
                manager = ActionApprovalService(store, GoalManager(store))
                barrier.wait()
                try:
                    result = manager.decide(decision, request_id=str(uuid4()),
                        action_id=binding.action_id, binding=binding)
                    outcomes.append((decision, result["status"]))
                except Exception as exc:
                    outcomes.append((decision, type(exc).__name__))

        threads = [threading.Thread(target=decide, args=(value,)) for value in ("approve", "deny")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(2)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(1, sum(result in {"accepted", "denied"} for _, result in outcomes))
        self.assertEqual(1, sum(result == "ActionApprovalPreconditionFailed" for _, result in outcomes))

    def test_pause_and_expired_lease_races_fail_closed(self):
        _service, binding, _tool, _args = self.setup_proposal()
        self.store.update_state("scheduler:control", {"command": "pause"},
            event_type="test.pause", event_payload={})
        with self.assertRaises(ActionApprovalPreconditionFailed):
            ActionApprovalService(self.store, self.goals).approve(
                request_id=str(uuid4()), action_id=binding.action_id, binding=binding)
        self.store.update_state("scheduler:control", {"command": "run"},
            event_type="test.resume", event_payload={})
        _service, binding, _tool, _args = self.setup_proposal()
        expired_now = datetime.now(timezone.utc) + timedelta(seconds=400)
        with patch.object(self.store, "_utc_now", return_value=expired_now):
            with self.assertRaises(ActionApprovalPreconditionFailed):
                ActionApprovalService(self.store, self.goals).approve(
                    request_id=str(uuid4()), action_id=binding.action_id, binding=binding)

    def test_stop_and_control_change_between_read_and_commit_fail_closed(self):
        _service, binding, _tool, _args = self.setup_proposal()
        self.store.update_state("autonomy:control", {"command": "stop"},
            event_type="test.stop", event_payload={})
        with self.assertRaises(ActionApprovalPreconditionFailed):
            ActionApprovalService(self.store, self.goals).approve(
                request_id=str(uuid4()), action_id=binding.action_id, binding=binding)
        self.store.update_state("autonomy:control", {"command": "run"},
            event_type="test.resume", event_payload={})
        _service, binding, _tool, _args = self.setup_proposal()
        original = self.store.update_states_with_idempotent_event
        changed = False

        def stop_before_commit(**kwargs):
            nonlocal changed
            if not changed and kwargs.get("event_id", "").startswith("action-approval-decision:"):
                changed = True
                self.store.update_state("scheduler:control", {"command": "stop"},
                    event_type="test.concurrent_stop", event_payload={})
            return original(**kwargs)

        with patch.object(self.store, "update_states_with_idempotent_event", side_effect=stop_before_commit):
            with self.assertRaises(ActionApprovalPreconditionFailed):
                ActionApprovalService(self.store, self.goals).approve(
                    request_id=str(uuid4()), action_id=binding.action_id, binding=binding)
        self.assertEqual("pending", ActionApprovalService(self.store, self.goals).get_proposal(
            binding.action_id)["status"])
        self.assertEqual(GoalStatus.AWAITING_CONFIRMATION,
                         self.goals.get(binding.goal_id).status)

    def test_runtime_approved_continuation_executes_without_reobserve_or_replan(self):
        secret = "M18B-RUNTIME-SECRET-NOT-DURABLE"
        tool = _Tool()
        observer = _Observer()
        planner = _Planner(tool.name, secret)
        service = ActionApprovalService(self.store, self.goals, self.identity)
        runtime = AgentRuntime(self.store, self.goals, observer, planner, (tool,),
            poll_interval=0.001, action_approval_service=service)
        goal = self.goals.create("runtime-approval", "Synthetic runtime action",
                                 max_cycles=2, max_tool_calls=1)
        proposed = runtime.run(goal.goal_id, max_cycles_per_run=1)
        self.assertEqual("awaiting_confirmation", proposed.termination_reason)
        self.assertEqual((1, 1), (observer.calls, planner.calls))
        binding = ApprovalBinding(**service.get_proposal(proposed.action_id)["binding"])
        ActionApprovalService(self.store, self.goals).approve(
            request_id=str(uuid4()), action_id=proposed.action_id, binding=binding)
        resumed = runtime.run(goal.goal_id, max_cycles_per_run=1)
        self.assertEqual("approved_action_executed", resumed.termination_reason)
        self.assertEqual((1, 1), (observer.calls, planner.calls))
        self.assertEqual(1, len(tool.calls))
        self.assertEqual(1, len(tool.wait_calls))
        self.assertEqual(20.0, tool.wait_calls[0][1])
        self.assertEqual(secret, tool.calls[0][1]["value"])
        proposal = service.get_proposal(proposed.action_id)
        self.assertEqual("verified", proposal["status"])
        self.assertRegex(proposal["result_sha256"], r"^[0-9a-f]{64}$")
        self.assertNotIn(proposed.action_id, service._pending)
        self.assertIsNone(service.claim(proposed.action_id, {tool.name: tool}))
        repeated = runtime.run(goal.goal_id, max_cycles_per_run=1)
        self.assertEqual(1, len(tool.calls))
        self.assertEqual("verified", service.get_proposal(proposed.action_id)["status"])
        self.assertNotEqual("approved_action_executed", repeated.termination_reason)
        durable = json.dumps([row for row in self.store.list_states()], ensure_ascii=False) + json.dumps(
            [event.payload for event in self.store.list_events()], ensure_ascii=False)
        self.assertNotIn(secret, durable)

    def test_foreground_timeout_invalidates_before_budget_or_execution(self):
        tool = _Tool(wait_result=False)
        observer, planner = _Observer(), _Planner(tool.name, "wait-secret")
        service = ActionApprovalService(self.store, self.goals, self.identity)
        runtime = AgentRuntime(self.store, self.goals, observer, planner, (tool,),
            poll_interval=0.001, action_approval_service=service)
        goal = self.goals.create("wait-timeout", "Wait for approved target",
                                 max_cycles=2, max_tool_calls=1)
        proposed = runtime.run(goal.goal_id, max_cycles_per_run=1)
        binding = ApprovalBinding(**service.get_proposal(proposed.action_id)["binding"])
        ActionApprovalService(self.store, self.goals).approve(
            request_id=str(uuid4()), action_id=proposed.action_id, binding=binding)
        result = runtime.run(goal.goal_id, max_cycles_per_run=1)
        self.assertEqual("approval_unexecutable_reproposal_required", result.termination_reason)
        self.assertEqual("unexecutable", service.get_proposal(proposed.action_id)["status"])
        current = self.goals.get(goal.goal_id)
        self.assertEqual(0, current.tool_calls_used)
        self.assertEqual(GoalStatus.AWAITING_CONFIRMATION, current.status)
        self.assertEqual([], tool.calls)
        saved = self.store.get_state(f"runtime:{goal.goal_id}")[0]["last_action"]
        self.assertEqual("approval_unexecutable", saved["status"])
        self.assertEqual("foreground_wait_timeout", saved["error_code"])
        self.assertIn("waiting_started_at", saved)
        self.assertIn("waiting_deadline_at", saved)
        events = self.store.list_events()
        waiting = next(event for event in events
                       if event.event_type == "runtime.action_waiting_for_target")
        self.assertEqual(proposed.action_id, waiting.payload["action_id"])
        self.assertNotIn("wait-secret", json.dumps(waiting.payload))

    def test_missing_public_wait_method_fails_closed_without_adapter_fallback(self):
        tool = _Tool()
        tool.wait_for_target = None
        class _Adapter:
            calls = 0

            def wait_for_target(self, *_args, **_kwargs):
                self.calls += 1
                return True

        adapter = _Adapter()
        tool.adapter = adapter
        observer, planner = _Observer(), _Planner(tool.name, "missing-wait-secret")
        service = ActionApprovalService(self.store, self.goals, self.identity)
        runtime = AgentRuntime(self.store, self.goals, observer, planner, (tool,),
            poll_interval=0.001, action_approval_service=service)
        goal = self.goals.create("missing-wait-method", "Missing public wait method",
                                 max_cycles=2, max_tool_calls=1)
        proposed = runtime.run(goal.goal_id, max_cycles_per_run=1)
        binding = ApprovalBinding(**service.get_proposal(proposed.action_id)["binding"])
        ActionApprovalService(self.store, self.goals).approve(
            request_id=str(uuid4()), action_id=proposed.action_id, binding=binding)
        result = runtime.run(goal.goal_id, max_cycles_per_run=1)
        self.assertEqual("approval_unexecutable_reproposal_required", result.termination_reason)
        self.assertEqual("unexecutable", service.get_proposal(proposed.action_id)["status"])
        self.assertEqual(0, self.goals.get(goal.goal_id).tool_calls_used)
        self.assertEqual([], tool.calls)
        self.assertEqual(0, adapter.calls)
        self.assertEqual("foreground_wait_unavailable",
            self.store.get_state(f"runtime:{goal.goal_id}")[0]["last_action"]["error_code"])

    def test_lease_loss_during_foreground_wait_is_unexecutable(self):
        def lose_lease(cancel_check):
            self.store.update_state("scheduler:lease", {
                "run_id": self.scheduler_run_id, "owner_id": self.scheduler_owner,
                "parent_run_id": self.lifecycle_run_id,
                "expires_at": datetime.now(timezone.utc).timestamp() - 1},
                event_type="test.expire_scheduler_lease", event_payload={})
            return cancel_check()

        tool = _Tool(wait_behavior=lose_lease)
        observer, planner = _Observer(), _Planner(tool.name, "lease-secret")
        service = ActionApprovalService(self.store, self.goals, self.identity)
        runtime = AgentRuntime(self.store, self.goals, observer, planner, (tool,),
            poll_interval=0.001, action_approval_service=service)
        goal = self.goals.create("wait-lease-loss", "Lease loss during wait",
                                 max_cycles=2, max_tool_calls=1)
        proposed = runtime.run(goal.goal_id, max_cycles_per_run=1)
        binding = ApprovalBinding(**service.get_proposal(proposed.action_id)["binding"])
        ActionApprovalService(self.store, self.goals).approve(
            request_id=str(uuid4()), action_id=proposed.action_id, binding=binding)
        result = runtime.run(goal.goal_id, max_cycles_per_run=1)
        self.assertEqual("approval_unexecutable_reproposal_required", result.termination_reason)
        self.assertEqual("unexecutable", service.get_proposal(proposed.action_id)["status"])
        self.assertEqual(0, self.goals.get(goal.goal_id).tool_calls_used)
        self.assertEqual([], tool.calls)
        self.assertEqual("lease_lost",
            self.store.get_state(f"runtime:{goal.goal_id}")[0]["last_action"]["error_code"])

    def test_cancellation_during_foreground_wait_is_unexecutable(self):
        cancellation = {"requested": False}

        def cancel_wait(cancel_check):
            cancellation["requested"] = True
            return cancel_check()

        tool = _Tool(wait_behavior=cancel_wait)
        observer, planner = _Observer(), _Planner(tool.name, "cancel-secret")
        service = ActionApprovalService(self.store, self.goals, self.identity)
        runtime = AgentRuntime(self.store, self.goals, observer, planner, (tool,),
            poll_interval=0.001, action_approval_service=service)
        goal = self.goals.create("wait-cancel", "Cancellation during target wait",
                                 max_cycles=2, max_tool_calls=1)
        proposed = runtime.run(goal.goal_id, max_cycles_per_run=1)
        binding = ApprovalBinding(**service.get_proposal(proposed.action_id)["binding"])
        ActionApprovalService(self.store, self.goals).approve(
            request_id=str(uuid4()), action_id=proposed.action_id, binding=binding)
        result = runtime.run(goal.goal_id, max_cycles_per_run=1,
            cancel_check=lambda: cancellation["requested"])
        self.assertEqual("approval_unexecutable_reproposal_required", result.termination_reason)
        self.assertEqual("unexecutable", service.get_proposal(proposed.action_id)["status"])
        self.assertEqual(0, self.goals.get(goal.goal_id).tool_calls_used)
        self.assertEqual([], tool.calls)
        self.assertEqual("lifecycle_stopped",
            self.store.get_state(f"runtime:{goal.goal_id}")[0]["last_action"]["error_code"])

    def test_tool_failure_after_execution_begins_remains_uncertain(self):
        tool = _Tool(execute_error=RuntimeError("private helper detail"))
        tool.execute_error.error_code = "readback_mismatch;private stderr"
        observer, planner = _Observer(), _Planner(tool.name, "execution-error-secret")
        service = ActionApprovalService(self.store, self.goals, self.identity)
        runtime = AgentRuntime(self.store, self.goals, observer, planner, (tool,),
            poll_interval=0.001, action_approval_service=service)
        goal = self.goals.create("wait-then-fail", "Execution failure after target wait",
                                 max_cycles=2, max_tool_calls=1)
        proposed = runtime.run(goal.goal_id, max_cycles_per_run=1)
        binding = ApprovalBinding(**service.get_proposal(proposed.action_id)["binding"])
        ActionApprovalService(self.store, self.goals).approve(
            request_id=str(uuid4()), action_id=proposed.action_id, binding=binding)
        result = runtime.run(goal.goal_id, max_cycles_per_run=1)
        self.assertEqual("manual_action_review_required", result.termination_reason)
        self.assertEqual("uncertain", service.get_proposal(proposed.action_id)["status"])
        self.assertEqual(1, len(tool.calls))
        self.assertEqual(1, self.goals.get(goal.goal_id).tool_calls_used)
        durable = json.dumps([row for row in self.store.list_states()], ensure_ascii=False) + json.dumps(
            [event.payload for event in self.store.list_events()], ensure_ascii=False)
        self.assertNotIn("private helper detail", durable)
        self.assertNotIn("readback_mismatch;private stderr", durable)
        self.assertNotIn("execution-error-secret", durable)
        saved = self.store.get_state(f"runtime:{goal.goal_id}")[0]["last_action"]
        self.assertEqual("helper_failed_unknown", saved["error_code"])
        error_event = next(event for event in self.store.list_events()
                           if event.event_type == "runtime.tool_error")
        self.assertEqual("helper_failed_unknown", error_event.payload["error_code"])

    def test_whitelisted_execution_error_code_is_persisted_without_exception_text(self):
        failure = RuntimeError("private stderr detail")
        failure.error_code = "readback_mismatch"
        tool = _Tool(execute_error=failure)
        observer, planner = _Observer(), _Planner(tool.name, "safe-code-secret")
        service = ActionApprovalService(self.store, self.goals, self.identity)
        runtime = AgentRuntime(self.store, self.goals, observer, planner, (tool,),
            poll_interval=0.001, action_approval_service=service)
        goal = self.goals.create("safe-error-code", "Whitelist desktop error code",
                                 max_cycles=2, max_tool_calls=1)
        proposed = runtime.run(goal.goal_id, max_cycles_per_run=1)
        binding = ApprovalBinding(**service.get_proposal(proposed.action_id)["binding"])
        ActionApprovalService(self.store, self.goals).approve(
            request_id=str(uuid4()), action_id=proposed.action_id, binding=binding)
        runtime.run(goal.goal_id, max_cycles_per_run=1)
        self.assertEqual("readback_mismatch",
            self.store.get_state(f"runtime:{goal.goal_id}")[0]["last_action"]["error_code"])
        error_event = next(event for event in self.store.list_events()
                           if event.event_type == "runtime.tool_error")
        self.assertEqual("readback_mismatch", error_event.payload["error_code"])
        durable = json.dumps([row for row in self.store.list_states()], ensure_ascii=False) + json.dumps(
            [event.payload for event in self.store.list_events()], ensure_ascii=False)
        self.assertNotIn("private stderr detail", durable)
        self.assertNotIn("safe-code-secret", durable)

    def test_missing_parameters_invalidates_approved_action_before_planning(self):
        tool = _Tool()
        observer, planner = _Observer(), _Planner(tool.name, "new-secret")
        service = ActionApprovalService(self.store, self.goals, self.identity)
        runtime = AgentRuntime(self.store, self.goals, observer, planner, (tool,),
            poll_interval=0.001, action_approval_service=service)
        goal = self.goals.create("lost-args", "Lost parameter action", max_cycles=3, max_tool_calls=1)
        proposed = runtime.run(goal.goal_id, max_cycles_per_run=1)
        binding = ApprovalBinding(**service.get_proposal(proposed.action_id)["binding"])
        ActionApprovalService(self.store, self.goals).approve(
            request_id=str(uuid4()), action_id=proposed.action_id, binding=binding)
        restarted_service = ActionApprovalService(self.store, self.goals, self.identity)
        restarted = AgentRuntime(self.store, self.goals, observer, planner, (tool,),
            poll_interval=0.001, action_approval_service=restarted_service)
        result = restarted.run(goal.goal_id, max_cycles_per_run=1)
        self.assertEqual("approval_unexecutable_reproposal_required", result.termination_reason)
        self.assertEqual("unexecutable", restarted_service.get_proposal(proposed.action_id)["status"])
        self.assertEqual(GoalStatus.AWAITING_CONFIRMATION, self.goals.get(goal.goal_id).status)
        self.assertEqual((1, 1), (observer.calls, planner.calls))
        self.assertEqual([], tool.calls)

    def test_lost_claim_is_uncertain_and_never_replayed(self):
        tool = _Tool()
        observer, planner = _Observer(), _Planner(tool.name, "claimed-secret")
        service = ActionApprovalService(self.store, self.goals, self.identity)
        runtime = AgentRuntime(self.store, self.goals, observer, planner, (tool,),
            poll_interval=0.001, action_approval_service=service)
        goal = self.goals.create("claimed-lost", "Claimed action", max_cycles=3, max_tool_calls=1)
        proposed = runtime.run(goal.goal_id, max_cycles_per_run=1)
        binding = ApprovalBinding(**service.get_proposal(proposed.action_id)["binding"])
        ActionApprovalService(self.store, self.goals).approve(
            request_id=str(uuid4()), action_id=proposed.action_id, binding=binding)
        self.assertIsNotNone(service.claim(proposed.action_id, {tool.name: tool}))
        restarted_service = ActionApprovalService(self.store, self.goals, self.identity)
        restarted = AgentRuntime(self.store, self.goals, observer, planner, (tool,),
            poll_interval=0.001, action_approval_service=restarted_service)
        result = restarted.run(goal.goal_id, max_cycles_per_run=1)
        self.assertEqual("manual_action_review_required", result.termination_reason)
        self.assertEqual("uncertain", restarted_service.get_proposal(proposed.action_id)["status"])
        self.assertEqual(GoalStatus.AWAITING_CONFIRMATION, self.goals.get(goal.goal_id).status)
        self.assertEqual((1, 1), (observer.calls, planner.calls))
        self.assertEqual([], tool.calls)


if __name__ == "__main__":
    unittest.main()
