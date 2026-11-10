"""Synthetic-only isolated relationship assertion SQLite prototype.

This module has no production authentication, encryption, logging, or physical
erasure capability. It is independent of the application's main store.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
import os
import re
import sqlite3
import uuid
from types import MappingProxyType
from typing import Any, Mapping, Protocol

SCOPE = "user_agent_pair"
OPERATION_GUARD_TIMEOUT_SECONDS = 0.2
RETENTION = "synthetic_prototype_only"
CAP_KEYS = frozenset("capability_version command_type request_id scope kind value evidence_refs valid_from valid_until expires_at target_assertion_id expected_revision lineage_id predecessor_assertion_id expected_predecessor_revision nonce issuer_id key_version restore_epoch db_instance_id issued_at capability_expires_at".split())
COMMANDS = frozenset({"create_direct", "create_draft", "confirm", "correct", "supersede", "revoke", "delete_lineage"})
OUTCOMES = frozenset("accepted pending_confirmation confirmed corrected superseded revoked deleted expired stale_revision assertion_conflict invalid_transition assertion_not_found nonce_used limit_exceeded".split())
STATUSES = frozenset("candidate pending_confirmation active corrected superseded revoked expired rejected abandoned".split())
KINDS = {"interaction_boundary": ({"no_unsolicited_desktop_action", "ask_before_external_side_effect", "no_sensitive_detail_recall"}, {"enabled", "disabled"}, None), "communication_preference": ({"concise_responses", "ask_one_question_at_a_time", "avoid_unsolicited_follow_up"}, {"enabled", "disabled"}, None), "user_agent_commitment": ({"provide_status_update", "review_user_supplied_material", "complete_user_defined_checklist"}, None, {"user", "agent", "both"})}
TS_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z\Z", re.ASCII)
ID_RE = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z", re.ASCII)

DDL = """
CREATE TABLE meta(singleton INTEGER PRIMARY KEY CHECK(singleton=1),schema_version INTEGER NOT NULL CHECK(schema_version=1),db_instance_id TEXT NOT NULL UNIQUE,restore_epoch INTEGER NOT NULL CHECK(restore_epoch>=0));
CREATE TABLE lineages(lineage_id TEXT PRIMARY KEY NOT NULL,created_at TEXT NOT NULL,CHECK(length(lineage_id) BETWEEN 1 AND 128));
CREATE TABLE assertion_revisions(
 assertion_id TEXT PRIMARY KEY NOT NULL,lineage_id TEXT NOT NULL REFERENCES lineages(lineage_id) ON DELETE CASCADE,revision INTEGER NOT NULL CHECK(revision>0),predecessor_assertion_id TEXT,scope TEXT NOT NULL CHECK(scope='user_agent_pair'),kind TEXT NOT NULL CHECK(kind IN ('interaction_boundary','communication_preference','user_agent_commitment')),code TEXT NOT NULL,setting TEXT,owner TEXT,authority TEXT NOT NULL CHECK(authority IN ('user_authored','user_confirmed')),source_class TEXT NOT NULL CHECK(source_class IN ('direct_user_entry','explicit_confirmation')),status TEXT NOT NULL CHECK(status IN ('candidate','pending_confirmation','active','corrected','superseded','revoked','expired','rejected','abandoned')),created_at TEXT NOT NULL,confirmed_at TEXT,valid_from TEXT,valid_until TEXT,expires_at TEXT,revoked_at TEXT,privacy_class TEXT NOT NULL CHECK(privacy_class='sensitive_user_assertion'),retention_class TEXT NOT NULL CHECK(retention_class='synthetic_prototype_only'),UNIQUE(lineage_id,revision),UNIQUE(lineage_id,assertion_id),FOREIGN KEY(lineage_id,predecessor_assertion_id) REFERENCES assertion_revisions(lineage_id,assertion_id),CHECK(valid_from IS NULL OR valid_until IS NULL OR valid_until>valid_from),CHECK((authority='user_authored' AND source_class='direct_user_entry') OR (authority='user_confirmed' AND source_class='explicit_confirmation')),CHECK((status='active' AND confirmed_at IS NOT NULL) OR (status IN ('candidate','pending_confirmation') AND confirmed_at IS NULL) OR status IN ('corrected','superseded','revoked','expired','rejected','abandoned')),CHECK(status!='revoked' OR revoked_at IS NOT NULL),CHECK(predecessor_assertion_id IS NULL OR predecessor_assertion_id!=assertion_id),CHECK((kind='interaction_boundary' AND code IN ('no_unsolicited_desktop_action','ask_before_external_side_effect','no_sensitive_detail_recall') AND setting IN ('enabled','disabled') AND owner IS NULL) OR (kind='communication_preference' AND code IN ('concise_responses','ask_one_question_at_a_time','avoid_unsolicited_follow_up') AND setting IN ('enabled','disabled') AND owner IS NULL) OR (kind='user_agent_commitment' AND code IN ('provide_status_update','review_user_supplied_material','complete_user_defined_checklist') AND setting IS NULL AND owner IN ('user','agent','both'))));
CREATE TABLE assertion_evidence(assertion_id TEXT NOT NULL REFERENCES assertion_revisions(assertion_id) ON DELETE CASCADE,evidence_ref TEXT NOT NULL,PRIMARY KEY(assertion_id,evidence_ref));
CREATE TABLE request_receipts(request_id TEXT PRIMARY KEY NOT NULL,command_type TEXT NOT NULL CHECK(command_type IN ('create_direct','create_draft','confirm','correct','supersede','revoke','delete_lineage')),outcome TEXT NOT NULL CHECK(outcome IN ('accepted','pending_confirmation','confirmed','corrected','superseded','revoked','deleted','expired','stale_revision','assertion_conflict','invalid_transition','assertion_not_found','nonce_used','limit_exceeded')),result_id TEXT REFERENCES assertion_revisions(assertion_id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED,result_status TEXT CHECK(result_status IS NULL OR result_status IN ('active','pending_confirmation','revoked')),result_revision INTEGER CHECK(result_revision IS NULL OR result_revision>=1),processed_at TEXT NOT NULL,sentinel TEXT NOT NULL CHECK(sentinel IN ('processed','deleted')),CHECK((sentinel='deleted' AND outcome='deleted' AND result_id IS NULL AND result_status IS NULL AND result_revision IS NULL) OR (sentinel='processed' AND ((command_type='create_direct' AND outcome IN ('accepted','expired','assertion_conflict','limit_exceeded','nonce_used')) OR (command_type='create_draft' AND outcome IN ('pending_confirmation','expired','limit_exceeded','nonce_used')) OR (command_type='confirm' AND outcome IN ('confirmed','expired','stale_revision','assertion_conflict','invalid_transition','assertion_not_found','nonce_used')) OR (command_type='correct' AND outcome IN ('corrected','expired','stale_revision','assertion_conflict','invalid_transition','assertion_not_found','nonce_used','limit_exceeded')) OR (command_type='supersede' AND outcome IN ('superseded','expired','stale_revision','assertion_conflict','invalid_transition','assertion_not_found','nonce_used','limit_exceeded')) OR (command_type='revoke' AND outcome IN ('revoked','expired','stale_revision','invalid_transition','assertion_not_found','nonce_used')) OR (command_type='delete_lineage' AND outcome IN ('deleted','stale_revision','invalid_transition','assertion_not_found','nonce_used'))) AND ((outcome IN ('accepted','pending_confirmation','confirmed','corrected','superseded','revoked') AND result_id IS NOT NULL AND result_status IS NOT NULL AND result_revision IS NOT NULL AND result_status=CASE outcome WHEN 'accepted' THEN 'active' WHEN 'pending_confirmation' THEN 'pending_confirmation' WHEN 'confirmed' THEN 'active' WHEN 'corrected' THEN 'active' WHEN 'superseded' THEN 'active' WHEN 'revoked' THEN 'revoked' END) OR (outcome IN ('expired','stale_revision','assertion_conflict','invalid_transition','assertion_not_found','nonce_used','limit_exceeded') AND result_id IS NULL AND result_status IS NULL AND result_revision IS NULL)))));
CREATE TABLE nonce_consumptions(nonce TEXT PRIMARY KEY NOT NULL,issuer_id TEXT NOT NULL CHECK(issuer_id IN ('synthetic_test_issuer')),key_version TEXT NOT NULL CHECK(key_version IN ('synthetic_v1')),restore_epoch INTEGER NOT NULL CHECK(restore_epoch>=0),consumed_at TEXT NOT NULL);
CREATE TABLE lineage_tombstones(lineage_id TEXT PRIMARY KEY NOT NULL,terminal_revision INTEGER NOT NULL CHECK(terminal_revision>0),deleted_at TEXT NOT NULL,status TEXT NOT NULL CHECK(status='deleted'),restore_epoch INTEGER NOT NULL CHECK(restore_epoch>=0));
CREATE UNIQUE INDEX one_active_assertion_per_lineage ON assertion_revisions(lineage_id) WHERE status='active';
CREATE INDEX assertion_revisions_lineage_revision ON assertion_revisions(lineage_id,revision);
CREATE INDEX assertion_revisions_predecessor ON assertion_revisions(lineage_id,predecessor_assertion_id);
CREATE INDEX assertion_revisions_status_expiry ON assertion_revisions(status,valid_until,expires_at);
CREATE INDEX assertion_evidence_ref_lookup ON assertion_evidence(evidence_ref);
CREATE INDEX request_receipts_processed ON request_receipts(processed_at);
"""
EXPECTED_TABLES = {"meta", "lineages", "assertion_revisions", "assertion_evidence", "request_receipts", "nonce_consumptions", "lineage_tombstones"}
EXPECTED_INDEXES = {"one_active_assertion_per_lineage", "assertion_revisions_lineage_revision", "assertion_revisions_predecessor", "assertion_revisions_status_expiry", "assertion_evidence_ref_lookup", "request_receipts_processed"}

class ContractError(ValueError):
    """Content-free fail-closed contract error."""

class Verifier(Protocol):
    def verify(self, capability: Mapping[str, Any], signature: bytes, snapshot: Mapping[str, Any]) -> bool: ...

class Guard(Protocol):
    snapshot: Mapping[str, Any]
    def assert_valid(self, fence_token: object) -> None: ...

class Coordinator(Protocol):
    def operation_guard(self, timeout: float | None = None): ...
    def restore_guard(self, timeout: float | None = None): ...
    def complete_restore(self, guard: Guard, db_instance_id: str, restore_epoch: int) -> None: ...

def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

def _valid_ts(v: Any, nullable: bool = True) -> bool:
    if v is None: return nullable
    if type(v) is not str or not TS_RE.fullmatch(v): return False
    try: datetime.strptime(v, "%Y-%m-%dT%H:%M:%S.%fZ"); return True
    except ValueError: return False

def _id(v: Any) -> bool: return type(v) is str and ID_RE.fullmatch(v) is not None

def _safe_mapping(value: Any) -> dict[str, Any]:
    if type(value) is not dict: raise ContractError("invalid_request")
    try: return dict(value)
    except Exception: raise ContractError("invalid_request") from None

def _freeze_capability(value: Any):
    """Copy the exact external JSON shape into a deeply immutable snapshot."""
    try:
        if type(value) is not dict: raise ContractError("invalid_request")
        copied=dict(value)
        if set(copied)!=CAP_KEYS or any(type(k) is not str for k in copied): raise ContractError("invalid_request")
        frozen={}
        for key,item in copied.items():
            if key=="value":
                if item is None: frozen[key]=None
                elif type(item) is dict:
                    nested=dict(item)
                    if any(type(k) is not str or type(v) not in (str,int,bool,type(None)) for k,v in nested.items()): raise ContractError("invalid_request")
                    frozen[key]=MappingProxyType(nested)
                else: raise ContractError("invalid_request")
            elif key=="evidence_refs":
                if copied["command_type"]=="delete_lineage" and item is None: frozen[key]=None
                else:
                    if type(item) is not list or any(type(v) is not str for v in item): raise ContractError("invalid_request")
                    frozen[key]=tuple(item)
            elif type(item) in (str,int,bool,type(None)):
                frozen[key]=item
            else: raise ContractError("invalid_request")
        return MappingProxyType(frozen)
    except ContractError: raise
    except Exception: raise ContractError("invalid_request") from None

def _thaw_capability(cap):
    if type(cap) is not MappingProxyType or set(cap)!=CAP_KEYS: raise ContractError("invalid_request")
    out={}
    for key,value in cap.items():
        if key=="value" and type(value) is MappingProxyType: out[key]=dict(value)
        elif key=="evidence_refs" and type(value) is tuple: out[key]=list(value)
        else: out[key]=value
    return out

def canonical_capability(cap: Mapping[str, Any]) -> bytes:
    try:
        snapshot=_freeze_capability(cap) if type(cap) is dict else cap
        return _canonical_frozen(snapshot)
    except ContractError: raise
    except Exception: raise ContractError("invalid_request") from None

def _canonical_frozen(snapshot) -> bytes:
    plain=_thaw_capability(snapshot)
    if type(plain.get("capability_version")) is not int or plain["capability_version"]!=1: raise ContractError("invalid_request")
    return json.dumps(plain, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")

class RelationshipAssertionStore:
    """Repository is the isolated durable authority for the synthetic prototype."""
    def __init__(self, path: str, *, synthetic_only: bool, verifier: Verifier, coordinator: Coordinator):
        if synthetic_only is not True or verifier is None or coordinator is None: raise ContractError("dependencies_required")
        if not isinstance(path, str) or not path or path==":memory:": raise ContractError("invalid_path")
        self.path, self.verifier, self.coordinator = path, verifier, coordinator
        self._open_validate()

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        db.execute("PRAGMA foreign_keys=ON")
        if db.execute("PRAGMA foreign_keys").fetchone() != (1,): db.close(); raise ContractError("foreign_keys_unavailable")
        return db

    def _open_validate(self):
        existed = os.path.exists(self.path) and os.path.getsize(self.path) > 0
        db = None
        try:
            db = self._connect()
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if not existed:
                db.execute("BEGIN IMMEDIATE")
                try:
                    for stmt in DDL.split(";"):
                        if stmt.strip(): db.execute(stmt)
                    instance = uuid.uuid4().hex
                    db.execute("INSERT INTO meta VALUES(1,1,?,0)", (instance,))
                    db.execute("PRAGMA user_version=1")
                    db.execute("COMMIT")
                except Exception: db.execute("ROLLBACK"); raise
            elif version != 1: raise ContractError("schema_version")
            self._validate_schema(db)
        except ContractError: raise
        except Exception: raise ContractError("database_invalid") from None
        finally:
            if db is not None: db.close()

    def _validate_schema(self, db):
        if db.execute("PRAGMA user_version").fetchone()[0] != 1: raise ContractError("schema_version")
        objects = db.execute("SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchall()
        tables = {n for t,n in objects if t == "table"}; indexes = {n for t,n in objects if t == "index"}
        if tables != EXPECTED_TABLES or indexes != EXPECTED_INDEXES: raise ContractError("schema_objects")
        # Compare normalized actual DDL against the frozen statements (object set plus exact SQL).
        actual = {n: re.sub(r"\s+", "", sql or "").lower() for _, n, sql in db.execute("SELECT type,name,sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")}
        for stmt in DDL.split(";"):
            stmt=stmt.strip()
            if not stmt: continue
            m=re.search(r"(?:TABLE|INDEX)\s+(?:IF NOT EXISTS\s+)?([A-Za-z0-9_]+)",stmt,re.I)
            if not m or actual.get(m.group(1)) != re.sub(r"\s+", "", stmt).lower(): raise ContractError("schema_definition")
        cols=db.execute("PRAGMA table_info(nonce_consumptions)").fetchall()
        if [r[1] for r in cols] != ["nonce","issuer_id","key_version","restore_epoch","consumed_at"] or db.execute("PRAGMA foreign_key_list(nonce_consumptions)").fetchall(): raise ContractError("nonce_schema")
        if db.execute("PRAGMA integrity_check").fetchone() != ("ok",): raise ContractError("database_corrupt")
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None: raise ContractError("database_corrupt")
        if len(db.execute("SELECT singleton,schema_version,db_instance_id,restore_epoch FROM meta").fetchall())!=1: raise ContractError("database_corrupt")
        if db.execute("SELECT singleton,schema_version,db_instance_id,restore_epoch FROM meta WHERE singleton=1 AND schema_version=1").fetchone() is None: raise ContractError("database_corrupt")

    @contextmanager
    def _guarded(self, cap, signature):
        cm=self.coordinator.operation_guard(timeout=OPERATION_GUARD_TIMEOUT_SECONDS)
        with cm as guard:
            snap=guard.snapshot
            if snap.get("mode") != "ACTIVE": raise ContractError("registry_unavailable")
            try: verified=self.verifier.verify(cap, signature, snap)
            except Exception: raise ContractError("verification_failed") from None
            if not verified or any(cap[k] != snap.get(sk) for k,sk in (("db_instance_id","db_instance_id"),("restore_epoch","restore_epoch"),("issuer_id","issuer_id"),("key_version","key_version"))): raise ContractError("verification_failed")
            if cap["capability_expires_at"] <= _now(): raise ContractError("verification_failed")
            yield guard,snap

    @contextmanager
    def _read_guard(self):
        try:
            with self.coordinator.operation_guard(timeout=OPERATION_GUARD_TIMEOUT_SECONDS) as guard:
                if guard.snapshot.get("mode") != "ACTIVE": raise ContractError("registry_unavailable")
                yield guard
        except ContractError: raise
        except Exception: raise ContractError("operation_failed") from None

    def execute(self, capability: Mapping[str, Any], signature: bytes):
        cap=_freeze_capability(capability)
        _canonical_frozen(cap)
        try: self._validate_capability(cap)
        except ContractError: raise
        except Exception: raise ContractError("invalid_request") from None
        command=cap["command_type"]
        try:
            with self._guarded(cap, signature) as (guard,snap):
                db=self._connect()
                try:
                    self._validate_schema(db)
                    meta=db.execute("SELECT db_instance_id,restore_epoch FROM meta WHERE singleton=1").fetchone()
                    if meta != (snap["db_instance_id"], snap["restore_epoch"]): raise ContractError("registry_mismatch")
                    db.execute("BEGIN IMMEDIATE")
                    try:
                        prior=db.execute("SELECT command_type,outcome,result_id,result_status,result_revision,sentinel FROM request_receipts WHERE request_id=?",(cap["request_id"],)).fetchone()
                        if prior:
                            guard.assert_valid(snap["fence_token"])
                            db.execute("ROLLBACK")
                            return {"outcome":prior[1],"result_id":prior[2],"result_status":prior[3],"result_revision":prior[4],"replayed":True}
                        if db.execute("SELECT 1 FROM nonce_consumptions WHERE nonce=?",(cap["nonce"],)).fetchone():
                            outcome,result="nonce_used",None
                        else:
                            db.execute("SAVEPOINT command_change")
                            outcome,result=self._apply(db,cap)
                            if outcome != "nonce_used":
                                try: db.execute("INSERT INTO nonce_consumptions VALUES(?,?,?,?,?)",(cap["nonce"],cap["issuer_id"],cap["key_version"],cap["restore_epoch"],_now()))
                                except sqlite3.IntegrityError:
                                    db.execute("ROLLBACK TO command_change")
                                    outcome,result="nonce_used",None
                            db.execute("RELEASE command_change")
                        rid,st,rev=(result if result else (None,None,None))
                        initial_sentinel="deleted" if command=="delete_lineage" and outcome=="deleted" else "processed"
                        db.execute("INSERT INTO request_receipts VALUES(?,?,?,?,?,?,?,?)",(cap["request_id"],command,outcome,rid,st,rev,_now(),initial_sentinel))
                        if command=="delete_lineage" and outcome=="deleted": self._delete_lineage(db,cap["lineage_id"],cap["request_id"],cap["restore_epoch"])
                        guard.assert_valid(snap["fence_token"])
                        db.execute("COMMIT")
                        return {"outcome":outcome,"result_id":rid,"result_status":st,"result_revision":rev,"replayed":False}
                    except Exception:
                        if db.in_transaction: db.execute("ROLLBACK")
                        raise
                finally: db.close()
        except ContractError: raise
        except Exception: raise ContractError("operation_failed") from None

    def _validate_capability(self,c):
        cmd=c["command_type"]
        if type(c["capability_version"]) is not int or c["capability_version"]!=1 or c["command_type"] not in COMMANDS or not all(_id(c[k]) for k in ("request_id","nonce","issuer_id","key_version","db_instance_id")): raise ContractError("invalid_request")
        if type(c["restore_epoch"]) is not int or c["restore_epoch"]<0 or not _valid_ts(c["issued_at"],False) or not _valid_ts(c["capability_expires_at"],False) or c["capability_expires_at"] < c["issued_at"]: raise ContractError("invalid_request")
        for k in ("valid_from","valid_until","expires_at"):
            if not _valid_ts(c[k]): raise ContractError("invalid_request")
        if c["valid_from"] is not None and c["valid_until"] is not None and c["valid_until"] <= c["valid_from"]: raise ContractError("invalid_request")
        uppers=[v for v in (c["valid_until"],c["expires_at"]) if v is not None]
        if c["valid_from"] is not None and uppers and min(uppers)<=c["valid_from"]: raise ContractError("invalid_request")
        if c["issued_at"] > _now(): raise ContractError("invalid_request")
        if c["scope"] != SCOPE: raise ContractError("invalid_request")
        if cmd=="delete_lineage":
            if c["evidence_refs"] is not None: raise ContractError("invalid_request")
        elif type(c["evidence_refs"]) is not tuple or len(c["evidence_refs"])>16 or any(not _id(x) for x in c["evidence_refs"]) or c["evidence_refs"] != tuple(sorted(set(c["evidence_refs"]))): raise ContractError("invalid_request")
        if cmd in {"create_direct","create_draft"} and any(c[k] is not None for k in ("target_assertion_id","expected_revision","lineage_id","predecessor_assertion_id","expected_predecessor_revision")): raise ContractError("invalid_request")
        if cmd=="confirm":
            if any(c[k] is None for k in ("kind","value","evidence_refs","target_assertion_id","expected_revision","lineage_id")) or c["predecessor_assertion_id"] is not None or c["expected_predecessor_revision"] is not None: raise ContractError("invalid_request")
        if cmd not in {"create_direct","create_draft"}:
            if not _id(c["target_assertion_id"]) or not _id(c["lineage_id"]) or type(c["expected_revision"]) is not int or c["expected_revision"]<1: raise ContractError("invalid_request")
        if cmd in {"correct","supersede"} and (c["target_assertion_id"] is None or c["expected_revision"] is None or c["lineage_id"] is None or c["predecessor_assertion_id"] != c["target_assertion_id"] or c["expected_predecessor_revision"] != c["expected_revision"]): raise ContractError("invalid_request")
        if cmd=="revoke" and (any(c[k] is None for k in ("target_assertion_id","expected_revision","lineage_id")) or c["predecessor_assertion_id"] is not None or c["expected_predecessor_revision"] is not None): raise ContractError("invalid_request")
        if cmd=="delete_lineage" and (any(c[k] is not None for k in ("kind","value","evidence_refs","valid_from","valid_until","expires_at","predecessor_assertion_id","expected_predecessor_revision")) or any(c[k] is None for k in ("target_assertion_id","expected_revision","lineage_id"))): raise ContractError("invalid_request")
        if cmd not in {"delete_lineage"}:
            if c["kind"] not in KINDS or type(c["value"]) is not MappingProxyType: raise ContractError("invalid_request")
            keys=KINDS[c["kind"]]; expected={"boundary_code","setting"} if c["kind"]=="interaction_boundary" else ({"preference_code","setting"} if c["kind"]=="communication_preference" else {"commitment_code","owner"})
            if set(c["value"])!=expected: raise ContractError("invalid_request")
            code=c["value"].get("boundary_code",c["value"].get("preference_code",c["value"].get("commitment_code")))
            if code not in keys[0]: raise ContractError("invalid_request")
            if c["kind"] in {"interaction_boundary","communication_preference"} and c["value"].get("setting") not in keys[1]: raise ContractError("invalid_request")
            if c["kind"]=="user_agent_commitment" and c["value"].get("owner") not in keys[2]: raise ContractError("invalid_request")

    def _apply(self,db,c):
        cmd=c["command_type"]; now=_now()
        if cmd in {"create_direct","create_draft"}:
            if self._is_due(c["valid_until"],c["expires_at"],now): return "expired",None
            lid=uuid.uuid4().hex
            if db.execute("SELECT 1 FROM lineages WHERE lineage_id=? UNION SELECT 1 FROM lineage_tombstones WHERE lineage_id=?",(lid,lid)).fetchone(): return "assertion_conflict",None
            v=c["value"]
            code=v.get("boundary_code",v.get("preference_code",v.get("commitment_code")))
            if cmd=="create_direct" and self._has_interval_conflict(db,c["kind"],code,c["valid_from"],c["valid_until"],c["expires_at"],now): return "assertion_conflict",None
            aid=uuid.uuid4().hex
            if db.execute("SELECT 1 FROM assertion_revisions WHERE assertion_id=?",(aid,)).fetchone(): return "assertion_conflict",None
            db.execute("INSERT INTO lineages VALUES(?,?)",(lid,now))
            status="active" if cmd=="create_direct" else "pending_confirmation"; auth="user_authored"; source="direct_user_entry"
            self._insert_revision(db,c,lid,aid,1,None,status,auth,source,now,now if status=="active" else None)
            return ("accepted" if status=="active" else "pending_confirmation"),(aid,status,1)
        row=db.execute("SELECT * FROM assertion_revisions WHERE assertion_id=? AND lineage_id=?",(c["target_assertion_id"],c["lineage_id"])).fetchone()
        if row is None: return "assertion_not_found",None
        if row[2] != c["expected_revision"]: return "stale_revision",None
        if cmd=="confirm":
            refs=tuple(x[0] for x in db.execute("SELECT evidence_ref FROM assertion_evidence WHERE assertion_id=? ORDER BY evidence_ref",(row[0],)))
            current=(row[5], self._value_mapping(row), list(refs),row[14],row[15],row[16],row[0],row[2],row[1])
            asked=(c["kind"],c["value"],list(c["evidence_refs"]),c["valid_from"],c["valid_until"],c["expires_at"],c["target_assertion_id"],c["expected_revision"],c["lineage_id"])
            if row[11]!="pending_confirmation" or tuple(current)!=tuple(asked): return "assertion_conflict",None
            if self._is_due(row[15],row[16],now):
                db.execute("UPDATE assertion_revisions SET status='expired' WHERE assertion_id=?",(row[0],))
                return "expired",None
            if self._has_interval_conflict(db,row[5],row[6],row[14],row[15],row[16],now,exclude_lineage=row[1]): return "assertion_conflict",None
            db.execute("UPDATE assertion_revisions SET status='active',confirmed_at=?,authority='user_confirmed',source_class='explicit_confirmation' WHERE assertion_id=?",(now,row[0]))
            return "confirmed",(row[0],"active",row[2])
        if cmd=="revoke":
            if row[11]!="active": return "invalid_transition",None
            refs=tuple(x[0] for x in db.execute("SELECT evidence_ref FROM assertion_evidence WHERE assertion_id=? ORDER BY evidence_ref",(row[0],)))
            if (c["kind"],c["value"],list(c["evidence_refs"]),c["valid_from"],c["valid_until"],c["expires_at"]) != (row[5],self._value_mapping(row),list(refs),row[14],row[15],row[16]): return "assertion_conflict",None
            if self._is_due(row[15],row[16],now):
                db.execute("UPDATE assertion_revisions SET status='expired' WHERE assertion_id=?",(row[0],))
                return "expired",None
            db.execute("UPDATE assertion_revisions SET status='revoked',revoked_at=? WHERE assertion_id=?",(now,row[0])); return "revoked",(row[0],"revoked",row[2])
        if cmd in {"correct","supersede"}:
            if row[11]!="active": return "invalid_transition",None
            if self._is_due(row[15],row[16],now):
                db.execute("UPDATE assertion_revisions SET status='expired' WHERE assertion_id=?",(row[0],))
                return "expired",None
            if self._is_due(c["valid_until"],c["expires_at"],now): return "expired",None
            v=c["value"]; code=v.get("boundary_code",v.get("preference_code",v.get("commitment_code")))
            if self._has_interval_conflict(db,c["kind"],code,c["valid_from"],c["valid_until"],c["expires_at"],now,exclude_lineage=row[1]): return "assertion_conflict",None
            nxt=row[2]+1; aid=uuid.uuid4().hex
            db.execute("UPDATE assertion_revisions SET status=? WHERE assertion_id=?",("corrected" if cmd=="correct" else "superseded",row[0]))
            self._insert_revision(db,c,row[1],aid,nxt,row[0],"active","user_confirmed","explicit_confirmation",now,now)
            return ("corrected" if cmd=="correct" else "superseded"),(aid,"active",nxt)
        if cmd=="delete_lineage":
            latest=db.execute("SELECT MAX(revision) FROM assertion_revisions WHERE lineage_id=?",(row[1],)).fetchone()[0]
            if row[11] not in STATUSES or latest!=row[2]: return "invalid_transition",None
            return "deleted",None
        return "invalid_transition",None

    @staticmethod
    def _is_due(valid_until,expires_at,now):
        return any(bound is not None and now>=bound for bound in (valid_until,expires_at))

    @staticmethod
    def _window_open(valid_from,valid_until,expires_at,now):
        return (valid_from is None or now>=valid_from) and all(bound is None or now<bound for bound in (valid_until,expires_at))

    def _has_interval_conflict(self,db,kind,code,valid_from,valid_until,expires_at,now,exclude_lineage=None):
        new_upper=min((x for x in (valid_until,expires_at) if x is not None),default=None)
        rows=db.execute("SELECT lineage_id,valid_from,valid_until,expires_at FROM assertion_revisions WHERE status='active' AND kind=? AND code=?",(kind,code)).fetchall()
        for lineage,other_from,other_until,other_expiry in rows:
            if lineage==exclude_lineage: continue
            other_upper=min((x for x in (other_until,other_expiry) if x is not None),default=None)
            starts_before_other_end=other_upper is None or valid_from is None or valid_from<other_upper
            other_starts_before_end=new_upper is None or other_from is None or other_from<new_upper
            if starts_before_other_end and other_starts_before_end: return True
        return False

    @staticmethod
    def _value_mapping(r):
        if r[5]=="interaction_boundary": return {"boundary_code":r[6],"setting":r[7]}
        if r[5]=="communication_preference": return {"preference_code":r[6],"setting":r[7]}
        return {"commitment_code":r[6],"owner":r[8]}

    def _insert_revision(self,db,c,lid,aid,rev,pred,status,authority,source,created,confirmed):
        v=c["value"]; kind=c["kind"]
        code=v.get("boundary_code",v.get("preference_code",v.get("commitment_code"))); setting=v.get("setting"); owner=v.get("owner")
        db.execute("INSERT INTO assertion_revisions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(aid,lid,rev,pred,SCOPE,kind,code,setting,owner,authority,source,status,created,confirmed,c["valid_from"],c["valid_until"],c["expires_at"],None,"sensitive_user_assertion",RETENTION))
        for e in c["evidence_refs"]: db.execute("INSERT INTO assertion_evidence VALUES(?,?)",(aid,e))

    def _delete_lineage(self,db,lid,request_id,epoch):
        rows=db.execute("SELECT assertion_id,revision FROM assertion_revisions WHERE lineage_id=?",(lid,)).fetchall()
        ids=[r[0] for r in rows]; terminal=max((r[1] for r in rows),default=1)
        for aid in ids:
            db.execute("UPDATE request_receipts SET sentinel='deleted',outcome='deleted',result_id=NULL,result_status=NULL,result_revision=NULL WHERE result_id=?",(aid,))
        db.execute("DELETE FROM assertion_evidence WHERE assertion_id IN (SELECT assertion_id FROM assertion_revisions WHERE lineage_id=?)",(lid,))
        db.execute("DELETE FROM assertion_revisions WHERE lineage_id=?",(lid,)); db.execute("DELETE FROM lineages WHERE lineage_id=?",(lid,))
        db.execute("UPDATE request_receipts SET sentinel='deleted',outcome='deleted',result_id=NULL,result_status=NULL,result_revision=NULL WHERE request_id=?",(request_id,))
        db.execute("INSERT INTO lineage_tombstones VALUES(?,?,?,'deleted',?)",(lid,terminal,_now(),epoch))

    def get_current(self,lineage_id: str):
        if not _id(lineage_id): raise ContractError("invalid_request")
        with self._read_guard() as guard:
            snap=guard.snapshot
            db=self._connect()
            try:
                self._validate_schema(db)
                if db.execute("SELECT db_instance_id,restore_epoch FROM meta WHERE singleton=1").fetchone() != (snap["db_instance_id"],snap["restore_epoch"]): raise ContractError("registry_mismatch")
                guard.assert_valid(snap["fence_token"])
                if db.execute("SELECT 1 FROM lineage_tombstones WHERE lineage_id=?",(lineage_id,)).fetchone(): return {"outcome":"deleted"}
                r=db.execute("SELECT assertion_id,lineage_id,revision,status,kind,code,setting,owner,valid_from,valid_until,expires_at FROM assertion_revisions WHERE lineage_id=? AND status='active'",(lineage_id,)).fetchone()
                if r is not None and not self._window_open(r[8],r[9],r[10],_now()): return None
                return None if r is None else {"assertion_id":r[0],"lineage_id":r[1],"revision":r[2],"status":r[3],"kind":r[4],"value":r[5:8],"valid_from":r[8],"valid_until":r[9],"expires_at":r[10]}
            finally: db.close()

    def read_assertion(self, assertion_id: str):
        """Separate guarded read; returns a live revision body or no result."""
        if not _id(assertion_id): raise ContractError("invalid_request")
        with self._read_guard() as guard:
            snap=guard.snapshot
            db=self._connect()
            try:
                self._validate_schema(db)
                if db.execute("SELECT db_instance_id,restore_epoch FROM meta WHERE singleton=1").fetchone() != (snap["db_instance_id"],snap["restore_epoch"]): raise ContractError("registry_mismatch")
                guard.assert_valid(snap["fence_token"])
                r=db.execute("SELECT assertion_id,lineage_id,revision,scope,kind,code,setting,owner,authority,source_class,status,created_at,confirmed_at,valid_from,valid_until,expires_at,revoked_at FROM assertion_revisions WHERE assertion_id=? AND status='active'",(assertion_id,)).fetchone()
                if r is None: return None
                if not self._window_open(r[13],r[14],r[15],_now()): return None
                evidence=[x[0] for x in db.execute("SELECT evidence_ref FROM assertion_evidence WHERE assertion_id=? ORDER BY evidence_ref",(assertion_id,))]
                return {"assertion_id":r[0],"lineage_id":r[1],"revision":r[2],"scope":r[3],"kind":r[4],"code":r[5],"setting":r[6],"owner":r[7],"authority":r[8],"source_class":r[9],"status":r[10],"created_at":r[11],"confirmed_at":r[12],"valid_from":r[13],"valid_until":r[14],"expires_at":r[15],"revoked_at":r[16],"evidence_refs":evidence}
            finally: db.close()

    @contextmanager
    def restore(self, timeout: float = OPERATION_GUARD_TIMEOUT_SECONDS):
        try: valid_timeout=type(timeout) in (int,float) and math.isfinite(timeout) and timeout>=0
        except Exception: valid_timeout=False
        if not valid_timeout: raise ContractError("invalid_restore_timeout")
        try:
            with self.coordinator.restore_guard(timeout=timeout) as guard:
                yield guard
        except ContractError: raise
        except Exception: raise ContractError("operation_failed") from None

    def reconcile_restore(self, guard: Guard, new_db_instance_id: str, new_epoch: int):
        try:
            snap=guard.snapshot
            if (not _id(new_db_instance_id) or type(new_epoch) is not int or
                new_epoch<=snap["previous_restore_epoch"] or new_epoch!=snap["restore_epoch"] or
                new_db_instance_id==snap["previous_db_instance_id"]): raise ContractError("invalid_restore")
            db=self._connect()
        except ContractError: raise
        except Exception: raise ContractError("restore_failed") from None
        try:
            self._validate_schema(db)
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE meta SET db_instance_id=?,restore_epoch=? WHERE singleton=1",(new_db_instance_id,new_epoch))
            guard.assert_valid(snap["fence_token"])
            db.execute("COMMIT")
            self.coordinator.complete_restore(guard,new_db_instance_id,new_epoch)
        except ContractError:
            if db.in_transaction:
                try: db.execute("ROLLBACK")
                except Exception: pass
            raise
        except Exception:
            if db.in_transaction:
                try: db.execute("ROLLBACK")
                except Exception: pass
            raise ContractError("restore_failed") from None
        finally:
            try: db.close()
            except Exception: pass
