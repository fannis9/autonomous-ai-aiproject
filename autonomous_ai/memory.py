"""Evidence-linked, versioned memory records and bounded retrieval."""

from __future__ import annotations

import json
import hashlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

from .contracts import Event
from .store import SQLiteStore


MAX_QUERY_CHARS = 512
MAX_QUERY_TERMS = 32
MAX_QUERY_TERM_CHARS = 64
_QUERY_PART_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+|[A-Za-z0-9_]+")


def _query_terms(query: str) -> list[str]:
    """Normalize a bounded query into deterministic ASCII terms and Han bigrams."""
    if not isinstance(query, str):
        return []
    bounded = query[:MAX_QUERY_CHARS]
    terms: list[str] = []
    seen: set[str] = set()

    def add(term: str) -> bool:
        term = term.casefold()[:MAX_QUERY_TERM_CHARS]
        if term and term not in seen:
            seen.add(term)
            terms.append(term)
        return len(terms) >= MAX_QUERY_TERMS

    for token in bounded.split():
        if not any("\u3400" <= char <= "\u4dbf" or "\u4e00" <= char <= "\u9fff"
                   or "\uf900" <= char <= "\ufaff" for char in token):
            if add(token):
                break
            continue

        for part in _QUERY_PART_RE.findall(token):
            if part[0].isascii():
                if add(part):
                    return terms
            elif len(part) == 1:
                if add(part):
                    return terms
            else:
                for index in range(len(part) - 1):
                    if add(part[index:index + 2]):
                        return terms
    return terms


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


@dataclass(frozen=True)
class MemoryInspection:
    """Bounded inspect DTO with an optimistic concurrency version."""

    memory_id: str
    category: str
    content: str
    source_event_id: str
    claim_key: str | None
    confidence: float
    status: str
    created_at: str
    updated_at: str
    version: int
    human_authored: bool


@dataclass(frozen=True)
class MemoryCorrectionReceipt:
    operation: str
    request_id: str
    memory_id: str
    status: str
    version: int
    updated_at: str
    event_id: str
    receipt_id: str


class MemoryCorrectionError(ValueError):
    """Fixed-code checked memory correction error; never includes memory text."""

    _CODES = {"memory_invalid_request", "memory_not_found", "memory_stale",
              "memory_confirmation_required", "memory_terminal_immutable",
              "memory_idempotency_conflict", "memory_content_unchanged", "memory_unavailable"}

    def __init__(self, code: str):
        if code not in self._CODES:
            code = "memory_unavailable"
        self.code = code
        super().__init__(code)


class MemoryStore:
    def __init__(self, store: SQLiteStore):
        self.store = store

    _CORRECTION_EVENT_ID = "memory:user-change:"
    _CORRECTION_RECEIPT_KEY = "memory:user-change:receipt:"
    _MAX_INSPECT_LIMIT = 100
    _MAX_CORRECTION_CHARS = 64_000
    _MAX_CORRECTION_BYTES = 256_000

    @staticmethod
    def _canonical_request_id(request_id: str) -> str:
        try:
            parsed = UUID(request_id)
        except (ValueError, TypeError, AttributeError):
            raise MemoryCorrectionError("memory_invalid_request") from None
        if str(parsed) != request_id:
            raise MemoryCorrectionError("memory_invalid_request")
        return request_id

    @staticmethod
    def _memory_content_hash(content: str) -> str:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    @staticmethod
    def _inspection_from_row(connection: sqlite3.Connection, row: sqlite3.Row) -> MemoryInspection:
        human_authored = False
        if row["latest_snapshot_json"]:
            try:
                snapshot = json.loads(row["latest_snapshot_json"])
                human_authored = type(snapshot) is dict and snapshot.get("human_authored") is True
            except Exception:
                human_authored = False
        return MemoryInspection(row["memory_id"], row["category"], row["content"],
            row["source_event_id"], row["claim_key"], float(row["confidence"]), row["status"],
            row["created_at"], row["updated_at"], int(row["inspect_version"]), human_authored)

    def inspect_get(self, memory_id: str) -> MemoryInspection:
        """Read one memory and its stable history-count version without mutation."""
        if not isinstance(memory_id, str) or not 1 <= len(memory_id) <= 256:
            raise MemoryCorrectionError("memory_invalid_request")
        try:
            connection = self.store._connection
            row = connection.execute("""SELECT m.*,
                (SELECT COUNT(*) FROM memory_history h WHERE h.memory_id=m.memory_id) AS inspect_version,
                (SELECT snapshot_json FROM memory_history h WHERE h.memory_id=m.memory_id
                 ORDER BY revision DESC LIMIT 1) AS latest_snapshot_json
                FROM memories m WHERE m.memory_id=?""", (memory_id,)).fetchone()
            if not row:
                raise MemoryCorrectionError("memory_not_found")
            return self._inspection_from_row(connection, row)
        except MemoryCorrectionError:
            raise
        except Exception:
            raise MemoryCorrectionError("memory_unavailable") from None

    def inspect_list(self, *, limit: int = 50, status: MemoryStatus | None = None
                     ) -> tuple[MemoryInspection, ...]:
        """Return a bounded read-only inspect projection, newest updates first."""
        if (type(limit) is not int or not 1 <= limit <= self._MAX_INSPECT_LIMIT
                or status is not None and not isinstance(status, MemoryStatus)):
            raise MemoryCorrectionError("memory_invalid_request")
        try:
            connection = self.store._connection
            projection = """SELECT m.*,
                (SELECT COUNT(*) FROM memory_history h WHERE h.memory_id=m.memory_id) AS inspect_version,
                (SELECT snapshot_json FROM memory_history h WHERE h.memory_id=m.memory_id
                 ORDER BY revision DESC LIMIT 1) AS latest_snapshot_json FROM memories m"""
            if status is None:
                rows = connection.execute(projection + " ORDER BY m.updated_at DESC,m.memory_id LIMIT ?",
                    (limit,)).fetchall()
            else:
                rows = connection.execute(projection + " WHERE m.status=? ORDER BY m.updated_at DESC,m.memory_id LIMIT ?",
                    (status.value, limit)).fetchall()
            return tuple(self._inspection_from_row(connection, row) for row in rows)
        except MemoryCorrectionError:
            raise
        except Exception:
            raise MemoryCorrectionError("memory_unavailable") from None

    @staticmethod
    def _receipt_from_json(value: Any, *, request_id: str, operation: str,
                           memory_id: str, event_id: str, replayed: bool
                           ) -> MemoryCorrectionReceipt:
        if (type(value) is not dict or value.get("request_id") != request_id
                or value.get("operation") != operation or value.get("memory_id") != memory_id
                or value.get("event_id") != event_id or type(value.get("version")) is not int
                or type(value.get("updated_at")) is not str
                or value.get("status") not in {"corrected", "archived"}):
            raise MemoryCorrectionError("memory_idempotency_conflict")
        return MemoryCorrectionReceipt(operation, request_id, memory_id,
            "replayed" if replayed else value["status"], value["version"],
            value["updated_at"], event_id, event_id)

    def _checked_user_change(self, operation: str, *, request_id: str, memory_id: str,
                             expected_version: int, expected_updated_at: str,
                             original_content_sha256: str, new_content: str | None,
                             human_confirmed: bool) -> MemoryCorrectionReceipt:
        request_id = self._canonical_request_id(request_id)
        if (operation not in {"correct", "archive"} or not isinstance(memory_id, str)
                or not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", memory_id, re.ASCII)
                or type(expected_version) is not int or expected_version < 0
                or not isinstance(expected_updated_at, str)
                or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.+\-Z]+", expected_updated_at, re.ASCII)
                or not isinstance(original_content_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", original_content_sha256, re.ASCII)
                or type(human_confirmed) is not bool):
            raise MemoryCorrectionError("memory_invalid_request")
        if human_confirmed is not True:
            raise MemoryCorrectionError("memory_confirmation_required")
        if operation == "correct":
            if (not isinstance(new_content, str) or not new_content or new_content != new_content.strip()
                    or len(new_content) > self._MAX_CORRECTION_CHARS
                    or "\x00" in new_content):
                raise MemoryCorrectionError("memory_invalid_request")
            try:
                encoded_new_content = new_content.encode("utf-8")
            except UnicodeError:
                raise MemoryCorrectionError("memory_invalid_request") from None
            if len(encoded_new_content) > self._MAX_CORRECTION_BYTES:
                raise MemoryCorrectionError("memory_invalid_request")
            new_content_sha256 = self._memory_content_hash(new_content)
        else:
            if new_content is not None:
                raise MemoryCorrectionError("memory_invalid_request")
            new_content_sha256 = original_content_sha256
        binding = {"operation": operation, "request_id": request_id, "memory_id": memory_id,
            "expected_version": expected_version, "expected_updated_at": expected_updated_at,
            "original_content_sha256": original_content_sha256,
            "new_content_sha256": new_content_sha256, "human_confirmed": True}
        event_id = self._CORRECTION_EVENT_ID + request_id
        event_type = "memory.user_corrected" if operation == "correct" else "memory.user_archived"
        receipt_key = self._CORRECTION_RECEIPT_KEY + request_id
        try:
            with self.store._transaction() as connection:
                prior_event = connection.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()
                receipt_row = connection.execute(
                    "SELECT value_json,last_event_id FROM state WHERE state_key=?", (receipt_key,)).fetchone()
                if prior_event or receipt_row:
                    if not prior_event or not receipt_row:
                        raise MemoryCorrectionError("memory_idempotency_conflict")
                    prior_payload = json.loads(prior_event["payload_json"])
                    if (prior_event["event_type"] != event_type
                            or prior_event["correlation_id"] != request_id
                            or prior_payload.get("_idempotency_payload") != binding
                            or receipt_row["last_event_id"] != event_id):
                        raise MemoryCorrectionError("memory_idempotency_conflict")
                    receipt = json.loads(receipt_row["value_json"])
                    return self._receipt_from_json(receipt, request_id=request_id,
                        operation=operation, memory_id=memory_id, event_id=event_id, replayed=True)

                row = connection.execute("SELECT * FROM memories WHERE memory_id=?", (memory_id,)).fetchone()
                if not row:
                    raise MemoryCorrectionError("memory_not_found")
                if row["status"] in {MemoryStatus.SUPERSEDED.value, MemoryStatus.ARCHIVED.value}:
                    raise MemoryCorrectionError("memory_terminal_immutable")
                version = int(connection.execute(
                    "SELECT COUNT(*) FROM memory_history WHERE memory_id=?", (memory_id,)).fetchone()[0])
                previous_history = connection.execute(
                    "SELECT snapshot_json FROM memory_history WHERE memory_id=? ORDER BY revision DESC LIMIT 1",
                    (memory_id,)).fetchone()
                was_human_authored = False
                if previous_history:
                    try:
                        previous_snapshot = json.loads(previous_history["snapshot_json"])
                        was_human_authored = (type(previous_snapshot) is dict
                            and previous_snapshot.get("human_authored") is True)
                    except Exception:
                        was_human_authored = False
                actual_hash = self._memory_content_hash(row["content"])
                if (version != expected_version or row["updated_at"] != expected_updated_at
                        or actual_hash != original_content_sha256):
                    raise MemoryCorrectionError("memory_stale")
                next_content = new_content if operation == "correct" else row["content"]
                if operation == "correct" and next_content == row["content"]:
                    raise MemoryCorrectionError("memory_content_unchanged")
                next_status = MemoryStatus.ARCHIVED.value if operation == "archive" else row["status"]
                now = self.store._utc_now().isoformat()
                payload = {"memory_id": memory_id, "operation": operation,
                    "source_event_id": row["source_event_id"], "claim_key": row["claim_key"],
                    "original_content_sha256": actual_hash, "new_content_sha256": new_content_sha256,
                    "human_confirmed": True}
                stored_payload = {**payload, "_idempotency_payload": binding}
                connection.execute(
                    "INSERT INTO events(event_id,event_type,occurred_at,payload_json,correlation_id) VALUES(?,?,?,?,?)",
                    (event_id, event_type, now, self.store._encode(stored_payload), request_id))
                connection.execute("UPDATE memories SET content=?,status=?,updated_at=? WHERE memory_id=?",
                    (next_content, next_status, now, memory_id))
                snapshot = {key: row[key] for key in ("memory_id", "category", "content", "source_event_id",
                    "claim_key", "confidence", "valid_from", "valid_until", "status", "conflict_group",
                    "created_at")}
                snapshot.update(status=next_status, updated_at=now, operation=operation,
                    content=next_content,
                    original_content_sha256=actual_hash, new_content_sha256=new_content_sha256,
                    human_confirmed=True,
                    human_authored=(operation == "correct" or was_human_authored),
                    reviewed_by_human=True)
                self._history(connection, memory_id, event_id, snapshot, now)
                result = {"operation": operation, "request_id": request_id, "memory_id": memory_id,
                    "status": "corrected" if operation == "correct" else "archived",
                    "version": version + 1, "updated_at": now, "event_id": event_id}
                connection.execute("INSERT INTO state(state_key,value_json,version,updated_at,last_event_id) "
                    "VALUES(?,?,?,?,?)", (receipt_key, self.store._encode(result), 1, now, event_id))
                return self._receipt_from_json(result, request_id=request_id, operation=operation,
                    memory_id=memory_id, event_id=event_id, replayed=False)
        except MemoryCorrectionError:
            raise
        except Exception:
            raise MemoryCorrectionError("memory_unavailable") from None

    def correct_checked(self, *, request_id: str, memory_id: str, expected_version: int,
                        expected_updated_at: str, original_content_sha256: str,
                        new_content: str, human_confirmed: bool) -> MemoryCorrectionReceipt:
        """Commit a human-confirmed correction while preserving source provenance/history."""
        return self._checked_user_change("correct", request_id=request_id, memory_id=memory_id,
            expected_version=expected_version, expected_updated_at=expected_updated_at,
            original_content_sha256=original_content_sha256, new_content=new_content,
            human_confirmed=human_confirmed)

    def archive_checked(self, *, request_id: str, memory_id: str, expected_version: int,
                        expected_updated_at: str, original_content_sha256: str,
                        human_confirmed: bool) -> MemoryCorrectionReceipt:
        """Atomically archive a checked memory without deleting its content or history."""
        return self._checked_user_change("archive", request_id=request_id, memory_id=memory_id,
            expected_version=expected_version, expected_updated_at=expected_updated_at,
            original_content_sha256=original_content_sha256, new_content=None,
            human_confirmed=human_confirmed)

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
            existing_id = connection.execute("SELECT * FROM memories WHERE memory_id=?", (identifier,)).fetchone()
            if existing_id:
                same = (existing_id["category"] == category.value
                        and existing_id["content"] == content
                        and existing_id["source_event_id"] == source_event_id
                        and existing_id["claim_key"] == claim_key
                        and float(existing_id["confidence"]) == float(confidence))
                if same:
                    return self._decode(existing_id)
                raise ValueError(f"memory id {identifier!r} already exists with different content")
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
        words = _query_terms(query)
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
