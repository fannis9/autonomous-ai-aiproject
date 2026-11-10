"""Tests for persistent event-triggered monitoring and optional cloud routing."""

import json
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from autonomous_ai.contracts import ModelResponse, ModelUnavailable
from autonomous_ai.store import SQLiteStore
from autonomous_ai.memory import MemoryCategory, MemoryStore
from autonomous_ai.supervisor import (EventAnalysis, LocalEventInterpreter, ObservationSnapshot,
    PersistentSupervisor, SupervisorLeaseHeld, list_supervisor_candidates,
    request_supervisor_control, review_supervisor_candidate, supervisor_status)
from autonomous_ai.goals import GoalManager, GoalStatus


LOCAL_JSON = json.dumps({"significance": "high", "complexity": "complex", "sensitivity": "ordinary",
    "confidence": 0.93, "summary": "Several related application changes need analysis.",
    "candidate_goal": "Explain the changes without operating the applications."})


class StaticModel:
    def __init__(self, content=LOCAL_JSON, *, error=None, name="test-model"):
        self.content, self.error, self.name, self.requests = content, error, name, []

    def generate(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return ModelResponse(request.request_id, self.content, self.name, "test",
                             {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70})


class ChangingSource:
    def __init__(self, values):
        self.values = list(values)
        self.calls = 0

    def observe(self):
        self.calls += 1
        value = self.values[min(self.calls - 1, len(self.values) - 1)]
        return ObservationSnapshot("synthetic", "window-fingerprint", value)


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "supervisor.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def _supervisor(store, source, local, **kwargs):
        return PersistentSupervisor(store, source, LocalEventInterpreter(local, timeout_seconds=2),
            poll_interval=0.1, stable_samples=1, heartbeat_seconds=0.1,
            lease_seconds=5, **kwargs)

    def test_persists_hash_only_processes_stable_change_once_and_releases_lease(self):
        secret = "Fixture has a fake password=top-secret-value"
        local = StaticModel()
        with SQLiteStore(self.db) as store:
            result = self._supervisor(store, ChangingSource([secret]), local).run(max_processed_events=1)
            self.assertEqual(1, result["processed_events"])
            self.assertEqual("stopped", result["status"])
            self.assertEqual(1, len(local.requests))
            state = supervisor_status(store)
            self.assertEqual("stopped", state["run"]["status"])
            self.assertIsNone(state["lease"]["owner"])
            checkpoint = state["checkpoint"]
            self.assertEqual("processed", checkpoint["status"])
            self.assertEqual(64, len(checkpoint["last_text_sha256"]))
            persisted = json.dumps(store.list_states(prefix="supervisor:"), ensure_ascii=False)
            persisted += json.dumps([event.payload for event in store.list_events()], ensure_ascii=False)
            self.assertNotIn(secret, persisted)
            self.assertNotIn("top-secret-value", persisted)

    def test_unchanged_observation_does_not_reinvoke_model(self):
        local = StaticModel()
        source = ChangingSource(["stable screen"])
        stop = threading.Event()
        with SQLiteStore(self.db) as store:
            runner = self._supervisor(store, source, local)
            timer = threading.Timer(0.35, stop.set)
            timer.start()
            runner.run(stop_event=stop)
            timer.cancel()
            self.assertEqual(1, len(local.requests))
            self.assertGreaterEqual(source.calls, 2)
            changes = [event for event in store.list_events() if event.event_type == "supervisor.observation_changed"]
            self.assertEqual(1, len(changes))

    def test_second_process_cannot_take_unexpired_lease(self):
        with SQLiteStore(self.db) as store:
            first = self._supervisor(store, ChangingSource(["x"]), StaticModel())
            second = self._supervisor(store, ChangingSource(["y"]), StaticModel())
            first._acquire_lease()
            try:
                with self.assertRaises(SupervisorLeaseHeld):
                    second._acquire_lease()
            finally:
                first._release_lease()

    def test_new_parent_lifecycle_reclaims_orphaned_child_lease(self):
        with SQLiteStore(self.db) as store:
            old = PersistentSupervisor(store, ChangingSource(["x"]),
                LocalEventInterpreter(StaticModel(), timeout_seconds=2),
                poll_interval=0.1, stable_samples=1, heartbeat_seconds=0.1,
                lease_seconds=5, parent_run_id="old-parent")
            old._acquire_lease()
            old._renew_lease()
            self.assertEqual("old-parent", supervisor_status(store)["lease"]["parent_run_id"])
            store.update_state("autonomy:lease",
                {"owner": "new-owner", "run_id": "new-parent",
                 "expires_at": datetime.now(timezone.utc).timestamp() + 60},
                event_type="test.new_parent_acquired", event_payload={})
            new = PersistentSupervisor(store, ChangingSource(["y"]),
                LocalEventInterpreter(StaticModel(), timeout_seconds=2),
                poll_interval=0.1, stable_samples=1, heartbeat_seconds=0.1,
                lease_seconds=5, parent_run_id="new-parent")
            new._acquire_lease()
            try:
                lease = supervisor_status(store)["lease"]
                self.assertEqual("new-parent", lease["parent_run_id"])
                self.assertEqual(new._owner, lease["owner"])
            finally:
                new._release_lease()

    def test_same_text_in_a_different_foreground_window_is_a_new_observation(self):
        first = ObservationSnapshot("window-A", "A", "same contents")
        second = ObservationSnapshot("window-B", "B", "same contents")
        self.assertEqual(first.text_sha256, second.text_sha256)
        self.assertNotEqual(PersistentSupervisor._observation_sha256(first),
                            PersistentSupervisor._observation_sha256(second))

    def test_complex_ordinary_event_calls_cloud_with_summary_only(self):
        local = StaticModel()
        cloud = StaticModel(json.dumps({"analysis": "Review the related facts before proposing work.",
                                        "candidate_goal": "Prepare an evidence-based review."}), name="fake-cloud")
        with SQLiteStore(self.db) as store:
            runner = self._supervisor(store, ChangingSource(["Private full screen text should never leave local." ]),
                local, cloud_model=cloud, cloud_enabled=True, cloud_daily_token_budget=5000,
                cloud_daily_request_budget=1)
            runner.run(max_processed_events=1)
            self.assertEqual(1, len(cloud.requests))
            self.assertNotIn("Private full screen text", cloud.requests[0].user_prompt)
            self.assertEqual(512, cloud.requests[0].max_output_tokens)
            budget = store.get_state("supervisor:cloud-budget:" + runner._now().date().isoformat())[0]
            self.assertEqual(1, budget["calls"])
            self.assertGreaterEqual(budget["reserved_tokens"], 582)
            event = [e for e in store.list_events() if e.event_type == "supervisor.event_processed"][-1]
            self.assertEqual("completed", event.payload["decision"]["cloud"]["status"])
            second = runner._cloud_escalate(EventAnalysis("high", "complex", "ordinary", 0.9,
                "A second complex summary.", "Review a second task.", "test-model", "test", None),
                ObservationSnapshot("synthetic", "another-window", "raw second screen"))
            self.assertEqual("daily_request_budget_exhausted", second["status"])
            self.assertEqual(1, len(cloud.requests))

    def test_sensitive_or_disabled_complex_event_never_calls_cloud(self):
        sensitive_json = json.dumps({"significance": "high", "complexity": "complex", "sensitivity": "sensitive",
            "confidence": 0.9, "summary": "A complex private account screen.", "candidate_goal": None})
        cloud = StaticModel()
        with SQLiteStore(self.db) as store:
            runner = self._supervisor(store, ChangingSource(["account fixture"]),
                StaticModel(sensitive_json), cloud_model=cloud, cloud_enabled=True)
            runner.run(max_processed_events=1)
            self.assertEqual([], cloud.requests)
        with SQLiteStore(self.db) as store:
            # An ordinary but complex local decision is still local-only by default.
            runner = self._supervisor(store, ChangingSource(["ordinary fixture"]), StaticModel(),
                cloud_model=cloud, cloud_enabled=False)
            runner.run(max_processed_events=1)
            self.assertEqual([], cloud.requests)

    def test_high_confidence_ordinary_candidate_survives_and_requires_review(self):
        with SQLiteStore(self.db) as store:
            self._supervisor(store, ChangingSource(["ordinary work context"]), StaticModel()).run(
                max_processed_events=1)
            candidates = list_supervisor_candidates(store)
            self.assertEqual(1, len(candidates))
            candidate = candidates[0]
            self.assertEqual("awaiting_review", candidate["status"])
            self.assertEqual([], GoalManager(store).list())
            result = review_supervisor_candidate(store, candidate["candidate_id"], approve=True)
            goal = GoalManager(store).get(result["goal_id"])
            self.assertEqual("approved", result["status"])
            self.assertEqual(GoalStatus.PENDING, goal.status)
            self.assertEqual("exploration", goal.kind.value)
            self.assertEqual(3, goal.max_cycles)
            self.assertEqual(1, goal.max_tool_calls)
            self.assertEqual([], list_supervisor_candidates(store))

    def test_ordinary_experience_is_saved_and_retrieved_for_later_local_reasoning(self):
        later_model = StaticModel()
        with SQLiteStore(self.db) as store:
            self._supervisor(store, ChangingSource(["first ordinary work context"]),
                StaticModel()).run(max_processed_events=1)
            memories = MemoryStore(store).retrieve("related application", categories=(MemoryCategory.EPISODIC,))
            self.assertEqual(1, len(memories))
            self.assertEqual("Several related application changes need analysis.", memories[0].memory.content)
            self._supervisor(store, ChangingSource(["second related application work context"]), later_model).run(
                max_processed_events=1)
            self.assertIn(memories[0].memory.memory_id, later_model.requests[0].user_prompt)
            decision = store.get_state(PersistentSupervisor.CHECKPOINT_KEY)[0]["last_decision"]
            self.assertIn(memories[0].memory.memory_id, decision["retrieved_memory_ids"])

    def test_local_model_failure_is_logged_and_monitor_stays_usable(self):
        with SQLiteStore(self.db) as store:
            result = self._supervisor(store, ChangingSource(["changing screen"]),
                StaticModel(error=ModelUnavailable("offline"))).run(max_processed_events=1)
            self.assertEqual("stopped", result["status"])
            self.assertEqual("analysis_failed", store.get_state(PersistentSupervisor.CHECKPOINT_KEY)[0]["status"])
            self.assertTrue(any(e.event_type == "supervisor.local_analysis_failed" for e in store.list_events()))

    def test_control_requests_are_persisted_for_another_process(self):
        with SQLiteStore(self.db) as store:
            request_supervisor_control(store, "pause")
            self.assertEqual("pause", supervisor_status(store)["control"]["command"])
            request_supervisor_control(store, "run")
            self.assertEqual("run", supervisor_status(store)["control"]["command"])
            with self.assertRaises(ValueError):
                request_supervisor_control(store, "erase")

    def test_revisiting_an_identical_observation_reuses_episodic_memory(self):
        with SQLiteStore(self.db) as store:
            for text in ("screen A", "screen B", "screen A"):
                self._supervisor(store, ChangingSource([text]), StaticModel()).run(
                    max_processed_events=1)
            memories = store._connection.execute(
                "SELECT memory_id,content FROM memories WHERE category='episodic' ORDER BY created_at"
            ).fetchall()
            self.assertEqual(2, len(memories))
            self.assertEqual(2, len({row["memory_id"] for row in memories}))

    def test_restart_abandons_old_pending_id_and_uses_fresh_observation_event(self):
        with SQLiteStore(self.db) as store:
            old_id = "old-pending"
            store.update_state(PersistentSupervisor.CHECKPOINT_KEY,
                {"status": "thinking", "pending_event_id": old_id,
                 "pending_text_sha256": "a" * 64, "raw_observation_persisted": False},
                event_type="supervisor.observation_pending",
                event_payload={"run_id": "old-run", "observation_event_id": old_id},
                expected_version=0, event_id=f"supervisor-pending-state:{old_id}")
            self._supervisor(store, ChangingSource(["fresh screen"]), StaticModel()).run(
                max_processed_events=1)
            events = store.list_events(limit=200)
            self.assertTrue(any(event.event_type == "supervisor.pending_abandoned"
                                and event.payload["observation_event_id"] == old_id
                                for event in events))
            changed = [event for event in events
                       if event.event_type == "supervisor.observation_changed"]
            self.assertEqual(1, len(changed))
            self.assertNotEqual(old_id, changed[0].payload["observation_event_id"])

    def test_stop_requested_by_local_inference_prevents_cloud_goal_and_memory(self):
        cloud = StaticModel()
        with SQLiteStore(self.db) as store:
            class StopDuringInference(StaticModel):
                def generate(self, request):
                    response = super().generate(request)
                    request_supervisor_control(store, "stop")
                    return response

            result = self._supervisor(store, ChangingSource(["stop after local inference"]),
                StopDuringInference(), cloud_model=cloud, cloud_enabled=True).run()
            self.assertEqual(0, result["processed_events"])
            self.assertEqual([], cloud.requests)
            self.assertEqual([], list_supervisor_candidates(store))
            self.assertEqual([], MemoryStore(store).retrieve("application",
                categories=(MemoryCategory.EPISODIC,)))
            checkpoint = store.get_state(PersistentSupervisor.CHECKPOINT_KEY)[0]
            self.assertEqual("interrupted", checkpoint["status"])
            self.assertIsNone(checkpoint["pending_event_id"])

    def test_paused_monitor_renews_lease_until_external_stop(self):
        stop = threading.Event()
        with SQLiteStore(self.db) as store:
            request_supervisor_control(store, "pause")
            timer = threading.Timer(0.35, stop.set)
            timer.start()
            result = self._supervisor(store, ChangingSource(["not observed while paused"]),
                StaticModel()).run(stop_event=stop)
            timer.cancel()
            heartbeats = [event for event in store.list_events(limit=200)
                          if event.event_type == "supervisor.heartbeat"]
            self.assertGreaterEqual(len(heartbeats), 2)
            self.assertEqual("paused", result["status"])


if __name__ == "__main__":
    unittest.main()
