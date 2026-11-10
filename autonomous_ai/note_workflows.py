"""Fixed note-summary state and private drafts; no model, tool or approval authority."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from .document_conversion import (MARKITDOWN_VERSION, DocumentConversionError,
                                  MarkItDownConverter, validate_document_filename)
from .notes import MAX_CONTENT_BYTES, MAX_CONTENT_CHARS, NoteError, NotesRepository, validate_note_filename
from .note_workflow_sources import PrivateWorkflowFiles, validate_uploaded_text
from .store import IdempotencyConflict, StateSnapshotConflict, StateVersionConflict

WORKFLOW_ERROR_CODES = frozenset({
    "workflow_invalid_request", "workflow_not_found", "workflow_state_conflict",
    "workflow_request_conflict", "workflow_invalid_transition", "workflow_confirmation_required",
    "workflow_paused", "workflow_source_missing", "workflow_source_changed", "workflow_source_unverified",
    "workflow_candidate_missing", "workflow_candidate_changed", "workflow_output_invalid",
    "workflow_output_too_large", "workflow_draft_uncertain", "workflow_draft_pending",
    "workflow_model_unavailable", "workflow_budget_exhausted", "workflow_generation_interrupted",
    "workflow_filename_conflict", "workflow_approval_lost", "workflow_save_uncertain",
    "workflow_binding_mismatch", "workflow_invalid_record",
    "workflow_source_invalid", "workflow_source_stage_uncertain",
    "workflow_context_exceeded", "workflow_context_preflight_unavailable",
    "workflow_converter_unavailable", "workflow_conversion_failed",
    "workflow_conversion_timeout",
})
_STATES = {"source_selected", "source_authorized", "candidate_ready", "awaiting_save_approval",
           "saved_verified", "needs_attention", "cancelled"}
_TERMINAL = {"saved_verified", "cancelled"}
_FIELDS = {"schema_version", "workflow_type", "workflow_id", "goal_id", "state", "paused",
    "source_note_id", "source_filename", "source_sha256", "source_chars", "source_utf8_bytes",
    "local_model", "source_authorized_at", "candidate_revision", "candidate_filename",
    "candidate_sha256", "candidate_chars", "candidate_utf8_bytes", "draft_status",
    "generation_status", "generation_claim_id", "generation_owner_id", "generation_parent_run_id",
    "generation_scheduler_run_id", "generation_attempts", "save_requested", "save_request_id",
    "save_execution_status", "action_id", "saved_note_id",
    "error_code", "created_at", "updated_at", "candidate_verified_at", "saved_verified_at"}
_UPLOAD_FIELDS = {"source_kind", "source_id", "source_revision", "source_stage_status", "source_bom"}
_DOCUMENT_FIELDS = {"source_original_sha256", "source_original_bytes", "source_format",
                    "source_converter", "source_converter_version"}


class WorkflowError(ValueError):
    def __init__(self, code: str):
        if code not in WORKFLOW_ERROR_CODES:
            raise ValueError("unknown workflow code")
        self.code = self.error_code = code
        super().__init__(code)


def _uuid(value: Any) -> str:
    try:
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError
    except (ValueError, AttributeError):
        raise WorkflowError("workflow_invalid_request") from None
    return value


def _hash(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise WorkflowError("workflow_invalid_request")
    return value


def _model(value: Any) -> str:
    if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", value)
            or "://" in value):
        raise WorkflowError("workflow_invalid_request")
    return value


def _content(value: Any) -> bytes:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise WorkflowError("workflow_output_invalid")
    try:
        encoded = value.encode("utf-8")
    except UnicodeError:
        raise WorkflowError("workflow_output_invalid") from None
    if len(value) > MAX_CONTENT_CHARS or len(encoded) > MAX_CONTENT_BYTES:
        raise WorkflowError("workflow_output_too_large")
    return encoded


class NoteWorkflowRepository:
    def __init__(self, store: object, notes_root: str | Path, *, clock: Callable[[], datetime] | None = None,
                 document_converter: MarkItDownConverter | None = None):
        self.store = store
        self.notes = NotesRepository(store, notes_root)
        self.drafts = NotesRepository(store, self.notes.root.parent / "note_workflow_drafts")
        self.source_files = PrivateWorkflowFiles(self.notes.root.parent / "note_workflow_sources")
        self.draft_files = PrivateWorkflowFiles(self.notes.root.parent / "note_workflow_drafts")
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.document_converter = document_converter

    def _now(self) -> str:
        value = self.clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise WorkflowError("workflow_invalid_request")
        return value.astimezone(timezone.utc).isoformat()

    @staticmethod
    def _key(workflow_id: str) -> str:
        return f"note-workflow:{_uuid(workflow_id)}"

    def _get(self, workflow_id: str) -> tuple[dict[str, Any], int]:
        found = self.store.get_state(self._key(workflow_id))
        if not found:
            raise WorkflowError("workflow_not_found")
        raw_value, version = found
        try:
            if not isinstance(raw_value, dict):
                raise ValueError
            legacy = set(raw_value) == _FIELDS
            record_fields = set(raw_value)
            if (not legacy and record_fields not in (
                    _FIELDS | _UPLOAD_FIELDS,
                    _FIELDS | _UPLOAD_FIELDS | _DOCUMENT_FIELDS)):
                raise ValueError
            value = ({**raw_value, "source_kind": "note", "source_id": raw_value["source_note_id"],
                "source_revision": 1, "source_stage_status": "staged", "source_bom": False}
                if legacy else dict(raw_value))
            if (record_fields not in (_FIELDS, _FIELDS | _UPLOAD_FIELDS,
                                      _FIELDS | _UPLOAD_FIELDS | _DOCUMENT_FIELDS)
                    or type(value["schema_version"]) is not int or value["schema_version"] != 1
                    or value["workflow_type"] != "note_summary" or value["workflow_id"] != workflow_id
                    or value["goal_id"] != f"note-workflow:{workflow_id}" or value["state"] not in _STATES
                    or type(value["paused"]) is not bool or type(value["save_requested"]) is not bool
                    or value["draft_status"] not in {"none", "prepared", "verified", "uncertain"}
                    or value["generation_status"] not in {"idle", "claimed", "finished", "interrupted"}
                    or value["save_execution_status"] not in {"idle", "executing", "uncertain", "verified"}
                    or value["error_code"] is not None and value["error_code"] not in WORKFLOW_ERROR_CODES):
                raise ValueError
            if value["source_kind"] == "note":
                if value["source_note_id"] != value["source_id"] or value["source_revision"] != 1:
                    raise ValueError
                _uuid(value["source_note_id"])
                if value["source_stage_status"] != "staged" or value["source_bom"] is not False:
                    raise ValueError
            elif (value["source_kind"] not in {"uploaded_file", "converted_document"}
                    or value["source_note_id"] is not None
                    or type(value["source_revision"]) is not int or value["source_revision"] < 1
                    or value["source_stage_status"] not in {"staging", "staged", "uncertain"}
                    or type(value["source_bom"]) is not bool):
                raise ValueError
            if value["source_kind"] in {"uploaded_file", "converted_document"}:
                _uuid(value["source_id"])
                if value["source_stage_status"] != "staged" and (
                        value["state"] != "source_selected" or value["source_authorized_at"] is not None
                        or value["error_code"] != "workflow_source_stage_uncertain"):
                    raise ValueError
            _hash(value["source_sha256"])
            if value["source_kind"] == "converted_document":
                validate_document_filename(value["source_filename"])
                _hash(value["source_original_sha256"])
                if (type(value["source_original_bytes"]) is not int
                        or not 1 <= value["source_original_bytes"] <= 16 * 1024 * 1024
                        or value["source_format"] != Path(value["source_filename"]).suffix.lower().removeprefix(".")
                        or value["source_converter"] != "markitdown"
                        or value["source_converter_version"] != MARKITDOWN_VERSION
                        or value["source_bom"] is not False):
                    raise ValueError
            else:
                validate_note_filename(value["source_filename"])
                if record_fields == _FIELDS | _UPLOAD_FIELDS | _DOCUMENT_FIELDS and any(
                        value[field] is not None for field in _DOCUMENT_FIELDS):
                    raise ValueError
            for field, maximum in (("source_chars", MAX_CONTENT_CHARS), ("source_utf8_bytes", MAX_CONTENT_BYTES),
                ("candidate_chars", MAX_CONTENT_CHARS), ("candidate_utf8_bytes", MAX_CONTENT_BYTES),
                ("candidate_revision", 20), ("generation_attempts", 2)):
                if type(value[field]) is not int or not 0 <= value[field] <= maximum:
                    raise ValueError
            if value["candidate_filename"] is not None:
                validate_note_filename(value["candidate_filename"])
                _hash(value["candidate_sha256"])
            if value["local_model"] is not None:
                _model(value["local_model"])
            for field in ("generation_claim_id", "generation_owner_id", "generation_parent_run_id",
                          "generation_scheduler_run_id", "save_request_id", "action_id", "saved_note_id"):
                if value[field] is not None:
                    _uuid(value[field])
            for field in ("created_at", "updated_at", "source_authorized_at", "candidate_verified_at", "saved_verified_at"):
                if value[field] is not None:
                    parsed = datetime.fromisoformat(value[field])
                    if parsed.tzinfo is None or parsed.astimezone(timezone.utc).isoformat() != value[field]:
                        raise ValueError
        except (ValueError, KeyError, TypeError):
            raise WorkflowError("workflow_invalid_record") from None
        value["_persisted_snapshot"] = (raw_value, version)
        return value, version

    def get(self, workflow_id: str) -> dict[str, Any]:
        value, version = self._get(workflow_id)
        value.pop("_persisted_snapshot", None)
        return {**value, "version": version}

    def list_workflows(self, limit: int = 50) -> list[dict[str, Any]]:
        if type(limit) is not int or not 1 <= limit <= 50:
            raise WorkflowError("workflow_invalid_request")
        result = []
        for key, _, _ in self.store.list_states(prefix="note-workflow:"):
            try:
                result.append(self.get(key.removeprefix("note-workflow:")))
            except WorkflowError:
                continue
        return sorted(result, key=lambda item: (item["created_at"], item["workflow_id"]), reverse=True)[:limit]

    @staticmethod
    def _binding(operation: str, payload: dict[str, Any]) -> dict[str, str]:
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return {"operation": operation, "payload_sha256": hashlib.sha256(encoded.encode()).hexdigest()}

    def _replay(self, request_id: str, binding: dict[str, str]) -> dict[str, Any] | None:
        _uuid(request_id)
        try:
            found = self.store.get_idempotent_event_receipt(event_id=f"note-workflow-control:{request_id}",
                idempotency_payload=binding, correlation_id=request_id,
                receipt_state_key=f"note-workflow-control:receipt:{request_id}")
            return found[1] if found else None
        except IdempotencyConflict:
            raise WorkflowError("workflow_request_conflict") from None

    def _checked(self, workflow_id: str, expected_version: int, *, active: bool = True):
        value, version = self._get(workflow_id)
        if type(expected_version) is not int or expected_version != version:
            raise WorkflowError("workflow_state_conflict")
        if value["state"] in _TERMINAL:
            raise WorkflowError("workflow_invalid_transition")
        if active and value["paused"]:
            raise WorkflowError("workflow_paused")
        return value, version

    def _goal_update(self, value: dict[str, Any], *, create: bool = False):
        key = f"goal:{value['goal_id']}"
        found = self.store.get_state(key)
        if value["source_authorized_at"] is None:
            return {}, {}
        if create:
            from .goals import GoalManager
            goal_id, goal = GoalManager.build_note_workflow_state(value["workflow_id"])
            if found or goal_id != value["goal_id"]:
                raise WorkflowError("workflow_state_conflict")
            expected = (None, 0)
        else:
            if not found or found[0].get("kind") != "note_workflow":
                raise WorkflowError("workflow_state_conflict")
            goal = dict(found[0])
            expected = found
        state = value["state"]
        status = ("completed" if state == "saved_verified" else "cancelled" if state == "cancelled"
            else "paused" if value["paused"] or state == "needs_attention"
            else "awaiting_confirmation" if state == "candidate_ready"
            or state == "awaiting_save_approval" and value["action_id"] is not None
            else "in_progress" if state == "awaiting_save_approval" or value["generation_status"] == "claimed"
            else "pending")
        if found and goal.get("status") in {"completed", "cancelled"} and goal["status"] != status:
            raise WorkflowError("workflow_invalid_transition")
        return {key: expected}, ({key: {**goal, "status": status}}
                                 if create or goal.get("status") != status else {})

    def _commit(self, operation: str, request_id: str, binding: dict[str, str], previous,
                updated: dict[str, Any], *, create_goal: bool = False, extra_expected=None, extra_updates=None,
                fresh_lease=None, fresh_leases=()):
        value, version = previous
        expected_value, expected_version = ((None, version) if value is None else
            value.get("_persisted_snapshot", (value, version)))
        updated = {key: item for key, item in updated.items() if key != "_persisted_snapshot"}
        if expected_value is not None and expected_value.keys() == _FIELDS:
            updated = {key: item for key, item in updated.items() if key in _FIELDS}
        updated = {**updated, "updated_at": self._now()}
        key, receipt_key = self._key(updated["workflow_id"]), f"note-workflow-control:receipt:{request_id}"
        result = {"operation": operation, "request_id": request_id, "workflow": {**updated, "version": version + 1}}
        expected, updates = self._goal_update(updated, create=create_goal)
        try:
            _, _, result = self.store.update_states_with_idempotent_event(
                event_id=f"note-workflow-control:{request_id}", event_type=f"note_workflow.{operation}",
                event_payload={"workflow_id": updated["workflow_id"], "state": updated["state"],
                               "error_code": updated["error_code"]},
                idempotency_payload=binding, correlation_id=request_id,
                expected_states={**expected, **(extra_expected or {}), key: (expected_value, expected_version), receipt_key: (None, 0)},
                state_updates={**updates, **(extra_updates or {}), key: updated, receipt_key: result},
                receipt_state_key=receipt_key, fresh_lease=fresh_lease, fresh_leases=fresh_leases)
            return result
        except IdempotencyConflict:
            raise WorkflowError("workflow_request_conflict") from None
        except (StateSnapshotConflict, StateVersionConflict):
            raise WorkflowError("workflow_state_conflict") from None

    def _source(self, value: dict[str, Any]) -> dict[str, Any]:
        if value.get("source_kind", "note") == "uploaded_file":
            return self._uploaded_source(value)
        if value.get("source_kind") == "converted_document":
            return self._converted_document_source(value)
        try:
            note = self.notes.read_note(value["source_note_id"])
        except NoteError as error:
            code = ("workflow_source_missing" if error.code in {"notes_missing", "notes_unknown", "notes_unavailable"}
                    else "workflow_source_changed" if error.code == "notes_modified" else "workflow_source_unverified")
            raise WorkflowError(code) from None
        if note["content_sha256"] != value["source_sha256"]:
            raise WorkflowError("workflow_source_changed")
        return note

    def _uploaded_source(self, value: dict[str, Any]) -> dict[str, Any]:
        if value.get("source_stage_status") != "staged":
            raise WorkflowError("workflow_source_stage_uncertain")
        try:
            raw = self.source_files.read(f"{value['source_id']}.source")
            filename, content, byte_count, char_count, digest, bom = validate_uploaded_text(
                value["source_filename"], raw)
        except FileNotFoundError:
            raise WorkflowError("workflow_source_missing") from None
        except (OSError, ValueError):
            raise WorkflowError("workflow_source_changed") from None
        if (filename != value["source_filename"] or byte_count != value["source_utf8_bytes"]
                or char_count != value["source_chars"] or digest != value["source_sha256"]
                or bom != value["source_bom"]):
            raise WorkflowError("workflow_source_changed")
        return {"source_id": value["source_id"], "filename": filename, "content": content,
                "content_sha256": digest, "content_utf8_bytes": byte_count, "content_chars": char_count,
                "verified": True}

    def _converted_document_source(self, value: dict[str, Any]) -> dict[str, Any]:
        if value.get("source_stage_status") != "staged":
            raise WorkflowError("workflow_source_stage_uncertain")
        try:
            original = self.source_files.read(
                f"{value['source_id']}.original.{value['source_format']}",
                max_bytes=value["source_original_bytes"])
            markdown_bytes = self.source_files.read(f"{value['source_id']}.source")
            markdown = markdown_bytes.decode("utf-8", errors="strict")
            if _content(markdown) != markdown_bytes or markdown.startswith("\ufeff"):
                raise ValueError
        except FileNotFoundError:
            raise WorkflowError("workflow_source_missing") from None
        except (OSError, UnicodeError, ValueError, WorkflowError):
            raise WorkflowError("workflow_source_changed") from None
        if (len(original) != value["source_original_bytes"]
                or hashlib.sha256(original).hexdigest() != value["source_original_sha256"]
                or len(markdown) != value["source_chars"]
                or len(markdown_bytes) != value["source_utf8_bytes"]
                or hashlib.sha256(markdown_bytes).hexdigest() != value["source_sha256"]):
            raise WorkflowError("workflow_source_changed")
        return {"source_id": value["source_id"], "filename": value["source_filename"],
                "content": markdown, "content_sha256": value["source_sha256"],
                "content_utf8_bytes": len(markdown_bytes), "content_chars": len(markdown),
                "verified": True}

    def read_staged_source(self, workflow_id: str):
        """Read the selected private snapshot for preview; this does not authorize model use."""
        value, version = self._get(workflow_id)
        if value["state"] in _TERMINAL or value["source_stage_status"] != "staged":
            raise WorkflowError("workflow_source_stage_uncertain")
        source = self._source(value)
        result = {"workflow_id": workflow_id, "version": version, "source_kind": value["source_kind"],
            "source_id": value["source_id"], "source_revision": value["source_revision"],
            "filename": value["source_filename"], "source_sha256": value["source_sha256"],
            "source_utf8_bytes": value["source_utf8_bytes"], "source_chars": value["source_chars"],
            "source_bom": value["source_bom"], "content": source["content"], "verified": True}
        if value["source_kind"] == "converted_document":
            result.update({field: value[field] for field in _DOCUMENT_FIELDS})
        return result

    def stage_uploaded_source_checked(self, workflow_id: str, *, request_id: str,
                                      filename: str, raw: bytes):
        """Stage a selected byte snapshot through durable intent and same-hash reconciliation."""
        _uuid(workflow_id)
        _uuid(request_id)
        try:
            filename, content, byte_count, char_count, digest, bom = validate_uploaded_text(filename, raw)
        except ValueError:
            raise WorkflowError("workflow_source_invalid") from None
        try:
            # Lock existing drafts and both roots before any durable source intent.
            with self.draft_files.guard(create=True):
                pass
            with self.source_files.guard(create=True):
                pass
        except OSError:
            raise WorkflowError("workflow_source_stage_uncertain") from None
        binding = self._binding("stage_uploaded_source", {"workflow_id": workflow_id,
            "filename": filename, "source_sha256": digest, "source_utf8_bytes": byte_count,
            "source_chars": char_count, "source_bom": bom})
        replay = self._replay(request_id, binding)
        if replay is not None:
            current, _ = self._get(workflow_id)
            if current["source_stage_status"] == "staged":
                self._source(current)
                completed = self.store.get_state(
                    f"note-workflow-source-stage-complete:receipt:{request_id}")
                if not completed:
                    raise WorkflowError("workflow_source_stage_uncertain")
                return completed[0]
            return self._reconcile_source_stage(workflow_id, request_id, binding, raw)
        if self.store.get_state(self._key(workflow_id)):
            raise WorkflowError("workflow_state_conflict")

        now = self._now()
        intent = {"schema_version": 1, "workflow_type": "note_summary", "workflow_id": workflow_id,
            "goal_id": f"note-workflow:{workflow_id}", "state": "source_selected", "paused": False,
            "source_note_id": None, "source_filename": filename, "source_sha256": digest,
            "source_chars": char_count, "source_utf8_bytes": byte_count, "local_model": None,
            "source_authorized_at": None, "candidate_revision": 0, "candidate_filename": None,
            "candidate_sha256": None, "candidate_chars": 0, "candidate_utf8_bytes": 0,
            "draft_status": "none", "generation_status": "idle", "generation_claim_id": None,
            "generation_owner_id": None, "generation_parent_run_id": None,
            "generation_scheduler_run_id": None, "generation_attempts": 0, "save_requested": False,
            "save_request_id": None, "save_execution_status": "idle", "action_id": None,
            "saved_note_id": None, "error_code": "workflow_source_stage_uncertain",
            "created_at": now, "updated_at": now, "candidate_verified_at": None, "saved_verified_at": None,
            "source_kind": "uploaded_file", "source_id": str(uuid4()), "source_revision": 1,
            "source_stage_status": "staging", "source_bom": bom}
        intent_key = f"note-workflow-source-stage:{request_id}"
        receipt_key = f"note-workflow-control:receipt:{request_id}"
        receipt = {"operation": "stage_uploaded_source", "request_id": request_id,
            "workflow": {**intent, "version": 1}}
        try:
            self.store.update_states_with_idempotent_event(event_id=f"note-workflow-control:{request_id}",
                event_type="note_workflow.source_stage_intent",
                event_payload={"workflow_id": workflow_id, "source_sha256": digest,
                               "source_stage_status": "staging"},
                idempotency_payload=binding, correlation_id=request_id,
                expected_states={self._key(workflow_id): (None, 0), intent_key: (None, 0),
                                 receipt_key: (None, 0)},
                state_updates={self._key(workflow_id): intent, intent_key: {"workflow_id": workflow_id,
                    "source_sha256": digest, "binding": binding}, receipt_key: receipt},
                receipt_state_key=receipt_key)
        except (StateVersionConflict, StateSnapshotConflict, IdempotencyConflict):
            raise WorkflowError("workflow_state_conflict") from None
        return self._reconcile_source_stage(workflow_id, request_id, binding, raw)

    def stage_converted_document_checked(self, workflow_id: str, *, request_id: str,
                                         filename: str, raw: bytes):
        """Convert and stage one exact private document without custom format parsing."""
        _uuid(workflow_id)
        _uuid(request_id)
        if self.document_converter is None:
            raise WorkflowError("workflow_converter_unavailable")
        try:
            filename = validate_document_filename(filename)
        except DocumentConversionError:
            raise WorkflowError("workflow_source_invalid") from None
        if (not isinstance(raw, bytes) or not raw
                or len(raw) > self.document_converter.max_input_bytes):
            raise WorkflowError("workflow_source_invalid")
        try:
            with self.draft_files.guard(create=True):
                pass
            with self.source_files.guard(create=True):
                pass
        except OSError:
            raise WorkflowError("workflow_source_stage_uncertain") from None
        source_id = str(uuid5(NAMESPACE_URL, f"document-source:{request_id}"))
        original_name = f"{source_id}.original{Path(filename).suffix.lower()}"
        try:
            self.source_files.write_exclusive(original_name, raw)
        except FileExistsError:
            try:
                if self.source_files.read(original_name, max_bytes=len(raw)) != raw:
                    raise WorkflowError("workflow_source_stage_uncertain")
            except OSError:
                raise WorkflowError("workflow_source_stage_uncertain") from None
        except OSError:
            raise WorkflowError("workflow_source_stage_uncertain") from None
        try:
            converted = self.document_converter.convert(self.source_files.root / original_name)
        except DocumentConversionError as exc:
            code = ({"document_conversion_timeout": "workflow_conversion_timeout",
                     "document_converter_unavailable": "workflow_converter_unavailable",
                     "document_output_too_large": "workflow_output_too_large"}.get(
                         exc.code, "workflow_conversion_failed"))
            raise WorkflowError(code) from None
        original_digest = hashlib.sha256(raw).hexdigest()
        if (converted.source_sha256 != original_digest
                or converted.source_bytes != len(raw)
                or converted.format != Path(filename).suffix.lower().removeprefix(".")
                or converted.engine != "markitdown"
                or converted.engine_version != MARKITDOWN_VERSION):
            raise WorkflowError("workflow_conversion_failed")
        markdown_bytes = _content(converted.markdown)
        if (hashlib.sha256(markdown_bytes).hexdigest() != converted.markdown_sha256
                or len(markdown_bytes) != converted.markdown_bytes
                or len(converted.markdown) != converted.markdown_chars):
            raise WorkflowError("workflow_conversion_failed")
        binding_payload = {"workflow_id": workflow_id, "filename": filename,
            "source_sha256": converted.markdown_sha256,
            "source_original_sha256": original_digest,
            "source_original_bytes": len(raw), "source_format": converted.format,
            "source_converter": converted.engine,
            "source_converter_version": converted.engine_version}
        binding = self._binding("stage_converted_document", binding_payload)
        replay = self._replay(request_id, binding)
        if replay is not None:
            current, _version = self._get(workflow_id)
            self._source(current)
            return replay
        if self.store.get_state(self._key(workflow_id)):
            raise WorkflowError("workflow_state_conflict")
        source_name = f"{source_id}.source"
        try:
            self.source_files.write_exclusive(source_name, markdown_bytes)
        except FileExistsError:
            try:
                if self.source_files.read(source_name) != markdown_bytes:
                    raise WorkflowError("workflow_source_stage_uncertain")
            except OSError:
                raise WorkflowError("workflow_source_stage_uncertain") from None
        except OSError:
            raise WorkflowError("workflow_source_stage_uncertain") from None
        now = self._now()
        value = {"schema_version": 1, "workflow_type": "note_summary",
            "workflow_id": workflow_id, "goal_id": f"note-workflow:{workflow_id}",
            "state": "source_selected", "paused": False, "source_note_id": None,
            "source_filename": filename, "source_sha256": converted.markdown_sha256,
            "source_chars": converted.markdown_chars,
            "source_utf8_bytes": converted.markdown_bytes, "local_model": None,
            "source_authorized_at": None, "candidate_revision": 0,
            "candidate_filename": None, "candidate_sha256": None,
            "candidate_chars": 0, "candidate_utf8_bytes": 0,
            "draft_status": "none", "generation_status": "idle",
            "generation_claim_id": None, "generation_owner_id": None,
            "generation_parent_run_id": None, "generation_scheduler_run_id": None,
            "generation_attempts": 0, "save_requested": False,
            "save_request_id": None, "save_execution_status": "idle",
            "action_id": None, "saved_note_id": None, "error_code": None,
            "created_at": now, "updated_at": now, "candidate_verified_at": None,
            "saved_verified_at": None, "source_kind": "converted_document",
            "source_id": source_id, "source_revision": 1,
            "source_stage_status": "staged", "source_bom": False,
            "source_original_sha256": original_digest,
            "source_original_bytes": len(raw), "source_format": converted.format,
            "source_converter": converted.engine,
            "source_converter_version": converted.engine_version}
        self._converted_document_source(value)
        return self._commit("stage_converted_document", request_id, binding,
                            (None, 0), value)

    def _reconcile_source_stage(self, workflow_id: str, request_id: str,
                                binding: dict[str, str], raw: bytes):
        current, version = self._get(workflow_id)
        if current["source_stage_status"] != "staging":
            raise WorkflowError("workflow_source_stage_uncertain")
        target_name = f"{current['source_id']}.source"
        try:
            try:
                self.source_files.write_exclusive(target_name, raw)
            except FileExistsError:
                existing = self.source_files.read(target_name)
                if existing != raw:
                    raise WorkflowError("workflow_source_stage_uncertain")
            self._uploaded_source(current | {"source_stage_status": "staged"})
            staged = {key: item for key, item in current.items() if key != "_persisted_snapshot"}
            staged.update({"source_stage_status": "staged", "error_code": None, "updated_at": self._now()})
            intent_key = f"note-workflow-source-stage:{request_id}"
            attempt = self.store.get_state(intent_key)
            if (not attempt or attempt[0].get("source_sha256") != current["source_sha256"]
                    or attempt[0].get("binding") != binding):
                raise WorkflowError("workflow_source_stage_uncertain")
            receipt_key = f"note-workflow-source-stage-complete:receipt:{request_id}"
            receipt = {"operation": "stage_uploaded_source", "request_id": request_id,
                "workflow": {**staged, "version": version + 1}}
            try:
                self.store.update_states_with_idempotent_event(event_id=f"note-workflow-source-stage-complete:{request_id}",
                    event_type="note_workflow.source_staged",
                    event_payload={"workflow_id": workflow_id, "source_sha256": current["source_sha256"],
                                   "source_stage_status": "staged"},
                    idempotency_payload={"intent": binding}, correlation_id=request_id,
                    expected_states={self._key(workflow_id): current["_persisted_snapshot"],
                        intent_key: attempt, receipt_key: (None, 0)},
                    state_updates={self._key(workflow_id): staged,
                        intent_key: {**attempt[0], "source_stage_status": "staged"}, receipt_key: receipt},
                    receipt_state_key=receipt_key)
            except (StateVersionConflict, StateSnapshotConflict, IdempotencyConflict):
                raise WorkflowError("workflow_state_conflict") from None
            return receipt
        except WorkflowError:
            raise
        except Exception:
            raise WorkflowError("workflow_source_stage_uncertain") from None

    def select_source_checked(self, workflow_id: str, source_note_id: str, *, request_id: str):
        _uuid(workflow_id)
        _uuid(source_note_id)
        binding = self._binding("select_source", {"workflow_id": workflow_id, "source_note_id": source_note_id})
        replay = self._replay(request_id, binding)
        if replay is not None:
            return replay
        if self.store.get_state(self._key(workflow_id)):
            raise WorkflowError("workflow_state_conflict")
        try:
            note = self.notes.read_note(source_note_id)
        except NoteError:
            raise WorkflowError("workflow_source_unverified") from None
        now = self._now()
        value = {"schema_version": 1, "workflow_type": "note_summary", "workflow_id": workflow_id,
            "goal_id": f"note-workflow:{workflow_id}", "state": "source_selected", "paused": False,
            "source_note_id": source_note_id, "source_filename": note["filename"],
            "source_sha256": note["content_sha256"], "source_chars": len(note["content"]),
            "source_utf8_bytes": len(note["content"].encode()), "local_model": None, "source_authorized_at": None,
            "candidate_revision": 0, "candidate_filename": None, "candidate_sha256": None,
            "candidate_chars": 0, "candidate_utf8_bytes": 0, "draft_status": "none",
            "generation_status": "idle", "generation_claim_id": None, "generation_owner_id": None,
            "generation_parent_run_id": None, "generation_scheduler_run_id": None, "generation_attempts": 0,
            "save_requested": False, "save_request_id": None, "save_execution_status": "idle",
            "action_id": None, "saved_note_id": None,
            "error_code": None, "created_at": now, "updated_at": now,
            "candidate_verified_at": None, "saved_verified_at": None}
        return self._commit("select_source", request_id, binding, (None, 0), value)

    def authorize_source_checked(self, workflow_id: str, *, request_id: str, expected_version: int,
                                 source_sha256: str, local_model: str, confirmed: bool,
                                 source_kind: str | None = None, source_id: str | None = None,
                                 source_revision: int | None = None, source_filename: str | None = None,
                                 source_utf8_bytes: int | None = None, source_bom: bool | None = None,
                                 source_original_sha256: str | None = None,
                                 source_original_bytes: int | None = None,
                                 source_format: str | None = None,
                                 source_converter: str | None = None,
                                 source_converter_version: str | None = None):
        if confirmed is not True:
            raise WorkflowError("workflow_confirmation_required")
        _hash(source_sha256)
        _model(local_model)
        payload = dict(workflow_id=workflow_id, expected_version=expected_version,
            source_sha256=source_sha256, local_model=local_model, confirmed=True)
        submitted = (source_kind, source_id, source_revision, source_filename, source_utf8_bytes, source_bom)
        document_submitted = (source_original_sha256, source_original_bytes, source_format,
                              source_converter, source_converter_version)
        if any(item is not None for item in submitted):
            payload.update(source_kind=source_kind, source_id=source_id, source_revision=source_revision,
                source_filename=source_filename, source_utf8_bytes=source_utf8_bytes, source_bom=source_bom)
        if any(item is not None for item in document_submitted):
            payload.update(source_original_sha256=source_original_sha256,
                source_original_bytes=source_original_bytes, source_format=source_format,
                source_converter=source_converter,
                source_converter_version=source_converter_version)
        binding = self._binding("authorize_source", payload)
        replay = self._replay(request_id, binding)
        if replay is not None:
            return replay
        value, version = self._checked(workflow_id, expected_version)
        if value["state"] != "source_selected" or source_sha256 != value["source_sha256"]:
            raise WorkflowError("workflow_binding_mismatch")
        current = (value["source_kind"], value["source_id"], value["source_revision"],
                   value["source_filename"], value["source_utf8_bytes"], value["source_bom"])
        document_current = tuple(value.get(field) for field in (
            "source_original_sha256", "source_original_bytes", "source_format",
            "source_converter", "source_converter_version"))
        if (value["source_kind"] == "uploaded_file" and (submitted != current
                or type(source_revision) is not int or type(source_utf8_bytes) is not int
                or type(source_bom) is not bool)):
            raise WorkflowError("workflow_binding_mismatch")
        if any(item is not None for item in submitted):
            if (not all(item is not None for item in submitted) or submitted != current
                    or type(source_revision) is not int or type(source_utf8_bytes) is not int
                    or type(source_bom) is not bool):
                raise WorkflowError("workflow_binding_mismatch")
        if value["source_kind"] == "converted_document":
            if (submitted != current or document_submitted != document_current
                    or not all(item is not None for item in document_submitted)):
                raise WorkflowError("workflow_binding_mismatch")
        elif any(item is not None for item in document_submitted):
            raise WorkflowError("workflow_binding_mismatch")
        self._source(value)
        return self._commit("authorize_source", request_id, binding, (value, version),
            {**value, "state": "source_authorized", "local_model": local_model, "source_authorized_at": self._now()},
            create_goal=True)

    def read_authorized_source(self, workflow_id: str):
        value, _ = self._get(workflow_id)
        if value["paused"]:
            raise WorkflowError("workflow_paused")
        if value["source_authorized_at"] is None or value["state"] in _TERMINAL:
            raise WorkflowError("workflow_invalid_transition")
        source = self._source(value)
        result = {"workflow_id": workflow_id, "source_kind": value.get("source_kind", "note"),
            "source_id": value.get("source_id", value["source_note_id"]),
            "source_revision": value.get("source_revision", 1),
            "source_sha256": value["source_sha256"], "filename": value["source_filename"],
            "content": source["content"], "verified": True}
        if value.get("source_kind", "note") == "note":
            result["source_note_id"] = value["source_note_id"]
        elif value["source_kind"] == "converted_document":
            result.update({field: value[field] for field in _DOCUMENT_FIELDS})
        return result

    def _generation_gate(self, value):
        keys = ("autonomy:run", "autonomy:control", "autonomy:lease",
                "scheduler:run", "scheduler:control", "scheduler:lease")
        snapshots = {key: self.store.get_state(key) for key in keys}
        try:
            if any(not found or not isinstance(found[0], dict) for found in snapshots.values()):
                raise ValueError
            run, control, lease, scheduler_run, scheduler_control, scheduler_lease = (snapshots[key][0] for key in keys)
            expiry = float(lease.get("expires_at", 0))
            scheduler_expiry = float(scheduler_lease.get("expires_at", 0))
            parent = value["generation_parent_run_id"]
            scheduler_id = scheduler_lease.get("run_id")
            _uuid(scheduler_id)
            now = datetime.fromisoformat(self._now()).timestamp()
            if (run.get("run_id") != parent or lease.get("run_id") != parent
                    or not lease.get("owner") or run.get("owner") != lease.get("owner")
                    or run.get("status") != "running" or control.get("command") != "run"
                    or not math.isfinite(expiry) or expiry <= now
                    or scheduler_run.get("run_id") != scheduler_id
                    or scheduler_run.get("status") not in {"running", "dispatching", "idle", "resting"}
                    or scheduler_control.get("command") != "run"
                    or scheduler_lease.get("owner_id") != value["generation_owner_id"]
                    or scheduler_lease.get("parent_run_id") != parent
                    or value["generation_scheduler_run_id"] is not None
                    and value["generation_scheduler_run_id"] != scheduler_id
                    or not math.isfinite(scheduler_expiry) or scheduler_expiry <= now):
                raise ValueError
        except (ValueError, TypeError, OverflowError):
            raise WorkflowError("workflow_paused") from None
        return snapshots, (("autonomy:lease", parent, "owner", lease["owner"]),
                           ("scheduler:lease", scheduler_id, "owner_id", scheduler_lease["owner_id"]))

    def claim_generation(self, workflow_id: str, *, expected_version: int, parent_run_id: str,
                         owner_id: str, claim_id: str | None = None):
        _uuid(parent_run_id)
        _uuid(owner_id)
        claim_id = claim_id or str(uuid5(NAMESPACE_URL, f"{workflow_id}:{expected_version}:{parent_run_id}:{owner_id}"))
        _uuid(claim_id)
        binding = self._binding("claim_generation", dict(workflow_id=workflow_id, expected_version=expected_version,
                                                       parent_run_id=parent_run_id, owner_id=owner_id, claim_id=claim_id))
        replay = self._replay(claim_id, binding)
        if replay is not None:
            return replay
        value, version = self._checked(workflow_id, expected_version)
        if (value["state"] != "source_authorized" or value["generation_status"] != "idle"
                or value["source_authorized_at"] is None or value["local_model"] is None):
            raise WorkflowError("workflow_invalid_transition")
        if value["generation_attempts"] >= 2:
            raise WorkflowError("workflow_budget_exhausted")
        self._source(value)
        snapshots, leases = self._generation_gate({**value, "generation_parent_run_id": parent_run_id,
                                                  "generation_owner_id": owner_id})
        return self._commit("claim_generation", claim_id, binding, (value, version),
            {**value, "generation_status": "claimed", "generation_claim_id": claim_id,
             "generation_owner_id": owner_id, "generation_parent_run_id": parent_run_id,
             "generation_scheduler_run_id": snapshots["scheduler:lease"][0]["run_id"],
             "generation_attempts": value["generation_attempts"] + 1}, extra_expected=snapshots, fresh_leases=leases)

    @staticmethod
    def _draft_filename(value):
        return f"{value['workflow_id']}-r{value['candidate_revision']}.txt"

    def read_candidate(self, workflow_id: str, *, candidate_revision: int):
        value, _ = self._get(workflow_id)
        if type(candidate_revision) is not int or candidate_revision != value["candidate_revision"]:
            raise WorkflowError("workflow_binding_mismatch")
        if value["draft_status"] != "verified" or candidate_revision < 1:
            raise WorkflowError("workflow_candidate_missing")
        try:
            encoded = self.draft_files.read(self._draft_filename(value))
            content = encoded.decode("utf-8")
        except FileNotFoundError:
            raise WorkflowError("workflow_candidate_missing") from None
        except (NoteError, UnicodeError) as error:
            raise WorkflowError("workflow_candidate_missing" if isinstance(error, NoteError)
                and error.code in {"notes_missing", "notes_unavailable"} else "workflow_candidate_changed") from None
        except OSError:
            raise WorkflowError("workflow_candidate_changed") from None
        if (len(encoded) != value["candidate_utf8_bytes"] or len(content) != value["candidate_chars"]
                or hashlib.sha256(encoded).hexdigest() != value["candidate_sha256"]):
            raise WorkflowError("workflow_candidate_changed")
        return {"workflow_id": workflow_id, "candidate_revision": candidate_revision,
                "filename": value["candidate_filename"], "content": content,
                "content_sha256": value["candidate_sha256"], "verified": True}

    def write_candidate_checked(self, workflow_id: str, filename: str, content: str, *,
                                request_id: str, expected_version: int, generation_claim_id: str | None = None):
        try:
            validate_note_filename(filename)
        except NoteError:
            raise WorkflowError("workflow_invalid_request") from None
        encoded = _content(content)
        digest = hashlib.sha256(encoded).hexdigest()
        binding = self._binding("write_candidate", dict(workflow_id=workflow_id, expected_version=expected_version,
            filename=filename, content_sha256=digest, content_chars=len(content), generation_claim_id=generation_claim_id))
        replay = self._replay(request_id, binding)
        if replay is not None:
            return replay
        attempt_key = f"note-workflow-draft:{request_id}"
        attempted = self.store.get_state(attempt_key)
        if attempted:
            raise WorkflowError("workflow_draft_uncertain" if attempted[0].get("binding") == binding
                                else "workflow_request_conflict")
        value, version = self._checked(workflow_id, expected_version)
        if value["save_execution_status"] in {"executing", "uncertain"} or value["error_code"] == "workflow_save_uncertain":
            raise WorkflowError("workflow_save_uncertain")
        if value["draft_status"] in {"prepared", "uncertain"}:
            raise WorkflowError("workflow_draft_uncertain")
        if generation_claim_id is not None:
            if (value["generation_status"] != "claimed" or value["generation_claim_id"] != generation_claim_id
                    or value["state"] != "source_authorized"):
                raise WorkflowError("workflow_binding_mismatch")
        elif value["candidate_revision"] < 1 or value["draft_status"] == "prepared":
            raise WorkflowError("workflow_invalid_transition")
        if value["candidate_revision"] >= 20:
            raise WorkflowError("workflow_budget_exhausted")
        self._source(value)
        prepared = {**value, "state": "needs_attention", "error_code": "workflow_draft_pending",
            "candidate_revision": value["candidate_revision"] + 1, "candidate_filename": filename,
            "candidate_sha256": digest, "candidate_chars": len(content), "candidate_utf8_bytes": len(encoded),
            "draft_status": "prepared", "candidate_verified_at": None, "action_id": None,
            "save_requested": False, "save_request_id": None, "updated_at": self._now()}
        persisted_value, persisted_version = value["_persisted_snapshot"]
        prepared.pop("_persisted_snapshot", None)
        if set(persisted_value) == _FIELDS:
            prepared = {key: item for key, item in prepared.items() if key in _FIELDS}
        expected, updates = self._goal_update(prepared)
        parent_expected, leases = self._generation_gate(value) if generation_claim_id is not None else ({}, ())
        try:
            self.store.update_states_with_idempotent_event(event_id=f"note-workflow-draft:{request_id}",
                event_type="note_workflow.draft_prepared", event_payload={"workflow_id": workflow_id,
                    "candidate_revision": prepared["candidate_revision"], "content_sha256": digest},
                idempotency_payload=binding, correlation_id=request_id,
                expected_states={**expected, **parent_expected,
                                 self._key(workflow_id): (persisted_value, persisted_version), attempt_key: (None, 0)},
                state_updates={**updates, self._key(workflow_id): prepared,
                               attempt_key: {"workflow_id": workflow_id, "binding": binding, "from_version": version}},
                receipt_state_key=attempt_key, fresh_leases=leases)
        except (StateVersionConflict, StateSnapshotConflict, IdempotencyConflict):
            raise WorkflowError("workflow_state_conflict") from None
        try:
            with self.draft_files.guard(create=True):
                current, _ = self._get(workflow_id)
                if current["paused"] or current["state"] == "cancelled":
                    raise WorkflowError("workflow_paused")
                if generation_claim_id is not None:
                    self._generation_gate(current)
                try:
                    self.draft_files.write_exclusive(self._draft_filename(prepared), encoded)
                except FileExistsError:
                    raise WorkflowError("workflow_draft_uncertain") from None
                if self.draft_files.read(self._draft_filename(prepared)) != encoded:
                    raise WorkflowError("workflow_draft_uncertain")
            current, current_version = self._get(workflow_id)
            if current["candidate_revision"] != prepared["candidate_revision"] or current["draft_status"] != "prepared":
                raise WorkflowError("workflow_state_conflict")
            finished = {**current, "state": "cancelled" if current["state"] == "cancelled" else "candidate_ready",
                "error_code": None, "draft_status": "verified", "candidate_verified_at": self._now(),
                "generation_status": "finished"}
            parent_expected, leases = self._generation_gate(current) if generation_claim_id is not None else ({}, ())
            return self._commit("write_candidate", request_id, binding, (current, current_version), finished,
                                extra_expected=parent_expected, fresh_leases=leases)
        except BaseException as error:
            current, current_version = self._get(workflow_id)
            if current["state"] not in _TERMINAL:
                self._mark_attention(workflow_id, current_version, "workflow_draft_uncertain", draft_status="uncertain")
            if isinstance(error, (KeyboardInterrupt, SystemExit)):
                raise
            raise WorkflowError("workflow_draft_uncertain") from None

    def publish_candidate_checked(self, workflow_id: str, *, claim_id: str, content: str,
                                  local_model: str, filename: str | None = None):
        _uuid(claim_id)
        value, version = self._get(workflow_id)
        if local_model != value["local_model"]:
            raise WorkflowError("workflow_binding_mismatch")
        request_id = str(uuid5(NAMESPACE_URL, f"workflow-candidate:{claim_id}"))
        attempted = self.store.get_state(f"note-workflow-draft:{request_id}")
        if attempted:
            version = attempted[0]["from_version"]
        return self.write_candidate_checked(workflow_id, filename or f"summary-{workflow_id[:8]}.md", content,
            request_id=request_id, expected_version=version, generation_claim_id=claim_id)

    def _mark_attention(self, workflow_id, expected_version, error_code, **changes):
        return self.attention_checked(workflow_id, request_id=str(uuid4()), expected_version=expected_version,
                                      error_code=error_code, _changes=changes)

    def attention_checked(self, workflow_id: str, *, request_id: str, expected_version: int,
                          error_code: str, _changes=None):
        changes = _changes or {}
        if (not isinstance(error_code, str) or error_code not in WORKFLOW_ERROR_CODES
                or set(changes) - {"generation_status", "draft_status"}
                or "generation_status" in changes and changes["generation_status"] != "interrupted"
                or "draft_status" in changes and changes["draft_status"] != "uncertain"):
            raise WorkflowError("workflow_invalid_request")
        binding = self._binding("attention", dict(workflow_id=workflow_id, expected_version=expected_version,
                                                 error_code=error_code, changes=changes))
        replay = self._replay(request_id, binding)
        if replay is not None:
            return replay
        value, version = self._checked(workflow_id, expected_version, active=False)
        return self._commit("attention", request_id, binding, (value, version),
            {**value, **changes, "state": "needs_attention", "error_code": error_code,
             "save_execution_status": "uncertain" if error_code == "workflow_save_uncertain"
                                      else value["save_execution_status"]})

    def recover_interrupted_generation(self, workflow_id: str, *, request_id: str, expected_version: int,
                                       claim_id=None, parent_run_id=None, owner_id=None):
        binding = self._binding("recover_generation", dict(workflow_id=workflow_id, expected_version=expected_version,
            claim_id=claim_id, parent_run_id=parent_run_id, owner_id=owner_id))
        replay = self._replay(request_id, binding)
        if replay is not None:
            return replay
        value, version = self._checked(workflow_id, expected_version, active=False)
        if value["generation_status"] != "claimed" or claim_id is not None and claim_id != value["generation_claim_id"]:
            raise WorkflowError("workflow_binding_mismatch")
        if (parent_run_id == value["generation_parent_run_id"] and owner_id == value["generation_owner_id"]):
            raise WorkflowError("workflow_invalid_transition")
        return self._commit("recover_generation", request_id, binding, (value, version),
            {**value, "state": "needs_attention", "error_code": "workflow_generation_interrupted",
             "generation_status": "interrupted"})

    def _control(self, operation, workflow_id, request_id, expected_version):
        binding = self._binding(operation, dict(workflow_id=workflow_id, expected_version=expected_version))
        replay = self._replay(request_id, binding)
        if replay is not None:
            return replay
        value, version = self._checked(workflow_id, expected_version, active=False)
        if value["save_execution_status"] in {"executing", "uncertain"}:
            raise WorkflowError("workflow_invalid_transition")
        updated = {**value}
        if operation == "cancel":
            updated.update(state="cancelled", paused=False, save_requested=False)
        elif operation == "pause":
            updated["paused"] = True
        else:
            if value["draft_status"] in {"prepared", "uncertain"}:
                raise WorkflowError("workflow_invalid_transition")
            updated["paused"] = False
            if value["state"] == "needs_attention":
                if value["error_code"] in {"workflow_save_uncertain", "workflow_draft_uncertain", "workflow_draft_pending"}:
                    raise WorkflowError("workflow_invalid_transition")
                self._source(value)
                if value["source_authorized_at"] is None:
                    updated.update(state="source_selected", error_code=None)
                elif value["draft_status"] == "verified":
                    self.read_candidate(workflow_id, candidate_revision=value["candidate_revision"])
                    updated.update(state="candidate_ready", error_code=None, action_id=None,
                                   save_requested=False, save_request_id=None)
                elif value["generation_attempts"] < 2:
                    updated.update(state="source_authorized", error_code=None, generation_status="idle")
                else:
                    raise WorkflowError("workflow_budget_exhausted")
        return self._commit(operation, request_id, binding, (value, version), updated)

    def pause_checked(self, workflow_id, *, request_id, expected_version):
        return self._control("pause", workflow_id, request_id, expected_version)

    def continue_checked(self, workflow_id, *, request_id, expected_version):
        return self._control("continue", workflow_id, request_id, expected_version)

    def cancel_checked(self, workflow_id, *, request_id, expected_version):
        return self._control("cancel", workflow_id, request_id, expected_version)

    def prepare_save_checked(self, workflow_id: str, *, request_id: str, expected_version: int,
                             candidate_revision: int, candidate_sha256: str, confirmed: bool):
        if confirmed is not True:
            raise WorkflowError("workflow_confirmation_required")
        binding = self._binding("prepare_save", dict(workflow_id=workflow_id, expected_version=expected_version,
            candidate_revision=candidate_revision, candidate_sha256=candidate_sha256, confirmed=True))
        replay = self._replay(request_id, binding)
        if replay is not None:
            return replay
        value, version = self._checked(workflow_id, expected_version)
        if value["save_execution_status"] != "idle" or value["draft_status"] in {"prepared", "uncertain"}:
            raise WorkflowError("workflow_save_uncertain")
        if value["state"] != "candidate_ready" or candidate_sha256 != value["candidate_sha256"]:
            raise WorkflowError("workflow_binding_mismatch")
        self._source(value)
        self.read_candidate(workflow_id, candidate_revision=candidate_revision)
        return self._commit("prepare_save", request_id, binding, (value, version),
            {**value, "state": "awaiting_save_approval", "save_requested": True,
             "save_request_id": request_id, "action_id": None, "error_code": None})

    def bind_action_checked(self, workflow_id: str, *, request_id: str, expected_version: int,
                            action_id: str, candidate_revision: int, candidate_sha256: str, filename=None):
        _uuid(action_id)
        binding = self._binding("bind_action", dict(workflow_id=workflow_id, expected_version=expected_version,
            action_id=action_id, candidate_revision=candidate_revision, candidate_sha256=candidate_sha256, filename=filename))
        replay = self._replay(request_id, binding)
        if replay is not None:
            return replay
        value, version = self._checked(workflow_id, expected_version)
        self.current_save_binding(workflow_id, candidate_revision=candidate_revision, candidate_sha256=candidate_sha256)
        if value["action_id"] is not None or filename is not None and filename != value["candidate_filename"]:
            raise WorkflowError("workflow_binding_mismatch")
        return self._commit("bind_action", request_id, binding, (value, version), {**value, "action_id": action_id})

    awaiting_save_checked = bind_action_checked

    def current_save_binding(self, workflow_id: str, *, candidate_revision=None, candidate_sha256=None,
                             action_id=None, arguments_sha256=None):
        if candidate_revision is not None and (type(candidate_revision) is not int or candidate_revision < 1):
            raise WorkflowError("workflow_invalid_request")
        if candidate_sha256 is not None:
            _hash(candidate_sha256)
        if action_id is not None:
            _uuid(action_id)
        if arguments_sha256 is not None:
            _hash(arguments_sha256)
        value, version = self._get(workflow_id)
        if value["paused"]:
            raise WorkflowError("workflow_paused")
        if (value["state"] != "awaiting_save_approval" or not value["save_requested"]
                or candidate_revision is not None and candidate_revision != value["candidate_revision"]
                or candidate_sha256 is not None and candidate_sha256 != value["candidate_sha256"]
                or action_id is not None and action_id != value["action_id"]):
            raise WorkflowError("workflow_binding_mismatch")
        self._source(value)
        candidate = self.read_candidate(workflow_id, candidate_revision=value["candidate_revision"])
        arguments = {"filename": candidate["filename"], "content": candidate["content"]}
        digest = hashlib.sha256(json.dumps(arguments, ensure_ascii=False, sort_keys=True,
                                           separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        if arguments_sha256 is not None and arguments_sha256 != digest:
            raise WorkflowError("workflow_binding_mismatch")
        return {"workflow_id": workflow_id, "goal_id": value["goal_id"],
            "source_kind": value["source_kind"], "source_id": value["source_id"],
            "source_revision": value["source_revision"], "source_note_id": value["source_note_id"],
            "source_sha256": value["source_sha256"],
            "candidate_revision": value["candidate_revision"], "candidate_sha256": value["candidate_sha256"],
            "action_id": value["action_id"], **arguments, "arguments_sha256": digest,
            "_workflow_snapshot": value["_persisted_snapshot"]}

    def approval_guard_snapshot(self, workflow_id: str, action_id: str):
        _uuid(action_id)
        return self.current_save_binding(workflow_id, action_id=action_id)["_workflow_snapshot"]

    def denial_guard_update(self, workflow_id: str, action_id: str):
        """Return the bound workflow snapshot and its cancellation update for a DENY CAS."""
        _uuid(action_id)
        current = self.current_save_binding(workflow_id, action_id=action_id)
        snapshot = current["_workflow_snapshot"]
        value, _ = snapshot
        if (value["state"] != "awaiting_save_approval" or not value["save_requested"]
                or value["action_id"] != action_id or value["paused"]):
            raise WorkflowError("workflow_binding_mismatch")
        if value["save_execution_status"] != "idle":
            raise WorkflowError("workflow_save_uncertain")
        cancelled = {**value, "state": "cancelled", "paused": False,
                     "save_requested": False, "updated_at": self._now()}
        return snapshot, cancelled

    def execution_guard_update(self, workflow_id: str, action_id: str):
        snapshot = self.approval_guard_snapshot(workflow_id, action_id)
        value, _ = snapshot
        if value["save_execution_status"] != "idle":
            raise WorkflowError("workflow_save_uncertain")
        return snapshot, {**value, "save_execution_status": "executing", "updated_at": self._now()}

    def saved_verified_checked(self, workflow_id: str, *, request_id: str, expected_version: int,
                               action_id: str, note_id: str):
        _uuid(action_id)
        _uuid(note_id)
        binding = self._binding("saved_verified", dict(workflow_id=workflow_id, expected_version=expected_version,
                                                       action_id=action_id, note_id=note_id))
        replay = self._replay(request_id, binding)
        if replay is not None:
            return replay
        value, version = self._checked(workflow_id, expected_version)
        candidate = self.current_save_binding(workflow_id, action_id=action_id)
        if note_id != action_id or note_id == value["source_note_id"]:
            raise WorkflowError("workflow_binding_mismatch")
        try:
            note = self.notes.read_note(note_id)
        except NoteError:
            raise WorkflowError("workflow_save_uncertain") from None
        if (note["filename"] != candidate["filename"] or note["content"] != candidate["content"]
                or note["content_sha256"] != value["candidate_sha256"]):
            raise WorkflowError("workflow_binding_mismatch")
        return self._commit("saved_verified", request_id, binding, (value, version),
            {**value, "state": "saved_verified", "saved_note_id": note_id, "save_requested": False,
             "save_execution_status": "verified", "saved_verified_at": self._now(), "error_code": None})
