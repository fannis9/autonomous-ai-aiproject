"""Local-only control dashboard for the persistent autonomy runtime."""

from __future__ import annotations

import json
import base64
import hmac
import hashlib
import io
import ipaddress
import math
import re
import secrets
import select
import socket
import threading
import time
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

from .action_approval import (ActionApprovalError, ActionApprovalIdempotencyConflict,
                              ActionApprovalPreconditionFailed, ActionApprovalService,
                              ApprovalBinding)
from .action_projections import validate_action_projection
from .advancement import project_goal_advancement
from .clipboard_coordinator import (ClipboardConfirmIn, ClipboardCoordinatorError,
                                    ClipboardGoalIn, ClipboardProposalIn)
from .autonomy import (AutonomyControlIdempotencyConflict,
                       AutonomyControlInvalidRequest,
                       AutonomyControlInvalidTransition,
                       AutonomyControlPreconditionFailed,
                       autonomy_status, request_autonomy_control_checked)
from .config import Settings
from .continuity import EvidenceReference, GoalContinuity, GoalContinuityService
from .document_conversion import MarkItDownConverter
from .goals import (GoalControlGoalIdConflict, GoalControlIdempotencyConflict,
                    GoalControlInvalidRequest, GoalControlInvalidTransition,
                    GoalControlPreconditionFailed, GoalKind, GoalManager, GoalStatus)
from .local_conversation import (ApprovedLocalConversationAdapter,
                                 ConversationError, LocalConversationService)
from .memory import (MemoryCategory, MemoryCorrectionError, MemoryCorrectionReceipt,
                     MemoryInspection, MemoryStatus, MemoryStore)
from .module_host import HostErrorCode, HostLifecycle, ModuleHost, ModuleLifecycle
from .notes import NOTE_ERROR_CODES, NoteError, NotesRepository
from .observation_scope import (ObservationScopeError,
                                ObservationScopeIdempotencyConflict,
                                ObservationScopeInvalidRequest,
                                ObservationScopePreconditionFailed,
                                ObservationScopeStore)
from .persona import (ConversationProfileError,
                      ConversationProfileIdempotencyConflict,
                      ConversationProfileInvalidRequest,
                      ConversationProfilePreconditionFailed,
                      ConversationProfileStore)
from .note_workflows import NoteWorkflowRepository, WorkflowError, WORKFLOW_ERROR_CODES
from .note_workflow_runner import local_workflow_model_descriptor
from .proactive_inbox import (
    ProactiveInbox, SuggestionControlIdempotencyConflict,
    SuggestionControlInvalidRequest, SuggestionControlPreconditionFailed,
    SuggestionNotFound)
from .reflection import list_reflection_candidates, reflection_status
from .reminders import (REMINDER_ERROR_CODES, ReminderError, ReminderRepository,
                        validate_reminder_creation)
from .store import SQLiteStore
from .supervisor import (SupervisorControlIdempotencyConflict,
                         SupervisorControlInvalidRequest,
                         SupervisorControlInvalidTransition,
                         SupervisorControlPreconditionFailed,
                         list_supervisor_candidates,
                         request_supervisor_control_checked, supervisor_status)


STATIC_DIR = Path(__file__).with_name("dashboard_static")
DOCUMENT_UPLOAD_MAX_BYTES = 8 * 1024 * 1024
DOCUMENT_UPLOAD_SUFFIXES = frozenset({".pdf", ".docx", ".pptx", ".xlsx"})
DENIED_ACTIONS = {"autonomy_start", "model_start", "reflection_review", "supervisor_candidate_review",
                  "scheduler_start", "supervisor_start", "tool_execute", "shell_execute",
                  "path_browse", "config_update", "b1_start", "b2_start"}
SUGGESTION_CANDIDATE_ID = re.compile(r"(?:goal-[0-9a-f]{24}|mem-[0-9a-f]{24}|[0-9a-f]{24})\Z", re.ASCII)


def _constant_time_token_matches(presented: str | None, expected: str) -> bool:
    """Compare browser control tokens without leaking a prefix/length timing signal."""
    if not isinstance(presented, str) or not presented.isascii():
        return False
    return hmac.compare_digest(presented, expected)


class DashboardActionError(ValueError):
    def __init__(self, code: str, status: int = HTTPStatus.BAD_REQUEST):
        super().__init__(code)
        self.code = code
        self.status = status


class DashboardService:
    """Read privacy-safe status and apply explicit operator controls."""

    def __init__(self, settings: Settings, *, clock=None,
                 conversation_adapter: ApprovedLocalConversationAdapter | None = None,
                 clipboard_capability=None):
        self.settings = settings
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._goal_create_confirmation_secret = secrets.token_bytes(32)
        self.clipboard_capability = (clipboard_capability
            if self.valid_clipboard_capability(clipboard_capability) else None)
        self.local_conversation = None
        self.module_host = None
        self._conversation_module_wired = False
        self._conversation_close_lock = threading.Lock()
        if conversation_adapter is not None:
            self._wire_conversation_module(conversation_adapter)

    @staticmethod
    def valid_clipboard_capability(capability) -> bool:
        return (isinstance(capability, Mapping)
                and set(capability) in ({"propose", "confirm", "status"},
                                        {"prepare_goal", "propose", "confirm", "status"})
                and all(callable(value) for value in capability.values()))

    @staticmethod
    def _module_transition_succeeded(result: Any, *, health: bool = False) -> bool:
        return (result is not None
                and result.error_code is HostErrorCode.NONE
                and result.host_state is HostLifecycle.RUNNING
                and result.module_state is ModuleLifecycle.RUNNING
                and not result.binding_revoked
                and (not health or result.callback.value == "HEALTH"))

    def _wire_conversation_module(self, adapter: ApprovedLocalConversationAdapter) -> None:
        service = None
        host = None
        try:
            service = LocalConversationService(self.settings.database_path, adapter)
            host = ModuleHost(conversation_service=service)
            constructed = host.construct("conversation")
            if (constructed.error_code is not HostErrorCode.NONE
                    or constructed.module_state is not ModuleLifecycle.CONSTRUCTED):
                raise RuntimeError("module_construct_failed")
            started = host.start("conversation")
            if not self._module_transition_succeeded(started):
                raise RuntimeError("module_start_failed")
            health = host.health("conversation")
            if not self._module_transition_succeeded(health, health=True):
                raise RuntimeError("module_health_failed")
        except BaseException:
            if host is not None:
                try:
                    host.shutdown()
                except BaseException:
                    pass
            if service is not None:
                try:
                    service.close()
                except BaseException:
                    pass
            self.local_conversation = None
            self.module_host = None
            self._conversation_module_wired = False
            return
        self.local_conversation = service
        self.module_host = host
        self._conversation_module_wired = True

    def _now(self) -> datetime:
        value = self._clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise DashboardActionError("internal_error", HTTPStatus.INTERNAL_SERVER_ERROR)
        return value.astimezone(timezone.utc)

    def close(self) -> None:
        with self._conversation_close_lock:
            host, service = self.module_host, self.local_conversation
            self.module_host = None
            self.local_conversation = None
            self._conversation_module_wired = False
        if host is not None:
            try:
                host.shutdown()
            except BaseException:
                pass
        if service is not None:
            try:
                service.close()
            except BaseException:
                pass

    def goal_continuity(self, goal_id: str) -> GoalContinuity:
        """Project one read-only continuity DTO using a short-lived store handle."""
        with SQLiteStore(self.settings.database_path) as store:
            return GoalContinuityService(store).project(goal_id)

    def memory_inspect(self, memory_id: str | None = None):
        with SQLiteStore(self.settings.database_path) as store:
            memories = MemoryStore(store)
            return memories.inspect_get(memory_id) if memory_id is not None else memories.inspect_list(limit=50)

    @staticmethod
    def _memory_change_digest(binding: dict[str, Any]) -> str:
        canonical = json.dumps(binding, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def prepare_memory_change(self, data: dict[str, Any]) -> dict[str, Any]:
        operation = data.get("operation")
        request_id = data.get("request_id")
        memory_id = data.get("memory_id")
        try:
            request_id = self._canonical_request_id(request_id)
        except DashboardActionError:
            raise DashboardActionError("memory_invalid_request") from None
        if (type(operation) is not str or operation not in {"correct", "archive"}
                or type(memory_id) is not str
                or not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", memory_id, re.ASCII)
                or type(data.get("expected_version")) is not int or data["expected_version"] < 1
                or type(data.get("expected_updated_at")) is not str
                or len(data["expected_updated_at"]) > 40
                or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.+\-Z]+",
                                    data["expected_updated_at"], re.ASCII)
                or type(data.get("original_content_sha256")) is not str
                or not re.fullmatch(r"[0-9a-f]{64}", data["original_content_sha256"], re.ASCII)):
            raise DashboardActionError("memory_invalid_request")
        new_content = data.get("new_content")
        if operation == "correct":
            if (type(new_content) is not str or not new_content or new_content != new_content.strip()
                    or len(new_content) > 64_000 or "\x00" in new_content):
                raise DashboardActionError("memory_invalid_request")
            try:
                encoded_new = new_content.encode("utf-8")
            except UnicodeError:
                raise DashboardActionError("memory_invalid_request") from None
            if len(encoded_new) > 256_000:
                raise DashboardActionError("memory_invalid_request")
            new_hash = hashlib.sha256(encoded_new).hexdigest()
        elif new_content is not None:
            raise DashboardActionError("memory_invalid_request")
        else:
            new_hash = data["original_content_sha256"]
        with SQLiteStore(self.settings.database_path) as store:
            inspection = MemoryStore(store).inspect_get(memory_id)
        if (inspection.version != data["expected_version"]
                or inspection.updated_at != data["expected_updated_at"]
                or hashlib.sha256(inspection.content.encode("utf-8")).hexdigest()
                    != data["original_content_sha256"]):
            raise MemoryCorrectionError("memory_stale")
        if operation == "correct" and inspection.content == new_content:
            raise MemoryCorrectionError("memory_content_unchanged")
        binding = {"operation": operation, "request_id": request_id, "memory_id": memory_id,
            "expected_version": data["expected_version"], "expected_updated_at": data["expected_updated_at"],
            "original_content_sha256": data["original_content_sha256"],
            "new_content_sha256": new_hash, "human_confirmed": True}
        digest = self._memory_change_digest(binding)
        now = self._now()
        expires_at = now + timedelta(seconds=60)
        claims = {"purpose": "memory_checked_change", "request_id": request_id,
            "payload_digest": digest, "issued_at": now.isoformat(),
            "expires_at": expires_at.isoformat(), "nonce": secrets.token_urlsafe(18)}
        return {"request_id": request_id, "confirmation_token": self._sign_goal_create_confirmation(claims),
            "expires_at": expires_at.isoformat(), "summary": {"request_id": request_id, "operation": operation,
            "memory_id": memory_id, "category": inspection.category, "status": inspection.status,
            "expected_version": inspection.version, "expected_updated_at": inspection.updated_at,
            "original_content_sha256": data["original_content_sha256"],
            "new_content_sha256": new_hash, "original_chars": len(inspection.content),
            "new_chars": len(new_content) if new_content is not None else None}}

    def commit_memory_change(self, data: dict[str, Any]) -> MemoryCorrectionReceipt:
        request_id = data["request_id"]
        try:
            request_id = self._canonical_request_id(request_id)
        except DashboardActionError:
            raise DashboardActionError("memory_invalid_request") from None
        operation = data["operation"]
        memory_id = data["memory_id"]
        new_content = data["new_content"]
        new_hash = (hashlib.sha256(new_content.encode("utf-8")).hexdigest()
                    if operation == "correct" else data["original_content_sha256"])
        binding = {"operation": operation, "request_id": request_id, "memory_id": memory_id,
            "expected_version": data["expected_version"], "expected_updated_at": data["expected_updated_at"],
            "original_content_sha256": data["original_content_sha256"],
            "new_content_sha256": new_hash, "human_confirmed": True}
        self._verify_goal_create_confirmation(data["confirmation_token"], request_id=request_id,
            payload_digest=self._memory_change_digest(binding), purpose="memory_checked_change")
        with SQLiteStore(self.settings.database_path) as store:
            memories = MemoryStore(store)
            if operation == "correct":
                return memories.correct_checked(request_id=request_id, memory_id=memory_id,
                    expected_version=data["expected_version"], expected_updated_at=data["expected_updated_at"],
                    original_content_sha256=data["original_content_sha256"], new_content=new_content,
                    human_confirmed=data["human_confirmed"])
            return memories.archive_checked(request_id=request_id, memory_id=memory_id,
                expected_version=data["expected_version"], expected_updated_at=data["expected_updated_at"],
                original_content_sha256=data["original_content_sha256"],
                human_confirmed=data["human_confirmed"])

    def get_proactive_suggestion(self, candidate_id: str) -> dict[str, Any]:
        with SQLiteStore(self.settings.database_path) as store:
            return ProactiveInbox(store).get_suggestion(candidate_id)

    @staticmethod
    def _action_goal_id_valid(value: Any) -> bool:
        return type(value) is str and (re.fullmatch(r"[A-Za-z0-9._-]{1,128}", value) is not None
            or re.fullmatch(r"note-workflow:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", value) is not None)

    def _workflow_preview(self, request_id: str, purpose: str, summary: dict[str, Any]) -> dict[str, Any]:
        now = self._now()
        claims = {"purpose": purpose, "request_id": request_id,
            "payload_digest": self._goal_create_confirmation_digest(request_id, summary),
            "issued_at": now.isoformat(), "expires_at": (now + timedelta(seconds=60)).isoformat(),
            "nonce": secrets.token_urlsafe(18)}
        return {"request_id": request_id, "summary": summary, "expires_at": claims["expires_at"],
                "confirmation_token": self._sign_goal_create_confirmation(claims)}

    def workflow_request(self, operation: str, data: dict[str, Any]) -> dict[str, Any]:
        fields = {
            "source/import": {"workflow_id", "request_id", "filename", "content_base64"},
            "select": {"workflow_id", "source_note_id", "request_id"},
            "source-preview": {"workflow_id", "expected_version", "request_id"},
            "authorize": {"workflow_id", "expected_version", "request_id", "source_sha256", "local_model", "confirmed", "confirmation_token"},
            "candidate/read": {"workflow_id", "candidate_revision", "request_id"},
            "candidate/edit": {"workflow_id", "expected_version", "request_id", "filename", "content"},
            "save-proposal": {"workflow_id", "expected_version", "request_id", "candidate_revision", "candidate_sha256", "confirmed", "confirmation_token"},
            **{name: {"workflow_id", "expected_version", "request_id"} for name in ("pause", "continue", "cancel")},
        }
        upload_authorization_fields = {"source_kind", "source_id", "source_revision", "source_filename",
            "source_utf8_bytes", "source_bom"}
        document_authorization_fields = {"source_original_sha256", "source_original_bytes",
            "source_format", "source_converter", "source_converter_version"}
        if (type(data) is not dict or operation not in fields
                or set(data) != fields[operation]
                and not (operation == "authorize" and set(data) in (
                    fields[operation] | upload_authorization_fields,
                    fields[operation] | upload_authorization_fields
                    | document_authorization_fields))):
            raise DashboardActionError("workflow_invalid_request")
        request_id = self._canonical_request_id(data["request_id"])
        workflow_id = self._canonical_request_id(data["workflow_id"])
        if operation == "source/import":
            encoded = data["content_base64"]
            filename = data.get("filename")
            document_upload = (type(filename) is str
                               and Path(filename).suffix.lower() in DOCUMENT_UPLOAD_SUFFIXES)
            raw_limit = DOCUMENT_UPLOAD_MAX_BYTES if document_upload else 64_000
            encoded_limit = ((raw_limit + 2) // 3) * 4
            if (type(encoded) is not str or not encoded or len(encoded) > encoded_limit
                    or len(encoded) % 4 or not re.fullmatch(r"(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?", encoded)):
                raise DashboardActionError("workflow_invalid_request", HTTPStatus.BAD_REQUEST)
            try:
                raw = base64.b64decode(encoded, validate=True)
            except (ValueError, base64.binascii.Error):
                raise DashboardActionError("workflow_invalid_request", HTTPStatus.BAD_REQUEST) from None
            if not raw or len(raw) > raw_limit or base64.b64encode(raw).decode("ascii") != encoded:
                raise DashboardActionError("workflow_invalid_request", HTTPStatus.BAD_REQUEST)
        if "expected_version" in data and (type(data["expected_version"]) is not int or data["expected_version"] < 1):
            raise DashboardActionError("workflow_invalid_request")
        if "candidate_revision" in data and (type(data["candidate_revision"]) is not int or data["candidate_revision"] < 1):
            raise DashboardActionError("workflow_invalid_request")
        with SQLiteStore(self.settings.database_path) as store:
            root = Path(self.settings.database_path).parent / "notes"
            repository = NoteWorkflowRepository(store, root, clock=self._clock)
            if operation == "source/import":
                if document_upload:
                    if self.settings.document_converter_python is None:
                        raise WorkflowError("workflow_converter_unavailable")
                    try:
                        with repository.source_files.guard(create=True):
                            pass
                        repository.document_converter = MarkItDownConverter(
                            self.settings.document_converter_python,
                            repository.source_files.root, repository.source_files.root,
                            max_input_bytes=DOCUMENT_UPLOAD_MAX_BYTES,
                            max_output_bytes=64_000)
                    except (OSError, ValueError):
                        raise WorkflowError("workflow_converter_unavailable") from None
                    return repository.stage_converted_document_checked(
                        workflow_id, request_id=request_id,
                        filename=data["filename"], raw=raw)
                return repository.stage_uploaded_source_checked(workflow_id, request_id=request_id,
                    filename=data["filename"], raw=raw)
            if operation == "select":
                return repository.select_source_checked(workflow_id, data["source_note_id"], request_id=request_id)
            if operation == "candidate/edit":
                return repository.write_candidate_checked(workflow_id, data["filename"], data["content"],
                    request_id=request_id, expected_version=data["expected_version"])
            if operation in ("pause", "continue", "cancel"):
                return getattr(repository, f"{operation}_checked")(workflow_id, request_id=request_id,
                    expected_version=data["expected_version"])
            workflow = repository.get(workflow_id)
            if operation == "source-preview":
                if workflow["version"] != data["expected_version"]:
                    raise DashboardActionError("workflow_state_conflict", HTTPStatus.CONFLICT)
                if workflow.get("source_kind") in {"uploaded_file", "converted_document"}:
                    source = repository.read_staged_source(workflow_id)
                    model = local_workflow_model_descriptor(self.settings)
                    summary = {"workflow_id": workflow_id, "expected_version": source["version"],
                        "source_kind": source["source_kind"], "source_id": source["source_id"],
                        "source_revision": source["source_revision"], "source_filename": source["filename"],
                        "source_utf8_bytes": source["source_utf8_bytes"], "source_chars": source["source_chars"],
                        "source_bom": source["source_bom"], "source_sha256": source["source_sha256"],
                        "local_model": model}
                    if source["source_kind"] == "converted_document":
                        summary.update({field: source[field]
                            for field in document_authorization_fields})
                    return {**self._workflow_preview(request_id, "note_workflow_source", summary),
                        "filename": source["filename"], "content": source["content"],
                        "content_chars": source["source_chars"], "content_utf8_bytes": source["source_utf8_bytes"],
                        "source_bom": source["source_bom"], "source_kind": source["source_kind"],
                        "source_id": source["source_id"], "source_revision": source["source_revision"],
                        "source_sha256": source["source_sha256"], "verified": True,
                        **({field: source[field] for field in document_authorization_fields}
                           if source["source_kind"] == "converted_document" else {}),
                        "retention_notice": "这是保留在本机私有目录的文件快照；关闭或取消流程不会删除。原文件之后的变化不会更新此快照。"}
                note = NotesRepository(store, root).read_note(workflow["source_note_id"])
                if note["content_sha256"] != workflow["source_sha256"]:
                    raise DashboardActionError("workflow_source_changed", HTTPStatus.CONFLICT)
                model = local_workflow_model_descriptor(self.settings)
                summary = {"workflow_id": workflow_id, "expected_version": workflow["version"],
                    "source_note_id": workflow["source_note_id"], "source_sha256": workflow["source_sha256"], "local_model": model}
                return {**self._workflow_preview(request_id, "note_workflow_source", summary),
                    "filename": workflow["source_filename"], "content_chars": workflow["source_chars"]}
            if operation == "candidate/read":
                candidate = repository.read_candidate(workflow_id, candidate_revision=data["candidate_revision"])
                if (candidate["candidate_revision"] != workflow["candidate_revision"]
                        or candidate["content_sha256"] != workflow["candidate_sha256"]):
                    raise DashboardActionError("workflow_candidate_changed", HTTPStatus.CONFLICT)
                summary = {"workflow_id": workflow_id, "expected_version": workflow["version"],
                    "candidate_revision": candidate["candidate_revision"], "candidate_sha256": candidate["content_sha256"],
                    "filename": candidate["filename"]}
                return {**candidate, **self._workflow_preview(request_id, "note_workflow_save", summary),
                        "workflow_state": workflow["state"], "paused": workflow["paused"], "error_code": workflow["error_code"],
                        "save_execution_status": workflow["save_execution_status"]}
            if data["confirmed"] is not True:
                raise DashboardActionError("workflow_confirmation_required")
            replay = store.get_state(f"note-workflow-control:receipt:{request_id}") is not None
            if operation == "authorize":
                model = data["local_model"] if replay else local_workflow_model_descriptor(self.settings)
                if data["local_model"] != model:
                    raise DashboardActionError("workflow_binding_mismatch", HTTPStatus.CONFLICT)
                if workflow.get("source_kind") in {"uploaded_file", "converted_document"}:
                    descriptor_fields = (upload_authorization_fields | document_authorization_fields
                        if workflow["source_kind"] == "converted_document"
                        else upload_authorization_fields)
                    source = repository.read_staged_source(workflow_id)
                    summary = {"workflow_id": workflow_id, "expected_version": data["expected_version"],
                        "source_kind": source["source_kind"], "source_id": source["source_id"],
                        "source_revision": source["source_revision"], "source_filename": source["filename"],
                        "source_utf8_bytes": source["source_utf8_bytes"], "source_chars": source["source_chars"],
                        "source_bom": source["source_bom"], "source_sha256": source["source_sha256"],
                        "local_model": model}
                    if source["source_kind"] == "converted_document":
                        summary.update({field: source[field]
                            for field in document_authorization_fields})
                else:
                    if set(data) != fields[operation]:
                        raise DashboardActionError("workflow_invalid_request", HTTPStatus.BAD_REQUEST)
                    summary = {"workflow_id": workflow_id, "expected_version": data["expected_version"],
                        "source_note_id": workflow["source_note_id"], "source_sha256": data["source_sha256"], "local_model": model}
                if not replay:
                    self._verify_goal_create_confirmation(data["confirmation_token"], request_id=request_id,
                        payload_digest=self._goal_create_confirmation_digest(request_id, summary), purpose="note_workflow_source")
                authorization = {"request_id": request_id, "expected_version": data["expected_version"],
                    "source_sha256": data["source_sha256"], "local_model": model, "confirmed": True}
                if workflow.get("source_kind") in {"uploaded_file", "converted_document"}:
                    authorization.update({key: data[key] for key in descriptor_fields})
                return repository.authorize_source_checked(workflow_id, **authorization)
            summary = {"workflow_id": workflow_id, "expected_version": data["expected_version"],
                "candidate_revision": data["candidate_revision"], "candidate_sha256": data["candidate_sha256"],
                "filename": workflow["candidate_filename"]}
            if not replay:
                self._verify_goal_create_confirmation(data["confirmation_token"], request_id=request_id,
                    payload_digest=self._goal_create_confirmation_digest(request_id, summary), purpose="note_workflow_save")
            return repository.prepare_save_checked(workflow_id, request_id=request_id,
                expected_version=data["expected_version"], candidate_revision=data["candidate_revision"],
                candidate_sha256=data["candidate_sha256"], confirmed=True)

    def _reminder_worker_view(self, store: SQLiteStore) -> dict[str, Any]:
        found = store.get_state("reminders:worker")
        raw = found[0] if found and type(found[0]) is dict else {}
        # Status never includes a title, request body or arbitrary backend text.
        view = {"state": raw.get("state") if raw.get("state") in
                ("running", "paused", "stopped", "offline") else "unavailable"}
        for key in ("last_checked_at",):
            view[key] = DashboardService._safe_action_outcome_timestamp(raw.get(key))
        run_id = raw.get("parent_run_id")
        view["parent_run_id"] = run_id if type(run_id) is str and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", run_id) else None
        for key in ("fired_count", "last_fired_count"):
            count = raw.get(key)
            view[key] = count if type(count) is int and 0 <= count <= 10**9 else None
        if view["state"] == "running":
            def state(key):
                found = store.get_state(key)
                return found[0] if found and type(found[0]) is dict else {}
            run, control, lease = (state(key) for key in ("autonomy:run", "autonomy:control", "autonomy:lease"))
            checked = view["last_checked_at"]
            age = (self._now() - datetime.fromisoformat(checked)).total_seconds() if checked else float("inf")
            expires = lease.get("expires_at")
            if (raw.get("schema_version") != 1 or run.get("run_id") != view["parent_run_id"]
                    or lease.get("run_id") != view["parent_run_id"] or run.get("status") != "running"
                    or not lease.get("owner") or lease.get("owner") != run.get("owner")
                    or control.get("command") != "run" or not -5 <= age <= 10
                    or type(expires) not in (int, float) or not math.isfinite(expires)
                    or expires <= self._now().timestamp()):
                view["state"] = "unavailable"
        return view

    def reminder_request(self, operation: str, data: dict[str, Any]) -> dict[str, Any]:
        create_fields = {"request_id", "reminder_id", "title", "due_at"}
        mutation_fields = {"request_id", "reminder_id", "expected_version", "expected_status"}
        required = (create_fields if operation == "preview" else
                    create_fields | {"confirmed", "confirmation_token"} if operation == "create" else
                    mutation_fields if operation in ("cancel", "acknowledge") else None)
        if required is None or type(data) is not dict or set(data) != required:
            raise DashboardActionError("invalid_request")
        request_id = self._canonical_request_id(data["request_id"])
        if operation == "preview":
            normalized = validate_reminder_creation(data["reminder_id"], data["title"], data["due_at"], now=self._now())
            issued = self._now()
            claims = {"purpose": "reminder_create", "request_id": request_id,
                "payload_digest": self._goal_create_confirmation_digest(request_id, normalized),
                "issued_at": issued.isoformat(), "expires_at": (issued + timedelta(seconds=60)).isoformat(),
                "nonce": secrets.token_urlsafe(18)}
            due = normalized["due_at"]
            return {"request_id": request_id, "summary": normalized,
                "due_local": datetime.fromisoformat(due).astimezone().isoformat() if due else None,
                "issued_at": claims["issued_at"], "expires_at": claims["expires_at"],
                "confirmation_token": self._sign_goal_create_confirmation(claims)}
        with SQLiteStore(self.settings.database_path) as store:
            repository = ReminderRepository(store, clock=self._clock)
            if operation == "create":
                if data["confirmed"] is not True:
                    raise DashboardActionError("reminder_confirmation_required")
                # A durable exact retry is reconciled by the repository before TTL/due validation.
                # No new creation can bypass the signed preview when no receipt exists.
                if store.get_state(f"reminder-control:receipt:{request_id}") is None:
                    normalized = validate_reminder_creation(data["reminder_id"], data["title"], data["due_at"], now=self._now())
                    self._verify_goal_create_confirmation(data["confirmation_token"], request_id=request_id,
                        payload_digest=self._goal_create_confirmation_digest(request_id, normalized), purpose="reminder_create")
                return repository.create_checked(data["reminder_id"], data["title"], data["due_at"],
                                                  request_id=request_id, confirmed=True)
            method = repository.cancel_checked if operation == "cancel" else repository.acknowledge_checked
            return method(data["reminder_id"], request_id=request_id,
                          expected_version=data["expected_version"], expected_status=data["expected_status"])

    @staticmethod
    def _safe_action_approval_projection(value: Any, tool_name: str = "desktop_set_value") -> dict[str, Any] | None:
        safe = validate_action_projection(tool_name, value)
        if (safe is not None and tool_name == "desktop_set_value"
                and not re.fullmatch(r"[0-9a-f]{16}", safe["window_fingerprint"])):
            return None
        return safe

    @classmethod
    def _safe_action_approval_view(cls, action_id: str, proposal: Any) -> dict[str, Any] | None:
        binding_fields = set(ApprovalBinding.__dataclass_fields__)
        if (type(proposal) is not dict or proposal.get("status") != "pending"
                or proposal.get("action_id") != action_id):
            return None
        binding = proposal.get("binding")
        if type(binding) is not dict or set(binding) != binding_fields:
            return None
        if (type(binding.get("goal_id")) is not str
                or not cls._action_goal_id_valid(binding["goal_id"])
                or type(binding.get("goal_version")) is not int or binding["goal_version"] < 1
                or binding.get("goal_status") != GoalStatus.IN_PROGRESS.value
                or binding.get("action_id") != action_id
                or binding.get("tool") not in ("desktop_set_value", "workspace_create_note")
                or type(binding.get("arguments_sha256")) is not str
                or not re.fullmatch(r"[0-9a-f]{64}", binding["arguments_sha256"])):
            return None
        for key in ("scheduler_run_id", "scheduler_owner_id", "scheduler_parent_run_id",
                    "lifecycle_run_id", "lifecycle_owner"):
            if type(binding.get(key)) is not str or not binding[key] or len(binding[key]) > 128:
                return None
        projection = cls._safe_action_approval_projection(proposal.get("safe_projection"), binding["tool"])
        proposed_at = proposal.get("proposed_at")
        if type(proposed_at) is not str or not proposed_at.isascii() or not 1 <= len(proposed_at) <= 40:
            return None
        try:
            parsed = datetime.fromisoformat(proposed_at.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0) or projection is None:
            return None
        return {"action_id": action_id, "goal_id": binding["goal_id"],
                "goal_version": binding["goal_version"], "goal_status": binding["goal_status"],
                "tool": binding["tool"], "arguments_sha256": binding["arguments_sha256"],
                "safe_projection": projection, "proposed_at": proposed_at}

    @classmethod
    def _pending_action_approval_views(cls, store: SQLiteStore) -> list[dict[str, Any]]:
        rows = []
        for key, proposal, _version in store.list_states(prefix="action-approval:"):
            if key.count(":") != 1:
                continue
            action_id = key.removeprefix("action-approval:")
            try:
                if str(UUID(action_id)) != action_id:
                    continue
            except (ValueError, TypeError, AttributeError):
                continue
            safe = cls._safe_action_approval_view(action_id, proposal)
            if safe is not None:
                rows.append(safe)
        rows.sort(key=lambda item: item["proposed_at"], reverse=True)
        return rows[:50]

    @staticmethod
    def _pending_action_approval_count(store: SQLiteStore) -> int:
        count = 0
        for key, proposal, _version in store.list_states(prefix="action-approval:"):
            if key.count(":") != 1 or type(proposal) is not dict or proposal.get("status") != "pending":
                continue
            action_id = key.removeprefix("action-approval:")
            try:
                if str(UUID(action_id)) == action_id:
                    count += 1
            except (ValueError, TypeError, AttributeError):
                continue
        return count

    @staticmethod
    def _safe_action_outcome_timestamp(value: Any) -> str | None:
        if type(value) is not str or not value.isascii() or not 1 <= len(value) <= 40:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
            return None
        return value

    @classmethod
    def _recent_action_outcome_views(cls, store: SQLiteStore) -> list[dict[str, Any]]:
        allowed_statuses = {"awaiting_confirmation", "waiting_for_target", "prepared", "executing",
                            "verified", "verified_recovered", "uncertain", "approval_unexecutable",
                            "manually_reviewed_applied", "manually_reviewed_not_applied"}
        allowed_error_codes = {
            "foreground_mismatch", "target_not_found_or_ambiguous", "target_disabled",
            "value_pattern_unavailable", "target_read_only", "readback_mismatch",
            "helper_timeout", "helper_cancelled", "helper_start_failed", "helper_protocol_invalid",
            "helper_failed_unknown", "foreground_wait_timeout", "foreground_wait_cancelled",
            "foreground_wait_failed", "foreground_wait_unavailable",
            "lifecycle_stopped", "lease_lost",
        } | NOTE_ERROR_CODES
        rows = []
        for key, runtime, _version in store.list_states(prefix="runtime:"):
            if type(runtime) is not dict:
                continue
            goal_id = key.removeprefix("runtime:")
            if (not cls._action_goal_id_valid(goal_id)
                    or runtime.get("goal_id", goal_id) != goal_id):
                continue
            last = runtime.get("last_action")
            if (type(last) is not dict or type(last.get("status")) is not str
                    or last["status"] not in allowed_statuses
                    or last.get("tool") not in ("desktop_set_value", "workspace_create_note")
                    or type(last.get("action_id")) is not str
                    or type(last.get("arguments_sha256")) is not str
                    or not re.fullmatch(r"[0-9a-f]{64}", last["arguments_sha256"])):
                continue
            action_id = last["action_id"]
            try:
                if str(UUID(action_id)) != action_id:
                    continue
            except (ValueError, TypeError, AttributeError):
                continue
            found = store.get_state(f"action-approval:{action_id}")
            proposal = found[0] if found else None
            if (type(proposal) is not dict or proposal.get("action_id") != action_id
                    or type(proposal.get("status")) is not str
                    or proposal["status"] not in {"pending", "accepted", "denied", "claimed",
                                                  "executing", "verified", "uncertain", "unexecutable"}):
                continue
            binding = proposal.get("binding")
            projection = cls._safe_action_approval_projection(proposal.get("safe_projection"), last["tool"])
            if (type(binding) is not dict or binding.get("goal_id") != goal_id
                    or binding.get("action_id") != action_id
                    or binding.get("tool") != last.get("tool")
                    or binding.get("arguments_sha256") != last.get("arguments_sha256")
                    or projection is None):
                continue
            result_hash = last.get("result_sha256")
            if type(result_hash) is not str or not re.fullmatch(r"[0-9a-f]{64}", result_hash):
                result_hash = None
            error_code = last.get("error_code")
            if type(error_code) is not str or error_code not in allowed_error_codes:
                error_code = None

            def first_timestamp(source: dict[str, Any], names: tuple[str, ...]) -> str | None:
                for name in names:
                    safe = cls._safe_action_outcome_timestamp(source.get(name))
                    if safe is not None:
                        return safe
                return None

            wait_started = (first_timestamp(last, ("waiting_started_at", "wait_started_at", "started_at", "timestamp"))
                            or first_timestamp(proposal, ("waiting_started_at", "wait_started_at")))
            wait_deadline = (first_timestamp(last, ("wait_deadline_at", "waiting_deadline_at", "deadline_at"))
                             or first_timestamp(proposal, ("wait_deadline_at", "waiting_deadline_at")))
            status = last["status"]
            if status in {"verified", "verified_recovered"}:
                occurred_at = (first_timestamp(last, ("verified_at", "finished_at", "completed_at", "timestamp"))
                               or first_timestamp(proposal, ("verified_at", "resolved_at")))
            elif status in {"uncertain", "approval_unexecutable", "manually_reviewed_applied",
                            "manually_reviewed_not_applied"}:
                occurred_at = (first_timestamp(last, ("resolved_at", "reviewed_at", "timestamp"))
                               or first_timestamp(proposal, ("resolved_at", "verified_at")))
            else:
                occurred_at = (first_timestamp(last, ("updated_at", "timestamp"))
                               or first_timestamp(proposal, ("execution_started_at", "claimed_at",
                                                             "decided_at", "proposed_at")))
            if status == "waiting_for_target":
                occurred_at = wait_started or occurred_at
            rows.append({"action_id": action_id, "goal_id": goal_id,
                "tool": last["tool"], "status": status,
                "decision_status": proposal["status"],
                "arguments_sha256": last["arguments_sha256"], "result_sha256": result_hash,
                "window_fingerprint": projection.get("window_fingerprint"),
                **({"safe_projection": projection} if last["tool"] == "workspace_create_note" else {}),
                "error_code": error_code, "wait_started_at": wait_started,
                "wait_deadline_at": wait_deadline, "occurred_at": occurred_at})

        def sort_timestamp(row: dict[str, Any]) -> datetime:
            stamp = row.get("occurred_at") or row.get("wait_started_at")
            try:
                parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00")) if stamp else None
            except ValueError:
                parsed = None
            return parsed.astimezone(timezone.utc) if parsed and parsed.tzinfo else datetime.min.replace(tzinfo=timezone.utc)

        rows.sort(key=sort_timestamp, reverse=True)
        return rows[:50]

    def _module_catalog(self, lifecycle_run_status: str | None) -> list[dict[str, Any]]:
        enabled = self._conversation_module_wired
        readiness = ("disabled" if not enabled else
                     "available" if lifecycle_run_status == "running" else
                     "waiting_for_lifecycle")
        return [{"module_id": "conversation", "module_version": "1.0.0",
                 "module_type": "built_in", "enabled": enabled,
                 "readiness": readiness, "lifecycle_owner": "dashboard_process"}]

    def _live_model_health(self, persisted: Any) -> dict[str, Any]:
        """Project the guardian's last durable probe; Dashboard performs no network probe."""
        configured = bool(self.settings.model_url and self.settings.model_name)
        if not configured:
            return {"status": "not_configured", "error_code": "missing_model_url",
                    "endpoint_configured": False, "endpoint_scope": "unknown",
                    "endpoint_scheme": None, "health_source": "not_configured",
                    "checked_at": None, "age_seconds": None, "stale": False}
        try:
            endpoint = urlparse(self.settings.model_url)
            scheme = endpoint.scheme.lower() if endpoint.scheme.lower() in {"http", "https"} else None
            hostname = endpoint.hostname
        except ValueError:
            scheme, hostname = None, None
        if not scheme or not hostname:
            scope = "unknown"
        else:
            try:
                is_loopback = ipaddress.ip_address(hostname).is_loopback
            except ValueError:
                is_loopback = hostname.lower() == "localhost"
            scope = "loopback" if is_loopback else "remote"
        health = self._safe_model_health(persisted)
        checked_at = health.get("checked_at") if health else None
        age_seconds = self._timestamp_age_seconds(checked_at)
        stale_after = max(60, int(self.settings.model_health_interval * 3))
        status = (health.get("status") if health else None) or "unknown"
        return {"status": status, "error_code": health.get("error_code") if health else None,
                "endpoint_configured": True, "endpoint_scope": scope,
                "endpoint_scheme": scheme, "health_source": "persisted_guardian" if health else "no_persisted_check",
                "checked_at": checked_at, "age_seconds": age_seconds,
                "stale": age_seconds is None or age_seconds > stale_after}

    @staticmethod
    def _timestamp_age_seconds(value: Any, *, now: datetime | None = None) -> int | None:
        if type(value) is not str or not value or len(value) > 40:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        current = now or datetime.now(timezone.utc)
        return max(0, int((current.astimezone(timezone.utc) - parsed.astimezone(timezone.utc)).total_seconds()))

    @classmethod
    def _component_activity(cls, run: dict[str, Any], lease: dict[str, Any], *,
                            now: datetime) -> dict[str, Any]:
        status = run.get("status")
        heartbeat_at = lease.get("heartbeat_at")
        age = cls._timestamp_age_seconds(heartbeat_at, now=now)
        stale_after = 60
        expires_at = lease.get("expires_at")
        if age is not None and type(expires_at) in {int, float}:
            try:
                heartbeat_time = datetime.fromisoformat(heartbeat_at.replace("Z", "+00:00"))
                lease_duration = max(0, float(expires_at) - heartbeat_time.timestamp())
                stale_after = max(stale_after, min(900, int(lease_duration * 0.8)))
            except (ValueError, TypeError, OverflowError):
                pass
        active_statuses = {"running", "monitoring", "idle", "resting", "dispatching"}
        if lease.get("active"):
            activity = "stale" if age is None or age > stale_after else "paused" if status == "paused" else "active"
        elif status in active_statuses:
            activity = "stale"
        elif status in {"paused", "stopped", "faulted", "completed", "failed"}:
            activity = "inactive"
        else:
            activity = "unknown"
        return {"status": status, "activity": activity,
                "updated_at": run.get("updated_at"), "heartbeat_at": heartbeat_at,
                "heartbeat_age_seconds": age, "stale_after_seconds": stale_after}

    @staticmethod
    def _goal_budget_view(goal: Any) -> dict[str, Any] | None:
        if goal is None:
            return None
        return {"goal_id": goal.goal_id, "status": goal.status.value,
                "cycles_used": goal.cycles_used, "cycles_budget": goal.max_cycles,
                "cycles_remaining": max(0, goal.max_cycles - goal.cycles_used),
                "tool_calls_used": goal.tool_calls_used, "tool_calls_budget": goal.max_tool_calls,
                "tool_calls_remaining": max(0, goal.max_tool_calls - goal.tool_calls_used)}

    @staticmethod
    def _error_type_view(value: Any) -> str | None:
        if type(value) is not str or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", value):
            return None
        return value

    @classmethod
    def _latest_runtime_error(cls, raw_lifecycle: dict[str, Any], raw_supervisor: dict[str, Any],
                              raw_scheduler: dict[str, Any], supervisor_checkpoint: Any,
                              scheduler_checkpoint: Any) -> dict[str, Any] | None:
        candidates: list[dict[str, Any]] = []
        run = raw_lifecycle.get("run")
        if type(run) is dict and run.get("status") == "faulted":
            reason = run.get("reason")
            error_type = None
            if type(reason) is str and reason.startswith("startup_or_runtime_"):
                error_type = cls._error_type_view(reason.removeprefix("startup_or_runtime_"))
            elif type(reason) is str and reason.endswith("_join_timeout"):
                error_type = "WorkerJoinTimeout"
            elif type(reason) is str and reason.endswith("_failed"):
                error_type = "WorkerFailure"
            if error_type:
                candidates.append({"component": "autonomy", "error_type": error_type,
                                   "occurred_at": run.get("updated_at")})
        scheduler_run = raw_scheduler.get("run")
        if type(scheduler_run) is dict and scheduler_run.get("status") == "faulted":
            candidates.append({"component": "scheduler", "error_type": "Exception",
                               "occurred_at": scheduler_run.get("updated_at")})
        supervisor_run = raw_supervisor.get("run")
        checkpoint = supervisor_checkpoint if type(supervisor_checkpoint) is dict else {}
        if type(supervisor_run) is dict and (supervisor_run.get("status") == "faulted"
                or checkpoint.get("status") == "analysis_failed"):
            error_type = cls._error_type_view(checkpoint.get("last_error_type"))
            if error_type is None and supervisor_run.get("status") == "faulted":
                error_type = cls._error_type_view(supervisor_run.get("reason"))
            if error_type:
                candidates.append({"component": "supervisor", "error_type": error_type,
                                   "occurred_at": supervisor_run.get("updated_at")})
        dispatch = (scheduler_checkpoint.get("result")
                    if type(scheduler_checkpoint) is dict else None)
        if type(dispatch) is dict and dispatch.get("status") == "failed":
            candidates.append({"component": "runtime", "error_type": "RuntimeResultFailure",
                               "occurred_at": scheduler_checkpoint.get("completed_at")})
        valid = []
        for candidate in candidates:
            stamp = candidate.get("occurred_at")
            if type(stamp) is not str:
                continue
            try:
                parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            except ValueError:
                continue
            if parsed.tzinfo is not None and parsed.utcoffset() is not None:
                candidate["_sort"] = parsed.astimezone(timezone.utc)
                candidate["occurred_at"] = stamp
                valid.append(candidate)
        if not valid:
            return None
        latest = max(valid, key=lambda item: item["_sort"])
        return {key: latest[key] for key in ("component", "error_type", "occurred_at")}

    @staticmethod
    def _candidate_view(candidate: dict[str, Any]) -> dict[str, Any]:
        candidate_type = candidate.get("candidate_type", "goal")
        return {
            "candidate_id": candidate.get("candidate_id") if isinstance(candidate.get("candidate_id"), str) else None,
            "candidate_type": candidate_type if isinstance(candidate_type, str) and candidate_type in {"goal", "memory"} else "unknown",
            "status": candidate.get("status") if isinstance(candidate.get("status"), str) and candidate.get("status") in {
                "awaiting_review", "auto_budget_exhausted"} else "unknown",
            "confidence": candidate.get("confidence") if isinstance(candidate.get("confidence"), (int, float)) else None,
            "created_at": candidate.get("created_at") if isinstance(candidate.get("created_at"), str) else None,
            "content": None,
            "evidence_count": len(candidate.get("evidence_event_ids"))
            if isinstance(candidate.get("evidence_event_ids"), list) else 0,
        }

    @staticmethod
    def _lease_view(value: Any) -> dict[str, Any]:
        lease = value if isinstance(value, dict) else {}
        owner = lease.get("owner") or lease.get("owner_id")
        expiry = lease.get("expires_at")
        try:
            expires_at = float(expiry) if expiry is not None else None
        except (TypeError, ValueError):
            expires_at = None
        now = datetime.now(timezone.utc).timestamp()
        return {"owner": owner if isinstance(owner, str) else None,
                "run_id": lease.get("run_id") if isinstance(lease.get("run_id"), str) else None,
                "heartbeat_at": lease.get("heartbeat_at") if isinstance(lease.get("heartbeat_at"), str) else None,
                "expires_at": expires_at,
                "active": bool(owner and expires_at and expires_at > now),
                "seconds_until_expiry": max(0, int(expires_at - now)) if expires_at else None}

    @staticmethod
    def _safe_run(value: Any) -> dict[str, Any]:
        run = value if isinstance(value, dict) else {}
        result = {"status": run.get("status") if isinstance(run.get("status"), str) and run.get("status") in {
                      "running", "starting", "monitoring", "idle", "resting", "paused", "stopped", "faulted",
                      "dispatching", "completed", "failed"} else None,
                  "updated_at": run.get("updated_at") if isinstance(run.get("updated_at"), str) else None,
                  "run_id": run.get("run_id") if isinstance(run.get("run_id"), str) else None,
                  "reason": run.get("reason") if isinstance(run.get("reason"), str) and run.get("reason") in {
                      "requested", "external_stop", "exception", "idle_reflection",
                      "reflection_completed", "no_runnable_goals", "max_dispatches",
                      "local_analysis_failed", "max_processed_events", "resumed",
                      "event_threshold_reached", "lease_lost"} else None}
        result["dispatch_scope"] = (run.get("dispatch_scope")
            if run.get("dispatch_scope") in {
                "all_goals", "zero_tool_only", "manual_actions_only"} else None)
        for key in ("dispatches", "processed_events", "checks"):
            result[key] = run.get(key) if isinstance(run.get(key), (int, float)) else None
        workers = run.get("workers")
        allowed_workers = {"supervisor", "scheduler", "model_guardian", "reminders"}
        result["workers"] = ({name: ({"outcome": item.get("outcome") if isinstance(item.get("outcome"), str) and item.get("outcome") in {
                                         "returned", "failed", "faulted", "join_timeout"} else None,
                                     "status": item.get("status") if isinstance(item.get("status"), str) and item.get("status") in {
                                         "running", "starting", "stopped", "paused", "faulted", "healthy",
                                         "unhealthy", "idle"} else None}
                                    if isinstance(item, dict) else item if isinstance(item, str) and item in {
                                        "running", "starting", "stopped", "paused", "faulted", "healthy",
                                        "unhealthy", "idle"} else None)
                              for name, item in workers.items() if name in allowed_workers}
                             if isinstance(workers, dict) else {})
        return result

    @staticmethod
    def _control_view(value: Any) -> dict[str, Any] | None:
        if not isinstance(value, dict): return None
        command = value.get("command")
        return {"command": command if isinstance(command, str) and command in {"run", "pause", "stop"} else None,
                "requested_at": value.get("requested_at")
                if isinstance(value.get("requested_at"), str) else None,
                "run_id": value.get("run_id") if isinstance(value.get("run_id"), str)
                and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", value["run_id"]) else None,
                "request_id": value.get("request_id") if isinstance(value.get("request_id"), str)
                and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                                 value["request_id"]) else None}

    def snapshot(self) -> dict[str, Any]:
        with SQLiteStore(self.settings.database_path) as store:
            raw_lifecycle = autonomy_status(store)
            raw_supervisor = raw_lifecycle.get("supervisor")
            raw_supervisor = raw_supervisor if isinstance(raw_supervisor, dict) else {}
            raw_scheduler = raw_lifecycle.get("scheduler")
            raw_scheduler = raw_scheduler if isinstance(raw_scheduler, dict) else {}
            scope_store = ObservationScopeStore(store)
            try:
                observation_scope = scope_store.get_policy().public_view()
                observation_scope["last_activity"] = scope_store.get_activity()
                observation_scope["error"] = None
            except ObservationScopeError:
                observation_scope = {"schema_version": 1, "version": None,
                    "default_action": "deny", "rules": [], "updated_at": None,
                    "last_activity": None, "error": "invalid_policy"}
            profile_store = ConversationProfileStore(store)
            try:
                conversation_profile = profile_store.get().safe_summary()
                conversation_profile["error"] = None
            except ConversationProfileError:
                conversation_profile = {"schema_version": 1, "version": None,
                    "configured": False, "customized": False,
                    "style": None, "tone": None,
                    "language": None, "assistant_name_present": False,
                    "user_name_present": False, "context_entry_count": 0,
                    "updated_at": None, "error": "invalid_profile"}
            goals_all = GoalManager(store).list()
            goals = [{"goal_id": goal.goal_id, "title": None, "status": goal.status.value,
                      "completed_steps": None,
                      "kind": goal.kind.value, "version": goal.version,
                      "priority": goal.priority, "max_cycles": goal.max_cycles,
                      "max_tool_calls": goal.max_tool_calls, "cycles_used": goal.cycles_used,
                      "tool_calls_used": goal.tool_calls_used, "created_at": goal.created_at,
                      "wake_at": goal.wake_at, "deadline_at": goal.deadline_at}
                     for goal in goals_all[:200]]
            reflection = reflection_status(store) or {}
            candidates_all = list_reflection_candidates(store)
            supervisor_candidates_all = list_supervisor_candidates(store)
            candidates = [self._candidate_view(item) for item in candidates_all[:100]]
            supervisor_candidates = [self._candidate_view(item) for item in supervisor_candidates_all[:100]]
            inbox = ProactiveInbox(store, clock=self._clock)
            candidate_ids = [item.get("candidate_id") for item in
                             [*candidates_all, *supervisor_candidates_all]
                             if isinstance(item, dict) and isinstance(item.get("candidate_id"), str)]
            try:
                suggestion_queue = inbox.queue_view(candidate_ids)
                suggestion_queue["error"] = None
            except SuggestionControlInvalidRequest:
                suggestion_queue = {"schema_version": 1, "quiet_active": True,
                    "quiet_until": None, "settings_version": None, "items": [],
                    "presented_count": 0, "queued_count": 0,
                    "hidden_backlog_count": 0, "snoozed_count": 0,
                    "rejected_count": 0, "invalid_count": 0,
                    "max_presented": 1,
                    "feedback_summary": {"useful_count": 0,
                                         "not_useful_count": 0,
                                         "rated_count": 0},
                    "error": "invalid_settings"}
            latest = store.latest_event_sequence()
            connection = store._connection
            recent = connection.execute(
                "SELECT sequence,event_id,event_type,occurred_at FROM events "
                "ORDER BY sequence DESC LIMIT 100").fetchall()
            events = [{"sequence": int(row[0]), "event_id": row[1],
                       "event_type": row[2], "occurred_at": row[3]}
                      for row in recent
                      if isinstance(row[2], str) and re.fullmatch(r"[a-z][a-z0-9_.-]{0,80}", row[2])]
            memory_by_category = {row[0]: int(row[1]) for row in connection.execute(
                "SELECT category,COUNT(*) FROM memories GROUP BY category")}
            memory_by_status = {row[0]: int(row[1]) for row in connection.execute(
                "SELECT status,COUNT(*) FROM memories GROUP BY status")}
            memory_count = sum(memory_by_category.values())
            active_memory_count = memory_by_status.get("active", 0) + memory_by_status.get("contested", 0)
            confidence = connection.execute(
                "SELECT AVG(confidence),MIN(confidence),MAX(confidence) FROM memories").fetchone()
            skills_by_status = {row[0]: int(row[1]) for row in connection.execute(
                "SELECT status,COUNT(*) FROM skill_versions GROUP BY status")}
            skill_count = int(connection.execute("SELECT COUNT(*) FROM skills").fetchone()[0])
            state_count = int(connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
            event_count = int(connection.execute("SELECT COUNT(*) FROM events").fetchone()[0])
            last_event_row = connection.execute(
                "SELECT sequence,occurred_at FROM events ORDER BY sequence DESC LIMIT 1").fetchone()
            pending_action_reviews = 0
            for key, value, _version in store.list_states(prefix="runtime:"):
                if self._action_goal_id_valid(key.removeprefix("runtime:")) and isinstance(value, dict):
                    last_action = value.get("last_action")
                    if isinstance(last_action, dict) and last_action.get("status") in {"prepared", "uncertain"}:
                        pending_action_reviews += 1
            pending_action_approvals = self._pending_action_approval_views(store)
            pending_action_approval_count = self._pending_action_approval_count(store)
            recent_action_outcomes = self._recent_action_outcome_views(store)
            notes = NotesRepository(store, Path(self.settings.database_path).parent / "notes").list_notes(limit=50)
            reminders = ReminderRepository(store, clock=self._clock).list_reminders(limit=50)
            note_workflows = NoteWorkflowRepository(store, Path(self.settings.database_path).parent / "notes", clock=self._clock).list_workflows(limit=50)
            reminder_worker = self._reminder_worker_view(store)
            db_path = Path(self.settings.database_path)
            database_bytes = sum(candidate.stat().st_size for candidate in
                                 (db_path, Path(str(db_path) + "-wal")) if candidate.exists())

        status_counts: dict[str, int] = {}
        for status in GoalStatus:
            status_counts[status.value] = 0
        for goal in goals_all:
            status_counts[goal.status.value] = status_counts.get(goal.status.value, 0) + 1
        for category in ("working", "episodic", "semantic", "procedural", "prospective", "self_state"):
            memory_by_category.setdefault(category, 0)
        for status in ("active", "contested", "superseded", "archived"):
            memory_by_status.setdefault(status, 0)
        for status in ("candidate", "approved", "rejected", "rolled_back"):
            skills_by_status.setdefault(status, 0)
        scheduler_counts = {
            "eligible": len(raw_scheduler.get("eligible_goal_ids") or []),
            "blocked": len(raw_scheduler.get("blocked_goal_ids") or []),
            "queued": status_counts.get("pending", 0) + status_counts.get("waiting", 0),
        }
        lifecycle = {
            "run": self._safe_run(raw_lifecycle.get("run")),
            "control": self._control_view(raw_lifecycle.get("control")),
            "lease": self._lease_view(raw_lifecycle.get("lease")),
            "supervisor": {"run": self._safe_run(raw_supervisor.get("run")),
                           "control": self._control_view(raw_supervisor.get("control")),
                           "lease": self._lease_view(raw_supervisor.get("lease")),
                           "checkpoint": self._safe_checkpoint(raw_supervisor.get("checkpoint")),
                           "observation_scope": observation_scope},
            "scheduler": {"run": self._safe_run(raw_scheduler.get("run")),
                          "control": self._control_view(raw_scheduler.get("control")),
                          "lease": self._lease_view(raw_scheduler.get("lease")),
                          "checkpoint": self._safe_checkpoint(raw_scheduler.get("checkpoint")),
                          **scheduler_counts},
            "model_health": self._safe_model_health(raw_lifecycle.get("model_health")),
        }
        goal_advancement = project_goal_advancement(
            goals_all, lifecycle, now=self._now())
        reflection_view = {
            "run": self._safe_run(reflection.get("run")),
            "lease": self._lease_view(reflection.get("lease")),
            "candidate_count": len(candidates_all),
            "cursor": self._safe_cursor(reflection.get("cursor")),
        }
        health_now = datetime.now(timezone.utc)
        generated_at = health_now.isoformat()
        supervisor_health = self._component_activity(
            lifecycle["supervisor"]["run"], lifecycle["supervisor"]["lease"], now=health_now)
        scheduler_health = self._component_activity(
            lifecycle["scheduler"]["run"], lifecycle["scheduler"]["lease"], now=health_now)
        autonomy_health = self._component_activity(lifecycle["run"], lifecycle["lease"], now=health_now)
        reflection_health = self._component_activity(reflection_view["run"], reflection_view["lease"], now=health_now)
        guardian_health = lifecycle["model_health"] or {}
        guardian_age = self._timestamp_age_seconds(guardian_health.get("checked_at"), now=health_now)
        if autonomy_health["activity"] == "stale":
            guardian_activity = "stale"
        elif autonomy_health["activity"] == "inactive":
            guardian_activity = "inactive"
        elif guardian_age is None or guardian_age > max(60, int(self.settings.model_health_interval * 3)):
            guardian_activity = "stale" if autonomy_health["activity"] in {"active", "paused"} else "unknown"
        else:
            guardian_activity = "active" if autonomy_health["activity"] == "active" else "paused"
        model_live = self._live_model_health(raw_lifecycle.get("model_health"))
        goal_by_id = {goal.goal_id: goal for goal in goals_all}
        scheduler_run = raw_scheduler.get("run") if type(raw_scheduler.get("run")) is dict else {}
        scheduler_checkpoint = raw_scheduler.get("checkpoint") if type(raw_scheduler.get("checkpoint")) is dict else {}
        safe_scheduler_checkpoint = lifecycle["scheduler"]["checkpoint"] or {}
        last_dispatch = safe_scheduler_checkpoint.get("last_dispatch")
        if type(last_dispatch) is dict:
            last_dispatch = {**last_dispatch,
                "goal_id": safe_scheduler_checkpoint.get("goal_id"),
                "completed_at": safe_scheduler_checkpoint.get("completed_at")}
        current_goal_id = scheduler_run.get("current_goal_id") if scheduler_run.get("status") == "dispatching" else None
        last_goal_id = scheduler_checkpoint.get("goal_id")
        runtime_health = {
            "snapshot_at": generated_at,
            "data_updated_at": last_event_row["occurred_at"] if last_event_row else None,
            "latest_event_sequence": latest,
            "pending_action_approvals": pending_action_approval_count,
            "components": {
                "autonomy": autonomy_health,
                "supervisor": supervisor_health,
                "scheduler": scheduler_health,
                "reflection": reflection_health,
                "model_guardian": {"status": guardian_health.get("status"),
                    "activity": guardian_activity, "updated_at": guardian_health.get("checked_at"),
                    "heartbeat_at": guardian_health.get("checked_at"),
                    "heartbeat_age_seconds": guardian_age},
                "runtime": {"status": scheduler_run.get("status"),
                    "activity": ("active" if scheduler_run.get("status") == "dispatching"
                                 and scheduler_health["activity"] == "active"
                                 else "stale" if scheduler_run.get("status") == "dispatching"
                                 and scheduler_health["activity"] == "stale"
                                 else "waiting" if scheduler_run.get("status") in {"running", "idle", "resting"}
                                 and scheduler_health["activity"] == "active"
                                 else "inactive" if scheduler_health["activity"] == "inactive"
                                 else "unknown"),
                    "updated_at": scheduler_run.get("updated_at"),
                    "heartbeat_at": raw_scheduler.get("lease", {}).get("heartbeat_at")
                    if type(raw_scheduler.get("lease")) is dict else None,
                    "heartbeat_age_seconds": scheduler_health.get("heartbeat_age_seconds")},
            },
            "current_target": self._goal_budget_view(goal_by_id.get(current_goal_id)),
            "last_target": self._goal_budget_view(goal_by_id.get(last_goal_id)),
            "last_dispatch": last_dispatch,
            "last_error": self._latest_runtime_error(
                raw_lifecycle, raw_supervisor, raw_scheduler,
                raw_supervisor.get("checkpoint"), scheduler_checkpoint),
        }
        expires_soon = [entry for entry in (lifecycle["lease"], lifecycle["supervisor"]["lease"],
                                             lifecycle["scheduler"]["lease"], reflection_view["lease"])
                        if entry["active"] and entry["seconds_until_expiry"] is not None
                        and entry["seconds_until_expiry"] <= 30]
        heartbeat_stale = []
        for name, lease in (("autonomy", lifecycle["lease"]), ("supervisor", lifecycle["supervisor"]["lease"]),
                            ("scheduler", lifecycle["scheduler"]["lease"])):
            stamp = lease.get("heartbeat_at")
            try:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds()
                if lease["active"] and age > 60:
                    heartbeat_stale.append(name)
            except (TypeError, ValueError):
                if lease["active"]:
                    heartbeat_stale.append(name)
        alerts = []
        if lifecycle["run"].get("status") == "faulted": alerts.append({"code": "lifecycle_fault", "severity": "critical"})
        if heartbeat_stale: alerts.append({"code": "stale_heartbeat", "severity": "warning", "components": heartbeat_stale})
        if expires_soon: alerts.append({"code": "lease_near_expiry", "severity": "warning", "count": len(expires_soon)})
        if pending_action_reviews: alerts.append({"code": "pending_action_review", "severity": "warning", "count": pending_action_reviews})
        active_component_lease = any(entry["active"] for entry in
                                     (lifecycle["lease"], lifecycle["supervisor"]["lease"],
                                      lifecycle["scheduler"]["lease"], reflection_view["lease"]))
        if ((lifecycle["run"].get("status") == "stopped"
             or (lifecycle["control"] or {}).get("command") == "stop")
                and active_component_lease):
            alerts.append({"code": "stop_incomplete", "severity": "warning"})
        if (lifecycle["run"].get("status") == "faulted"
                or lifecycle["supervisor"]["run"].get("status") == "faulted"
                or lifecycle["scheduler"]["run"].get("status") == "faulted"
                or any(worker.get("outcome") == "failed" for worker in lifecycle["run"]["workers"].values()
                       if isinstance(worker, dict))):
            alerts.append({"code": "worker_fault", "severity": "critical"})
        if lifecycle["model_health"] and lifecycle["model_health"].get("status") in {"unhealthy", "restart_failed"}:
            alerts.append({"code": "model_health_fault", "severity": "warning"})
        if suggestion_queue["queued_count"] and not suggestion_queue["quiet_active"]:
            alerts.append({"code": "pending_candidate_review", "severity": "info",
                           "count": suggestion_queue["queued_count"]})
        return {
            "schema_version": 1,
            "modules": self._module_catalog(lifecycle["run"].get("status")),
            "generated_at": generated_at,
            "project": {
                "name": "Autonomous AI Control",
                "database": None,
                "database_available": True,
                "model_name": self.settings.model_name,
                "cloud_enabled": self.settings.cloud_model_enabled,
                "reflection_enabled": self.settings.reflection_enabled,
                "autorestart_enabled": self.settings.model_autorestart_enabled,
            },
            "configuration": {"model_configured": bool(self.settings.model_url and self.settings.model_name),
                              "cloud_enabled": self.settings.cloud_model_enabled,
                              "cloud_daily_token_budget": self.settings.cloud_daily_token_budget,
                              "cloud_daily_request_budget": self.settings.cloud_daily_request_budget,
                              "reflection_enabled": self.settings.reflection_enabled,
                              "reflection_min_events": self.settings.reflection_min_events,
                              "readonly_internal_goals_enabled": self.settings.autonomous_readonly_goals_enabled,
                              "readonly_internal_goals_daily_limit": self.settings.autonomous_readonly_goals_daily_limit,
                              "persist_observation_text": self.settings.persist_observation_text},
            "model_live": model_live,
            "conversation_profile": conversation_profile,
            "runtime_health": runtime_health,
            "lifecycle": lifecycle,
            "reflection": reflection_view,
            "goals": goals,
            "goal_advancement": goal_advancement,
            "goal_status_counts": status_counts,
            "goal_total": len(goals_all),
            "goal_list_truncated": len(goals_all) > len(goals),
            "reflection_candidates": candidates,
            "supervisor_candidates": supervisor_candidates,
            "supervisor_candidate_count": len(supervisor_candidates_all),
            "suggestion_queue": suggestion_queue,
            "pending_action_approvals": pending_action_approvals,
            "recent_action_outcomes": recent_action_outcomes,
            "notes": notes,
            "reminders": reminders,
            "note_workflows": note_workflows,
            "reminder_worker": reminder_worker,
            "events": events,
            "alerts": alerts,
            "memory": {"by_category": memory_by_category, "by_status": memory_by_status,
                       "total": memory_count, "active_or_contested": active_memory_count,
                       "confidence": {"average": confidence[0], "minimum": confidence[1], "maximum": confidence[2]}},
            "skills": {"by_status": skills_by_status,
                      "version_count": sum(skills_by_status.values()),
                       "skill_count": skill_count},
            "model": {"persisted": lifecycle["model_health"],
                      "configured": bool(self.settings.model_url and self.settings.model_name),
                      "restart_policy": {"enabled": self.settings.model_autorestart_enabled,
                                         "failure_threshold": self.settings.model_restart_failure_threshold,
                                         "daily_limit": self.settings.model_restart_daily_limit,
                                         "cooldown_seconds": self.settings.model_restart_cooldown,
                                         "health_timeout_seconds": self.settings.model_health_timeout}},
            "storage": {"database_bytes": database_bytes, "event_count": event_count,
                        "latest_sequence": latest,
                        "latest_event_at": last_event_row["occurred_at"] if last_event_row else None},
            "metrics": {
                "event_count": event_count,
                "state_count": state_count,
                "memory_count": memory_count,
                "active_memory_count": active_memory_count,
                "goal_count": len(goals_all),
                "candidate_count": len(candidates_all) + len(supervisor_candidates_all),
                "pending_action_reviews": pending_action_reviews,
                "pending_action_approvals": pending_action_approval_count,
            },
            "capabilities": {
                "can_start_autonomy": False,
                "can_start_model": False,
            },
        }

    @staticmethod
    def _safe_checkpoint(value: Any) -> dict[str, Any] | None:
        if not isinstance(value, dict): return None
        # Expose bounded counters and timestamps only. Checkpoints can contain
        # model summaries, event content, tool arguments, or action values.
        result = {}
        for key in ("run_id", "goal_id", "status", "updated_at", "completed_at", "last_processed_at",
                    "pending_event_id", "processed_events", "dispatches", "goal_priority"):
            item = value.get(key)
            if key == "status":
                result[key] = item if isinstance(item, str) and item in {
                    "pending", "running", "monitoring", "processing", "analysis_failed",
                    "interrupted", "completed", "failed", "idle", "dispatching"} else None
            elif (isinstance(item, (str, int, float)) and not isinstance(item, bool)) or item is None:
                result[key] = item
        dispatch_result = value.get("result")
        if isinstance(dispatch_result, dict):
            result["last_dispatch"] = {
                "status": dispatch_result.get("status") if isinstance(dispatch_result.get("status"), str) and dispatch_result.get("status") in {
                    "completed", "failed", "paused", "budget_exhausted", "awaiting_confirmation"} else None,
                "cycles_used": dispatch_result.get("cycles_used")
                if isinstance(dispatch_result.get("cycles_used"), int) else None,
                "tool_calls_used": dispatch_result.get("tool_calls_used")
                if isinstance(dispatch_result.get("tool_calls_used"), int) else None,
                "termination_reason": dispatch_result.get("termination_reason")
                if isinstance(dispatch_result.get("termination_reason"), str) and dispatch_result.get("termination_reason") in {
                    "completed", "max_cycles", "max_tool_calls", "awaiting_confirmation",
                    "manual_action_review_required", "external_stop", "deadline_reached"} else None}
        return result

    @staticmethod
    def _safe_cursor(value: Any) -> dict[str, Any] | None:
        if not isinstance(value, dict): return None
        return {key: value.get(key) for key in ("last_sequence", "pending_count", "updated_at")}

    @staticmethod
    def _safe_model_health(value: Any) -> dict[str, Any] | None:
        if not isinstance(value, dict): return None
        status = value.get("status")
        error_code = value.get("error_code")
        return {"status": status if isinstance(status, str) and status in {
                    "healthy", "unhealthy", "restart_started", "restart_failed"} else None,
                "checked_at": value.get("checked_at") if isinstance(value.get("checked_at"), str) else None,
                "consecutive_failures": value.get("consecutive_failures")
                if isinstance(value.get("consecutive_failures"), int) else None,
                "error_code": error_code if isinstance(error_code, str)
                and re.fullmatch(r"[a-z0-9_]{1,40}", error_code) else None,
                "restart_enabled": value.get("restart_enabled")
                if isinstance(value.get("restart_enabled"), bool) else None,
                "restart_day": value.get("restart_day") if isinstance(value.get("restart_day"), str) else None,
                "restart_count": value.get("restart_count")
                if isinstance(value.get("restart_count"), int) else None,
                "last_restart_at": value.get("last_restart_at")
                if isinstance(value.get("last_restart_at"), str) else None}

    def action(self, data: dict[str, Any]) -> dict[str, Any]:
        action = data.get("action")
        if isinstance(action, str) and action in DENIED_ACTIONS:
            raise DashboardActionError("action_not_allowed", HTTPStatus.FORBIDDEN)
        if action == "goal_create_preview":
            required = {"action", "request_id", "goal_id", "title", "kind", "priority",
                        "max_cycles", "max_tool_calls", "deadline_at"}
            self._require_exact_fields(data, required)
            request_id = self._canonical_request_id(data["request_id"])
            deadline, normalized = self._validated_goal_create(data)
            del deadline
            digest = self._goal_create_confirmation_digest(request_id, normalized)
            issued_at = self._now()
            expires_at = issued_at + timedelta(seconds=60)
            claims = {"purpose": "goal_create", "request_id": request_id,
                      "payload_digest": digest,
                      "issued_at": issued_at.isoformat(timespec="microseconds"),
                      "expires_at": expires_at.isoformat(timespec="microseconds"),
                      "nonce": secrets.token_urlsafe(18)}
            confirmation_token = self._sign_goal_create_confirmation(claims)
            return {"request_id": request_id, "summary": normalized,
                    "issued_at": claims["issued_at"], "expires_at": claims["expires_at"],
                    "confirmation_token": confirmation_token}
        if action == "goal_receipt_lookup":
            self._require_exact_fields(data, {"action", "request_id"})
            request_id = self._canonical_request_id(data["request_id"])
            return self.lookup_goal_receipt(request_id)
        if action == "autonomy_receipt_lookup":
            self._require_exact_fields(data, {"action", "request_id"})
            request_id = self._canonical_request_id(data["request_id"])
            return self.lookup_lifecycle_receipt(request_id)
        if action == "supervisor_receipt_lookup":
            self._require_exact_fields(data, {"action", "request_id"})
            request_id = self._canonical_request_id(data["request_id"])
            return self.lookup_supervisor_receipt(request_id)
        if action == "observation_scope_receipt_lookup":
            self._require_exact_fields(data, {"action", "request_id"})
            request_id = self._canonical_request_id(data["request_id"])
            with SQLiteStore(self.settings.database_path) as store:
                manager = ObservationScopeStore(store)
                result = manager.lookup_receipt(request_id)
                result["current_scope"] = manager.get_policy().public_view()
            return result
        if action == "conversation_profile_read":
            self._require_exact_fields(data, {"action"})
            with SQLiteStore(self.settings.database_path) as store:
                return ConversationProfileStore(store).get().public_view()
        if action == "conversation_profile_receipt_lookup":
            self._require_exact_fields(data, {"action", "request_id"})
            request_id = self._canonical_request_id(data["request_id"])
            with SQLiteStore(self.settings.database_path) as store:
                manager = ConversationProfileStore(store)
                result = manager.lookup_receipt(request_id)
                result["current_profile"] = manager.get().safe_summary()
            return result
        if action == "suggestion_receipt_lookup":
            self._require_exact_fields(data, {"action", "request_id"})
            request_id = self._canonical_request_id(data["request_id"])
            with SQLiteStore(self.settings.database_path) as store:
                manager = ProactiveInbox(store, clock=self._clock)
                result = manager.lookup_receipt(request_id)
                result["current_settings"] = manager.settings()
            return result
        lifecycle_actions = {"autonomy_pause", "autonomy_resume", "autonomy_stop"}
        supervisor_actions = {"supervisor_pause", "supervisor_resume"}
        scope_actions = {"observation_scope_update"}
        profile_actions = {"conversation_profile_update"}
        suggestion_actions = {"suggestion_snooze", "suggestion_reject",
                              "suggestion_feedback",
                              "suggestion_quiet", "suggestion_quiet_clear"}
        goal_actions = {"goal_create", "goal_pause", "goal_resume", "goal_cancel", "goal_wake"}
        if (not isinstance(action, str)
                or action not in goal_actions | lifecycle_actions | supervisor_actions
                | scope_actions | profile_actions | suggestion_actions):
            raise DashboardActionError("action_not_allowed", HTTPStatus.FORBIDDEN)

        try:
            request_id = self._canonical_request_id(data.get("request_id"))
            if action in suggestion_actions:
                if action in {"suggestion_snooze", "suggestion_reject",
                              "suggestion_feedback"}:
                    required = {"action", "request_id", "candidate_id",
                                "expected_candidate_version"}
                    if action == "suggestion_snooze":
                        required.add("duration_seconds")
                    if action == "suggestion_feedback":
                        required.add("rating")
                    self._require_exact_fields(data, required)
                    if (not isinstance(data["candidate_id"], str)
                            or not SUGGESTION_CANDIDATE_ID.fullmatch(data["candidate_id"])):
                        raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
                    with SQLiteStore(self.settings.database_path) as store:
                        inbox = ProactiveInbox(store, clock=self._clock)
                        if action == "suggestion_feedback":
                            return inbox.feedback_checked(
                                request_id=request_id,
                                candidate_id=data["candidate_id"],
                                expected_candidate_version=data["expected_candidate_version"],
                                rating=data["rating"])
                        return inbox.decide_checked(
                            action=action.removeprefix("suggestion_"), request_id=request_id,
                            candidate_id=data["candidate_id"],
                            expected_candidate_version=data["expected_candidate_version"],
                            duration_seconds=data.get("duration_seconds"))
                required = {"action", "request_id", "expected_version"}
                if action == "suggestion_quiet":
                    required.add("duration_seconds")
                self._require_exact_fields(data, required)
                with SQLiteStore(self.settings.database_path) as store:
                    return ProactiveInbox(store, clock=self._clock).set_quiet_checked(
                        request_id=request_id, expected_version=data["expected_version"],
                        duration_seconds=(data["duration_seconds"]
                                          if action == "suggestion_quiet" else None))
            if action in profile_actions:
                required = {"action", "request_id", "expected_version", "profile", "confirmed"}
                self._require_exact_fields(data, required)
                with SQLiteStore(self.settings.database_path) as store:
                    return ConversationProfileStore(store).replace_checked(
                        request_id=request_id, expected_version=data["expected_version"],
                        profile=data["profile"], confirmed=data["confirmed"])
            if action in scope_actions:
                required = {"action", "request_id", "expected_version",
                            "default_action", "rules", "confirmed"}
                self._require_exact_fields(data, required)
                with SQLiteStore(self.settings.database_path) as store:
                    return ObservationScopeStore(store).replace_checked(
                        request_id=request_id,
                        expected_version=data["expected_version"],
                        default_action=data["default_action"],
                        rules=data["rules"], confirmed=data["confirmed"])
            if action in supervisor_actions:
                required = {"action", "request_id", "expected_run_id", "expected_status"}
                self._require_exact_fields(data, required)
                if (not isinstance(data["expected_run_id"], str)
                        or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", data["expected_run_id"])
                        or data["expected_status"] not in {"monitoring", "paused"}):
                    raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
                with SQLiteStore(self.settings.database_path) as store:
                    result = request_supervisor_control_checked(
                        store, action.removeprefix("supervisor_"), request_id=request_id,
                        expected_run_id=data["expected_run_id"],
                        expected_status=data["expected_status"])
                return self._lifecycle_operation_view(result)
            if action in lifecycle_actions:
                required = {"action", "request_id", "expected_run_id", "expected_status"}
                if action == "autonomy_stop":
                    required.add("confirmation")
                self._require_exact_fields(data, required)
                if (not isinstance(data["expected_run_id"], str)
                        or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", data["expected_run_id"])
                        or not isinstance(data["expected_status"], str)
                        or data["expected_status"] not in {"running", "paused", "stopped", "faulted"}):
                    raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
                if action == "autonomy_stop" and data["confirmation"] != f"STOP {data['expected_run_id']}":
                    raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
                with SQLiteStore(self.settings.database_path) as store:
                    result = request_autonomy_control_checked(
                        store, action.removeprefix("autonomy_"), request_id=request_id,
                        expected_run_id=data["expected_run_id"],
                        expected_status=data["expected_status"])
                return self._lifecycle_operation_view(result)
            if action == "goal_create":
                required = {"action", "request_id", "goal_id", "title", "kind", "priority",
                            "max_cycles", "max_tool_calls", "deadline_at",
                            "confirmation_token", "confirmed"}
                self._require_exact_fields(data, required)
                deadline, normalized = self._validated_goal_create(data)
                digest = self._goal_create_confirmation_digest(request_id, normalized)
                if data["confirmed"] is not True:
                    raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
                self._verify_goal_create_confirmation(
                    data.get("confirmation_token"), request_id=request_id,
                    payload_digest=digest)
                with SQLiteStore(self.settings.database_path) as store:
                    result = GoalManager(store).create_checked(
                        data["goal_id"], data["title"], request_id=data["request_id"],
                        kind=GoalKind(data["kind"]), priority=data["priority"],
                        max_cycles=data["max_cycles"], max_tool_calls=data["max_tool_calls"],
                        deadline_at=deadline)
            else:
                required = {"action", "request_id", "goal_id", "expected_version", "expected_status"}
                if action in {"goal_resume", "goal_cancel", "goal_wake"}:
                    required.add("confirmation")
                self._require_exact_fields(data, required)
                if (not isinstance(data["goal_id"], str)
                        or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", data["goal_id"])
                        or isinstance(data["expected_version"], bool)
                        or not isinstance(data["expected_version"], int)
                        or data["expected_version"] < 1
                        or not isinstance(data["expected_status"], str)
                        or data["expected_status"] not in {status.value for status in GoalStatus}):
                    raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
                if action in {"goal_resume", "goal_cancel", "goal_wake"}:
                    verb = {"goal_resume": "RESUME", "goal_cancel": "CANCEL", "goal_wake": "WAKE"}[action]
                    expected_confirmation = f"{verb} goal {data['goal_id']}"
                    if data["confirmation"] != expected_confirmation:
                        raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
                with SQLiteStore(self.settings.database_path) as store:
                    manager = GoalManager(store)
                    checked = {"request_id": data["request_id"],
                               "expected_version": data["expected_version"],
                               "expected_status": data["expected_status"]}
                    method = {"goal_pause": manager.pause_checked,
                              "goal_resume": manager.resume_checked,
                              "goal_cancel": manager.cancel_checked,
                              "goal_wake": manager.wake_checked}[action]
                    if action == "goal_resume":
                        result = method(data["goal_id"], human_confirmed=True, **checked)
                    else:
                        result = method(data["goal_id"], **checked)
            return self._goal_operation_view(result)
        except DashboardActionError:
            raise
        except GoalControlInvalidRequest as exc:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST) from exc
        except KeyError as exc:
            raise DashboardActionError("not_found", HTTPStatus.NOT_FOUND) from exc
        except GoalControlPreconditionFailed as exc:
            raise DashboardActionError("state_conflict", HTTPStatus.CONFLICT) from exc
        except GoalControlInvalidTransition as exc:
            raise DashboardActionError("invalid_transition", HTTPStatus.CONFLICT) from exc
        except GoalControlIdempotencyConflict as exc:
            raise DashboardActionError("idempotency_conflict", HTTPStatus.CONFLICT) from exc
        except GoalControlGoalIdConflict as exc:
            raise DashboardActionError("state_conflict", HTTPStatus.CONFLICT) from exc
        except AutonomyControlInvalidRequest as exc:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST) from exc
        except AutonomyControlPreconditionFailed as exc:
            raise DashboardActionError("precondition_failed", HTTPStatus.CONFLICT) from exc
        except AutonomyControlInvalidTransition as exc:
            raise DashboardActionError("invalid_transition", HTTPStatus.CONFLICT) from exc
        except AutonomyControlIdempotencyConflict as exc:
            raise DashboardActionError("idempotency_conflict", HTTPStatus.CONFLICT) from exc
        except SupervisorControlInvalidRequest as exc:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST) from exc
        except SupervisorControlPreconditionFailed as exc:
            raise DashboardActionError("precondition_failed", HTTPStatus.CONFLICT) from exc
        except SupervisorControlInvalidTransition as exc:
            raise DashboardActionError("invalid_transition", HTTPStatus.CONFLICT) from exc
        except SupervisorControlIdempotencyConflict as exc:
            raise DashboardActionError("idempotency_conflict", HTTPStatus.CONFLICT) from exc
        except ObservationScopeInvalidRequest as exc:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST) from exc
        except ObservationScopePreconditionFailed as exc:
            raise DashboardActionError("precondition_failed", HTTPStatus.CONFLICT) from exc
        except ObservationScopeIdempotencyConflict as exc:
            raise DashboardActionError("idempotency_conflict", HTTPStatus.CONFLICT) from exc
        except ConversationProfileInvalidRequest as exc:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST) from exc
        except ConversationProfilePreconditionFailed as exc:
            raise DashboardActionError("precondition_failed", HTTPStatus.CONFLICT) from exc
        except ConversationProfileIdempotencyConflict as exc:
            raise DashboardActionError("idempotency_conflict", HTTPStatus.CONFLICT) from exc
        except SuggestionControlInvalidRequest as exc:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST) from exc
        except SuggestionControlPreconditionFailed as exc:
            raise DashboardActionError("precondition_failed", HTTPStatus.CONFLICT) from exc
        except SuggestionControlIdempotencyConflict as exc:
            raise DashboardActionError("idempotency_conflict", HTTPStatus.CONFLICT) from exc
        except Exception as exc:
            raise DashboardActionError("internal_error", HTTPStatus.INTERNAL_SERVER_ERROR) from exc

    @staticmethod
    def _require_exact_fields(data: dict[str, Any], required: set[str]) -> None:
        if set(data) != required:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)

    @staticmethod
    def _canonical_request_id(value: Any) -> str:
        if not isinstance(value, str):
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
        try:
            parsed = UUID(value)
        except (ValueError, AttributeError, TypeError) as exc:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST) from exc
        if str(parsed) != value:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
        return value

    @staticmethod
    def _normalized_goal_create(data: dict[str, Any], deadline: datetime | None) -> dict[str, Any]:
        return {
            "goal_id": data["goal_id"],
            "title": data["title"],
            "kind": data["kind"],
            "priority": data["priority"],
            "max_cycles": data["max_cycles"],
            "max_tool_calls": data["max_tool_calls"],
            "deadline_at": deadline.isoformat(timespec="microseconds") if deadline else None,
        }

    @staticmethod
    def _goal_create_confirmation_digest(request_id: str, normalized: dict[str, Any]) -> str:
        canonical = json.dumps({"request_id": request_id, "summary": normalized},
                               ensure_ascii=False, sort_keys=True,
                               separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def _validated_goal_create(self, data: dict[str, Any]) -> tuple[datetime | None, dict[str, Any]]:
        deadline = self._parse_goal_deadline(data["deadline_at"])
        if (isinstance(data["priority"], bool) or not isinstance(data["priority"], int)
                or not 0 <= data["priority"] <= 100
                or isinstance(data["max_cycles"], bool) or not isinstance(data["max_cycles"], int)
                or not 1 <= data["max_cycles"] <= 10
                or isinstance(data["max_tool_calls"], bool)
                or not isinstance(data["max_tool_calls"], int)
                or not 0 <= data["max_tool_calls"] <= 5
                or not isinstance(data["kind"], str)
                or data["kind"] not in {kind.value for kind in GoalKind}
                or not isinstance(data["title"], str) or not data["title"].strip()
                or len(data["title"]) > 500
                or not isinstance(data["goal_id"], str)
                or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", data["goal_id"])):
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
        return deadline, self._normalized_goal_create(data, deadline)

    def _sign_goal_create_confirmation(self, claims: dict[str, Any]) -> str:
        payload = json.dumps(claims, sort_keys=True, separators=(",", ":")).encode("utf-8")
        encoded = base64.urlsafe_b64encode(payload).rstrip(b"=")
        signature = hmac.new(self._goal_create_confirmation_secret, encoded,
                             hashlib.sha256).digest()
        return (encoded + b"." + base64.urlsafe_b64encode(signature).rstrip(b"=")).decode("ascii")

    def _verify_goal_create_confirmation(self, token: Any, *, request_id: str,
                                         payload_digest: str, purpose: str = "goal_create") -> None:
        if not isinstance(token, str) or len(token) > 2048:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
        parts = token.split(".")
        if len(parts) != 2 or any(not re.fullmatch(r"[A-Za-z0-9_-]+", part) for part in parts):
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
        encoded = parts[0].encode("ascii")
        signature = self._b64url_decode(parts[1])
        expected_signature = hmac.new(self._goal_create_confirmation_secret, encoded,
                                      hashlib.sha256).digest()
        if signature is None or not hmac.compare_digest(signature, expected_signature):
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
        payload = self._b64url_decode(parts[0])
        try:
            claims = json.loads(payload.decode("utf-8")) if payload is not None else None
            if not isinstance(claims, dict) or set(claims) != {
                    "purpose", "request_id", "payload_digest", "issued_at", "expires_at", "nonce"}:
                raise ValueError("invalid confirmation claims")
            issued_at = datetime.fromisoformat(claims["issued_at"])
            expires_at = datetime.fromisoformat(claims["expires_at"])
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST) from exc
        token_digest = claims.get("payload_digest")
        if (claims.get("purpose") != purpose
                or claims.get("request_id") != request_id
                or not isinstance(token_digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", token_digest)
                or not hmac.compare_digest(token_digest, payload_digest)
                or not isinstance(claims.get("nonce"), str)
                or not claims["nonce"]
                or issued_at.tzinfo is None or issued_at.utcoffset() is None
                or expires_at.tzinfo is None or expires_at.utcoffset() is None):
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
        issued_at = issued_at.astimezone(timezone.utc)
        expires_at = expires_at.astimezone(timezone.utc)
        now = self._now()
        if (expires_at - issued_at != timedelta(seconds=60)
                or now < issued_at or now >= expires_at):
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)

    @staticmethod
    def _b64url_decode(value: str) -> bytes | None:
        try:
            padded = value + "=" * (-len(value) % 4)
            return base64.b64decode(padded, altchars=b"-_", validate=True)
        except (ValueError, TypeError):
            return None

    def lookup_goal_receipt(self, request_id: str) -> dict[str, Any]:
        """Read only the fixed dashboard goal receipt namespace for one UUID."""
        request_id = self._canonical_request_id(request_id)
        receipt_key = f"goal:dashboard-control-receipt:{request_id}"
        try:
            with SQLiteStore(self.settings.database_path) as store:
                receipt_state = store.get_state(receipt_key)
                if receipt_state is None:
                    return {"found": False, "request_id": request_id,
                            "action": None, "target_id": None, "result": None,
                            "status": None, "event_id": None, "current_goal": None}
                receipt = receipt_state[0]
                if not isinstance(receipt, dict):
                    raise ValueError("invalid receipt")
                action = receipt.get("action")
                target_id = receipt.get("target_id")
                result = receipt.get("result")
                status = receipt.get("status")
                event_id = receipt.get("event_id")
                if (receipt.get("request_id") != request_id
                        or action not in {"goal_create", "goal_pause", "goal_resume", "goal_cancel", "goal_wake"}
                        or not isinstance(target_id, str)
                        or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", target_id)
                        or result not in {"accepted", "no_op"}
                        or status not in {"accepted", "no_op"}
                        or event_id != request_id):
                    raise ValueError("inconsistent receipt")
                try:
                    goal = GoalManager(store).get(target_id)
                    current_goal = {"status": goal.status.value, "version": goal.version}
                except KeyError:
                    current_goal = None
                return {"found": True, "request_id": request_id,
                        "action": action, "target_id": target_id, "result": result,
                        "status": status, "event_id": event_id,
                        "current_goal": current_goal}
        except DashboardActionError:
            raise
        except Exception as exc:
            raise DashboardActionError("internal_error", HTTPStatus.INTERNAL_SERVER_ERROR) from exc

    def _parse_goal_deadline(self, value: Any) -> datetime | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST) from exc
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
        now = self._now()
        deadline = parsed.astimezone(timezone.utc)
        if not now + timedelta(minutes=5) <= deadline <= now + timedelta(days=30):
            raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
        return deadline

    @staticmethod
    def _goal_operation_view(result: dict[str, Any]) -> dict[str, Any]:
        state = {key: result.get(key) for key in (
            "goal_status", "version", "priority", "max_cycles", "cycles_used",
            "max_tool_calls", "tool_calls_used")}
        view = {"request_id": result.get("request_id"), "action": result.get("action"),
                "status": result.get("status"), "target_id": result.get("target_id"),
                "result": result.get("result", result.get("status")),
                "state": state, "event_id": result.get("event_id"),
                "receipt_id": result.get("receipt_id")}
        if result.get("original_status") is not None:
            view["original_status"] = result["original_status"]
        return view

    @staticmethod
    def _lifecycle_operation_view(result: dict[str, Any]) -> dict[str, Any]:
        state = result.get("state")
        if state not in {"pause_requested", "run_requested", "stop_requested",
                         "running", "paused", "stopped"}:
            state = None
        receipt = result.get("receipt") if isinstance(result.get("receipt"), dict) else {}
        return {"request_id": result.get("request_id"),
                "action": result.get("action"), "status": result.get("status"),
                "target_id": result.get("target_id"), "state": state,
                "event_id": result.get("event_id"),
                "receipt_id": result.get("receipt_id"),
                "receipt_status": receipt.get("status") if receipt.get("status") in {"accepted", "no_op"} else None}

    def lookup_lifecycle_receipt(self, request_id: str) -> dict[str, Any]:
        """Read only one canonical lifecycle-control receipt and safe live state."""
        request_id = self._canonical_request_id(request_id)
        receipt_key = f"autonomy:dashboard-control-receipt:{request_id}"
        try:
            with SQLiteStore(self.settings.database_path) as store:
                receipt_state = store.get_state(receipt_key)
                raw_lifecycle = autonomy_status(store)
                current = self._safe_lifecycle_receipt_snapshot(raw_lifecycle)
                if receipt_state is None:
                    return {"found": False, "request_id": request_id,
                            "action": None, "target_id": None, "status": None,
                            "state": None, "event_id": None, "receipt_id": None,
                            "current_lifecycle": current}
                receipt = receipt_state[0]
                if not isinstance(receipt, dict):
                    raise ValueError("invalid receipt")
                action = receipt.get("action")
                target_id = receipt.get("target_id")
                status = receipt.get("status")
                state = receipt.get("state")
                event_id = receipt.get("event_id")
                receipt_id = receipt.get("receipt_id")
                if (receipt.get("request_id") != request_id
                        or action not in {"autonomy_pause", "autonomy_resume", "autonomy_stop"}
                        or not isinstance(target_id, str)
                        or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", target_id)
                        or status not in {"accepted", "no_op"}
                        or state not in {"pause_requested", "run_requested", "stop_requested",
                                         "running", "paused", "stopped"}
                        or event_id != request_id or receipt_id != request_id):
                    raise ValueError("inconsistent lifecycle receipt")
                return {"found": True, "request_id": request_id,
                        "action": action, "target_id": target_id, "status": status,
                        "state": state, "event_id": event_id, "receipt_id": receipt_id,
                        "current_lifecycle": current}
        except DashboardActionError:
            raise
        except Exception as exc:
            raise DashboardActionError("internal_error", HTTPStatus.INTERNAL_SERVER_ERROR) from exc

    def lookup_supervisor_receipt(self, request_id: str) -> dict[str, Any]:
        """Read only one fixed supervisor-control receipt and safe current state."""
        request_id = self._canonical_request_id(request_id)
        receipt_key = f"supervisor:dashboard-control-receipt:{request_id}"
        try:
            with SQLiteStore(self.settings.database_path) as store:
                receipt_state = store.get_state(receipt_key)
                raw = supervisor_status(store)
                lease = self._lease_view(raw.get("lease"))
                current = {"run": self._safe_run(raw.get("run")),
                           "control": self._control_view(raw.get("control")),
                           "lease": {"owner_present": bool(lease.get("owner")),
                                     "run_id": lease.get("run_id"),
                                     "heartbeat_at": lease.get("heartbeat_at"),
                                     "expires_at": lease.get("expires_at"),
                                     "active": lease.get("active"),
                                     "seconds_until_expiry": lease.get("seconds_until_expiry")}}
                if receipt_state is None:
                    return {"found": False, "request_id": request_id,
                            "action": None, "target_id": None, "status": None,
                            "state": None, "event_id": None, "receipt_id": None,
                            "current_supervisor": current}
                receipt = receipt_state[0]
                if not isinstance(receipt, dict):
                    raise ValueError("invalid receipt")
                action = receipt.get("action")
                target_id = receipt.get("target_id")
                status = receipt.get("status")
                state = receipt.get("state")
                event_id = receipt.get("event_id")
                receipt_id = receipt.get("receipt_id")
                if (receipt.get("request_id") != request_id
                        or action not in {"supervisor_pause", "supervisor_resume"}
                        or not isinstance(target_id, str)
                        or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", target_id)
                        or status not in {"accepted", "no_op"}
                        or state not in {"pause_requested", "run_requested", "paused", "monitoring"}
                        or event_id != request_id or receipt_id != request_id):
                    raise ValueError("inconsistent supervisor receipt")
                return {"found": True, "request_id": request_id,
                        "action": action, "target_id": target_id, "status": status,
                        "state": state, "event_id": event_id,
                        "receipt_id": receipt_id, "current_supervisor": current}
        except DashboardActionError:
            raise
        except Exception as exc:
            raise DashboardActionError("internal_error", HTTPStatus.INTERNAL_SERVER_ERROR) from exc

    def _safe_lifecycle_receipt_snapshot(self, raw: dict[str, Any]) -> dict[str, Any]:
        run = raw.get("run") if isinstance(raw.get("run"), dict) else {}
        control = raw.get("control") if isinstance(raw.get("control"), dict) else {}
        lease = raw.get("lease") if isinstance(raw.get("lease"), dict) else {}
        safe_lease = self._lease_view(lease)
        run_id = run.get("run_id")
        control_run_id = control.get("run_id")
        lease_run_id = safe_lease["run_id"]
        control_request_id = control.get("request_id")
        if not isinstance(lease_run_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", lease_run_id):
            lease_run_id = None
        return {
            "run": {"run_id": run_id if isinstance(run_id, str)
                    and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", run_id) else None,
                    "status": run.get("status") if isinstance(run.get("status"), str)
                    and run.get("status") in {"running", "paused", "stopped", "faulted"} else None},
            "control": {"command": control.get("command") if isinstance(control.get("command"), str)
                        and control.get("command") in {"run", "pause", "stop"} else None,
                        "run_id": control_run_id if isinstance(control_run_id, str)
                        and re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", control_run_id) else None,
                        "request_id": control_request_id if isinstance(control_request_id, str)
                        and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                                         control_request_id) else None,
                        "requested_at": control.get("requested_at") if isinstance(control.get("requested_at"), str) else None},
            "lease": {"active": safe_lease["active"], "owner_present": bool(safe_lease["owner"]),
                      "run_id": lease_run_id, "expires_at": safe_lease["expires_at"]},
        }


class DashboardHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, address: tuple[str, int], service: DashboardService):
        self.service = service
        self.control_token = secrets.token_urlsafe(32)
        self._handler_slots = threading.BoundedSemaphore(16)
        self._handler_condition = threading.Condition()
        self._admission_open = True
        self._active_handlers: set[socket.socket] = set()
        super().__init__(address, DashboardHandler)

    def stop_admission(self) -> None:
        with self._handler_condition:
            self._admission_open = False
            self._handler_condition.notify_all()

    def process_request(self, request, client_address):
        with self._handler_condition:
            admitted = self._admission_open
        if not admitted:
            self.shutdown_request(request)
            return
        if not self._handler_slots.acquire(blocking=False):
            try:
                request.setblocking(False)
                request.send(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n"
                             b"Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n"
                             b"Connection: close\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        with self._handler_condition:
            if not self._admission_open:
                self._handler_slots.release()
                self.shutdown_request(request)
                return
            self._active_handlers.add(request)
        try:
            super().process_request(request, client_address)
        except Exception:
            self._handler_finished(request)
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._handler_finished(request)

    def _handler_finished(self, request: socket.socket) -> None:
        with self._handler_condition:
            if request in self._active_handlers:
                self._active_handlers.remove(request)
                self._handler_slots.release()
            self._handler_condition.notify_all()

    def drain_handlers(self, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._handler_condition:
            while self._active_handlers:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._handler_condition.wait(remaining)
            return True

    def abort_active_handlers(self) -> None:
        with self._handler_condition:
            active = tuple(self._active_handlers)
        for request in active:
            try:
                request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                request.close()
            except OSError:
                pass

    @property
    def active_handler_count(self) -> int:
        with self._handler_condition:
            return len(self._active_handlers)

    def server_close(self) -> None:
        self.stop_admission()
        super().server_close()

    def handle_error(self, request, client_address):
        # Never print handler tracebacks or exception text; conversation requests
        # can contain untrusted text and are deliberately absent from diagnostics.
        return


class DashboardServerHandle:
    """Own a Dashboard server thread and its service resources."""

    def __init__(self, settings: Settings, *, port: int = 8765,
                 conversation_adapter: ApprovedLocalConversationAdapter | None = None,
                 clipboard_capability=None):
        if not 1024 <= port <= 65535:
            raise ValueError("dashboard port must be between 1024 and 65535")
        self.service = DashboardService(settings, conversation_adapter=conversation_adapter,
                                         clipboard_capability=clipboard_capability)
        try:
            self.server = DashboardHTTPServer(("127.0.0.1", port), self.service)
        except BaseException:
            self.service.close()
            raise
        self._thread: threading.Thread | None = None
        self._closed = False
        self._lifecycle_lock = threading.Lock()

    @property
    def port(self) -> int:
        return self.server.server_port

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._closed or self._thread is not None:
                raise RuntimeError("dashboard handle cannot be started")
            self._thread = threading.Thread(target=self.server.serve_forever,
                kwargs={"poll_interval": 0.25}, name="autonomous-ai-dashboard", daemon=True)
            self._thread.start()

    def set_clipboard_capability(self, capability) -> None:
        """Install the narrow bridge before start; never replace a live capability."""
        with self._lifecycle_lock:
            if (self._closed or self._thread is not None
                    or self.service.clipboard_capability is not None
                    or not DashboardService.valid_clipboard_capability(capability)):
                raise RuntimeError("clipboard capability cannot be installed")
            self.service.clipboard_capability = capability

    def wait(self, timeout: float) -> bool:
        thread = self._thread
        if thread is None:
            return True
        thread.join(max(0.0, timeout))
        return not thread.is_alive()

    def shutdown(self) -> None:
        self.server.stop_admission()
        if self._thread is not None and self._thread.is_alive():
            self.server.shutdown()

    def drain(self, timeout: float) -> bool:
        return self.server.drain_handlers(timeout)

    def abort_handlers(self) -> None:
        self.server.abort_active_handlers()

    def close(self) -> None:
        with self._lifecycle_lock:
            if self._closed:
                return
            self._closed = True
        try:
            self.server.server_close()
        finally:
            self.service.close()


def create_dashboard_handle(settings: Settings, *, port: int = 8765,
                            conversation_adapter: ApprovedLocalConversationAdapter | None = None,
                            clipboard_capability=None
                            ) -> DashboardServerHandle:
    """Create an unstarted Dashboard handle for an owning application host."""
    return DashboardServerHandle(settings, port=port,
                                 conversation_adapter=conversation_adapter,
                                 clipboard_capability=clipboard_capability)


class DashboardHandler(BaseHTTPRequestHandler):
    server: DashboardHTTPServer
    _MAXLINE = 2049
    _MAXHEADERS = 33

    def setup(self):
        super().setup()
        self._request_timer = None

    def handle(self) -> None:
        self.close_connection = True
        while True:
            self._arm_request_deadline(5.0)
            try:
                self.handle_one_request()
            finally:
                self._cancel_request_deadline()
            if self.close_connection:
                break

    def _arm_request_deadline(self, seconds: float) -> None:
        self._cancel_request_deadline()
        sock = self.connection
        self._request_timer = threading.Timer(seconds, self._expire_connection, args=(sock,))
        self._request_timer.daemon = True
        self._request_timer.start()

    def _cancel_request_deadline(self) -> None:
        timer = getattr(self, "_request_timer", None)
        if timer is not None:
            timer.cancel()
            self._request_timer = None

    @staticmethod
    def _expire_connection(sock) -> None:
        try: sock.shutdown(socket.SHUT_RDWR)
        except OSError: pass

    def handle_one_request(self) -> None:
        # BaseHTTPRequestHandler reads up to 64 KiB before parse_request. Read
        # the smaller contract limit directly so that oversized lines are
        # rejected before the stdlib parser receives them.
        try:
            self.raw_requestline = self.rfile.readline(2049)
            if len(self.raw_requestline) > 2048:
                self.requestline = ""
                self.request_version = ""
                self.command = ""
                self.send_error(HTTPStatus.REQUEST_URI_TOO_LONG)
                return
            if not self.raw_requestline:
                self.close_connection = True
                return
            if not self.parse_request():
                return
            method = getattr(self, "do_" + self.command, None)
            if method is None:
                self.send_error(HTTPStatus.NOT_IMPLEMENTED,
                                "Unsupported method (%r)" % self.command)
                return
            method()
            self.wfile.flush()
        except TimeoutError:
            self.close_connection = True
        except OSError:
            self.close_connection = True

    def log_message(self, format: str, *args: Any) -> None:
        # Request logging is disabled so paths, headers and malformed request
        # fragments can never capture conversation material or control tokens.
        return

    def send_error(self, code, message=None, explain=None):
        raw = getattr(self, "raw_requestline", b"")
        if (any(prefix in raw for prefix in (b"/api/conversation", b"/api/notes", b"/api/reminders", b"/api/note-workflows"))
                or getattr(self, "path", "").startswith(("/api/conversation", "/api/notes", "/api/reminders", "/api/note-workflows"))):
            self.close_connection = True
            try:
                self._bounded_reply(code if 400 <= int(code) <= 599 else HTTPStatus.BAD_REQUEST,
                                    {"ok": False, "error": {"code": "invalid_request"}})
            except (OSError, TimeoutError):
                self._expire_connection(self.connection)
            return
        if b"/api/candidates/" in raw or getattr(self, "path", "").startswith("/api/candidates/"):
            self.close_connection = True
            try:
                self._bounded_reply(HTTPStatus.NOT_FOUND,
                                    {"ok": False, "error": {"code": "not_found"}})
            except (OSError, TimeoutError):
                self._expire_connection(self.connection)
            return
        if (b"/api/actions/decision" in raw
                or urlparse(getattr(self, "path", "")).path.startswith("/api/actions/decision")):
            self.close_connection = True
            try:
                self._bounded_reply(HTTPStatus.NOT_FOUND,
                                    {"ok": False, "error": "not_found"})
            except (OSError, TimeoutError):
                self._expire_connection(self.connection)
            return
        return super().send_error(code, message, explain)

    def parse_request(self) -> bool:
        raw_line = getattr(self, "raw_requestline", b"")
        if len(raw_line) > 2048:
            self.send_error(HTTPStatus.REQUEST_URI_TOO_LONG)
            return False
        # Read and bound each wire header before http.client's parser allocates
        # the parsed header collection. Body bytes remain unread in the socket.
        original_rfile = self.rfile
        block = bytearray()
        count = 0
        while True:
            line = original_rfile.readline(2049)
            if not line:
                self.send_error(HTTPStatus.BAD_REQUEST)
                return False
            if len(line) > 2048:
                self.send_error(HTTPStatus.REQUEST_HEADER_FIELDS_TOO_LARGE)
                return False
            if line == b"\r\n":
                if len(block) + len(line) > 8192:
                    self.send_error(HTTPStatus.REQUEST_HEADER_FIELDS_TOO_LARGE)
                    return False
                block.extend(line)
                break
            count += 1
            if (count > 32 or len(block) + len(line) > 8192
                    or line[:1] in b" \t" or not line.endswith(b"\r\n")
                    or b":" not in line or any(byte < 32 and byte != 9 for byte in line[:-2])):
                self.send_error(HTTPStatus.REQUEST_HEADER_FIELDS_TOO_LARGE)
                return False
            name = line.split(b":", 1)[0]
            if not name or not re.fullmatch(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name):
                self.send_error(HTTPStatus.BAD_REQUEST)
                return False
            block.extend(line)
            if len(block) > 8192:
                self.send_error(HTTPStatus.REQUEST_HEADER_FIELDS_TOO_LARGE)
                return False
        self.rfile = io.BytesIO(bytes(block))
        try:
            ok = super().parse_request()
        finally:
            self.rfile = original_rfile
            # The initial deadline covers request line and headers only. A
            # conversation body arms its own deadline at the read site.
            self._cancel_request_deadline()
        return ok

    def _bounded_send(self, data: bytes) -> None:
        if len(data) > 262_500:
            raise OSError("response bound")
        deadline = time.monotonic() + 5.0
        sock = self.connection
        sock.setblocking(False)
        offset = 0
        while offset < len(data):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("write deadline")
            _read, writable, _error = select.select([], [sock], [], remaining)
            if not writable:
                raise TimeoutError("write deadline")
            sent = sock.send(data[offset:])
            if sent <= 0:
                raise OSError("connection closed")
            offset += sent

    def _bounded_reply(self, status: int | HTTPStatus, value: Any) -> None:
        body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._bounded_response(status, "application/json; charset=utf-8", body)

    def _bounded_response(self, status: int | HTTPStatus, content_type: str, body: bytes) -> None:
        if len(body) > 262_144:
            raise OSError("response bound")
        phrase = HTTPStatus(status).phrase
        headers = (f"HTTP/1.1 {int(status)} {phrase}\r\n"
                   f"Content-Type: {content_type}\r\nContent-Length: {len(body)}\r\n"
                   "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n"
                   "X-Frame-Options: DENY\r\nReferrer-Policy: no-referrer\r\n"
                   "Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'\r\n"
                   "Connection: close\r\n\r\n").encode("ascii")
        self._bounded_send(headers + body)

    def _conversation_error(self, exc: ConversationError) -> None:
        code = exc.code
        status = (HTTPStatus.REQUEST_ENTITY_TOO_LARGE if code == "request_too_large" else
                  HTTPStatus.BAD_REQUEST if code == "invalid_request" else
                  HTTPStatus.CONFLICT if code in {"session_busy", "idempotency_conflict", "session_expired",
                    "service_paused", "service_stopped", "request_cancelled", "turn_limit_reached"} else
                  HTTPStatus.TOO_MANY_REQUESTS if code in {"rate_limited", "reset_rate_limited"} else
                  HTTPStatus.SERVICE_UNAVAILABLE)
        self._bounded_reply(status, {"ok": False, "error": {"code": code}})

    def _conversation_auth(self, *, post: bool) -> bool:
        expected_host = f"127.0.0.1:{self.server.server_port}"
        hosts = self.headers.get_all("Host", [])
        tokens = self.headers.get_all("X-Control-Token", [])
        origins = self.headers.get_all("Origin", [])
        origin = f"http://127.0.0.1:{self.server.server_port}"
        if len(hosts) != 1 or hosts[0] != expected_host or len(tokens) != 1:
            return False
        if not _constant_time_token_matches(tokens[0], self.server.control_token):
            return False
        if post:
            return len(origins) == 1 and origins[0] == origin
        return not origins or (len(origins) == 1 and origins[0] == origin)

    def _conversation_auth_failure(self, *, post: bool) -> str:
        origins = self.headers.get_all("Origin", [])
        expected = f"http://127.0.0.1:{self.server.server_port}"
        if (post and (len(origins) != 1 or origins[0] != expected)) or (
                not post and origins and (len(origins) != 1 or origins[0] != expected)):
            return "invalid_origin"
        return "invalid_token"

    def _read_conversation_json(self, limit: int) -> dict:
        lengths = self.headers.get_all("Content-Length", [])
        types = self.headers.get_all("Content-Type", [])
        if (len(lengths) != 1 or len(types) != 1
                or self.headers.get_all("Transfer-Encoding", [])
                or types[0].strip().lower() != "application/json"):
            raise ConversationError("invalid_request")
        if not lengths[0].isascii() or not lengths[0].isdigit():
            raise ConversationError("invalid_request")
        try: size = int(lengths[0])
        except ValueError: raise ConversationError("invalid_request") from None
        if size <= 0: raise ConversationError("invalid_request")
        if size > limit: raise ConversationError("request_too_large")
        self._arm_request_deadline(5.0)
        try:
            raw = self.rfile.read(size)
        finally:
            self._cancel_request_deadline()
        if len(raw) != size:
            raise ConversationError("invalid_request")
        from .local_conversation import _strict_json
        try:
            value = _strict_json(raw, max_depth=4, max_nodes=32)
        except Exception:
            raise ConversationError("invalid_request") from None
        if not isinstance(value, dict): raise ConversationError("invalid_request")
        return value

    def _conversation_route(self, method: str) -> bool:
        if not self.path.startswith("/api/conversation"):
            return False
        service = self.server.service.local_conversation
        route = self.path
        if service is None or "?" in route or "#" in route:
            self._bounded_reply(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "invalid_request"}})
            return True

        if route not in {"/api/conversation", "/api/conversation/turn", "/api/conversation/cancel",
                         "/api/conversation/reset", "/api/conversation/status"}:
            self._bounded_reply(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "invalid_request"}})
            return True
        if method == "OPTIONS":
            self._bounded_reply(HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False, "error": {"code": "invalid_request"}})
            return True
        post = method == "POST"
        if not self._conversation_auth(post=post):
            self._bounded_reply(HTTPStatus.FORBIDDEN,
                {"ok": False, "error": {"code": self._conversation_auth_failure(post=post)}})
            return True
        try:
            if route == "/api/conversation/status" and method == "GET":
                self._bounded_reply(HTTPStatus.OK, {"ok": True, "result": service.status()})
                return True
            if route == "/api/conversation" and method == "GET":
                def writer(body):
                    envelope = json.dumps({"ok": True, "result": json.loads(body)},
                        ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    self._bounded_response(HTTPStatus.OK, "application/json; charset=utf-8", envelope)
                service.messages(writer=writer)
                return True
            if route == "/api/conversation/turn" and method == "POST":
                data = self._read_conversation_json(10_240)
                if set(data) != {"session_id", "request_id", "text"}:
                    raise ConversationError("invalid_request")
                response = service.start_turn(data["session_id"], data["request_id"], data["text"])
                service.publish_turn(data["session_id"], data["request_id"], data["text"], response,
                    writer=lambda body: self._bounded_response(HTTPStatus.OK,
                        "application/json; charset=utf-8", body))
                return True
            if route in {"/api/conversation/cancel", "/api/conversation/reset"} and method == "POST":
                data = self._read_conversation_json(16_384)
                if set(data) != {"session_id", "request_id"}:
                    raise ConversationError("invalid_request")
                if route.endswith("/cancel"):
                    result = {"status": service.cancel(data["session_id"], data["request_id"])}
                else:
                    result = service.reset(data["session_id"], data["request_id"])
                self._bounded_reply(HTTPStatus.OK, {"ok": True, "result": result})
                return True
            self._bounded_reply(HTTPStatus.METHOD_NOT_ALLOWED,
                                {"ok": False, "error": {"code": "invalid_request"}})
            return True
        except ConversationError as exc:
            try: self._conversation_error(exc)
            except (OSError, TimeoutError): self._expire_connection(self.connection)
            return True
        except (OSError, TimeoutError):
            self._expire_connection(self.connection)
            return True
        except Exception:
            try: self._bounded_reply(HTTPStatus.SERVICE_UNAVAILABLE,
                {"ok": False, "error": {"code": "service_unavailable"}})
            except (OSError, TimeoutError): self._expire_connection(self.connection)
            return True

    def _workflow_route(self, method: str) -> bool:
        if not self.path.startswith("/api/note-workflows"):
            return False
        self.close_connection = True
        names = {"source/import", "select", "source-preview", "authorize", "candidate/read", "candidate/edit", "save-proposal", "pause", "continue", "cancel"}
        operation = self.path.removeprefix("/api/note-workflows/")
        try:
            if operation not in names or method != "POST":
                self._bounded_reply(HTTPStatus.NOT_FOUND if operation not in names else HTTPStatus.METHOD_NOT_ALLOWED,
                                    {"ok": False, "error": {"code": "workflow_invalid_request"}})
                return True
            if not self._conversation_auth(post=True):
                self._bounded_reply(HTTPStatus.FORBIDDEN,
                    {"ok": False, "error": {"code": self._conversation_auth_failure(post=True)}})
                return True
            body_limit = 12 * 1024 * 1024 if operation == "source/import" else (
                131_072 if operation == "candidate/edit" else 8192)
            data = self._read_conversation_json(body_limit)
            result = self.server.service.workflow_request(operation, data)
            self._bounded_reply(HTTPStatus.OK, {"ok": True, "result": result})
        except ConversationError as exc:
            try: self._conversation_error(exc)
            except (OSError, TimeoutError): self._expire_connection(self.connection)
        except (WorkflowError, DashboardActionError, NoteError) as exc:
            code = exc.code if exc.code in WORKFLOW_ERROR_CODES | {"invalid_request"} else (
                "workflow_source_changed" if exc.code == "notes_modified" else
                "workflow_source_missing" if exc.code in {"notes_missing", "notes_unknown"} else "workflow_source_unverified")
            status = (HTTPStatus.NOT_FOUND if code == "workflow_not_found" else
                      HTTPStatus.SERVICE_UNAVAILABLE if code in {
                          "workflow_converter_unavailable", "workflow_conversion_failed",
                          "workflow_conversion_timeout"} else
                      HTTPStatus.BAD_REQUEST if code in {"workflow_invalid_request", "invalid_request", "workflow_confirmation_required",
                                                          "workflow_output_invalid", "workflow_output_too_large",
                                                          "workflow_source_invalid"} else HTTPStatus.CONFLICT)
            try: self._bounded_reply(status, {"ok": False, "error": {"code": code}})
            except (OSError, TimeoutError): self._expire_connection(self.connection)
        except (OSError, TimeoutError):
            self._expire_connection(self.connection)
        except Exception:
            try: self._bounded_reply(HTTPStatus.SERVICE_UNAVAILABLE,
                                    {"ok": False, "error": {"code": "workflow_model_unavailable"}})
            except (OSError, TimeoutError): self._expire_connection(self.connection)
        return True

    @staticmethod
    def _clipboard_public(value, *, preview: bool) -> dict[str, Any]:
        names = ("request_id", "action_id", "goal_id", "operation", "content_sha256",
                 "content_chars", "content_utf8_bytes", "encoding", "warning",
                 "non_sensitive_attestation_required", "expires_at")
        if preview:
            return {name: getattr(value, name) for name in names} | {"text": value.text}
        names = ("request_id", "action_id", "goal_id", "operation", "status", "error_code",
                 "content_sha256", "content_chars", "content_utf8_bytes", "attempt_count",
                 "created_at", "expires_at", "confirmed_at", "prepared_at", "completed_at",
                 "encoding", "verification")
        return {name: getattr(value, name) for name in names}

    @staticmethod
    def _clipboard_goal_public(value) -> dict[str, Any]:
        return {name: getattr(value, name) for name in
                ("request_id", "goal_id", "status", "version", "max_tool_calls")}

    def _clipboard_route(self, method: str) -> bool:
        routes = {"/api/clipboard/goal": "prepare_goal",
                  "/api/clipboard/proposal": "propose", "/api/clipboard/confirm": "confirm",
                  "/api/clipboard/status": "status"}
        path = urlparse(self.path).path
        if not path.startswith("/api/clipboard"):
            return False
        if method != "POST" or self.path != path or path not in routes:
            self._bounded_reply(HTTPStatus.METHOD_NOT_ALLOWED if path in routes else HTTPStatus.NOT_FOUND,
                                {"ok": False, "error": {"code": "invalid_request"}})
            return True
        if not self._conversation_auth(post=True):
            self._bounded_reply(HTTPStatus.FORBIDDEN,
                {"ok": False, "error": {"code": self._conversation_auth_failure(post=True)}})
            return True
        capability = self.server.service.clipboard_capability
        if capability is None:
            self._bounded_reply(HTTPStatus.SERVICE_UNAVAILABLE,
                {"ok": False, "error": {"code": "clipboard_unavailable_standalone"}})
            return True
        try:
            data = self._read_conversation_json(20_480 if routes[path] == "propose" else 2048)
            operation = routes[path]
            if operation == "prepare_goal":
                if (set(data) != {"request_id", "goal_id"}
                        or any(type(data.get(k)) is not str for k in data)
                        or "prepare_goal" not in capability):
                    raise ClipboardCoordinatorError("clipboard_invalid_request")
                result = capability["prepare_goal"](ClipboardGoalIn(**data))
                public = self._clipboard_goal_public(result)
            elif operation == "propose":
                if (set(data) != {"request_id", "operation", "goal_id", "text"}
                        or any(type(data.get(k)) is not str for k in data)
                        or len(data["text"]) > 4000):
                    raise ClipboardCoordinatorError("clipboard_invalid_request")
                result = capability["propose"](ClipboardProposalIn(**data))
                public = self._clipboard_public(result, preview=True)
            elif operation == "confirm":
                expected = {"request_id", "action_id", "goal_id", "operation", "content_sha256",
                            "content_chars", "content_utf8_bytes", "confirmed", "non_sensitive_attested"}
                if (set(data) != expected
                        or any(type(data.get(k)) is not str for k in expected - {"content_chars", "content_utf8_bytes", "confirmed", "non_sensitive_attested"})
                        or type(data.get("content_chars")) is not int
                        or type(data.get("content_utf8_bytes")) is not int
                        or type(data.get("confirmed")) is not bool
                        or type(data.get("non_sensitive_attested")) is not bool):
                    raise ClipboardCoordinatorError("clipboard_invalid_request")
                result = capability["confirm"](ClipboardConfirmIn(**data))
                public = self._clipboard_public(result, preview=False)
            else:
                if (set(data) not in ({"request_id"}, {"action_id"})
                        or any(type(v) is not str for v in data.values())):
                    raise ClipboardCoordinatorError("clipboard_invalid_request")
                result = capability["status"](**data)
                public = None if result is None else self._clipboard_public(result, preview=False)
            self._bounded_reply(HTTPStatus.OK, {"ok": True, "result": public})
        except ConversationError as exc:
            status = HTTPStatus.REQUEST_ENTITY_TOO_LARGE if exc.code == "request_too_large" else HTTPStatus.BAD_REQUEST
            self._bounded_reply(status, {"ok": False, "error": {"code": "clipboard_invalid_request"}})
        except ClipboardCoordinatorError as exc:
            code = exc.code if exc.code.startswith("clipboard_") else "clipboard_unknown"
            status = HTTPStatus.CONFLICT if code in {"clipboard_busy", "clipboard_binding_stale",
                "clipboard_expired", "clipboard_budget_exhausted", "clipboard_denied"} else HTTPStatus.BAD_REQUEST
            self._bounded_reply(status, {"ok": False, "error": {"code": code}})
        except Exception:
            self._bounded_reply(HTTPStatus.SERVICE_UNAVAILABLE,
                {"ok": False, "error": {"code": "clipboard_unavailable"}})
        return True

    @staticmethod
    def _goal_continuity_public(value: GoalContinuity) -> dict[str, Any]:
        statuses = {"pending", "in_progress", "waiting", "awaiting_confirmation", "paused",
                    "completed", "cancelled", "failed", "budget_exhausted", "unknown"}
        labels = {"goal_step_recorded", "none_recorded", "action_verified", "unknown"}
        pending_labels = {"none", "unknown", "action_confirmation", "action_reproposal",
            "action_outcome", "wake_time", "resume_or_review", "goal_start",
            "approved_action_execution", "action_execution", "target_availability", "goal_work",
            "failure_review", "budget_decision", "uncertain_workflow_outcome",
            "context_preflight", "workflow_review"}
        blocker_labels = {"none", "unknown", "user_confirmation_required", "action_not_executable",
            "action_outcome_uncertain", "waiting_for_wake_time", "goal_paused",
            "action_outcome_requires_review", "action_in_progress", "waiting_for_target",
            "goal_failed", "goal_budget_exhausted", "workflow_outcome_uncertain",
            "workflow_context_exceeded", "workflow_context_preflight_unavailable",
            "workflow_needs_attention"}
        next_labels = {"none", "unknown", "review_action", "review_action_before_reproposal",
            "review_action_outcome", "wait_until_wake_time", "review_and_resume_goal", "start_goal",
            "continue_goal", "wait_for_action_result", "review_target_availability",
            "review_failure_before_resume", "review_budget_or_stop", "review_workflow_outcome",
            "review_context_limits", "review_workflow"}
        unknown_reasons = {"goal_state_missing_or_invalid", "goal_state_conflict_or_invalid",
            "runtime_checkpoint_conflict", "runtime_checkpoint_missing_or_invalid",
            "note_workflow_id_invalid", "note_workflow_missing_or_invalid", "goal_workflow_state_conflict",
            "runtime_action_invalid", "runtime_action_status_unknown", "action_approval_conflict_or_invalid",
            "action_approval_missing_or_invalid", "event_evidence_scan_limit", "goal_workflow_status_conflict",
            "note_workflow_state_required", "completed_steps_unknown", "confirmation_binding_unknown",
            "updated_at_unavailable", "projection_unavailable"}
        if type(value) is not GoalContinuity:
            raise ValueError("invalid continuity projection")
        if (type(value.projection_version) is not int or value.projection_version != 1
                or type(value.goal_id) is not str or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", value.goal_id, re.ASCII)
                or value.status not in statuses or value.last_completed not in labels
                or value.pending not in pending_labels or value.blocker not in blocker_labels
                or value.next_required_action not in next_labels
                or type(value.updated_at) is not str
                or (value.updated_at != "unknown" and not re.fullmatch(
                    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{6}Z",
                    value.updated_at, re.ASCII))
                or not isinstance(value.evidence, tuple) or len(value.evidence) > 12
                or not isinstance(value.unknown, tuple) or len(value.unknown) > 32
                or any(type(reason) is not str or reason not in unknown_reasons for reason in value.unknown)):
            raise ValueError("invalid continuity projection")
        evidence = []
        allowed_sources = {"goal_state", "runtime_checkpoint", "note_workflow", "action_approval", "event"}
        for reference in value.evidence:
            if (type(reference) is not EvidenceReference
                    or type(reference.source) is not str or reference.source not in allowed_sources
                    or type(reference.record_id) is not str or not 1 <= len(reference.record_id) <= 256
                    or not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", reference.record_id, re.ASCII)
                    or (reference.event_type is not None and (type(reference.event_type) is not str
                        or not re.fullmatch(r"[a-z][a-z0-9_.]{1,96}", reference.event_type, re.ASCII)))
                    or (reference.occurred_at is not None and (type(reference.occurred_at) is not str
                        or len(reference.occurred_at) > 64))):
                raise ValueError("invalid continuity evidence")
            evidence.append({"source": reference.source, "record_id": reference.record_id,
                "event_type": reference.event_type, "occurred_at": reference.occurred_at})
        # Fixed projection fields only; never serialize the store records behind them.
        return {"projection_version": value.projection_version, "goal_id": value.goal_id,
            "status": value.status, "last_completed": value.last_completed,
            "pending": value.pending, "blocker": value.blocker,
            "next_required_action": value.next_required_action, "updated_at": value.updated_at,
            "evidence": evidence, "unknown": list(value.unknown)}

    def _goal_continuity_route(self, method: str) -> bool:
        path = urlparse(self.path).path
        if not path.startswith("/api/goal-continuity"):
            return False
        if method != "POST" or self.path != "/api/goal-continuity":
            self._bounded_reply(HTTPStatus.METHOD_NOT_ALLOWED if path == "/api/goal-continuity" else HTTPStatus.NOT_FOUND,
                                {"ok": False, "error": {"code": "invalid_request"}})
            return True
        if not self._conversation_auth(post=True):
            self._bounded_reply(HTTPStatus.FORBIDDEN,
                {"ok": False, "error": {"code": self._conversation_auth_failure(post=True)}})
            return True
        try:
            data = self._read_conversation_json(1024)
            if (set(data) != {"goal_id"} or type(data.get("goal_id")) is not str
                    or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", data["goal_id"], re.ASCII)):
                raise ConversationError("invalid_request")
            projection = self.server.service.goal_continuity(data["goal_id"])
            public = self._goal_continuity_public(projection)
            if public["goal_id"] != data["goal_id"]:
                raise ValueError("projection conflict")
            self._bounded_reply(HTTPStatus.OK, {"ok": True, "result": public})
        except ConversationError as exc:
            status = HTTPStatus.REQUEST_ENTITY_TOO_LARGE if exc.code == "request_too_large" else HTTPStatus.BAD_REQUEST
            self._bounded_reply(status, {"ok": False, "error": {"code": "invalid_request"}})
        except Exception:
            unknown = GoalContinuity(1, data.get("goal_id", "unknown") if "data" in locals() else "unknown",
                "unknown", "unknown", "unknown", "unknown", "unknown", "unknown", (),
                ("projection_unavailable",))
            try:
                self._bounded_reply(HTTPStatus.OK, {"ok": True, "result": self._goal_continuity_public(unknown)})
            except Exception:
                self._bounded_reply(HTTPStatus.SERVICE_UNAVAILABLE,
                                    {"ok": False, "error": {"code": "projection_unavailable"}})
        return True

    @staticmethod
    def _memory_inspection_public(value: MemoryInspection, *, include_content: bool) -> dict[str, Any]:
        categories = {item.value for item in MemoryCategory}
        statuses = {item.value for item in MemoryStatus}
        if (type(value) is not MemoryInspection
                or type(value.memory_id) is not str
                or not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", value.memory_id, re.ASCII)
                or type(value.category) is not str or value.category not in categories
                or type(value.source_event_id) is not str
                or not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", value.source_event_id, re.ASCII)
                or type(value.confidence) not in {int, float}
                or not math.isfinite(value.confidence) or not 0 <= value.confidence <= 1
                or type(value.status) is not str or value.status not in statuses
                or type(value.created_at) is not str or len(value.created_at) > 40
                or type(value.updated_at) is not str or len(value.updated_at) > 40
                or type(value.version) is not int or value.version < 1
                or type(value.human_authored) is not bool
                or type(value.content) is not str or len(value.content) > 64_000
                or len(value.content.encode("utf-8")) > 256_000):
            raise ValueError("invalid memory inspect DTO")
        result = {"memory_id": value.memory_id, "category": value.category,
            "source_event_id": value.source_event_id, "confidence": value.confidence,
            "status": value.status, "created_at": value.created_at, "updated_at": value.updated_at,
            "version": value.version, "human_authored": value.human_authored,
            "content_chars": len(value.content),
            "content_sha256": hashlib.sha256(value.content.encode("utf-8")).hexdigest()}
        if include_content:
            result["content"] = value.content
        return result

    @staticmethod
    def _memory_receipt_public(value: MemoryCorrectionReceipt) -> dict[str, Any]:
        if (type(value) is not MemoryCorrectionReceipt
                or value.operation not in {"correct", "archive"}
                or value.status not in {"corrected", "archived", "replayed"}
                or type(value.request_id) is not str or type(value.memory_id) is not str
                or type(value.version) is not int or type(value.updated_at) is not str):
            raise ValueError("invalid memory receipt")
        return {"operation": value.operation, "request_id": value.request_id,
            "memory_id": value.memory_id, "status": value.status,
            "version": value.version, "updated_at": value.updated_at}

    def _memory_route(self, method: str) -> bool:
        path = urlparse(self.path).path
        routes = {"/api/memory/list", "/api/memory/inspect", "/api/memory/prepare", "/api/memory/commit"}
        if not path.startswith("/api/memory"):
            return False
        if method != "POST" or self.path != path or path not in routes:
            self._bounded_reply(HTTPStatus.METHOD_NOT_ALLOWED if path in routes else HTTPStatus.NOT_FOUND,
                                {"ok": False, "error": {"code": "memory_invalid_request"}})
            return True
        if not self._conversation_auth(post=True):
            self._bounded_reply(HTTPStatus.FORBIDDEN,
                {"ok": False, "error": {"code": self._conversation_auth_failure(post=True)}})
            return True
        limit = 280_000 if path in {"/api/memory/prepare", "/api/memory/commit"} else 1024
        try:
            data = self._read_conversation_json(limit)
            service = self.server.service
            if path == "/api/memory/list":
                if set(data) != set():
                    raise DashboardActionError("memory_invalid_request")
                rows = service.memory_inspect()
                result = [self._memory_inspection_public(row, include_content=False) for row in rows]
            elif path == "/api/memory/inspect":
                if (set(data) != {"memory_id"} or type(data.get("memory_id")) is not str
                        or not re.fullmatch(r"[A-Za-z0-9._:-]{1,256}", data["memory_id"], re.ASCII)):
                    raise DashboardActionError("memory_invalid_request")
                result = self._memory_inspection_public(service.memory_inspect(data["memory_id"]),
                                                        include_content=True)
            elif path == "/api/memory/prepare":
                expected = {"request_id", "memory_id", "operation", "expected_version",
                            "expected_updated_at", "original_content_sha256", "new_content"}
                if (set(data) != expected
                        or any(type(data.get(key)) is not str for key in
                            {"request_id", "memory_id", "operation", "expected_updated_at", "original_content_sha256"})
                        or type(data.get("expected_version")) is not int
                        or (data["operation"] == "correct" and type(data.get("new_content")) is not str)
                        or (data["operation"] == "archive" and data.get("new_content") is not None)):
                    raise DashboardActionError("memory_invalid_request")
                result = service.prepare_memory_change(data)
            else:
                expected = {"request_id", "memory_id", "expected_version", "expected_updated_at",
                    "original_content_sha256", "operation", "new_content", "human_confirmed", "confirmation_token"}
                if (set(data) != expected
                        or any(type(data.get(key)) is not str for key in
                            {"request_id", "memory_id", "expected_updated_at", "original_content_sha256",
                             "operation", "confirmation_token"})
                        or type(data.get("expected_version")) is not int
                        or data["expected_version"] < 1
                        or data["operation"] not in {"correct", "archive"}
                        or len(data["expected_updated_at"]) > 40
                        or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:.+\-Z]+",
                                            data["expected_updated_at"], re.ASCII)
                        or not re.fullmatch(r"[0-9a-f]{64}", data["original_content_sha256"], re.ASCII)
                        or type(data.get("human_confirmed")) is not bool or data["human_confirmed"] is not True
                        or len(data["confirmation_token"]) > 2048
                        or (data["operation"] == "correct" and (type(data.get("new_content")) is not str
                            or not data["new_content"] or data["new_content"] != data["new_content"].strip()
                            or len(data["new_content"]) > 64_000 or "\x00" in data["new_content"]
                            or len(data["new_content"].encode("utf-8")) > 256_000))
                        or (data["operation"] == "archive" and data.get("new_content") is not None)):
                    raise DashboardActionError("memory_invalid_request")
                result = self._memory_receipt_public(service.commit_memory_change(data))
            self._bounded_reply(HTTPStatus.OK, {"ok": True, "result": result})
        except ConversationError as exc:
            status = HTTPStatus.REQUEST_ENTITY_TOO_LARGE if exc.code == "request_too_large" else HTTPStatus.BAD_REQUEST
            self._bounded_reply(status, {"ok": False, "error": {"code": "memory_invalid_request"}})
        except MemoryCorrectionError as exc:
            code = exc.code
            status = (HTTPStatus.NOT_FOUND if code == "memory_not_found" else
                HTTPStatus.CONFLICT if code in {"memory_stale", "memory_terminal_immutable",
                    "memory_idempotency_conflict", "memory_content_unchanged"} else
                HTTPStatus.SERVICE_UNAVAILABLE if code == "memory_unavailable" else HTTPStatus.BAD_REQUEST)
            self._bounded_reply(status, {"ok": False, "error": {"code": code}})
        except DashboardActionError:
            self._bounded_reply(HTTPStatus.BAD_REQUEST,
                                {"ok": False, "error": {"code": "memory_invalid_request"}})
        except Exception:
            self._bounded_reply(HTTPStatus.SERVICE_UNAVAILABLE,
                                {"ok": False, "error": {"code": "memory_unavailable"}})
        return True

    def _reminder_route(self, method: str) -> bool:
        if not self.path.startswith("/api/reminders"):
            return False
        self.close_connection = True
        try:
            routes = {f"/api/reminders/{name}": name for name in ("preview", "create", "cancel", "acknowledge")}
            operation = routes.get(self.path)
            if operation is None or method != "POST":
                self._bounded_reply(HTTPStatus.NOT_FOUND if operation is None else HTTPStatus.METHOD_NOT_ALLOWED,
                                    {"ok": False, "error": {"code": "invalid_request"}})
                return True
            if not self._conversation_auth(post=True):
                self._bounded_reply(HTTPStatus.FORBIDDEN,
                    {"ok": False, "error": {"code": self._conversation_auth_failure(post=True)}})
                return True
            data = self._read_conversation_json(8192)
            result = self.server.service.reminder_request(operation, data)
            self._bounded_reply(HTTPStatus.OK, {"ok": True, "result": result})
        except ConversationError as exc:
            try: self._conversation_error(exc)
            except (OSError, TimeoutError): self._expire_connection(self.connection)
        except (ReminderError, DashboardActionError) as exc:
            code = exc.code if exc.code in REMINDER_ERROR_CODES | {"invalid_request"} else "reminder_invalid_request"
            status = (HTTPStatus.NOT_FOUND if code == "reminder_not_found" else
                      HTTPStatus.CONFLICT if code in {"reminder_version_conflict", "reminder_invalid_transition",
                                                       "reminder_request_conflict"} else HTTPStatus.BAD_REQUEST)
            try: self._bounded_reply(status, {"ok": False, "error": {"code": code}})
            except (OSError, TimeoutError): self._expire_connection(self.connection)
        except (OSError, TimeoutError):
            self._expire_connection(self.connection)
        except Exception:
            try: self._bounded_reply(HTTPStatus.SERVICE_UNAVAILABLE,
                                    {"ok": False, "error": {"code": "reminder_unavailable"}})
            except (OSError, TimeoutError): self._expire_connection(self.connection)
        return True

    def _note_read_route(self, method: str) -> bool:
        if not self.path.startswith("/api/notes"):
            return False
        self.close_connection = True
        try:
            if self.path != "/api/notes/read":
                self._bounded_reply(HTTPStatus.NOT_FOUND, {"ok": False, "error": {"code": "invalid_request"}})
                return True
            if method != "POST":
                self._bounded_reply(HTTPStatus.METHOD_NOT_ALLOWED, {"ok": False, "error": {"code": "invalid_request"}})
                return True
            if not self._conversation_auth(post=True):
                self._bounded_reply(HTTPStatus.FORBIDDEN,
                    {"ok": False, "error": {"code": self._conversation_auth_failure(post=True)}})
                return True
            data = self._read_conversation_json(1024)
            if set(data) != {"note_id"} or type(data["note_id"]) is not str:
                raise ConversationError("invalid_request")
            try:
                if str(UUID(data["note_id"])) != data["note_id"]:
                    raise ValueError
            except (ValueError, AttributeError):
                raise ConversationError("invalid_request") from None
            with SQLiteStore(self.server.service.settings.database_path) as store:
                root = Path(self.server.service.settings.database_path).parent / "notes"
                result = NotesRepository(store, root).read_note(data["note_id"])
            self._bounded_reply(HTTPStatus.OK, {"ok": True, "result": result})
        except ConversationError as exc:
            try: self._conversation_error(exc)
            except (OSError, TimeoutError): self._expire_connection(self.connection)
        except NoteError as exc:
            # Fixed public errors only: never reflect a filesystem path or exception text.
            code = exc.code if exc.code in {"notes_unknown", "notes_missing", "notes_modified",
                "notes_unavailable", "notes_invalid_id", "notes_invalid_metadata", "notes_unsafe_path"} else "notes_unavailable"
            try:
                self._bounded_reply(HTTPStatus.NOT_FOUND if code == "notes_unknown" else HTTPStatus.CONFLICT,
                                    {"ok": False, "error": {"code": code}})
            except (OSError, TimeoutError): self._expire_connection(self.connection)
        except (OSError, TimeoutError):
            self._expire_connection(self.connection)
        except Exception:
            try:
                self._bounded_reply(HTTPStatus.SERVICE_UNAVAILABLE,
                                    {"ok": False, "error": {"code": "notes_unavailable"}})
            except (OSError, TimeoutError): self._expire_connection(self.connection)
        return True

    def _candidate_suggestion_route(self, method: str) -> bool:
        route = "/api/candidates/suggestion"
        candidate_path = self.path.startswith("/api/candidates/") or urlparse(self.path).path.startswith(
            "/api/candidates/")
        if not candidate_path:
            return False

        def not_found() -> None:
            self.close_connection = True
            self._bounded_reply(HTTPStatus.NOT_FOUND,
                                {"ok": False, "error": {"code": "not_found"}})

        if self.path != route or method != "POST":
            not_found()
            return True

        expected_host = f"127.0.0.1:{self.server.server_port}"
        expected_origin = f"http://127.0.0.1:{self.server.server_port}"
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        tokens = self.headers.get_all("X-Control-Token", [])
        if (len(hosts) != 1 or hosts[0] != expected_host
                or len(origins) != 1 or origins[0] != expected_origin
                or len(tokens) != 1
                or not _constant_time_token_matches(tokens[0], self.server.control_token)):
            self.close_connection = True
            self._bounded_reply(HTTPStatus.FORBIDDEN,
                                {"ok": False, "error": {"code": "control_request_rejected"}})
            return True

        lengths = self.headers.get_all("Content-Length", [])
        content_types = self.headers.get_all("Content-Type", [])
        if (len(lengths) != 1 or len(content_types) != 1
                or self.headers.get_all("Transfer-Encoding", [])
                or content_types[0] != "application/json"
                or not lengths[0].isascii()
                or not re.fullmatch(r"[1-9][0-9]{0,3}", lengths[0], re.ASCII)):
            not_found()
            return True
        body_size = int(lengths[0])
        if body_size > 1024:
            not_found()
            return True

        self._arm_request_deadline(5.0)
        try:
            raw = self.rfile.read(body_size)
        finally:
            self._cancel_request_deadline()
        if len(raw) != body_size:
            not_found()
            return True
        try:
            from .local_conversation import _strict_json
            data = _strict_json(raw, max_depth=3, max_nodes=8)
        except Exception:
            not_found()
            return True
        if (not isinstance(data, dict) or set(data) != {"candidate_id"}
                or not isinstance(data["candidate_id"], str)
                or not SUGGESTION_CANDIDATE_ID.fullmatch(data["candidate_id"])):
            not_found()
            return True

        try:
            result = self.server.service.get_proactive_suggestion(data["candidate_id"])
            body = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if (set(result) != {"candidate_id", "candidate_type", "suggestion_code", "display_text",
                                "created_at", "confidence_bucket", "actionable"}
                    or len(body) > 1024):
                not_found()
                return True
            self._bounded_response(HTTPStatus.OK, "application/json; charset=utf-8", body)
        except SuggestionNotFound:
            not_found()
        except (OSError, TimeoutError):
            self._expire_connection(self.connection)
        except Exception:
            not_found()
        return True

    def _action_decision_route(self, method: str) -> bool:
        route = "/api/actions/decision"
        path = urlparse(self.path).path
        if not (self.path.startswith("/api/actions/") or path.startswith("/api/actions/")):
            return False

        def reply(status: HTTPStatus, code: str) -> None:
            self.close_connection = True
            self._bounded_reply(status, {"ok": False, "error": code})

        if self.path != route or method != "POST":
            reply(HTTPStatus.NOT_FOUND, "not_found")
            return True

        expected_host = f"127.0.0.1:{self.server.server_port}"
        expected_origin = f"http://127.0.0.1:{self.server.server_port}"
        hosts = self.headers.get_all("Host", [])
        origins = self.headers.get_all("Origin", [])
        tokens = self.headers.get_all("X-Control-Token", [])
        if (len(hosts) != 1 or hosts[0] != expected_host
                or len(origins) != 1 or origins[0] != expected_origin
                or len(tokens) != 1
                or not _constant_time_token_matches(tokens[0], self.server.control_token)):
            reply(HTTPStatus.FORBIDDEN, "control_request_rejected")
            return True

        lengths = self.headers.get_all("Content-Length", [])
        content_types = self.headers.get_all("Content-Type", [])
        if (len(lengths) != 1 or len(content_types) != 1
                or self.headers.get_all("Transfer-Encoding", [])
                or content_types[0] != "application/json"
                or not lengths[0].isascii()
                or not re.fullmatch(r"[1-9][0-9]{0,3}", lengths[0], re.ASCII)):
            reply(HTTPStatus.BAD_REQUEST, "invalid_request")
            return True
        body_size = int(lengths[0])
        if body_size > 4096:
            reply(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "request_too_large")
            return True
        self._arm_request_deadline(5.0)
        try:
            raw = self.rfile.read(body_size)
        finally:
            self._cancel_request_deadline()
        if len(raw) != body_size:
            reply(HTTPStatus.BAD_REQUEST, "invalid_request")
            return True
        try:
            from .local_conversation import _strict_json
            data = _strict_json(raw, max_depth=3, max_nodes=32)
        except Exception:
            reply(HTTPStatus.BAD_REQUEST, "invalid_request")
            return True

        required = {"decision", "request_id", "action_id", "goal_id", "goal_version",
                    "goal_status", "tool", "arguments_sha256", "confirmation"}
        if (type(data) is not dict or set(data) != required
                or type(data.get("decision")) is not str
                or data["decision"] not in {"approve", "deny"}
                or type(data.get("request_id")) is not str
                or type(data.get("action_id")) is not str
                or type(data.get("goal_id")) is not str
                or not self.server.service._action_goal_id_valid(data["goal_id"])
                or type(data.get("goal_version")) is not int or data["goal_version"] < 1
                or type(data.get("goal_status")) is not str
                or data["goal_status"] not in {status.value for status in GoalStatus}
                or type(data.get("tool")) is not str or not 1 <= len(data["tool"]) <= 64
                or type(data.get("arguments_sha256")) is not str
                or not re.fullmatch(r"[0-9a-f]{64}", data["arguments_sha256"])):
            reply(HTTPStatus.BAD_REQUEST, "invalid_request")
            return True
        try:
            if (str(UUID(data["request_id"])) != data["request_id"]
                    or str(UUID(data["action_id"])) != data["action_id"]):
                raise ValueError("noncanonical UUID")
        except (ValueError, TypeError, AttributeError):
            reply(HTTPStatus.BAD_REQUEST, "invalid_request")
            return True
        expected_confirmation = f"{data['decision'].upper()} action {data['action_id']}"
        if type(data.get("confirmation")) is not str or data["confirmation"] != expected_confirmation:
            reply(HTTPStatus.BAD_REQUEST, "invalid_request")
            return True

        try:
            with SQLiteStore(self.server.service.settings.database_path) as store:
                found = store.get_state(f"action-approval:{data['action_id']}")
                if found is None:
                    reply(HTTPStatus.NOT_FOUND, "not_found")
                    return True
                proposal = found[0]
                if (type(proposal) is not dict
                        or proposal.get("status") not in {"pending", "accepted", "denied"}):
                    reply(HTTPStatus.CONFLICT, "state_conflict")
                    return True
                # Reuse the snapshot's strict projection/binding validator, but allow
                # the durable decided state so an exact request replay can be checked.
                validated = self.server.service._safe_action_approval_view(
                    data["action_id"], {**proposal, "status": "pending"})
                binding_data = proposal.get("binding") if type(proposal) is dict else None
                if validated is None or type(binding_data) is not dict:
                    reply(HTTPStatus.CONFLICT, "state_conflict")
                    return True
                client_bound = {"action_id": data["action_id"], "goal_id": data["goal_id"],
                                "goal_version": data["goal_version"],
                                "goal_status": data["goal_status"], "tool": data["tool"],
                                "arguments_sha256": data["arguments_sha256"]}
                if any(binding_data.get(key) != value for key, value in client_bound.items()):
                    reply(HTTPStatus.CONFLICT, "state_conflict")
                    return True
                binding = ApprovalBinding(**binding_data)
                receipt = ActionApprovalService(store, GoalManager(store), workflow_repository=
                    NoteWorkflowRepository(store, Path(self.server.service.settings.database_path).parent / "notes")).decide(
                    data["decision"], request_id=data["request_id"],
                    action_id=data["action_id"], binding=binding)
            response = {"request_id": receipt["request_id"], "action_id": receipt["action_id"],
                        "goal_id": receipt["goal_id"], "decision": receipt["decision"],
                        "status": receipt["status"],
                        "receipt_id": ActionApprovalService.RECEIPT_PREFIX + receipt["request_id"],
                        "event_id": f"action-approval-decision:{receipt['request_id']}"}
            self._bounded_reply(HTTPStatus.OK, {"ok": True, "result": response})
        except ActionApprovalIdempotencyConflict:
            reply(HTTPStatus.CONFLICT, "idempotency_conflict")
        except ActionApprovalPreconditionFailed:
            reply(HTTPStatus.CONFLICT, "state_conflict")
        except ActionApprovalError:
            reply(HTTPStatus.BAD_REQUEST, "invalid_request")
        except (OSError, TimeoutError):
            self._expire_connection(self.connection)
        except Exception:
            reply(HTTPStatus.INTERNAL_SERVER_ERROR, "internal_error")
        return True

    def _headers(self, status: int, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
        self.end_headers()

    def _json(self, value: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self._headers(status, "application/json; charset=utf-8")
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self._memory_route("GET"):
            return
        if self._goal_continuity_route("GET"):
            return
        if self._clipboard_route("GET"):
            return
        if self._workflow_route("GET"):
            return
        if self._reminder_route("GET"):
            return
        if self._note_read_route("GET"):
            return
        if self._conversation_route("GET"):
            return
        if self._candidate_suggestion_route("GET"):
            return
        if self._action_decision_route("GET"):
            return
        path = urlparse(self.path).path
        if path == "/api/snapshot":
            try:
                snapshot = self.server.service.snapshot()
                if not self._conversation_auth(post=False):
                    snapshot.pop("reminders", None)
                    snapshot.pop("note_workflows", None)
                self._json(snapshot)
            except Exception as exc:
                self._json({"error": type(exc).__name__}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        static = {"/": "index.html", "/app.js": "app.js",
                  "/styles.css": "styles.css", "/style.css": "style.css"}
        name = static.get(path)
        if not name:
            self._json({"error": "not_found"}, HTTPStatus.NOT_FOUND)
            return
        content = (STATIC_DIR / name).read_bytes()
        if name == "index.html":
            content = content.replace(b"__CONTROL_TOKEN__",
                                      self.server.control_token.encode("ascii"))
            content = content.replace(b"__CLIPBOARD_AVAILABLE__",
                                      b"true" if self.server.service.clipboard_capability is not None else b"false")
        content_type = "text/html; charset=utf-8" if name.endswith(".html") else (
            "text/css; charset=utf-8" if name.endswith(".css") else
            "text/javascript; charset=utf-8")
        self._headers(HTTPStatus.OK, content_type)
        self.wfile.write(content)

    def do_POST(self) -> None:
        if self._memory_route("POST"):
            return
        if self._goal_continuity_route("POST"):
            return
        if self._clipboard_route("POST"):
            return
        if self._workflow_route("POST"):
            return
        if self._reminder_route("POST"):
            return
        if self._note_read_route("POST"):
            return
        if self._conversation_route("POST"):
            return
        if self._candidate_suggestion_route("POST"):
            return
        if self._action_decision_route("POST"):
            return
        if urlparse(self.path).path != "/api/action":
            self._json({"ok": False, "error": "not_found"}, HTTPStatus.NOT_FOUND)
            return
        origin_hosts = {
            f"http://127.0.0.1:{self.server.server_port}": f"127.0.0.1:{self.server.server_port}",
            f"http://localhost:{self.server.server_port}": f"localhost:{self.server.server_port}",
        }
        origin = self.headers.get("Origin")
        content_type = self.headers.get("Content-Type", "").strip().lower()
        if (origin not in origin_hosts
                or self.headers.get("Host", "").lower() != origin_hosts.get(origin)
                or not _constant_time_token_matches(
                    self.headers.get("X-Control-Token"), self.server.control_token)
                or content_type != "application/json"):
            self._json({"ok": False, "error": "control_request_rejected"}, HTTPStatus.FORBIDDEN)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
            if length > 16_384:
                raise DashboardActionError("request_too_large", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            data = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(data, dict):
                raise DashboardActionError("invalid_request", HTTPStatus.BAD_REQUEST)
            result = self.server.service.action(data)
            action = data.get("action")
            response_status = (HTTPStatus.ACCEPTED
                               if action in {"autonomy_pause", "autonomy_resume", "autonomy_stop"}
                               and result.get("status") == "accepted"
                               else HTTPStatus.OK)
            self._json({"ok": True, "result": result}, response_status)
        except DashboardActionError as exc:
            self._json({"ok": False, "error": exc.code}, exc.status)
        except (UnicodeDecodeError, ValueError, json.JSONDecodeError):
            self._json({"ok": False, "error": "invalid_request"}, HTTPStatus.BAD_REQUEST)
        except Exception:
            self._json({"ok": False, "error": "internal_error"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_OPTIONS(self) -> None:
        if self._clipboard_route("OPTIONS"):
            return
        if self._workflow_route("OPTIONS"):
            return
        if self._reminder_route("OPTIONS"):
            return
        if self._note_read_route("OPTIONS"):
            return
        if self._conversation_route("OPTIONS"):
            return
        if self._candidate_suggestion_route("OPTIONS"):
            return
        if self._action_decision_route("OPTIONS"):
            return
        self._json({"ok": False, "error": "not_found"}, HTTPStatus.METHOD_NOT_ALLOWED)


def serve_dashboard(settings: Settings, *, port: int = 8765,
                    conversation_adapter: ApprovedLocalConversationAdapter | None = None) -> int:
    if not 1024 <= port <= 65535:
        raise ValueError("dashboard port must be between 1024 and 65535")
    service = DashboardService(settings, conversation_adapter=conversation_adapter)
    server = DashboardHTTPServer(("127.0.0.1", port), service)
    database_path = Path(settings.database_path)
    print(json.dumps({"status": "serving", "url": f"http://127.0.0.1:{port}",
                      "local_only": True, "database": None,
                      "database_configured": bool(settings.database_path),
                      "database_available": database_path.exists()},
                     ensure_ascii=False, indent=2))
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        service.close()
    return 0
