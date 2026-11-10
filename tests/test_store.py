"""Storage acceptance tests using only the standard library."""

import multiprocessing
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from autonomous_ai.store import IdempotencyConflict, SQLiteStore, StateVersionConflict


def _concurrent_first_open(path, ready, barrier, results):
    """Both processes retain the pre-lock version=0 result before proceeding."""
    connect = sqlite3.connect

    class SnapshotConnection(sqlite3.Connection):
        initial_version_seen = False

        def execute(self, sql, parameters=()):
            cursor = super().execute(sql, parameters)
            if (sql.strip().upper() == "PRAGMA USER_VERSION" and not self.in_transaction
                    and not self.initial_version_seen):
                self.initial_version_seen = True
                row = cursor.fetchone()
                cursor.close()
                ready.set()
                barrier.wait(timeout=15)

                class CachedVersion:
                    def fetchone(self):
                        return row

                return CachedVersion()
            return cursor

    def factory(*args, **kwargs):
        return connect(*args, **kwargs, factory=SnapshotConnection)

    try:
        with patch("autonomous_ai.store.sqlite3.connect", side_effect=factory):
            with SQLiteStore(path) as store:
                store.append_event("concurrent.open", {})
                results.put(("ok", store._connection.execute("PRAGMA user_version").fetchone()[0]))
    except BaseException as error:
        results.put((type(error).__name__, str(error)))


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

    def test_event_sequences_support_restart_safe_consumers(self) -> None:
        with SQLiteStore(self.db_path) as store:
            store.append_event("first", {"n": 1})
            store.append_event("second", {"n": 2})
            first_page = store.list_events_with_sequence(limit=1)
            second_page = store.list_events_with_sequence(after_sequence=first_page[0][0])
            self.assertEqual("first", first_page[0][1].event_type)
            self.assertEqual("second", second_page[0][1].event_type)
            self.assertEqual(second_page[0][0], store.latest_event_sequence())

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

    def test_multi_state_event_transaction_replays_durable_receipt(self) -> None:
        with SQLiteStore(self.db_path) as store:
            store.update_state("run", {"status": "running"},
                               event_type="run.started", event_payload={})
            expected = {"run": store.get_state("run"), "control": (None, 0),
                        "receipt": (None, 0)}
            event, created, receipt = store.update_states_with_idempotent_event(
                event_id="request-1", event_type="control.pause_requested",
                event_payload={"source": "dashboard"},
                idempotency_payload={"action": "pause"}, correlation_id="request-1",
                expected_states=expected,
                state_updates={"control": {"command": "pause"},
                               "receipt": {"event_id": "request-1", "status": "accepted"}},
                receipt_state_key="receipt")
            replay_event, replay_created, replay_receipt = store.update_states_with_idempotent_event(
                event_id="request-1", event_type="different.on.replay",
                event_payload={}, idempotency_payload={"action": "pause"},
                correlation_id="request-1", expected_states=expected,
                state_updates={"receipt": {}}, receipt_state_key="receipt")
            self.assertTrue(created)
            self.assertFalse(replay_created)
            self.assertEqual(event, replay_event)
            self.assertEqual(receipt, replay_receipt)
            self.assertEqual(({"command": "pause"}, 1), store.get_state("control"))
            self.assertEqual(2, len(store.list_events()))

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

    def test_concurrent_processes_recheck_stale_fresh_database_version_under_lock(self) -> None:
        context = multiprocessing.get_context("spawn")
        ready = context.Event()
        barrier = context.Barrier(2)
        results = context.Queue()
        first = context.Process(target=_concurrent_first_open,
            args=(str(self.db_path), ready, barrier, results))
        second = context.Process(target=_concurrent_first_open,
            args=(str(self.db_path), ready, barrier, results))
        processes = [first, second]
        try:
            first.start()
            # First process has finished WAL setup and holds no transaction.
            # Start the second only after the initial zero-version snapshot.
            self.assertTrue(ready.wait(timeout=15))
            second.start()
            outcomes = [results.get(timeout=20), results.get(timeout=20)]
            for process in processes:
                process.join(timeout=10)
                self.assertEqual(0, process.exitcode)
            self.assertEqual([("ok", 3), ("ok", 3)], sorted(outcomes))
        finally:
            for process in processes:
                if process.pid is not None and process.is_alive():
                    process.terminate()
                    process.join(timeout=5)
            results.close()
            results.join_thread()
        with SQLiteStore(self.db_path) as store:
            self.assertEqual(2, len(store.list_events()))
            self.assertEqual("ok", store._connection.execute("PRAGMA integrity_check").fetchone()[0])

    def test_current_schema_open_uses_read_only_migration_fast_path(self) -> None:
        with SQLiteStore(self.db_path):
            pass
        statements = []
        connect = sqlite3.connect

        def capture(*args, **kwargs):
            connection = connect(*args, **kwargs)
            connection.set_trace_callback(statements.append)
            return connection

        with patch("autonomous_ai.store.sqlite3.connect", side_effect=capture):
            with SQLiteStore(self.db_path):
                pass
        self.assertFalse(any(statement.lstrip().upper().startswith("BEGIN") for statement in statements))

    def _v1_fixture(self):
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.executescript("""
                CREATE TABLE events (sequence INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT NOT NULL UNIQUE,
                    event_type TEXT NOT NULL,occurred_at TEXT NOT NULL,payload_json TEXT NOT NULL,correlation_id TEXT);
                CREATE TABLE state (state_key TEXT PRIMARY KEY,value_json TEXT NOT NULL,version INTEGER NOT NULL,
                    updated_at TEXT NOT NULL,last_event_id TEXT NOT NULL REFERENCES events(event_id));
                INSERT INTO events(event_id,event_type,occurred_at,payload_json)
                    VALUES('v1-event','fixture','2026-01-01T00:00:00+00:00','{}');
                INSERT INTO state VALUES('v1-state','{"preserved":true}',1,'2026-01-01T00:00:00+00:00','v1-event');
                PRAGMA user_version=1;
            """)

    def test_v1_upgrades_atomically_preserving_original_event_and_state(self) -> None:
        self._v1_fixture()
        with SQLiteStore(self.db_path) as store:
            self.assertEqual(({"preserved": True}, 1), store.get_state("v1-state"))
            self.assertEqual("v1-event", store.list_events()[0].event_id)
            self.assertEqual(3, store._connection.execute("PRAGMA user_version").fetchone()[0])
            self.assertEqual([], store._connection.execute("PRAGMA foreign_key_check").fetchall())

    def test_late_upgrade_failure_rolls_back_all_schema_changes_and_closes_connection(self) -> None:
        for start_version in (0, 1):
            with self.subTest(start_version=start_version):
                path = self.db_path if start_version == 1 else self.db_path.with_name("fresh-failure.sqlite")
                if start_version == 1:
                    self._v1_fixture()
                with closing(sqlite3.connect(path)) as connection, connection:
                    # An incompatible existing object must fail, never be masked or dropped.
                    connection.execute("CREATE TABLE skills (unrecognized TEXT)")
                    connection.execute("INSERT INTO skills VALUES('keep me')")
                    before = connection.execute("SELECT type,name,sql FROM sqlite_master ORDER BY type,name").fetchall()
                opened = []
                connect = sqlite3.connect

                def capture(*args, **kwargs):
                    connection = connect(*args, **kwargs)
                    opened.append(connection)
                    return connection

                with patch("autonomous_ai.store.sqlite3.connect", side_effect=capture):
                    with self.assertRaisesRegex(sqlite3.OperationalError, "skills already exists"):
                        SQLiteStore(path)
                with self.assertRaises(sqlite3.ProgrammingError):
                    opened[0].execute("SELECT 1")
                with closing(sqlite3.connect(path)) as connection, connection:
                    self.assertEqual(start_version, connection.execute("PRAGMA user_version").fetchone()[0])
                    after = connection.execute("SELECT type,name,sql FROM sqlite_master ORDER BY type,name").fetchall()
                    self.assertEqual(before, after)
                    self.assertEqual([("keep me",)], connection.execute("SELECT * FROM skills").fetchall())
                    if start_version == 1:
                        self.assertEqual('{"preserved":true}', connection.execute("SELECT value_json FROM state").fetchone()[0])

    def test_future_schema_is_rejected_without_changes_and_failed_connection_is_closed(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            connection.execute("PRAGMA user_version=4")
        failed = sqlite3.connect(self.db_path)
        with patch("autonomous_ai.store.sqlite3.connect", return_value=failed):
            with self.assertRaisesRegex(RuntimeError, "newer than supported"):
                SQLiteStore(self.db_path)
        with self.assertRaises(sqlite3.ProgrammingError):
            failed.execute("SELECT 1")
        with closing(sqlite3.connect(self.db_path)) as connection, connection:
            self.assertEqual(4, connection.execute("PRAGMA user_version").fetchone()[0])


if __name__ == "__main__":
    unittest.main()
