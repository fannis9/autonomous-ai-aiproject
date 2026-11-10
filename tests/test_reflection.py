"""Tests for bounded idle reflection and read-only autonomous goal admission."""

import json
import tempfile
import unittest
from pathlib import Path

from autonomous_ai.contracts import ModelOutputError, ModelResponse
from autonomous_ai.goals import GoalManager, GoalStatus
from autonomous_ai.memory import MemoryStore
from autonomous_ai.reflection import (LocalReflectionPlanner, PersistentReflectionEngine,
    list_reflection_candidates, reflection_status, review_reflection_candidate)
from autonomous_ai.store import SQLiteStore


class ReflectionModel:
    def __init__(self, titles=None, *, invalid_evidence=False):
        self.titles = list(titles or ["Inspect a recurring local anomaly without changing the system."])
        self.invalid_evidence = invalid_evidence
        self.requests = []

    def generate(self, request):
        self.requests.append(request)
        payload = json.loads(request.user_prompt)
        evidence = ("missing-event" if self.invalid_evidence
                    else payload["recent_events"][0]["event_id"])
        title = self.titles[min(len(self.requests) - 1, len(self.titles) - 1)]
        content = json.dumps({"summary": "The evidence supports one bounded follow-up.",
            "memory_candidates": [{"category": "semantic",
                "content": "A recurring local anomaly should be checked with read-only evidence first.",
                "claim_key": "reflection.test.anomaly", "confidence": 0.88,
                "evidence_event_ids": [evidence]}],
            "goal_candidates": [{"title": title, "kind": "system_maintenance",
                "priority": 40, "confidence": 0.95,
                "evidence_event_ids": [evidence]}]})
        return ModelResponse(request.request_id, content, "reflection-test", "test",
                             {"total_tokens": 100})


class ReflectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "reflection.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def add_events(store, count, prefix="e"):
        for index in range(count):
            store.append_event("goal.activity", {"goal_id": f"{prefix}-{index}",
                                                  "status": "completed"})

    def test_threshold_accumulates_then_reflects_and_admits_read_only_goal(self):
        model = ReflectionModel()
        with SQLiteStore(self.db) as store:
            self.add_events(store, 2)
            engine = PersistentReflectionEngine(store,
                LocalReflectionPlanner(model, timeout_seconds=1), min_events=3,
                batch_size=3, max_pending_events=10)
            self.assertFalse(engine.run_once())
            self.assertEqual([], model.requests)
            self.assertEqual(2, reflection_status(store)["cursor"]["pending_count"])

            self.add_events(store, 1, "later")
            self.assertTrue(engine.run_once())
            self.assertEqual(1, len(model.requests))
            goal = GoalManager(store).list()[0]
            self.assertEqual(GoalStatus.PENDING, goal.status)
            self.assertEqual(0, goal.max_tool_calls)
            self.assertEqual(2, goal.max_cycles)
            candidates = list_reflection_candidates(store)
            self.assertEqual(1, len(candidates))
            self.assertEqual("memory", candidates[0]["candidate_type"])
            completed = [event for event in store.list_events(limit=200)
                         if event.event_type == "reflection.completed"][-1]
            self.assertFalse(completed.payload["reflection_text_persisted"])
            self.assertNotIn("bounded follow-up", json.dumps(completed.payload))

    def test_memory_candidate_requires_manual_review_and_keeps_provenance(self):
        with SQLiteStore(self.db) as store:
            self.add_events(store, 3)
            engine = PersistentReflectionEngine(store,
                LocalReflectionPlanner(ReflectionModel(), timeout_seconds=1),
                min_events=3, batch_size=3, max_pending_events=10)
            engine.run_once()
            candidate = list_reflection_candidates(store)[0]
            result = review_reflection_candidate(store, candidate["candidate_id"], approve=True)
            memory = MemoryStore(store).get(result["result_id"])
            self.assertEqual("semantic", memory.category.value)
            self.assertEqual(candidate["reflection_event_id"], memory.source_event_id)
            self.assertEqual([], list_reflection_candidates(store))

    def test_daily_budget_stops_autonomous_goal_chains(self):
        model = ReflectionModel(["Read-only check A", "Read-only check B"])
        with SQLiteStore(self.db) as store:
            engine = PersistentReflectionEngine(store,
                LocalReflectionPlanner(model, timeout_seconds=1), min_events=2,
                batch_size=2, max_pending_events=20, max_auto_goals_per_day=1)
            self.add_events(store, 2, "first")
            self.assertTrue(engine.run_once())
            self.add_events(store, 2, "second")
            self.assertTrue(engine.run_once())
            self.assertEqual(1, len(GoalManager(store).list()))
            blocked = [item for item in list_reflection_candidates(store)
                       if item["candidate_type"] == "goal"]
            self.assertEqual(1, len(blocked))
            self.assertEqual("auto_budget_exhausted", blocked[0]["status"])

    def test_unknown_evidence_id_is_rejected_and_pending_batch_is_preserved(self):
        with SQLiteStore(self.db) as store:
            self.add_events(store, 2)
            engine = PersistentReflectionEngine(store,
                LocalReflectionPlanner(ReflectionModel(invalid_evidence=True), timeout_seconds=1),
                min_events=2, batch_size=2, max_pending_events=10,
                retry_delay_seconds=1)
            self.assertFalse(engine.run_once())
            self.assertEqual(2, reflection_status(store)["cursor"]["pending_count"])
            self.assertEqual([], GoalManager(store).list())
            self.assertEqual("failed", reflection_status(store)["run"]["status"])

    def test_external_control_after_model_prevents_candidate_persistence(self):
        checks = 0

        def cancelled():
            nonlocal checks
            checks += 1
            return checks >= 2

        with SQLiteStore(self.db) as store:
            self.add_events(store, 2)
            engine = PersistentReflectionEngine(store,
                LocalReflectionPlanner(ReflectionModel(), timeout_seconds=1),
                min_events=2, batch_size=2, max_pending_events=10)
            self.assertFalse(engine.run_once(cancel_check=cancelled))
            self.assertEqual([], GoalManager(store).list())
            self.assertEqual([], list_reflection_candidates(store))
            self.assertEqual(2, reflection_status(store)["cursor"]["pending_count"])
            self.assertEqual("interrupted", reflection_status(store)["run"]["status"])

    def test_goal_already_present_is_suppressed_before_review_queue(self):
        title = "Inspect a recurring local anomaly without changing the system."
        with SQLiteStore(self.db) as store:
            GoalManager(store).create("already-there", title, max_tool_calls=0)
            self.add_events(store, 2)
            engine = PersistentReflectionEngine(store,
                LocalReflectionPlanner(ReflectionModel([title]), timeout_seconds=1),
                min_events=2, batch_size=2, max_pending_events=10)
            self.assertTrue(engine.run_once())
            self.assertEqual([], [item for item in list_reflection_candidates(store)
                                  if item["candidate_type"] == "goal"])
            self.assertTrue(any(event.event_type ==
                "reflection.goal_candidate_suppressed_existing"
                for event in store.list_events(limit=200)))


if __name__ == "__main__":
    unittest.main()
