"""End-to-end tests for bounded P6 goal execution and lifecycle controls."""

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from autonomous_ai.contracts import ModelError, ModelTimeout
from autonomous_ai.desktop import ObservationError
from autonomous_ai.goals import GoalKind, GoalManager, GoalStatus, InvalidGoalTransition
from autonomous_ai.runtime import AgentRuntime, RuntimeAction, RuntimeDecision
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

    def test_structured_decision_normalizes_local_model_zero_wait_sentinel(self):
        parsed = RuntimeDecision.parse(json.dumps({"summary": "done", "done": True,
            "wait_seconds": 0, "action": None}))
        self.assertTrue(parsed.done)
        self.assertIsNone(parsed.wait_seconds)
        with self.assertRaises(ModelError):
            RuntimeDecision.parse(json.dumps({"summary": "invalid wait", "done": False,
                "wait_seconds": 0, "action": None}))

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


if __name__ == "__main__":
    unittest.main()
