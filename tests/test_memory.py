"""Evidence-linked memory storage, retrieval, conflict, and budget tests."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from autonomous_ai.memory import MemoryCategory, MemoryStatus, MemoryStore
from autonomous_ai.store import SQLiteStore


class MemoryStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "memory.sqlite3"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_add_retrieve_with_source_and_structured_filters(self) -> None:
        with SQLiteStore(self.path) as db:
            source = db.append_event("user.fact", {"source": "test"}, event_id="e-fact")
            memories = MemoryStore(db)
            memory = memories.add(MemoryCategory.SEMANTIC, "The local model is Qwen3-8B", source_event_id=source.event_id,
                                  confidence=.95, claim_key="model.identity")
            found = memories.retrieve("Qwen3", categories=(MemoryCategory.SEMANTIC,), limit=1, max_chars=50)
            self.assertEqual(memory.memory_id, found[0].memory.memory_id)
            self.assertEqual("e-fact", found[0].source_event.event_id)
            self.assertLessEqual(sum(len(x.memory.content) for x in found), 50)

    def test_conflicting_claims_are_marked_and_can_be_resolved_with_history(self) -> None:
        with SQLiteStore(self.path) as db:
            db.append_event("evidence.one", {"v": 1}, event_id="e1")
            db.append_event("evidence.two", {"v": 2}, event_id="e2")
            memories = MemoryStore(db)
            first = memories.add(MemoryCategory.SEMANTIC, "Model has 8B parameters", source_event_id="e1", claim_key="model.size")
            second = memories.add(MemoryCategory.SEMANTIC, "Model has 14B parameters", source_event_id="e2", claim_key="model.size")
            self.assertEqual(MemoryStatus.CONTESTED, memories.get(first.memory_id).status)
            self.assertEqual(memories.get(first.memory_id).conflict_group, memories.get(second.memory_id).conflict_group)
            memories.resolve_conflict(first.memory_id, [second.memory_id])
            self.assertEqual(MemoryStatus.ACTIVE, memories.get(first.memory_id).status)
            self.assertEqual(MemoryStatus.SUPERSEDED, memories.get(second.memory_id).status)
            self.assertGreaterEqual(len(memories.history(first.memory_id)), 2)

    def test_repeated_identical_claim_is_idempotent_and_not_marked_conflicting(self) -> None:
        with SQLiteStore(self.path) as db:
            db.append_event("evidence", {}, event_id="same-source")
            memories = MemoryStore(db)
            first = memories.add(MemoryCategory.SEMANTIC, "Python is used", source_event_id="same-source", claim_key="stack.python")
            again = memories.add(MemoryCategory.SEMANTIC, "Python is used", source_event_id="same-source", claim_key="stack.python")
            self.assertEqual(first.memory_id, again.memory_id)
            self.assertEqual(MemoryStatus.ACTIVE, memories.get(first.memory_id).status)

    def test_temporal_filter_excludes_expired_and_archive_is_not_default_retrieved(self) -> None:
        with SQLiteStore(self.path) as db:
            db.append_event("e", {}, event_id="e")
            memories = MemoryStore(db)
            old = memories.add(MemoryCategory.PROSPECTIVE, "Call tomorrow", source_event_id="e",
                               valid_until=datetime.now(timezone.utc) - timedelta(days=1))
            active = memories.add(MemoryCategory.WORKING, "Current focus", source_event_id="e")
            memories.update(active.memory_id, status=MemoryStatus.ARCHIVED)
            self.assertEqual([], memories.retrieve("Call Current"))

    def test_reference_recording_is_ordered_and_idempotent(self) -> None:
        with SQLiteStore(self.path) as db:
            db.append_event("source", {}, event_id="e")
            memories = MemoryStore(db)
            a = memories.add(MemoryCategory.EPISODIC, "one", source_event_id="e")
            b = memories.add(MemoryCategory.PROCEDURAL, "two", source_event_id="e")
            memories.record_references("s", 1, [b.memory_id, a.memory_id])
            memories.record_references("s", 1, [b.memory_id, a.memory_id])
            self.assertEqual([b.memory_id, a.memory_id], memories.references("s", 1))


if __name__ == "__main__":
    unittest.main()
