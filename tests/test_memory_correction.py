"""Checked user memory inspection/correction against disposable SQLite state."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from autonomous_ai.memory import (MemoryCategory, MemoryCorrectionError, MemoryStatus,
                                  MemoryStore)
from autonomous_ai.store import SQLiteStore


class CheckedMemoryCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "memory-test.sqlite"
        self.store = SQLiteStore(self.database)
        self.memories = MemoryStore(self.store)
        self.source_event = self.store.append_event("test.source", {"safe": True}, event_id=str(uuid4()))
        self.memory = self.memories.add(MemoryCategory.SEMANTIC, "Original persisted memory text",
            source_event_id=self.source_event.event_id, confidence=0.7, claim_key="person.preference")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    @staticmethod
    def digest(content):
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    def args(self, *, request_id=None, snapshot=None, content="Human corrected memory text"):
        snapshot = snapshot or self.memories.inspect_get(self.memory.memory_id)
        return {"request_id": request_id or str(uuid4()), "memory_id": snapshot.memory_id,
            "expected_version": snapshot.version, "expected_updated_at": snapshot.updated_at,
            "original_content_sha256": self.digest(snapshot.content), "new_content": content,
            "human_confirmed": True}

    def assert_code(self, code, action):
        with self.assertRaises(MemoryCorrectionError) as caught:
            action()
        self.assertEqual(code, caught.exception.code)
        self.assertEqual(code, str(caught.exception))
        self.assertNotIn("Original persisted memory text", str(caught.exception))

    def test_inspect_dto_is_read_only_bounded_and_has_checked_version(self):
        changes = self.store._connection.total_changes
        before = self.memories.inspect_get(self.memory.memory_id)
        listing = self.memories.inspect_list(limit=1)
        self.assertEqual(before, listing[0])
        self.assertEqual(changes, self.store._connection.total_changes)
        self.assertEqual((self.memory.source_event_id, "person.preference", 1),
            (before.source_event_id, before.claim_key, before.version))
        self.assertFalse(before.human_authored)
        self.assertEqual(self.database, Path(self.store.path))

    def test_success_preserves_provenance_records_human_authorship_and_replays(self):
        args = self.args()
        writes_before = self.store.latest_event_sequence()
        receipt = self.memories.correct_checked(**args)
        self.assertEqual("corrected", receipt.status)
        self.assertEqual(writes_before + 1, self.store.latest_event_sequence())
        current = self.memories.inspect_get(self.memory.memory_id)
        self.assertEqual(("Human corrected memory text", self.memory.source_event_id,
            "person.preference", 0.7, "active", True),
            (current.content, current.source_event_id, current.claim_key, current.confidence,
             current.status, current.human_authored))
        self.assertEqual(2, current.version)
        history = self.memories.history(self.memory.memory_id)
        self.assertEqual(2, len(history))
        self.assertEqual("Original persisted memory text", history[0]["snapshot"]["content"])
        self.assertEqual("Human corrected memory text", history[1]["snapshot"]["content"])
        self.assertTrue(history[1]["snapshot"]["human_authored"])
        self.assertEqual(self.memory.source_event_id, history[1]["snapshot"]["source_event_id"])
        event = self.store.list_events(after_sequence=writes_before, limit=1)[0]
        self.assertEqual("memory.user_corrected", event.event_type)
        self.assertNotIn("Human corrected memory text", json.dumps(event.payload))
        self.assertEqual(receipt.event_id, event.event_id)
        replay = self.memories.correct_checked(**args)
        self.assertEqual("replayed", replay.status)
        self.assertEqual(receipt.event_id, replay.event_id)
        self.assertEqual(writes_before + 1, self.store.latest_event_sequence())

    def test_stale_version_timestamp_or_content_hash_fails_without_write(self):
        args = self.args()
        self.memories.correct_checked(**args)
        writes = self.store.latest_event_sequence()
        stale_args = {**args, "request_id": str(uuid4())}
        self.assert_code("memory_stale", lambda: self.memories.correct_checked(**stale_args))
        fresh = self.memories.inspect_get(self.memory.memory_id)
        stale_hash_args = self.args(snapshot=fresh)
        stale_hash_args["original_content_sha256"] = "0" * 64
        self.assert_code("memory_stale", lambda: self.memories.correct_checked(**stale_hash_args))
        self.assertEqual(writes, self.store.latest_event_sequence())

    def test_reusing_request_id_for_changed_payload_fails_closed(self):
        args = self.args()
        self.memories.correct_checked(**args)
        changed = {**args, "new_content": "Different confirmed content"}
        self.assert_code("memory_idempotency_conflict",
            lambda: self.memories.correct_checked(**changed))
        self.assertEqual("Human corrected memory text", self.memories.inspect_get(self.memory.memory_id).content)

    def test_archive_is_checked_terminal_and_preserves_history_and_human_marker(self):
        args = self.args()
        self.memories.correct_checked(**args)
        current = self.memories.inspect_get(self.memory.memory_id)
        archive_args = {"request_id": str(uuid4()), "memory_id": current.memory_id,
            "expected_version": current.version, "expected_updated_at": current.updated_at,
            "original_content_sha256": self.digest(current.content), "human_confirmed": True}
        archived = self.memories.archive_checked(**archive_args)
        self.assertEqual("archived", archived.status)
        current = self.memories.inspect_get(self.memory.memory_id)
        self.assertEqual(("archived", "Human corrected memory text", True),
            (current.status, current.content, current.human_authored))
        self.assertEqual("memory.user_archived", self.store.list_events(after_sequence=
            self.store.latest_event_sequence() - 1, limit=1)[0].event_type)
        self.assertEqual(3, len(self.memories.history(self.memory.memory_id)))
        terminal_args = self.args(snapshot=current, content="another revision")
        self.assert_code("memory_terminal_immutable",
            lambda: self.memories.correct_checked(**terminal_args))
        replay = self.memories.archive_checked(**archive_args)
        self.assertEqual("replayed", replay.status)

    def test_confirmation_request_and_terminal_errors_are_fixed_and_do_not_leak_body(self):
        args = self.args()
        args["human_confirmed"] = False
        self.assert_code("memory_confirmation_required",
            lambda: self.memories.correct_checked(**args))
        args = self.args()
        args["request_id"] = "NOT-A-CANONICAL-UUID"
        self.assert_code("memory_invalid_request", lambda: self.memories.correct_checked(**args))
        self.assert_code("memory_not_found", lambda: self.memories.inspect_get("absent"))


if __name__ == "__main__":
    unittest.main()
