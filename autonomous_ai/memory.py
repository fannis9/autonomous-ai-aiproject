"""Evidence-linked, versioned memory records and bounded retrieval."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import uuid4

from .contracts import Event
from .store import SQLiteStore


class MemoryCategory(StrEnum):
    WORKING = "working"
    EPISODIC = "episodic"
    SEMANTIC = "semantic"
    PROCEDURAL = "procedural"
    PROSPECTIVE = "prospective"
    SELF_STATE = "self_state"


class MemoryStatus(StrEnum):
    ACTIVE = "active"
    CONTESTED = "contested"
    SUPERSEDED = "superseded"
    ARCHIVED = "archived"


@dataclass(frozen=True)
class Memory:
    memory_id: str
    category: MemoryCategory
    content: str
    source_event_id: str
    claim_key: str | None
    confidence: float
    valid_from: str | None
    valid_until: str | None
    status: MemoryStatus
    conflict_group: str | None
    created_at: str


@dataclass(frozen=True)
class RetrievedMemory:
    memory: Memory
    score: float
    source_event: Event


class MemoryStore:
    def __init__(self, store: SQLiteStore):
        self.store = store

    def add(self, category: MemoryCategory, content: str, *, source_event_id: str,
            confidence: float = 1.0, claim_key: str | None = None,
            valid_from: datetime | None = None, valid_until: datetime | None = None,
            memory_id: str | None = None) -> Memory:
        content = content.strip()
        if not content:
            raise ValueError("memory content must not be empty")
        if not 0 <= confidence <= 1:
            raise ValueError("confidence must be between 0 and 1")
        if valid_from and valid_until and valid_until <= valid_from:
            raise ValueError("valid_until must be later than valid_from")
        identifier = memory_id or str(uuid4())
        now = datetime.now(timezone.utc).isoformat()
        payload = {"memory_id": identifier, "category": category.value, "content": content,
                   "source_event_id": source_event_id, "claim_key": claim_key, "confidence": confidence,
                   "valid_from": valid_from.isoformat() if valid_from else None,
                   "valid_until": valid_until.isoformat() if valid_until else None}
        conflict_group = None
        with self.store._transaction() as connection:
            source = connection.execute("SELECT 1 FROM events WHERE event_id=?", (source_event_id,)).fetchone()
            if not source:
                raise KeyError(f"source event not found: {source_event_id}")
            peers = []
            if claim_key:
                peers = connection.execute("SELECT memory_id FROM memories WHERE claim_key=? AND status IN ('active','contested')", (claim_key,)).fetchall()
                identical = connection.execute("SELECT * FROM memories WHERE claim_key=? AND category=? AND content=? AND status IN ('active','contested') ORDER BY created_at LIMIT 1",
                    (claim_key, category.value, content)).fetchone()
                if identical:
                    return self._decode(identical)
                peers = [peer for peer in peers if peer["memory_id"] != identifier]
            if peers:
                conflict_group = str(uuid4())
                connection.execute("UPDATE memories SET status='contested', conflict_group=?, updated_at=? WHERE claim_key=? AND status IN ('active','contested')",
                                   (conflict_group, now, claim_key))
                for peer in peers:
                    self._history(connection, peer["memory_id"], source_event_id, {"status": "contested", "conflict_group": conflict_group}, now)
                event_type = "memory.conflict_detected"
            else:
                event_type = "memory.created"
            event = Event(str(uuid4()), event_type, datetime.now(timezone.utc), payload)
            connection.execute("INSERT INTO events(event_id,event_type,occurred_at,payload_json) VALUES(?,?,?,?)",
                               (event.event_id, event.event_type, event.occurred_at.isoformat(), self.store._encode(payload)))
            status = "contested" if peers else "active"
            connection.execute("""INSERT INTO memories(memory_id,category,content,source_event_id,claim_key,confidence,
                valid_from,valid_until,status,conflict_group,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (identifier, category.value, content, source_event_id, claim_key, confidence,
                 valid_from.isoformat() if valid_from else None, valid_until.isoformat() if valid_until else None,
                 status, conflict_group, now, now))
            self._history(connection, identifier, event.event_id, {**payload, "status": status, "conflict_group": conflict_group}, now)
        return self.get(identifier)

    @staticmethod
    def _history(connection: sqlite3.Connection, memory_id: str, event_id: str,
                 snapshot: dict[str, Any], recorded_at: str) -> None:
        connection.execute("INSERT INTO memory_history(memory_id,event_id,snapshot_json,recorded_at) VALUES(?,?,?,?)",
                           (memory_id, event_id, json.dumps(snapshot, ensure_ascii=False, sort_keys=True), recorded_at))

    def get(self, memory_id: str) -> Memory:
        row = self.store._connection.execute("SELECT * FROM memories WHERE memory_id=?", (memory_id,)).fetchone()
        if not row:
            raise KeyError(memory_id)
        return self._decode(row)

    @staticmethod
    def _decode(row: sqlite3.Row) -> Memory:
        return Memory(row["memory_id"], MemoryCategory(row["category"]), row["content"], row["source_event_id"],
                      row["claim_key"], row["confidence"], row["valid_from"], row["valid_until"],
                      MemoryStatus(row["status"]), row["conflict_group"], row["created_at"])

    def update(self, memory_id: str, *, content: str | None = None, confidence: float | None = None,
               valid_until: datetime | None = None, status: MemoryStatus | None = None) -> Memory:
        before = self.get(memory_id)
        new_content = content.strip() if content is not None else before.content
        new_confidence = confidence if confidence is not None else before.confidence
        if not new_content or not 0 <= new_confidence <= 1:
            raise ValueError("content must be non-empty and confidence between 0 and 1")
        new_status = status or before.status
        if before.status in {MemoryStatus.SUPERSEDED, MemoryStatus.ARCHIVED} and new_status != before.status:
            raise ValueError("archived/superseded memories are immutable terminal records")
        now = datetime.now(timezone.utc).isoformat()
        payload = {"memory_id": memory_id, "content": new_content, "confidence": new_confidence,
                   "valid_until": valid_until.isoformat() if valid_until else before.valid_until,
                   "status": new_status.value}
        event_id = str(uuid4())
        with self.store._transaction() as connection:
            connection.execute("INSERT INTO events(event_id,event_type,occurred_at,payload_json) VALUES(?,?,?,?)",
                (event_id, "memory.updated", now, self.store._encode(payload)))
            connection.execute("UPDATE memories SET content=?,confidence=?,valid_until=?,status=?,updated_at=? WHERE memory_id=?",
                (new_content, new_confidence, payload["valid_until"], new_status.value, now, memory_id))
            self._history(connection, memory_id, event_id, payload, now)
        return self.get(memory_id)

    def resolve_conflict(self, keep_id: str, supersede_ids: list[str]) -> None:
        keep = self.get(keep_id)
        if keep.status != MemoryStatus.CONTESTED or not supersede_ids:
            raise ValueError("keep memory must be contested and at least one conflicting ID is required")
        now = datetime.now(timezone.utc).isoformat()
        ids = [keep_id, *supersede_ids]
        with self.store._transaction() as connection:
            peers = connection.execute(f"SELECT memory_id,conflict_group FROM memories WHERE memory_id IN ({','.join('?' for _ in ids)})", ids).fetchall()
            if len(peers) != len(ids) or any(row["conflict_group"] != keep.conflict_group for row in peers):
                raise ValueError("memories must belong to the same conflict group")
            for memory_id, new_status in [(keep_id, "active"), *((item, "superseded") for item in supersede_ids)]:
                event_id = str(uuid4())
                snapshot = {"memory_id": memory_id, "status": new_status, "resolution": "user_or_policy_review"}
                connection.execute("INSERT INTO events(event_id,event_type,occurred_at,payload_json) VALUES(?,?,?,?)",
                    (event_id, "memory.conflict_resolved", now, self.store._encode(snapshot)))
                connection.execute("UPDATE memories SET status=?,updated_at=? WHERE memory_id=?", (new_status, now, memory_id))
                self._history(connection, memory_id, event_id, snapshot, now)

    def history(self, memory_id: str) -> list[dict[str, Any]]:
        rows = self.store._connection.execute("SELECT * FROM memory_history WHERE memory_id=? ORDER BY revision", (memory_id,)).fetchall()
        return [{"revision": row["revision"], "event_id": row["event_id"],
                 "snapshot": json.loads(row["snapshot_json"]), "recorded_at": row["recorded_at"]} for row in rows]

    def retrieve(self, query: str = "", *, categories: tuple[MemoryCategory, ...] = (),
                 statuses: tuple[MemoryStatus, ...] = (MemoryStatus.ACTIVE,),
                 as_of: datetime | None = None, limit: int = 10, max_chars: int = 4000) -> list[RetrievedMemory]:
        if limit < 1 or max_chars < 1:
            raise ValueError("limit and max_chars must be positive")
        clauses, params = [], []
        if categories:
            clauses.append(f"category IN ({','.join('?' for _ in categories)})")
            params.extend(x.value for x in categories)
        if statuses:
            clauses.append(f"status IN ({','.join('?' for _ in statuses)})")
            params.extend(x.value for x in statuses)
        instant = (as_of or datetime.now(timezone.utc)).isoformat()
        clauses.extend(["(valid_from IS NULL OR valid_from<=?)", "(valid_until IS NULL OR valid_until>?)"])
        params.extend([instant, instant])
        words = [word.casefold() for word in query.split() if word]
        if words:
            clauses.append("(" + " OR ".join("lower(content) LIKE ?" for _ in words) + ")")
            params.extend(f"%{word}%" for word in words)
        sql = "SELECT * FROM memories WHERE " + " AND ".join(clauses) + " ORDER BY confidence DESC, created_at DESC LIMIT ?"
        params.append(limit * 4)
        rows = self.store._connection.execute(sql, params).fetchall()
        scored = []
        for row in rows:
            terms = set(words)
            content = row["content"].casefold()
            score = (sum(term in content for term in terms) / len(terms) if terms else 0.0) + row["confidence"] * 0.1
            source_row = self.store._connection.execute("SELECT * FROM events WHERE event_id=?", (row["source_event_id"],)).fetchone()
            source_event = self.store._decode_event(source_row)
            scored.append(RetrievedMemory(self._decode(row), score, source_event))
        scored.sort(key=lambda item: (item.score, item.memory.created_at), reverse=True)
        selected, chars = [], 0
        for item in scored:
            cost = len(item.memory.content)
            if chars + cost > max_chars:
                continue
            selected.append(item)
            chars += cost
            if len(selected) >= limit:
                break
        return selected

    def record_references(self, session_id: str, turn: int, memory_ids: list[str]) -> None:
        with self.store._transaction() as connection:
            for rank, memory_id in enumerate(memory_ids, 1):
                connection.execute("INSERT OR IGNORE INTO memory_references(session_id,turn,memory_id,rank) VALUES(?,?,?,?)",
                                   (session_id, turn, memory_id, rank))

    def references(self, session_id: str, turn: int) -> list[str]:
        rows = self.store._connection.execute("SELECT memory_id FROM memory_references WHERE session_id=? AND turn=? ORDER BY rank",
                                               (session_id, turn)).fetchall()
        return [row[0] for row in rows]
