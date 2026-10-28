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
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def _migrate(self) -> None:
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
            self._connection.executescript(
                """BEGIN IMMEDIATE;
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
                PRAGMA user_version = 1;
                COMMIT;"""
            )
            version = 1
        if version == 1:
            self._connection.executescript("""BEGIN IMMEDIATE;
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
                PRAGMA user_version = 2;
                COMMIT;""")
            version = 2
        if version == 2:
            self._connection.executescript("""BEGIN IMMEDIATE;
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
                PRAGMA user_version = 3;
                COMMIT;""")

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


class IdempotencyConflict(RuntimeError):
    def __init__(self, event_id: str):
        super().__init__(f"event id {event_id!r} was already used for different content")
        self.event_id = event_id
