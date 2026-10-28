"""Read-only bounded cognition loop tests."""

import json
import tempfile
import unittest
from pathlib import Path

from autonomous_ai.cognition import ReadOnlyCognitionLoop, TextObservation
from autonomous_ai.contracts import ModelRequest, ModelResponse, ModelTimeout
from autonomous_ai.models import PlanProposer
from autonomous_ai.memory import MemoryCategory, MemoryStore
from autonomous_ai.store import SQLiteStore


class FakeModel:
    def __init__(self, outputs: list[str] | None = None, error: Exception | None = None,
                 usage: dict[str, int] | None = None):
        self.outputs, self.error, self.requests, self.usage = outputs or [], error, [], usage

    def generate(self, request: ModelRequest) -> ModelResponse:
        self.requests.append(request)
        if self.error:
            raise self.error
        return ModelResponse(request.request_id, self.outputs.pop(0), "fake", "test", self.usage)


class CognitionLoopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "agent.sqlite3"

    def tearDown(self) -> None:
        self.temp.cleanup()

    @staticmethod
    def response(text: str = "A read-only summary", steps: list[str] | None = None) -> str:
        return json.dumps({"summary": text, "steps": steps or [], "needs_user_confirmation": False})

    def test_one_turn_records_observation_and_proposal_without_tools(self) -> None:
        model = FakeModel([self.response(steps=["compare the supplied facts"])],
                          usage={"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20})
        with SQLiteStore(self.path) as store:
            loop = ReadOnlyCognitionLoop(store, PlanProposer(model))
            result = loop.start("s1", "Summarize", TextObservation("user_text", "Fact A"), max_turns=1)
            self.assertEqual("budget_exhausted", result.status)
            self.assertEqual(1, result.completed_turns)
            self.assertEqual("Fact A", model.requests[0].user_prompt.split("Read-only observation:\n")[1].split("\n")[0])
            self.assertEqual(["cognition.started", "cognition.turn_started", "cognition.proposal_recorded"],
                             [e.event_type for e in store.list_events()])
            self.assertEqual({"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
                             store.list_events()[-1].payload["usage"])

    def test_budget_and_resume_after_database_reopen(self) -> None:
        fake = FakeModel([self.response("first"), self.response("second")])
        with SQLiteStore(self.path) as store:
            loop = ReadOnlyCognitionLoop(store, PlanProposer(fake))
            result = loop.start("s2", "Analyze", TextObservation("fixture", "sample"), max_turns=2)
            self.assertEqual("awaiting_input", result.status)
        with SQLiteStore(self.path) as reopened:
            result = ReadOnlyCognitionLoop(reopened, PlanProposer(fake)).resume(
                "s2", observation=TextObservation("fixture", "sample"))
            self.assertEqual("budget_exhausted", result.status)
            self.assertEqual(2, result.completed_turns)

    def test_pause_and_cancel_stop_model_calls(self) -> None:
        fake = FakeModel([self.response()])
        with SQLiteStore(self.path) as store:
            loop = ReadOnlyCognitionLoop(store, PlanProposer(fake))
            loop.start("s3", "Analyze", TextObservation("fixture", "sample"), max_turns=3)
            paused = loop.pause("s3")
            self.assertEqual("paused", paused.status)
            cancelled = loop.cancel("s3")
            self.assertEqual("cancelled", cancelled.status)
            self.assertEqual(1, len(fake.requests))
            self.assertEqual("cancelled", loop.resume("s3").status)

    def test_model_timeout_is_persisted_as_resumable_error(self) -> None:
        with SQLiteStore(self.path) as store:
            loop = ReadOnlyCognitionLoop(store, PlanProposer(FakeModel(error=ModelTimeout("late"))))
            result = loop.start("s4", "Analyze", TextObservation("fixture", "sample"), max_turns=2)
            self.assertEqual("model_error", result.status)
            self.assertEqual("ModelTimeout", store.get_state("cognition:s4")[0]["last_error"])

    def test_invalid_model_json_persists_error_and_never_creates_proposal(self) -> None:
        with SQLiteStore(self.path) as store:
            loop = ReadOnlyCognitionLoop(store, PlanProposer(FakeModel(["not json"])))
            result = loop.start("s5", "Analyze", TextObservation("fixture", "sample"), max_turns=2)
            self.assertEqual("model_error", result.status)
            self.assertEqual(0, len(result.proposals))

    def test_retry_does_not_consume_turn_budget_and_checks_observation_hash(self) -> None:
        fake = FakeModel(error=ModelTimeout("late"))
        with SQLiteStore(self.path) as store:
            loop = ReadOnlyCognitionLoop(store, PlanProposer(fake), max_retries=1)
            result = loop.start("s6", "Analyze", TextObservation("fixture", "sample"), max_turns=1)
            self.assertEqual(1, result.completed_turns)
            self.assertIsNone(store.get_state("cognition:s6")[0]["observation"]["text"])
            with self.assertRaises(ValueError):
                loop.resume("s6", observation=TextObservation("fixture", "different"))
            self.assertEqual(1, len(fake.requests))

    def test_retry_limit_is_separate_from_success_turns(self) -> None:
        fake = FakeModel(error=ModelTimeout("late"))
        with SQLiteStore(self.path) as store:
            loop = ReadOnlyCognitionLoop(store, PlanProposer(fake), max_retries=1)
            loop.start("s7", "Analyze", TextObservation("fixture", "sample"), max_turns=1)
            retry = loop.resume("s7", observation=TextObservation("fixture", "sample"))
            self.assertEqual("model_error", retry.status)
            failed = loop.resume("s7", observation=TextObservation("fixture", "sample"))
            self.assertEqual("failed", failed.status)
            self.assertEqual(1, failed.completed_turns)
            self.assertEqual(2, len(fake.requests))

    def test_observation_text_can_be_persisted_only_when_explicitly_enabled(self) -> None:
        with SQLiteStore(self.path) as store:
            loop = ReadOnlyCognitionLoop(store, PlanProposer(FakeModel([self.response()])),
                                         persist_observation_text=True)
            loop.start("s8", "Analyze", TextObservation("fixture", "non-sensitive sample"), max_turns=1)
            self.assertEqual("non-sensitive sample",
                             store.get_state("cognition:s8")[0]["observation"]["text"])

    def test_retrieved_memory_is_in_prompt_and_actual_reference_is_recorded(self) -> None:
        model = FakeModel([self.response("Use the remembered local model")])
        with SQLiteStore(self.path) as store:
            event = store.append_event("user.preference", {"source": "user"}, event_id="pref-event")
            memories = MemoryStore(store)
            memory = memories.add(MemoryCategory.SEMANTIC, "The project uses local Qwen model", source_event_id=event.event_id)
            loop = ReadOnlyCognitionLoop(store, PlanProposer(model), memory_store=memories)
            loop.start("memory-session", "Recall local Qwen preference",
                       TextObservation("fixture", "local Qwen setup"), max_turns=1)
            self.assertIn(memory.memory_id, model.requests[0].user_prompt)
            self.assertEqual([memory.memory_id], memories.references("memory-session", 1))
            proposal = store.get_state("cognition:memory-session")[0]["proposals"][0]
            self.assertEqual([memory.memory_id], proposal["memory_ids"])

    def test_sensitive_observation_session_can_avoid_persisting_model_echo(self) -> None:
        sensitive = "classified-window-content"
        echoed = self.response(sensitive)
        with SQLiteStore(self.path) as store:
            loop = ReadOnlyCognitionLoop(store, PlanProposer(FakeModel([echoed])),
                persist_observation_text=False, persist_proposal_content=False)
            result = loop.start("private-ui", "Summarize", TextObservation("uia:hash", sensitive), max_turns=1)
            self.assertIn(sensitive, result.proposals[0]["summary"])  # returned transiently to caller
            saved = str(store.get_state("cognition:private-ui")[0])
            events = str([event.payload for event in store.list_events()])
            self.assertNotIn(sensitive, saved)
            self.assertNotIn(sensitive, events)
            self.assertFalse(store.get_state("cognition:private-ui")[0]["proposals"][0]["content_persisted"])

    def test_inflight_turn_after_process_crash_retries_same_turn_id(self) -> None:
        observation = TextObservation("fixture", "sample")
        with SQLiteStore(self.path) as store:
            store.update_state("cognition:s9", {
                "session_id": "s9", "goal": "Analyze", "observation": {"source": "fixture", "text": "sample"},
                "observation_sha256": __import__("hashlib").sha256(b"sample").hexdigest(),
                "status": "in_flight", "max_turns": 1, "turns_started": 1,
                "attempts": 1, "max_retries": 1, "retry_count": 0, "proposals": [],
            }, event_type="cognition.turn_started", event_payload={"turn": 1}, expected_version=0,
               event_id="cognition:s9:turn:1:started")
        fake = FakeModel([self.response("recovered")])
        with SQLiteStore(self.path) as reopened:
            result = ReadOnlyCognitionLoop(reopened, PlanProposer(fake), max_retries=1).resume("s9", observation=observation)
            self.assertEqual("budget_exhausted", result.status)
            self.assertEqual(1, result.completed_turns)
            self.assertEqual("s9-turn-1", fake.requests[0].request_id)


if __name__ == "__main__":
    unittest.main()
