"""Focused fixed-workflow dispatch and exact approval boundary tests."""

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from autonomous_ai.action_approval import ActionApprovalService, ApprovalBinding, ActionApprovalPreconditionFailed
from autonomous_ai.contracts import ModelResponse
from autonomous_ai.goals import GoalManager, GoalKind, GoalStatus
from autonomous_ai.note_workflows import NoteWorkflowRepository
from autonomous_ai.note_workflow_runner import NoteWorkflowRunner, WorkflowGuardedModel, local_workflow_model_descriptor
from autonomous_ai.models import LocalModelContextExceeded, LocalModelPreflightUnavailable
from autonomous_ai.notes import WorkspaceCreateNoteTool, NotesRepository
from autonomous_ai.runtime import AgentRuntime
from autonomous_ai.store import SQLiteStore


class Model:
    def __init__(self, callback=None):
        self.calls = []
        self.callback = callback
    def generate(self, request):
        self.calls.append(request)
        if self.callback:
            self.callback()
        return ModelResponse(request.request_id, json.dumps({"summary": "Verified summary candidate"}), "fixture", "test")


class NoGeneric:
    def observe(self, *args, **kwargs):
        raise AssertionError("workflow must not observe desktop/memory")
    def plan(self, *args, **kwargs):
        raise AssertionError("workflow must not run generic planner")


class NoteWorkflowRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "notes"
        self.store = SQLiteStore(Path(self.temp.name) / "workflow.sqlite3")
        self.goals = GoalManager(self.store)
        self.parent, self.owner, self.scheduler, self.scheduler_owner = (str(uuid4()) for _ in range(4))
        expiry = datetime.now(timezone.utc).timestamp() + 300
        for key, value in (
            ("autonomy:run", {"run_id": self.parent, "owner": self.owner, "status": "running"}),
            ("autonomy:lease", {"run_id": self.parent, "owner": self.owner, "expires_at": expiry}),
            ("autonomy:control", {"command": "run"}),
            ("scheduler:run", {"run_id": self.scheduler, "status": "dispatching"}),
            ("scheduler:lease", {"run_id": self.scheduler, "owner_id": self.scheduler_owner,
                                  "parent_run_id": self.parent, "expires_at": expiry}),
            ("scheduler:control", {"command": "run"}),
        ):
            self.store.update_state(key, value, event_type="test.seed", event_payload={})
        self.identity = lambda: {"run_id": self.scheduler, "owner_id": self.scheduler_owner, "parent_run_id": self.parent}
        self.tool = WorkspaceCreateNoteTool(self.store, self.root)
        self.source_id = str(uuid4())
        args = {"filename": "source.md", "content": "Only the explicitly authorized source body."}
        written = self.tool.execute(args, action_id=self.source_id, cancel_check=lambda: False)
        self.assertTrue(self.tool.verify(args, written))
        self.repo = NoteWorkflowRepository(self.store, self.root)
        self.workflow_id = str(uuid4())
        selected = self.repo.select_source_checked(self.workflow_id, self.source_id, request_id=str(uuid4()))["workflow"]
        self.repo.authorize_source_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=selected["version"], source_sha256=selected["source_sha256"], local_model="fixture", confirmed=True)
        self.goal_id = "note-workflow:" + self.workflow_id
        self.model = Model()
        self.model_factory_kinds = []
        self.preflight_calls = []
        self.preflight_behavior = None
        self.make_runner()

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def make_runner(self):
        self.approvals = ActionApprovalService(self.store, self.goals, self.identity, workflow_repository=self.repo)
        self.runtime = AgentRuntime(self.store, self.goals, NoGeneric(), NoGeneric(), (self.tool,),
            action_approval_service=self.approvals)
        def model_factory(cancel_check, *, uploaded_file=False):
            self.model_factory_kinds.append(uploaded_file)
            return WorkflowGuardedModel(self.model, cancel_check)
        def local_preflight(request):
            self.preflight_calls.append(request)
            if self.preflight_behavior is not None:
                return self.preflight_behavior(request)
            return 1
        self.runner = NoteWorkflowRunner(self.store, self.goals, self.repo, self.runtime,
            model_factory, scheduler_identity=self.identity, local_model="fixture",
            local_preflight=local_preflight)

    def select_uploaded_workflow(self, raw=b"Uploaded private source snapshot."):
        self.workflow_id = str(uuid4())
        staged = self.repo.stage_uploaded_source_checked(self.workflow_id, request_id=str(uuid4()),
            filename="uploaded.md", raw=raw)["workflow"]
        preview = self.repo.read_staged_source(self.workflow_id)
        authorized = self.repo.authorize_source_checked(self.workflow_id, request_id=str(uuid4()),
            expected_version=preview["version"], source_sha256=preview["source_sha256"],
            local_model="fixture", confirmed=True, source_kind=preview["source_kind"],
            source_id=preview["source_id"], source_revision=preview["source_revision"],
            source_filename=preview["filename"], source_utf8_bytes=preview["source_utf8_bytes"],
            source_bom=preview["source_bom"])
        self.goal_id = authorized["workflow"]["goal_id"]
        return staged, preview

    def propose(self):
        self.assertEqual("workflow_candidate_ready", self.runner.run(self.goal_id, cancel_check=lambda: False).termination_reason)
        candidate = self.repo.get(self.workflow_id)
        self.repo.prepare_save_checked(self.workflow_id, request_id=str(uuid4()), expected_version=candidate["version"],
            candidate_revision=candidate["candidate_revision"], candidate_sha256=candidate["candidate_sha256"], confirmed=True)
        result = self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("awaiting_confirmation", result.termination_reason)
        return result.action_id, ApprovalBinding(**self.approvals.get_proposal(result.action_id)["binding"])

    def approve(self, action_id, binding):
        return ActionApprovalService(self.store, self.goals, workflow_repository=self.repo).approve(
            request_id=str(uuid4()), action_id=action_id, binding=binding)

    def test_generate_preview_approve_write_and_verify_without_generic_context(self):
        action_id, binding = self.propose()
        request = self.model.calls[0]
        self.assertEqual("Only the explicitly authorized source body.", request.user_prompt)
        self.assertEqual({"source.md"}, {path.name for path in self.root.iterdir()})
        self.approve(action_id, binding)
        result = self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("workflow_saved_verified", result.termination_reason)
        self.assertEqual(GoalStatus.COMPLETED, self.goals.get(self.goal_id).status)
        workflow = self.repo.get(self.workflow_id)
        self.assertEqual("saved_verified", workflow["state"])
        self.assertEqual(action_id, workflow["saved_note_id"])
        self.assertEqual("Verified summary candidate", NotesRepository(self.store, self.root).read_note(action_id)["content"])
        self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual(1, len(self.model.calls))
        self.assertEqual([], self.preflight_calls)
        durable = json.dumps(list(self.store.list_states())) + json.dumps([e.payload for e in self.store.list_events()])
        self.assertNotIn("Verified summary candidate", durable)
        self.assertNotIn(request.user_prompt, durable)

    def test_saved_verified_survives_runner_reconstruction_after_execution_freeze(self):
        action_id, binding = self.propose()
        self.approve(action_id, binding)
        self.assertEqual("workflow_saved_verified",
            self.runner.run(self.goal_id, cancel_check=lambda: False).termination_reason)
        saved = self.repo.get(self.workflow_id)
        self.assertEqual(("saved_verified", "verified"),
            (saved["state"], saved["save_execution_status"]))
        note_ids = {path.name for path in self.root.iterdir()}
        self.repo = NoteWorkflowRepository(self.store, self.root)
        self.make_runner()  # Reconstruct data/runtime/approval objects; no volatile action args.
        resumed = self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("workflow_saved_verified", resumed.termination_reason)
        self.assertEqual(saved["version"], self.repo.get(self.workflow_id)["version"])
        self.assertEqual(note_ids, {path.name for path in self.root.iterdir()})
        self.assertEqual(1, len(self.model.calls))

    def test_late_model_output_after_pause_is_discarded(self):
        def pause():
            current = self.repo.get(self.workflow_id)
            self.repo.pause_checked(self.workflow_id, request_id=str(uuid4()), expected_version=current["version"])
        self.model.callback = pause
        result = self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("workflow_generation_interrupted", result.termination_reason)
        self.assertEqual(0, self.repo.get(self.workflow_id)["candidate_revision"])
        self.assertEqual({"source.md"}, {path.name for path in self.root.iterdir()})

    def test_approval_decision_includes_workflow_snapshot_in_same_cas(self):
        action_id, binding = self.propose()
        original = self.store.update_states_with_idempotent_event
        raced = False
        def race(**kwargs):
            nonlocal raced
            if kwargs["event_id"].startswith("action-approval-decision:") and not raced:
                raced = True
                key = "note-workflow:" + self.workflow_id
                record, version = self.store.get_state(key)
                self.store.update_state(key, {**record, "paused": True}, expected_version=version,
                    event_type="test.concurrent_workflow_pause", event_payload={})
            return original(**kwargs)
        with patch.object(self.store, "update_states_with_idempotent_event", side_effect=race):
            with self.assertRaises(ActionApprovalPreconditionFailed):
                self.approve(action_id, binding)
        self.assertEqual("pending", self.approvals.get_proposal(action_id)["status"])
        self.assertEqual({"source.md"}, {path.name for path in self.root.iterdir()})

    def test_denial_decision_includes_workflow_snapshot_in_same_cas(self):
        action_id, binding = self.propose()
        original = self.store.update_states_with_idempotent_event
        raced = False
        def race(**kwargs):
            nonlocal raced
            if kwargs["event_id"].startswith("action-approval-decision:") and not raced:
                raced = True
                key = "note-workflow:" + self.workflow_id
                record, version = self.store.get_state(key)
                self.store.update_state(key, {**record, "paused": True}, expected_version=version,
                    event_type="test.concurrent_workflow_pause_before_deny", event_payload={})
            return original(**kwargs)
        with patch.object(self.store, "update_states_with_idempotent_event", side_effect=race):
            with self.assertRaises(ActionApprovalPreconditionFailed):
                ActionApprovalService(self.store, self.goals, workflow_repository=self.repo).deny(
                    request_id=str(uuid4()), action_id=action_id, binding=binding)
        self.assertEqual("pending", self.approvals.get_proposal(action_id)["status"])
        self.assertEqual("awaiting_save_approval", self.repo.get(self.workflow_id)["state"])

    def test_valid_denial_atomically_cancels_workflow_and_goal_without_note_effect(self):
        action_id, binding = self.propose()
        model_calls = len(self.model.calls)
        receipt = self.approvals.deny(request_id=str(uuid4()), action_id=action_id, binding=binding)
        self.assertEqual("denied", receipt["status"])
        self.assertIsNone(self.approvals.claim(action_id, {}))
        self.assertEqual(GoalStatus.CANCELLED, self.goals.get(self.goal_id).status)
        workflow = self.repo.get(self.workflow_id)
        self.assertEqual("cancelled", workflow["state"])
        self.assertFalse(workflow["save_requested"])
        self.assertEqual(action_id, workflow["action_id"])
        self.assertEqual({"source.md"}, {path.name for path in self.root.iterdir()})
        self.assertEqual(model_calls, len(self.model.calls))

    def test_lost_approval_requires_new_preview_request_and_new_action(self):
        action_id, binding = self.propose()
        self.approve(action_id, binding)
        self.make_runner()  # New scheduler service cannot restore volatile original args.
        self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("workflow_approval_lost", self.repo.get(self.workflow_id)["error_code"])
        self.assertEqual("unexecutable", self.approvals.get_proposal(action_id)["status"])
        current = self.repo.get(self.workflow_id)
        self.repo.continue_checked(self.workflow_id, request_id=str(uuid4()), expected_version=current["version"])
        self.assertEqual("candidate_ready", self.repo.get(self.workflow_id)["state"])
        before = [key for key, *_ in self.store.list_states() if key.startswith("action-approval:")]
        self.runner.run(self.goal_id, cancel_check=lambda: False)
        after = [key for key, *_ in self.store.list_states() if key.startswith("action-approval:")]
        self.assertEqual(before, after)  # Continue alone never restores approval.
        current = self.repo.get(self.workflow_id)
        self.repo.prepare_save_checked(self.workflow_id, request_id=str(uuid4()), expected_version=current["version"],
            candidate_revision=current["candidate_revision"], candidate_sha256=current["candidate_sha256"], confirmed=True)
        reproposed = self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("awaiting_confirmation", reproposed.termination_reason)
        self.assertNotEqual(action_id, reproposed.action_id)
        new_binding = ApprovalBinding(**self.approvals.get_proposal(reproposed.action_id)["binding"])
        self.approve(reproposed.action_id, new_binding)
        self.assertEqual("workflow_saved_verified", self.runner.run(self.goal_id, cancel_check=lambda: False).termination_reason)
        self.assertEqual(1, len(self.model.calls))
        self.assertEqual(2, len(list(self.root.iterdir())))

    def test_begin_execution_race_cannot_create_file_from_stale_candidate(self):
        action_id, binding = self.propose()
        self.approve(action_id, binding)
        original = self.store.update_states_with_idempotent_event
        def race(**kwargs):
            if kwargs["event_id"] == "action-approval-executing:" + action_id:
                key = "note-workflow:" + self.workflow_id
                record, version = self.store.get_state(key)
                self.store.update_state(key, {**record, "paused": True}, expected_version=version,
                    event_type="test.pre_effect_workflow_pause", event_payload={})
            return original(**kwargs)
        with patch.object(self.store, "update_states_with_idempotent_event", side_effect=race):
            self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("unexecutable", self.approvals.get_proposal(action_id)["status"])
        self.assertEqual({"source.md"}, {path.name for path in self.root.iterdir()})

    def test_edited_candidate_invalidates_previously_accepted_claim(self):
        action_id, binding = self.propose()
        self.approve(action_id, binding)
        current = self.repo.get(self.workflow_id)
        self.repo.write_candidate_checked(self.workflow_id, "edited.md", "Edited candidate",
            request_id=str(uuid4()), expected_version=current["version"])
        self.assertIsNone(self.approvals.claim(action_id, {self.tool.name: self.tool}))
        self.assertEqual("unexecutable", self.approvals.get_proposal(action_id)["status"])
        self.assertEqual({"source.md"}, {path.name for path in self.root.iterdir()})

    def test_lost_claim_is_uncertain_and_never_reproposed(self):
        action_id, binding = self.propose()
        self.approve(action_id, binding)
        self.assertIsNotNone(self.approvals.claim(action_id, {self.tool.name: self.tool}))
        self.make_runner()
        self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("uncertain", self.approvals.get_proposal(action_id)["status"])
        self.assertEqual("workflow_save_uncertain", self.repo.get(self.workflow_id)["error_code"])
        self.assertEqual({"source.md"}, {path.name for path in self.root.iterdir()})

    def test_changed_source_while_waiting_for_model_lease_is_not_sent(self):
        def waiting_factory(before_call):
            # Simulates the interval SerializedModel waits to acquire its shared lease.
            (self.root / "source.md").write_text("Changed after authorization", encoding="utf-8")
            return WorkflowGuardedModel(self.model, before_call)
        self.runner.model_factory = waiting_factory
        result = self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("workflow_source_changed", result.termination_reason)
        self.assertEqual([], self.model.calls)
        self.assertEqual(0, self.repo.get(self.workflow_id)["candidate_revision"])

    def test_uploaded_source_preflights_after_lease_guard_and_before_completion(self):
        _staged, preview = self.select_uploaded_workflow()
        result = self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("workflow_candidate_ready", result.termination_reason)
        self.assertEqual(1, len(self.preflight_calls))
        self.assertIs(self.preflight_calls[0], self.model.calls[0])
        self.assertEqual("Uploaded private source snapshot.", self.model.calls[0].user_prompt)
        self.assertEqual([True], self.model_factory_kinds)
        source = self.repo.read_authorized_source(self.workflow_id)
        self.assertEqual((preview["source_kind"], preview["source_id"], preview["source_revision"],
                          preview["source_sha256"]),
            (source["source_kind"], source["source_id"], source["source_revision"], source["source_sha256"]))

    def test_uploaded_source_preflight_failures_are_fixed_attention_without_completion(self):
        self._assert_preflight_failure(LocalModelContextExceeded, "workflow_context_exceeded")

    def test_uploaded_source_preflight_unavailable_fails_closed_without_completion(self):
        self._assert_preflight_failure(LocalModelPreflightUnavailable,
                                       "workflow_context_preflight_unavailable")

    def _assert_preflight_failure(self, error_type, expected):
        self.select_uploaded_workflow()
        def fail(_request):
            raise error_type()
        self.preflight_behavior = fail
        result = self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual(expected, result.termination_reason)
        self.assertEqual([], self.model.calls)
        self.assertEqual(0, self.repo.get(self.workflow_id)["candidate_revision"])
        self.assertEqual(expected, self.repo.get(self.workflow_id)["error_code"])

    def test_uploaded_source_change_while_waiting_for_model_lease_is_not_sent(self):
        self.select_uploaded_workflow()
        workflow = self.repo.get(self.workflow_id)
        source_path = self.repo.source_files.root / f"{workflow['source_id']}.source"
        def waiting_factory(before_call, *, uploaded_file=False):
            self.assertTrue(uploaded_file)
            source_path.write_bytes(b"Changed while waiting for model lease.")
            return WorkflowGuardedModel(self.model, before_call)
        self.runner.model_factory = waiting_factory
        result = self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("workflow_source_changed", result.termination_reason)
        self.assertEqual([], self.model.calls)
        self.assertEqual([], self.preflight_calls)

    def test_uploaded_descriptor_is_saved_and_snapshot_bound_through_approval_cas_steps(self):
        self.select_uploaded_workflow()
        workflow = self.repo.get(self.workflow_id)
        expected_descriptor = {"source_kind": workflow["source_kind"], "source_id": workflow["source_id"],
            "source_revision": workflow["source_revision"], "source_sha256": workflow["source_sha256"]}
        original = self.store.update_states_with_idempotent_event
        observed = []
        def capture(**kwargs):
            event_id = kwargs["event_id"]
            if event_id.startswith(("action-approval-proposed:", "action-approval-decision:",
                                    "action-approval-claim:", "action-approval-executing:")):
                snapshot = self.store.get_state("note-workflow:" + self.workflow_id)
                self.assertEqual(snapshot, kwargs["expected_states"]["note-workflow:" + self.workflow_id])
                observed.append(event_id.split(":", 1)[0])
            return original(**kwargs)
        with patch.object(self.store, "update_states_with_idempotent_event", side_effect=capture):
            action_id, binding = self.propose()
            proposal = self.approvals.get_proposal(action_id)
            for key, value in expected_descriptor.items():
                self.assertEqual(value, proposal["workflow_binding"][key])
            self.approve(action_id, binding)
            result = self.runner.run(self.goal_id, cancel_check=lambda: False)
        self.assertEqual("workflow_saved_verified", result.termination_reason)
        self.assertEqual(["action-approval-proposed", "action-approval-decision",
                          "action-approval-claim", "action-approval-executing"], observed)
        self.assertEqual(1, len(self.preflight_calls))
        self.assertEqual(1, len(self.model.calls))

    def test_generic_runtime_cannot_plan_a_workflow(self):
        self.assertEqual("workflow_dispatch_required", self.runtime.run(self.goal_id).termination_reason)
        self.assertEqual([], self.model.calls)

    def test_local_descriptor_rejects_cloud_hostnames_and_endpoint_overrides(self):
        for url in ("https://cloud.example/v1", "http://localhost:8080/v1", "http://127.0.0.1:8080/path", "http://user@127.0.0.1:8080"):
            with self.assertRaises(ValueError):
                local_workflow_model_descriptor(SimpleNamespace(model_url=url, model_name="fixture"))
        self.assertEqual("fixture", local_workflow_model_descriptor(SimpleNamespace(model_url="http://127.0.0.1:8080/v1", model_name="fixture")))


if __name__ == "__main__":
    unittest.main()
