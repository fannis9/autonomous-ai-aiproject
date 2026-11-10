"""Evidence-linked memory storage, retrieval, conflict, and budget tests."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from autonomous_ai.memory import (MAX_QUERY_CHARS, MAX_QUERY_TERMS, MAX_QUERY_TERM_CHARS,
    MemoryCategory, MemoryStatus, MemoryStore, _query_terms)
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

    def test_all_memory_categories_round_trip(self) -> None:
        with SQLiteStore(self.path) as db:
            db.append_event("source", {}, event_id="e")
            memories = MemoryStore(db)
            for category in MemoryCategory:
                memory = memories.add(category, f"Evidence for {category.value}",
                                      source_event_id="e")
                self.assertEqual(category, memories.get(memory.memory_id).category)

    def test_confidence_boundaries_are_accepted_and_out_of_range_values_rejected(self) -> None:
        with SQLiteStore(self.path) as db:
            db.append_event("source", {}, event_id="e")
            memories = MemoryStore(db)
            for confidence in (0, 1):
                memory = memories.add(MemoryCategory.SEMANTIC, f"boundary {confidence}",
                                      source_event_id="e", confidence=confidence)
                self.assertEqual(confidence, memory.confidence)
            for confidence in (-0.001, 1.001):
                with self.subTest(confidence=confidence), self.assertRaises(ValueError):
                    memories.add(MemoryCategory.SEMANTIC, "out of range",
                                 source_event_id="e", confidence=confidence)

    def test_valid_from_excludes_memory_until_start_time(self) -> None:
        with SQLiteStore(self.path) as db:
            db.append_event("source", {}, event_id="e")
            memories = MemoryStore(db)
            start = datetime.now(timezone.utc) + timedelta(days=1)
            future = memories.add(MemoryCategory.PROSPECTIVE, "Future appointment",
                                  source_event_id="e", valid_from=start)
            before_start = start - timedelta(seconds=1)
            at_start = start + timedelta(seconds=1)
            self.assertEqual([], memories.retrieve("appointment", as_of=before_start))
            self.assertEqual([future.memory_id],
                             [item.memory.memory_id for item in memories.retrieve("appointment", as_of=at_start)])

    def test_explicit_status_filter_selects_requested_statuses(self) -> None:
        with SQLiteStore(self.path) as db:
            db.append_event("source", {}, event_id="e")
            memories = MemoryStore(db)
            active = memories.add(MemoryCategory.SEMANTIC, "Active finding", source_event_id="e")
            archived = memories.add(MemoryCategory.WORKING, "Archived finding", source_event_id="e")
            memories.update(archived.memory_id, status=MemoryStatus.ARCHIVED)
            found = memories.retrieve("finding", statuses=(MemoryStatus.ARCHIVED,))
            self.assertEqual([archived.memory_id], [item.memory.memory_id for item in found])
            self.assertNotIn(active.memory_id, [item.memory.memory_id for item in found])

    def test_result_count_limit_is_independent_of_character_budget(self) -> None:
        with SQLiteStore(self.path) as db:
            db.append_event("source", {}, event_id="e")
            memories = MemoryStore(db)
            inserted = [memories.add(MemoryCategory.EPISODIC, f"Finding number {index}",
                                     source_event_id="e") for index in range(5)]
            found = memories.retrieve("Finding", limit=2, max_chars=1000)
            self.assertEqual(2, len(found))
            self.assertLessEqual(sum(len(item.memory.content) for item in found), 1000)
            self.assertTrue(set(item.memory.memory_id for item in found).issubset(
                {item.memory_id for item in inserted}))

    def test_natural_chinese_query_matches_overlapping_ngrams(self) -> None:
        with SQLiteStore(self.path) as db:
            source = db.append_event("source", {}, event_id="e")
            memories = MemoryStore(db)
            memory = memories.add(MemoryCategory.SEMANTIC,
                "我偏好聚焦测试、全量测试和关键质量。", source_event_id=source.event_id)
            found = memories.retrieve("我对主要功能、聚焦测试、全量测试和质量之间有什么偏好？")
            self.assertIn(memory.memory_id, [item.memory.memory_id for item in found])

    def test_english_whitespace_query_terms_and_retrieval_remain_unchanged(self) -> None:
        self.assertEqual(["focused", "testing"], _query_terms("Focused testing"))
        with SQLiteStore(self.path) as db:
            source = db.append_event("source", {}, event_id="e")
            memories = MemoryStore(db)
            memory = memories.add(MemoryCategory.SEMANTIC,
                "The project favors focused testing and full-suite quality.",
                source_event_id=source.event_id)
            found = memories.retrieve("focused testing")
            self.assertEqual(memory.memory_id, found[0].memory.memory_id)

    def test_oversized_query_has_bounded_terms_and_sql_placeholders(self) -> None:
        class OversizedQuery(str):
            last_slice = None

            def __getitem__(self, key):
                self.last_slice = key
                return super().__getitem__(key)

        class EmptyResult:
            @staticmethod
            def fetchall():
                return []

        class RecordingConnection:
            sql = ""
            params = ()

            def execute(self, sql, params):
                self.sql, self.params = sql, tuple(params)
                return EmptyResult()

        class RecordingStore:
            def __init__(self):
                self._connection = RecordingConnection()

        store = RecordingStore()
        query = OversizedQuery("我对主要功能聚焦测试全量测试关键质量有什么偏好？" * 1000)
        terms = _query_terms(query)
        self.assertEqual(slice(None, MAX_QUERY_CHARS), query.last_slice)
        self.assertLessEqual(len(terms), MAX_QUERY_TERMS)
        self.assertTrue(all(0 < len(term) <= MAX_QUERY_TERM_CHARS for term in terms))
        self.assertEqual([], MemoryStore(store).retrieve(query))
        self.assertLessEqual(store._connection.sql.count("lower(content) LIKE ?"), MAX_QUERY_TERMS)
        self.assertLessEqual(len(store._connection.params), MAX_QUERY_TERMS + 4)


if __name__ == "__main__":
    unittest.main()
