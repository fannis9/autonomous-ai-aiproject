"""End-to-end tests for bounded P6 goal execution and lifecycle controls."""

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from autonomous_ai.contracts import ModelError, ModelOutputError, ModelRequest, ModelResponse, ModelTimeout
from autonomous_ai.desktop import ObservationError
from autonomous_ai.goals import GoalKind, GoalManager, GoalStatus, InvalidGoalTransition
from autonomous_ai.runtime import (AgentRuntime, GoalRunLeaseHeld, ModelRuntimePlanner,
    RUNTIME_DECISION_SCHEMA, RuntimeAction, RuntimeDecision)
from autonomous_ai.store import SQLiteStore


class ScriptedObserver:
    def __init__(self, text: str = "current state"):
        self.text = text
        self.calls = 0

    def observe(self, goal, *, cancel_check):
        self.calls += 1
        return "test_observer", self.text


class ScriptedPlanner:
    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.calls = 0

    def plan(self, goal, source, observation, memories, tools, previous_action):
        self.calls += 1
        current = self.decisions.pop(0)
        if isinstance(current, Exception):
            raise current
        return current


class FakeTool:
    name = "write_test_value"
    description = "Write a test-only value."
    arguments_schema = {"type": "object", "required": ["value"]}
    timeout_seconds = 1.0

    def __init__(self, *, error=None):
        self.calls = []
        self.error = error
        self.recovery = None

    def validate_arguments(self, arguments):
        if set(arguments) != {"value"} or not isinstance(arguments["value"], str):
            raise ValueError("invalid test arguments")

    def execute(self, arguments, *, action_id, cancel_check):
        self.calls.append((action_id, arguments["value"]))
        if self.error:
            raise self.error
        return {"verified": True, "value_sha256": hashlib.sha256(arguments["value"].encode()).hexdigest()}

    def verify(self, arguments, result):
        return result["verified"] and result["value_sha256"] == hashlib.sha256(arguments["value"].encode()).hexdigest()

    def recover_action(self, action_id):
        return self.recovery


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "runtime.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def setup_runtime(self, store, planner, tool=None, observer=None):
        goals = GoalManager(store)
        observer = observer or ScriptedObserver()
        runtime = AgentRuntime(store, goals, observer, planner, (tool,) if tool else (), poll_interval=0.001)
        return goals, observer, runtime

    def test_note_model_done_and_existing_file_cannot_complete(self):
        (Path(self.temp.name) / "already.md").write_text("existing file", encoding="utf-8")
        with SQLiteStore(self.db_path) as store:
            goals, _, runtime = self.setup_runtime(store,
                ScriptedPlanner([RuntimeDecision("Already exists", True)]))
            goals.create("note-done", "Create note", kind=GoalKind.NOTE)
            result = runtime.run("note-done")
            self.assertEqual("note_verification_required", result.termination_reason)
            self.assertEqual(GoalStatus.AWAITING_CONFIRMATION.value, result.status)
            self.assertEqual(0, result.tool_calls_used)

    def test_note_cannot_execute_another_registered_tool(self):
        tool = FakeTool()
        with SQLiteStore(self.db_path) as store:
            goals, _, runtime = self.setup_runtime(store, ScriptedPlanner([
                RuntimeDecision("write", False, RuntimeAction(tool.name, {"value": "x"}))]), tool)
            goals.create("note-wrong-tool", "Create note", kind=GoalKind.NOTE)
            result = runtime.run("note-wrong-tool", approve_action=lambda *_: True)
            self.assertEqual("note_tool_not_allowed", result.termination_reason)
            self.assertEqual([], tool.calls)
            self.assertEqual(0, result.tool_calls_used)

    def test_note_manual_approval_completes_after_durable_verified_write(self):
        from autonomous_ai.notes import WorkspaceCreateNoteTool, NotesRepository
        content = "笔" * 16000
        with SQLiteStore(self.db_path) as store:
            tool = WorkspaceCreateNoteTool(store, Path(self.temp.name) / "notes")
            goals, _, runtime = self.setup_runtime(store, ScriptedPlanner([
                RuntimeDecision("write note", False, RuntimeAction(tool.name,
                    {"filename": "complete.md", "content": content}))]), tool)
            goals.create("note-write", "Create note", kind=GoalKind.NOTE)
            result = runtime.run("note-write", approve_action=lambda *_: True)
            self.assertEqual(GoalStatus.COMPLETED.value, result.status)
            action = store.get_state("runtime:note-write")[0]["last_action"]
            self.assertEqual("verified", action["status"])
            self.assertEqual(result.action_id, action["action_id"])
            events = [event.event_type for event in store.list_events()]
            self.assertIn("runtime.action_verified", events)
        with SQLiteStore(self.db_path) as store:
            self.assertEqual(GoalStatus.COMPLETED, GoalManager(store).get("note-write").status)
            self.assertEqual(content, NotesRepository(store, Path(self.temp.name) / "notes")
                             .read_note(result.action_id)["content"])

    def test_note_verification_checkpoint_failure_cannot_report_completion(self):
        from unittest.mock import patch
        from autonomous_ai.notes import WorkspaceCreateNoteTool
        with SQLiteStore(self.db_path) as store:
            tool = WorkspaceCreateNoteTool(store, Path(self.temp.name) / "notes")
            goals, _, runtime = self.setup_runtime(store, ScriptedPlanner([
                RuntimeDecision("write", False, RuntimeAction(tool.name,
                    {"filename": "checkpoint.md", "content": "body"}))]), tool)
            goals.create("note-checkpoint", "Create note", kind=GoalKind.NOTE, max_cycles=1)
            original = runtime._checkpoint
            def fail_verified(goal_id, update, event_type, payload):
                if event_type == "runtime.action_verified":
                    raise OSError("simulated durable write failure")
                return original(goal_id, update, event_type, payload)
            with patch.object(runtime, "_checkpoint", side_effect=fail_verified):
                with self.assertRaises(OSError):
                    runtime.run("note-checkpoint", approve_action=lambda *_: True)
            self.assertNotEqual(GoalStatus.COMPLETED, goals.get("note-checkpoint").status)
            self.assertEqual("prepared", store.get_state("runtime:note-checkpoint")[0]["last_action"]["status"])
            # Tool recovery reopens and verifies durable metadata; no second write/model call.
            self.assertEqual(GoalStatus.COMPLETED.value, runtime.run("note-checkpoint").status)

    def test_structured_decision_normalizes_local_model_zero_wait_sentinel(self):
        parsed = RuntimeDecision.parse(json.dumps({"summary": "done", "done": True,
            "wait_seconds": 0, "action": None}))
        self.assertTrue(parsed.done)
        self.assertIsNone(parsed.wait_seconds)
        with self.assertRaises(ModelError):
            RuntimeDecision.parse(json.dumps({"summary": "invalid wait", "done": False,
                "wait_seconds": 0, "action": None}))

    def test_note_planner_schema_requires_one_registered_note_action(self):
        from autonomous_ai.notes import WorkspaceCreateNoteTool
        class CaptureModel:
            request = None
            def generate(self, request):
                self.request = request
                return ModelResponse(request.request_id, json.dumps({"summary": "Create note",
                    "done": False, "wait_seconds": None, "action": {"tool": "workspace_create_note",
                    "arguments": {"filename": "fixture.md", "content": "fixture"}}}), "fixture", "test")
        with SQLiteStore(self.db_path) as store:
            goal = GoalManager(store).create("schema-note", "Create fixture note", kind=GoalKind.NOTE)
            tool = WorkspaceCreateNoteTool(store, Path(self.temp.name) / "notes")
            model = CaptureModel()
            decision = ModelRuntimePlanner(model).plan(goal, "workspace_notes", "Available", (), (tool,), None)
            self.assertEqual("workspace_create_note", decision.action.tool)
            schema = model.request.json_schema
            self.assertNotIn("oneOf", schema)
            self.assertEqual({"const": False}, schema["properties"]["done"])
            self.assertEqual({"type": "null"}, schema["properties"]["wait_seconds"])
            fields = schema["properties"]["action"]["properties"]
            self.assertEqual({"const": "workspace_create_note"}, fields["tool"])
            self.assertEqual(tool.arguments_schema, fields["arguments"])
            self.assertFalse(fields["arguments"]["additionalProperties"])
            self.assertFalse((Path(self.temp.name) / "notes").exists())
        self.assertEqual({"type": "string", "minLength": 1},
            RUNTIME_DECISION_SCHEMA["oneOf"][1]["properties"]["action"]["properties"]["tool"])

    def test_runtime_planner_sends_schema_and_accepts_strict_json_only(self):
        decision_json = json.dumps({"summary": "fixture complete", "done": True,
                                    "wait_seconds": None, "action": None})

        class CapturingModel:
            def __init__(self):
                self.request = None

            def generate(self, request: ModelRequest) -> ModelResponse:
                self.request = request
                return ModelResponse(request.request_id, decision_json, "fixture", "test")

        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goal = goals.create("structured-plan", "Report fixture state", max_cycles=1,
                                max_tool_calls=0)
            model = CapturingModel()
            decision = ModelRuntimePlanner(model).plan(goal, "synthetic", "fixture only",
                                                       (), (), None)
        self.assertTrue(decision.done)
        self.assertEqual(RUNTIME_DECISION_SCHEMA, model.request.json_schema)
        self.assertIn("Return only one JSON object", model.request.system_prompt)
        branches = RUNTIME_DECISION_SCHEMA["oneOf"]
        self.assertEqual(3, len(branches))
        for branch in branches:
            self.assertEqual({"summary", "done", "wait_seconds", "action"},
                             set(branch["properties"]))
            self.assertEqual({"summary", "done", "wait_seconds", "action"},
                             set(branch["required"]))
            self.assertFalse(branch["additionalProperties"])
        done_fields = branches[0]["properties"]
        self.assertEqual({"const": True}, done_fields["done"])
        self.assertEqual({"type": "null"}, done_fields["wait_seconds"])
        self.assertEqual({"type": "null"}, done_fields["action"])
        action_fields = branches[1]["properties"]
        self.assertEqual({"const": False}, action_fields["done"])
        self.assertEqual({"type": "null"}, action_fields["wait_seconds"])
        self.assertEqual({"type": "object", "additionalProperties": False,
            "properties": {"tool": {"type": "string", "minLength": 1},
                           "arguments": {"type": "object"}},
            "required": ["tool", "arguments"]}, action_fields["action"])
        wait_fields = branches[2]["properties"]
        self.assertEqual({"const": False}, wait_fields["done"])
        self.assertEqual({"type": "number", "exclusiveMinimum": 0, "maximum": 300},
                         wait_fields["wait_seconds"])
        self.assertEqual({"type": "null"}, wait_fields["action"])

        invalid_variants = (
            "<think>considering fixture</think>\n" + decision_json,
            "Here is the result: " + decision_json,
            "```json\n" + decision_json + "\n```",
            decision_json + "\n" + decision_json,
            decision_json[:-1] + ', "tool":"unsafe"}',
            json.dumps({"summary": "conflicting decision", "done": True,
                        "wait_seconds": None, "action": {"tool": "unsafe", "arguments": {}}}),
        )
        for response in invalid_variants:
            with self.subTest(response_kind=response[:24]), self.assertRaises(ModelOutputError):
                RuntimeDecision.parse(response)

    def test_cognitive_only_planner_schema_removes_action_branch(self):
        class CapturingModel:
            request = None

            def generate(self, request):
                self.request = request
                return ModelResponse(request.request_id, json.dumps({
                    "summary": "wait for next cycle", "done": False,
                    "wait_seconds": 60, "action": None}), "fixture", "test")

        with SQLiteStore(self.db_path) as store:
            goal = GoalManager(store).create("cognitive-schema", "No tools",
                kind=GoalKind.EXPLORATION, max_tool_calls=0)
            model = CapturingModel()
            decision = ModelRuntimePlanner(model, allow_actions=False).plan(
                goal, "durable_goal_metadata", "metadata", (), (), None)
        self.assertEqual(60, decision.wait_seconds)
        branches = model.request.json_schema["oneOf"]
        self.assertEqual(2, len(branches))
        self.assertEqual(({"const": True}, {"const": False}),
                         (branches[0]["properties"]["done"],
                          branches[1]["properties"]["done"]))
        self.assertTrue(all(branch["properties"]["action"] == {"type": "null"}
                            for branch in branches))
        self.assertIn("No tool actions are available", model.request.user_prompt)
        self.assertIn("no action authority", model.request.system_prompt)
        with self.assertRaises(ValueError):
            ModelRuntimePlanner(model, allow_actions=1)

    def test_model_usage_is_recorded_as_noncontent_planning_metadata(self):
        usage = {"prompt_tokens": 24, "completion_tokens": 12, "total_tokens": 36}
        decision = RuntimeDecision("goal is complete", True, model_usage=usage)
        with SQLiteStore(self.db_path) as store:
            goals, _observer, runtime = self.setup_runtime(store, ScriptedPlanner([decision]))
            goals.create("usage-task", "Complete a fixture task", max_cycles=1, max_tool_calls=0)
            result = runtime.run("usage-task")
            self.assertEqual("completed", result.status)
            planned = next(event for event in store.list_events() if event.event_type == "runtime.planned")
            self.assertEqual(usage, planned.payload["model_usage"])

    def test_action_requires_approval_then_is_verified_and_recorded(self):
        secret = "transient test value"
        tool = FakeTool()
        planner = ScriptedPlanner([
            RuntimeDecision("set the test field", False, RuntimeAction(tool.name, {"value": secret})),
            RuntimeDecision("goal is complete", True),
        ])
        with SQLiteStore(self.db_path) as store:
            goals, observer, runtime = self.setup_runtime(store, planner, tool,
                ScriptedObserver("sensitive observation"))
            goals.create("task", "Perform a test edit", max_cycles=3, max_tool_calls=1)
            approvals = []
            result = runtime.run("task", approve_action=lambda action_id, adapter, args:
                approvals.append((action_id, adapter.name, args["value"])) or True)
            self.assertEqual("completed", result.status)
            self.assertEqual(2, result.cycles_used)
            self.assertEqual(1, result.tool_calls_used)
            self.assertEqual(1, len(tool.calls))
            self.assertEqual(1, len(approvals))
            action_events = [event.event_type for event in store.list_events()
                             if event.event_type.startswith("runtime.action_")]
            self.assertEqual(["runtime.action_awaiting_confirmation", "runtime.action_prepared",
                              "runtime.action_verified"], action_events)
            persisted = store._encode([event.payload for event in store.list_events()])
            state = store._encode(store.get_state("runtime:task")[0])
            self.assertNotIn(secret, persisted + state)
            self.assertNotIn("sensitive observation", persisted + state)

    def test_denied_action_waits_and_no_side_effect_occurs(self):
        tool = FakeTool()
        planner = ScriptedPlanner([RuntimeDecision("needs permission", False,
            RuntimeAction(tool.name, {"value": "x"}))])
        with SQLiteStore(self.db_path) as store:
            goals, _observer, runtime = self.setup_runtime(store, planner, tool)
            goals.create("deny", "Wait for approval")
            result = runtime.run("deny", approve_action=lambda *_: False)
            self.assertEqual(GoalStatus.AWAITING_CONFIRMATION.value, result.status)
            self.assertEqual("awaiting_confirmation", result.termination_reason)
            self.assertEqual([], tool.calls)

    def test_wait_can_yield_then_be_woken_and_resumed(self):
        planner = ScriptedPlanner([RuntimeDecision("wait for a refresh", False, wait_seconds=30),
                                   RuntimeDecision("refreshed state is complete", True)])
        with SQLiteStore(self.db_path) as store:
            goals, observer, runtime = self.setup_runtime(store, planner)
            goals.create("wait", "Wait for update", max_cycles=3)
            first = runtime.run("wait", wait_for_wake=False)
            self.assertEqual(GoalStatus.WAITING.value, first.status)
            self.assertEqual("scheduled_wait", first.termination_reason)
            with self.assertRaises(InvalidGoalTransition):
                goals.wake("wait", command_id="early-wake")
            goals.wake("wait", command_id="manual-wake", force=True)
            final = runtime.run("wait")
            self.assertEqual(GoalStatus.COMPLETED.value, final.status)
            self.assertEqual(2, observer.calls)
            event_types = [event.event_type for event in store.list_events()]
            self.assertIn("goal.waiting", event_types)
            self.assertIn("goal.woken", event_types)

    def test_model_errors_retry_within_goal_cycle_budget_then_fail(self):
        planner = ScriptedPlanner([ModelTimeout("private network detail"), ModelError("offline"),
                                   ModelError("third failure")])
        with SQLiteStore(self.db_path) as store:
            goals, observer, runtime = self.setup_runtime(store, planner)
            goals.create("model-error", "Resilient task", max_cycles=4)
            result = runtime.run("model-error")
            self.assertEqual(GoalStatus.FAILED.value, result.status)
            self.assertEqual("model_error_limit", result.termination_reason)
            self.assertEqual(3, observer.calls)
            self.assertEqual(3, planner.calls)
            saved = str(store.get_state("runtime:model-error")[0])
            self.assertNotIn("private network detail", saved)

    def test_tool_failure_is_not_retried(self):
        tool = FakeTool(error=RuntimeError("sensitive tool output"))
        planner = ScriptedPlanner([RuntimeDecision("try one safe action", False,
            RuntimeAction(tool.name, {"value": "once"}))])
        with SQLiteStore(self.db_path) as store:
            goals, _observer, runtime = self.setup_runtime(store, planner, tool)
            goals.create("tool-error", "Stop on tool failure")
            result = runtime.run("tool-error", approve_action=lambda *_: True)
            self.assertEqual(GoalStatus.FAILED.value, result.status)
            self.assertEqual("tool_failed", result.termination_reason)
            self.assertEqual(1, len(tool.calls))
            events = str([event.payload for event in store.list_events()])
            self.assertNotIn("sensitive tool output", events)
            resumed = runtime.run("tool-error", approve_action=lambda *_: True)
            self.assertEqual("manual_action_review_required", resumed.termination_reason)
            self.assertEqual(1, len(tool.calls))

    def test_verified_action_is_recovered_after_restart_without_reexecution(self):
        tool = FakeTool()
        tool.recovery = "verified"
        planner = ScriptedPlanner([RuntimeDecision("recovered state is complete", True)])
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("recover", "Recover after a crash", max_cycles=3)
            goals.transition("recover", GoalStatus.IN_PROGRESS, command_id="start")
            goals.consume_cycle("recover", command_id="reserved")
            runtime = AgentRuntime(store, goals, ScriptedObserver(), planner, (tool,))
            runtime._checkpoint("recover", {"last_action": {"action_id": "action-1", "tool": tool.name,
                "arguments_sha256": "a" * 64, "cycle": 1, "status": "prepared"}},
                "runtime.action_prepared", {"action_id": "action-1"})
            result = runtime.run("recover")
            self.assertEqual(GoalStatus.COMPLETED.value, result.status)
            self.assertEqual([], tool.calls)
            self.assertIn("runtime.action_recovered", [event.event_type for event in store.list_events()])

    def test_database_failure_before_action_prepare_prevents_tool_execution(self):
        tool = FakeTool()
        planner = ScriptedPlanner([RuntimeDecision("set field", False,
            RuntimeAction(tool.name, {"value": "once"}))])
        with SQLiteStore(self.db_path) as store:
            goals, _observer, runtime = self.setup_runtime(store, planner, tool)
            goals.create("db-before", "Fail closed before action")
            original = runtime._checkpoint

            def failing_checkpoint(goal_id, changes, event_type, payload):
                if event_type == "runtime.action_prepared":
                    raise sqlite3.OperationalError("database unavailable")
                return original(goal_id, changes, event_type, payload)

            runtime._checkpoint = failing_checkpoint
            with self.assertRaises(sqlite3.OperationalError):
                runtime.run("db-before", approve_action=lambda *_: True)
            self.assertEqual([], tool.calls)

    def test_database_failure_after_action_is_recovered_without_duplicate(self):
        tool = FakeTool()
        tool.recovery = "verified"
        action = RuntimeDecision("set field", False, RuntimeAction(tool.name, {"value": "once"}))
        with SQLiteStore(self.db_path) as store:
            goals, _observer, runtime = self.setup_runtime(store, ScriptedPlanner([action]), tool)
            goals.create("db-after", "Recover after checkpoint failure", max_cycles=3)
            original = runtime._checkpoint

            def failing_checkpoint(goal_id, changes, event_type, payload):
                if event_type == "runtime.action_verified":
                    raise sqlite3.OperationalError("database unavailable after action")
                return original(goal_id, changes, event_type, payload)

            runtime._checkpoint = failing_checkpoint
            with self.assertRaises(sqlite3.OperationalError):
                runtime.run("db-after", approve_action=lambda *_: True)
            self.assertEqual(1, len(tool.calls))
            recovered = AgentRuntime(store, goals, ScriptedObserver(),
                ScriptedPlanner([RuntimeDecision("verified state is complete", True)]), (tool,))
            result = recovered.run("db-after")
            self.assertEqual(GoalStatus.COMPLETED.value, result.status)
            self.assertEqual(1, len(tool.calls))

    def test_uncertain_action_requires_manual_review_and_never_replays(self):
        tool = FakeTool()
        planner = ScriptedPlanner([RuntimeDecision("done after review", True)])
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("review", "Inspect an uncertain action", max_cycles=3)
            goals.transition("review", GoalStatus.IN_PROGRESS, command_id="start")
            goals.consume_cycle("review", command_id="reserved")
            runtime = AgentRuntime(store, goals, ScriptedObserver(), planner, (tool,))
            runtime._checkpoint("review", {"last_action": {"action_id": "action-2", "tool": tool.name,
                "arguments_sha256": "b" * 64, "cycle": 1, "status": "uncertain"}},
                "runtime.action_uncertain", {"action_id": "action-2"})
            waiting = runtime.run("review")
            self.assertEqual("manual_action_review_required", waiting.termination_reason)
            runtime.review_action("review", "action-2", outcome="not-applied", confirmed_inspection=True)
            complete = runtime.run("review")
            self.assertEqual(GoalStatus.COMPLETED.value, complete.status)
            self.assertEqual([], tool.calls)

    def test_external_pause_during_planning_prevents_action(self):
        tool = FakeTool()
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("pause-race", "Do not act after pause")

            class PausingPlanner:
                def plan(self, *args):
                    goals.transition("pause-race", GoalStatus.PAUSED, command_id="external-pause")
                    return RuntimeDecision("would change field", False,
                        RuntimeAction(tool.name, {"value": "forbidden"}))

            runtime = AgentRuntime(store, goals, ScriptedObserver(), PausingPlanner(), (tool,))
            result = runtime.run("pause-race", approve_action=lambda *_: True)
            self.assertEqual(GoalStatus.PAUSED.value, result.status)
            self.assertEqual([], tool.calls)

    def test_cancel_during_observation_is_preserved_and_prevents_planning(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("cancel-observe", "Cancel during capture")

            class CancellingObserver:
                def observe(self, goal, *, cancel_check):
                    goals.transition("cancel-observe", GoalStatus.CANCELLED, command_id="external-cancel")
                    raise ObservationError("cancelled capture")

            planner = ScriptedPlanner([RuntimeDecision("not reachable", True)])
            runtime = AgentRuntime(store, goals, CancellingObserver(), planner)
            result = runtime.run("cancel-observe")
            self.assertEqual(GoalStatus.CANCELLED.value, result.status)
            self.assertEqual("cancelled", result.termination_reason)
            self.assertEqual(0, planner.calls)

    def test_cancel_after_observation_returns_prevents_planning(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("cancel-return", "Cancel just after capture")

            class CancellingObserver:
                def observe(self, goal, *, cancel_check):
                    result = ("test", "captured before cancellation")
                    goals.transition("cancel-return", GoalStatus.CANCELLED, command_id="external-cancel-return")
                    return result

            planner = ScriptedPlanner([RuntimeDecision("must not plan", True)])
            runtime = AgentRuntime(store, goals, CancellingObserver(), planner)
            result = runtime.run("cancel-return")
            self.assertEqual(GoalStatus.CANCELLED.value, result.status)
            self.assertEqual(0, planner.calls)

    def test_goal_types_priority_and_resource_budgets_are_persistent(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create("explore", "Explore", kind=GoalKind.EXPLORATION)
            goals.create("maint", "Maintain", kind=GoalKind.SYSTEM_MAINTENANCE)
            goals.create("commit", "Commit", kind=GoalKind.COMMITMENT, max_cycles=1, max_tool_calls=0)
            ordered = goals.list()
            self.assertEqual(["commit", "maint", "explore"], [goal.goal_id for goal in ordered])
            self.assertEqual(GoalKind.COMMITMENT, goals.get("commit").kind)
            goals.transition("commit", GoalStatus.IN_PROGRESS, command_id="start")
            goals.consume_cycle("commit", command_id="cycle-1")
            exhausted = goals.consume_cycle("commit", command_id="cycle-2")
            self.assertEqual(GoalStatus.BUDGET_EXHAUSTED, exhausted.status)

    def test_one_cycle_dispatch_yields_without_resuming_suspended_goals(self):
        planner = ScriptedPlanner([
            RuntimeDecision("one bounded cycle", False, wait_seconds=10),
            RuntimeDecision("second cycle complete", True),
        ])
        with SQLiteStore(self.db_path) as store:
            goals, _observer, runtime = self.setup_runtime(store, planner)
            goals.create("bounded-dispatch", "Run one cycle at a time", max_cycles=3)
            first = runtime.run("bounded-dispatch", max_cycles_per_run=1)
            self.assertEqual("scheduled_wait", first.termination_reason)
            goals.wake("bounded-dispatch", command_id="wake", force=True)
            second = runtime.run("bounded-dispatch", max_cycles_per_run=1)
            self.assertEqual(GoalStatus.COMPLETED.value, second.status)

            goals.create("paused-dispatch", "Remain paused")
            goals.transition("paused-dispatch", GoalStatus.PAUSED, command_id="pause")
            paused = runtime.run("paused-dispatch", resume_suspended=False)
            self.assertEqual("suspended_paused", paused.termination_reason)
            self.assertEqual(GoalStatus.PAUSED, goals.get("paused-dispatch").status)

    def test_external_stop_after_planning_prevents_plan_checkpoint_and_action(self):
        tool = FakeTool()
        planner = ScriptedPlanner([RuntimeDecision("would edit", False,
            RuntimeAction(tool.name, {"value": "never"}))])
        checks = 0

        def stop_after_planning():
            nonlocal checks
            checks += 1
            return checks >= 4

        with SQLiteStore(self.db_path) as store:
            goals, _observer, runtime = self.setup_runtime(store, planner, tool)
            goals.create("external-stop", "Stop between planning and action")
            result = runtime.run("external-stop", approve_action=lambda *_: True,
                                 cancel_check=stop_after_planning)
            self.assertEqual("external_stop", result.termination_reason)
            self.assertEqual([], tool.calls)
            self.assertNotIn("runtime.planned", [event.event_type for event in store.list_events()])

    def test_goal_run_lease_prevents_manual_and_scheduler_overlap(self):
        with SQLiteStore(self.db_path) as first_store, SQLiteStore(self.db_path) as second_store:
            first_goals, _observer, first_runtime = self.setup_runtime(
                first_store, ScriptedPlanner([RuntimeDecision("done", True)]))
            first_goals.create("leased", "Only one runner may own this goal")
            second_runtime = AgentRuntime(second_store, GoalManager(second_store),
                ScriptedObserver(), ScriptedPlanner([RuntimeDecision("not reached", True)]))
            first_runtime._acquire_goal_lease("leased", "first-owner", 60)
            try:
                with self.assertRaises(GoalRunLeaseHeld):
                    second_runtime.run("leased")
            finally:
                first_runtime._release_goal_lease("leased", "first-owner")
            result = second_runtime.run("leased")
            self.assertEqual(GoalStatus.COMPLETED.value, result.status)


if __name__ == "__main__":
    unittest.main()
