"""SQLite event log and versioned state store with idempotent writes."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from .contracts import Event

SCHEMA_VERSION = 3


class SQLiteStore:
    """Append-only events and atomic state/event updates for a local agent."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self.path, timeout=5.0)
        try:
            self._connection.row_factory = sqlite3.Row
            self._connection.execute("PRAGMA foreign_keys = ON")
            self._connection.execute("PRAGMA busy_timeout = 5000")
            self._connection.execute("PRAGMA journal_mode = WAL")
            self._migrate()
        except BaseException:
            self._connection.close()
            raise

    def _migrate(self) -> None:
        # Existing current-schema connections need no write lock. An upgrade
        # decision is only tentative until its version is rechecked under lock.
        if self._connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION:
            return
        with self._transaction():
            self._migrate_locked()

    def _execute_schema(self, script: str) -> None:
        # These fixed DDL scripts contain no semicolons inside literals.
        # executescript() would implicitly commit our migration lock first.
        for statement in script.split(";"):
            if statement.strip():
                self._connection.execute(statement)

    def _migrate_locked(self) -> None:
        version = self._connection.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"database schema {version} is newer than supported {SCHEMA_VERSION}")
        if version == 0:
            tables = {row[0] for row in self._connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            # Early project databases created these tables before user_version existed.
            if {"events", "state"}.issubset(tables):
                self._connection.execute("PRAGMA user_version = 1")
                version = 1
        if version == 0:
            self._execute_schema(
                """
                CREATE TABLE events (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    correlation_id TEXT
                );
                CREATE TABLE state (
                    state_key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    version INTEGER NOT NULL CHECK(version > 0),
                    updated_at TEXT NOT NULL,
                    last_event_id TEXT NOT NULL REFERENCES events(event_id)
                );
                PRAGMA user_version = 1;"""
            )
            version = 1
        if version == 1:
            self._execute_schema("""
                CREATE TABLE memories (
                    memory_id TEXT PRIMARY KEY,
                    category TEXT NOT NULL CHECK(category IN ('working','episodic','semantic','procedural','prospective','self_state')),
                    content TEXT NOT NULL,
                    source_event_id TEXT NOT NULL REFERENCES events(event_id),
                    claim_key TEXT,
                    confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
                    valid_from TEXT,
                    valid_until TEXT,
                    status TEXT NOT NULL CHECK(status IN ('active','contested','superseded','archived')),
                    conflict_group TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX memories_category_time ON memories(category, created_at DESC);
                CREATE INDEX memories_status ON memories(status);
                CREATE INDEX memories_claim ON memories(claim_key);
                CREATE TABLE memory_history (
                    revision INTEGER PRIMARY KEY AUTOINCREMENT,
                    memory_id TEXT NOT NULL REFERENCES memories(memory_id),
                    event_id TEXT NOT NULL REFERENCES events(event_id),
                    snapshot_json TEXT NOT NULL,
                    recorded_at TEXT NOT NULL
                );
                CREATE TABLE memory_references (
                    session_id TEXT NOT NULL,
                    turn INTEGER NOT NULL,
                    memory_id TEXT NOT NULL REFERENCES memories(memory_id),
                    rank INTEGER NOT NULL,
                    PRIMARY KEY(session_id, turn, memory_id)
                );
                PRAGMA user_version = 2;""")
            version = 2
        if version == 2:
            self._execute_schema("""
                CREATE TABLE skills (
                    skill_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    active_version INTEGER,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE skill_versions (
                    skill_id TEXT NOT NULL REFERENCES skills(skill_id),
                    version INTEGER NOT NULL CHECK(version > 0),
                    description TEXT NOT NULL,
                    applicability_json TEXT NOT NULL,
                    failure_modes_json TEXT NOT NULL,
                    procedure_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('candidate','approved','rejected','rolled_back')),
                    evaluation_json TEXT,
                    created_at TEXT NOT NULL,
                    reviewed_by TEXT,
                    PRIMARY KEY(skill_id, version)
                );
                CREATE TABLE skill_evidence (
                    skill_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    event_id TEXT NOT NULL REFERENCES events(event_id),
                    PRIMARY KEY(skill_id, version, event_id),
                    FOREIGN KEY(skill_id, version) REFERENCES skill_versions(skill_id, version)
                );
                CREATE TABLE skill_evaluations (
                    evaluation_id TEXT PRIMARY KEY,
                    skill_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    task_set_sha256 TEXT NOT NULL,
                    results_json TEXT NOT NULL,
                    passed INTEGER NOT NULL CHECK(passed IN (0,1)),
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(skill_id, version) REFERENCES skill_versions(skill_id, version)
                );
                CREATE INDEX skill_version_status ON skill_versions(skill_id, status);
                PRAGMA user_version = 3;""")

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _encode(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @staticmethod
    def _decode_event(row: sqlite3.Row) -> Event:
        return Event(row["event_id"], row["event_type"], datetime.fromisoformat(row["occurred_at"]),
                     json.loads(row["payload_json"]), row["correlation_id"])

    def append_event(self, event_type: str, payload: dict[str, Any], *,
                     correlation_id: str | None = None, event_id: str | None = None) -> Event:
        if not event_type.strip():
            raise ValueError("event_type must not be empty")
        identifier = event_id or str(uuid4())
        encoded = self._encode(payload)
        with self._transaction() as connection:
            row = connection.execute("SELECT * FROM events WHERE event_id = ?", (identifier,)).fetchone()
            if row:
                if (row["event_type"], row["payload_json"], row["correlation_id"]) != (event_type, encoded, correlation_id):
                    raise IdempotencyConflict(identifier)
                return self._decode_event(row)
            occurred = self._utc_now()
            connection.execute(
                "INSERT INTO events(event_id,event_type,occurred_at,payload_json,correlation_id) VALUES(?,?,?,?,?)",
                (identifier, event_type, occurred.isoformat(), encoded, correlation_id),
            )
        return Event(identifier, event_type, occurred, payload, correlation_id)

    def update_state(self, key: str, value: Any, *, event_type: str,
                     event_payload: dict[str, Any], expected_version: int | None = None,
                     event_id: str | None = None) -> int:
        """Atomically write a causal event and snapshot; event_id makes retries safe."""
        if not key.strip() or not event_type.strip():
            raise ValueError("key and event_type must not be empty")
        encoded_value, encoded_event = self._encode(value), self._encode(event_payload)
        identifier = event_id or str(uuid4())
        with self._transaction() as connection:
            previous = connection.execute("SELECT * FROM events WHERE event_id = ?", (identifier,)).fetchone()
            state = connection.execute("SELECT * FROM state WHERE state_key = ?", (key,)).fetchone()
            if previous:
                if (previous["event_type"], previous["payload_json"]) != (event_type, encoded_event):
                    raise IdempotencyConflict(identifier)
                if not state or state["last_event_id"] != identifier or state["value_json"] != encoded_value:
                    raise IdempotencyConflict(identifier)
                return state["version"]
            current = state["version"] if state else 0
            if expected_version is not None and current != expected_version:
                raise StateVersionConflict(key, expected_version, current)
            occurred, version = self._utc_now(), current + 1
            connection.execute(
                "INSERT INTO events(event_id,event_type,occurred_at,payload_json) VALUES(?,?,?,?)",
                (identifier, event_type, occurred.isoformat(), encoded_event),
            )
            connection.execute(
                """INSERT INTO state(state_key,value_json,version,updated_at,last_event_id) VALUES(?,?,?,?,?)
                ON CONFLICT(state_key) DO UPDATE SET value_json=excluded.value_json, version=excluded.version,
                updated_at=excluded.updated_at, last_event_id=excluded.last_event_id""",
                (key, encoded_value, version, occurred.isoformat(), identifier),
            )
        return version

    def update_states_with_idempotent_event(
            self, *, event_id: str, event_type: str, event_payload: dict[str, Any],
            idempotency_payload: dict[str, Any], correlation_id: str,
            expected_states: dict[str, tuple[Any | None, int]],
            state_updates: dict[str, Any], receipt_state_key: str,
            fresh_lease: tuple[str, str] | None = None,
            fresh_leases: tuple[tuple[str, str, str, str], ...] = (),
    ) -> tuple[Event, bool, Any]:
        """Atomically append one replayable event and update related state rows.

        The deterministic event ID is the durable idempotency key. Its stable
        idempotency payload is compared on replay; the receipt state row must
        still point to that event. State snapshots are rechecked under the same
        ``BEGIN IMMEDIATE`` transaction before any new event or state is written.
        """
        if not event_id or not event_type.strip() or not correlation_id:
            raise ValueError("event_id, event_type, and correlation_id are required")
        if not receipt_state_key or receipt_state_key not in state_updates:
            raise ValueError("receipt state must be included in state_updates")
        if "_idempotency_payload" in event_payload:
            raise ValueError("event_payload uses a reserved key")
        if set(state_updates) - set(expected_states):
            raise ValueError("every state update requires an expected state snapshot")

        stored_payload = {**event_payload, "_idempotency_payload": idempotency_payload}
        encoded_payload = self._encode(stored_payload)
        with self._transaction() as connection:
            previous = connection.execute(
                "SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
            if previous:
                previous_payload = json.loads(previous["payload_json"])
                if (previous_payload.get("_idempotency_payload") != idempotency_payload
                        or previous["correlation_id"] != correlation_id):
                    raise IdempotencyConflict(event_id)
                receipt = connection.execute(
                    "SELECT value_json,last_event_id FROM state WHERE state_key = ?",
                    (receipt_state_key,)).fetchone()
                if not receipt or receipt["last_event_id"] != event_id:
                    raise IdempotencyConflict(event_id)
                return self._decode_event(previous), False, json.loads(receipt["value_json"])

            current_versions: dict[str, int] = {}
            for key, (expected_value, expected_version) in expected_states.items():
                if expected_version < 0:
                    raise ValueError("expected state version must be non-negative")
                current = connection.execute(
                    "SELECT value_json,version FROM state WHERE state_key = ?", (key,)).fetchone()
                actual_version = int(current["version"]) if current else 0
                if actual_version != expected_version:
                    raise StateVersionConflict(key, expected_version, actual_version)
                if expected_version == 0:
                    if current is not None or expected_value is not None:
                        raise StateSnapshotConflict(key)
                elif (current is None or current["value_json"] != self._encode(expected_value)):
                    raise StateSnapshotConflict(key)
                current_versions[key] = actual_version

            if fresh_lease is not None:
                lease_key, expected_run_id = fresh_lease
                row = connection.execute(
                    "SELECT value_json FROM state WHERE state_key = ?", (lease_key,)).fetchone()
                lease = json.loads(row["value_json"]) if row else None
                if (not lease or not lease.get("owner")
                        or lease.get("run_id") != expected_run_id
                        or float(lease.get("expires_at", 0)) <= self._utc_now().timestamp()):
                    raise StateSnapshotConflict(lease_key)

            for lease_key, expected_run_id, owner_field, expected_owner in fresh_leases:
                row = connection.execute(
                    "SELECT value_json FROM state WHERE state_key = ?", (lease_key,)).fetchone()
                lease = json.loads(row["value_json"]) if row else None
                if (not lease or lease.get(owner_field) != expected_owner
                        or lease.get("run_id") != expected_run_id
                        or float(lease.get("expires_at", 0)) <= self._utc_now().timestamp()):
                    raise StateSnapshotConflict(lease_key)

            occurred = self._utc_now()
            connection.execute(
                "INSERT INTO events(event_id,event_type,occurred_at,payload_json,correlation_id) "
                "VALUES(?,?,?,?,?)",
                (event_id, event_type, occurred.isoformat(), encoded_payload, correlation_id),
            )
            for key, value in state_updates.items():
                version = current_versions[key] + 1
                connection.execute(
                    """INSERT INTO state(state_key,value_json,version,updated_at,last_event_id)
                    VALUES(?,?,?,?,?) ON CONFLICT(state_key) DO UPDATE SET
                    value_json=excluded.value_json,version=excluded.version,
                    updated_at=excluded.updated_at,last_event_id=excluded.last_event_id""",
                    (key, self._encode(value), version, occurred.isoformat(), event_id),
                )
        event = Event(event_id, event_type, occurred, stored_payload, correlation_id)
        return event, True, state_updates[receipt_state_key]

    def get_idempotent_event_receipt(
            self, *, event_id: str, idempotency_payload: dict[str, Any],
            correlation_id: str, receipt_state_key: str,
    ) -> tuple[Event, Any] | None:
        """Return a verified durable replay, or None when the event is absent."""
        with self._transaction() as connection:
            previous = connection.execute(
                "SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
            if not previous:
                return None
            previous_payload = json.loads(previous["payload_json"])
            if (previous_payload.get("_idempotency_payload") != idempotency_payload
                    or previous["correlation_id"] != correlation_id):
                raise IdempotencyConflict(event_id)
            receipt = connection.execute(
                "SELECT value_json,last_event_id FROM state WHERE state_key = ?",
                (receipt_state_key,)).fetchone()
            if not receipt or receipt["last_event_id"] != event_id:
                raise IdempotencyConflict(event_id)
            return self._decode_event(previous), json.loads(receipt["value_json"])

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        self._connection.execute("BEGIN IMMEDIATE")
        try:
            yield self._connection
            self._connection.commit()
        except Exception:
            self._connection.rollback()
            raise

    def get_state(self, key: str) -> tuple[Any, int] | None:
        row = self._connection.execute("SELECT value_json,version FROM state WHERE state_key=?", (key,)).fetchone()
        return (json.loads(row["value_json"]), row["version"]) if row else None

    def list_states(self, *, prefix: str = "") -> list[tuple[str, Any, int]]:
        """Return state snapshots, optionally restricted to a key prefix."""
        rows = self._connection.execute(
            "SELECT state_key,value_json,version FROM state WHERE substr(state_key,1,?) = ? ORDER BY state_key",
            (len(prefix), prefix),
        ).fetchall()
        return [(row["state_key"], json.loads(row["value_json"]), row["version"]) for row in rows]

    def list_events(self, *, after_sequence: int = 0, limit: int = 100) -> list[Event]:
        if after_sequence < 0 or limit < 1:
            raise ValueError("after_sequence must be non-negative and limit must be positive")
        rows = self._connection.execute(
            "SELECT event_id,event_type,occurred_at,payload_json,correlation_id FROM events WHERE sequence>? ORDER BY sequence LIMIT ?",
            (after_sequence, limit),
        ).fetchall()
        return [self._decode_event(row) for row in rows]

    def list_events_with_sequence(self, *, after_sequence: int = 0,
                                  limit: int = 100) -> list[tuple[int, Event]]:
        """Return durable event cursors with events for restart-safe consumers."""
        if after_sequence < 0 or limit < 1:
            raise ValueError("after_sequence must be non-negative and limit must be positive")
        rows = self._connection.execute(
            "SELECT sequence,event_id,event_type,occurred_at,payload_json,correlation_id "
            "FROM events WHERE sequence>? ORDER BY sequence LIMIT ?",
            (after_sequence, limit),
        ).fetchall()
        return [(int(row["sequence"]), self._decode_event(row)) for row in rows]

    def latest_event_sequence(self) -> int:
        row = self._connection.execute("SELECT COALESCE(MAX(sequence),0) AS value FROM events").fetchone()
        return int(row["value"])

    def backup_to(self, destination: str | Path) -> None:
        """Create a consistent SQLite backup, including committed WAL data."""
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        backup = sqlite3.connect(str(target))
        try:
            self._connection.backup(backup)
        finally:
            backup.close()

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "SQLiteStore":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class StateVersionConflict(RuntimeError):
    def __init__(self, key: str, expected: int, actual: int):
        super().__init__(f"state {key!r} version conflict: expected {expected}, found {actual}")
        self.key, self.expected, self.actual = key, expected, actual


class StateSnapshotConflict(RuntimeError):
    def __init__(self, key: str):
        super().__init__(f"state {key!r} no longer matches its expected snapshot")
        self.key = key


class IdempotencyConflict(RuntimeError):
    def __init__(self, event_id: str):
        super().__init__(f"event id {event_id!r} was already used for different content")
        self.event_id = event_id
