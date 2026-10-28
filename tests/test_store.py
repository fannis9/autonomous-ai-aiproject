"""Storage acceptance tests using only the standard library."""

import tempfile
import unittest
from pathlib import Path

from autonomous_ai.store import IdempotencyConflict, SQLiteStore, StateVersionConflict


class SQLiteStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "agent.sqlite3"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_append_events_are_ordered_and_retrievable(self) -> None:
        with SQLiteStore(self.db_path) as store:
            first = store.append_event("observation", {"screen": "idle"})
            second = store.append_event("decision", {"action": "wait"}, correlation_id="task-1")

            events = store.list_events()

        self.assertEqual([first.event_id, second.event_id], [e.event_id for e in events])
        self.assertEqual("task-1", events[1].correlation_id)
        self.assertEqual({"action": "wait"}, events[1].payload)

    def test_state_update_is_linked_to_an_event_and_increments_version(self) -> None:
        with SQLiteStore(self.db_path) as store:
            self.assertEqual(1, store.update_state("working", {"task": "A"}, event_type="state.saved", event_payload={"why": "start"}))
            self.assertEqual(2, store.update_state("working", {"task": "A", "step": 2}, event_type="state.saved", event_payload={"why": "progress"}, expected_version=1))
            value, version = store.get_state("working")
            events = store.list_events()

        self.assertEqual({"task": "A", "step": 2}, value)
        self.assertEqual(2, version)
        self.assertEqual(2, len(events))

    def test_version_conflict_does_not_write_event_or_state(self) -> None:
        with SQLiteStore(self.db_path) as store:
            store.update_state("working", {"step": 1}, event_type="state.saved", event_payload={})
            with self.assertRaises(StateVersionConflict):
                store.update_state("working", {"step": 2}, event_type="state.saved", event_payload={}, expected_version=0)
            self.assertEqual(({"step": 1}, 1), store.get_state("working"))
            self.assertEqual(1, len(store.list_events()))

    def test_restart_restores_state_and_event_history(self) -> None:
        with SQLiteStore(self.db_path) as store:
            store.update_state("goal:1", {"status": "in_progress"}, event_type="goal.started", event_payload={"goal_id": "1"})
        with SQLiteStore(self.db_path) as reopened:
            self.assertEqual(({"status": "in_progress"}, 1), reopened.get_state("goal:1"))
            self.assertEqual("goal.started", reopened.list_events()[0].event_type)

    def test_event_retry_is_idempotent_and_conflicting_reuse_is_rejected(self) -> None:
        with SQLiteStore(self.db_path) as store:
            first = store.append_event("task.started", {"task": "x"}, event_id="stable-1")
            retry = store.append_event("task.started", {"task": "x"}, event_id="stable-1")
            self.assertEqual(first, retry)
            with self.assertRaises(IdempotencyConflict):
                store.append_event("task.started", {"task": "y"}, event_id="stable-1")
            self.assertEqual(1, len(store.list_events()))

    def test_state_retry_is_idempotent(self) -> None:
        with SQLiteStore(self.db_path) as store:
            args = dict(key="working", value={"step": 1}, event_type="state.saved",
                        event_payload={"step": 1}, event_id="stable-state-1")
            self.assertEqual(1, store.update_state(**args))
            self.assertEqual(1, store.update_state(**args))
            self.assertEqual(1, len(store.list_events()))

    def test_backup_restores_state_and_events(self) -> None:
        backup_path = Path(self.temp_dir.name) / "backup.sqlite3"
        with SQLiteStore(self.db_path) as store:
            store.update_state("goal:1", {"status": "done"}, event_type="goal.done", event_payload={"id": 1})
            store.backup_to(backup_path)
        with SQLiteStore(backup_path) as restored:
            self.assertEqual(({"status": "done"}, 1), restored.get_state("goal:1"))
            self.assertEqual("goal.done", restored.list_events()[0].event_type)
        with SQLiteStore(backup_path) as restored:
            self.assertEqual(1, len(restored.list_events()))

    def test_new_database_is_schema_versioned(self) -> None:
        with SQLiteStore(self.db_path) as store:
            self.assertEqual(3, store._connection.execute("PRAGMA user_version").fetchone()[0])

    def test_adopts_legacy_schema_without_user_version(self) -> None:
        connection = __import__("sqlite3").connect(self.db_path)
        connection.executescript("""
            CREATE TABLE events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL, occurred_at TEXT NOT NULL, payload_json TEXT NOT NULL, correlation_id TEXT);
            CREATE TABLE state (state_key TEXT PRIMARY KEY, value_json TEXT NOT NULL, version INTEGER NOT NULL,
                updated_at TEXT NOT NULL, last_event_id TEXT NOT NULL REFERENCES events(event_id));
            INSERT INTO events(event_id,event_type,occurred_at,payload_json) VALUES('e1','legacy','2026-01-01T00:00:00+00:00','{}');
            INSERT INTO state(state_key,value_json,version,updated_at,last_event_id) VALUES('k','{"x":1}',1,'2026-01-01T00:00:00+00:00','e1');
        """)
        connection.close()
        with SQLiteStore(self.db_path) as migrated:
            self.assertEqual(3, migrated._connection.execute("PRAGMA user_version").fetchone()[0])
            self.assertEqual(({"x": 1}, 1), migrated.get_state("k"))

    def test_schema_v2_upgrades_without_losing_existing_records(self) -> None:
        with SQLiteStore(self.db_path) as original:
            original.append_event("before.v3", {"ok": True}, event_id="before-v3")
            original._connection.execute("DROP TABLE skill_evaluations")
            original._connection.execute("DROP TABLE skill_evidence")
            original._connection.execute("DROP TABLE skill_versions")
            original._connection.execute("DROP TABLE skills")
            original._connection.execute("PRAGMA user_version = 2")
        with SQLiteStore(self.db_path) as upgraded:
            self.assertEqual(3, upgraded._connection.execute("PRAGMA user_version").fetchone()[0])
            self.assertEqual("before.v3", upgraded.list_events()[0].event_type)


if __name__ == "__main__":
    unittest.main()
