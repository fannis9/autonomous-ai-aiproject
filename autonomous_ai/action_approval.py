"""Durable approval decisions with live-process-only action parameters."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable
from uuid import UUID

from .goals import Goal, GoalKind, GoalStatus
from .action_projections import validate_action_projection
from .store import (IdempotencyConflict, SQLiteStore, StateSnapshotConflict,
                    StateVersionConflict)


class ActionApprovalError(ValueError):
    pass


class ActionApprovalPreconditionFailed(ActionApprovalError):
    pass


class ActionApprovalIdempotencyConflict(ActionApprovalError):
    pass


@dataclass(frozen=True)
class ApprovalBinding:
    goal_id: str
    goal_version: int
    goal_status: str
    action_id: str
    tool: str
    arguments_sha256: str
    scheduler_run_id: str
    scheduler_owner_id: str
    scheduler_parent_run_id: str
    lifecycle_run_id: str
    lifecycle_owner: str


@dataclass(frozen=True)
class ClaimedAction:
    action_id: str
    tool: Any
    arguments: dict[str, Any]
    arguments_sha256: str
    binding: ApprovalBinding


@dataclass
class _PendingAction:
    tool: Any
    arguments_json: str
    arguments_sha256: str
    binding: ApprovalBinding


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _request_id(value: str) -> str:
    try:
        parsed = UUID(value)
    except (ValueError, TypeError, AttributeError) as exc:
        raise ActionApprovalError("request_id must be a lowercase canonical UUID") from exc
    if str(parsed) != value:
        raise ActionApprovalError("request_id must be a lowercase canonical UUID")
    return value


class ActionApprovalService:
    """Domain seam; only this scheduler-process instance retains action args."""

    RECEIPT_PREFIX = "action-approval:receipt:"

    def __init__(self, store: SQLiteStore, goals: Any,
                 scheduler_identity: Callable[[], dict[str, str | None]] | None = None, *,
                 workflow_repository: Any | None = None):
        self.store = store
        self.goals = goals
        self.scheduler_identity = scheduler_identity
        self.workflow_repository = workflow_repository
        self._lock = threading.Lock()
        self._pending: dict[str, _PendingAction] = {}

    @staticmethod
    def _state(store: SQLiteStore, key: str) -> tuple[Any | None, int]:
        found = store.get_state(key)
        return found if found else (None, 0)

    def _live_snapshots(self, binding: ApprovalBinding | None = None
                        ) -> tuple[dict[str, tuple[Any | None, int]], tuple[tuple[str, str, str, str], ...]]:
        identity = self.scheduler_identity() if self.scheduler_identity else (
            {"run_id": binding.scheduler_run_id,
             "owner_id": binding.scheduler_owner_id,
             "parent_run_id": binding.scheduler_parent_run_id} if binding else {})
        if set(identity) != {"run_id", "owner_id", "parent_run_id"}:
            raise ActionApprovalPreconditionFailed("scheduler identity is unavailable")
        keys = ("autonomy:run", "autonomy:lease", "autonomy:control",
                "scheduler:run", "scheduler:lease", "scheduler:control")
        snapshots = {key: self._state(self.store, key) for key in keys}
        values = {key: snapshot[0] or {} for key, snapshot in snapshots.items()}
        lifecycle_run = values["autonomy:run"]
        lifecycle_lease = values["autonomy:lease"]
        lifecycle_control = values["autonomy:control"]
        scheduler_run = values["scheduler:run"]
        scheduler_lease = values["scheduler:lease"]
        scheduler_control = values["scheduler:control"]
        now = datetime.now(timezone.utc).timestamp()
        lifecycle_run_id = lifecycle_run.get("run_id")
        scheduler_run_id = scheduler_lease.get("run_id")
        scheduler_owner_id = scheduler_lease.get("owner_id")
        if (lifecycle_run.get("status") != "running"
                or lifecycle_control.get("command") != "run"
                or not lifecycle_lease.get("owner")
                or lifecycle_lease.get("run_id") != lifecycle_run_id
                or float(lifecycle_lease.get("expires_at", 0)) <= now
                or scheduler_control.get("command", "run") != "run"
                or scheduler_run.get("run_id") != scheduler_run_id
                or scheduler_run.get("status") not in {"dispatching", "running", "idle", "resting"}
                or scheduler_run_id != identity["run_id"]
                or scheduler_owner_id != identity["owner_id"]
                or scheduler_lease.get("parent_run_id") != lifecycle_run_id
                or identity["parent_run_id"] != lifecycle_run_id
                or not scheduler_owner_id
                or float(scheduler_lease.get("expires_at", 0)) <= now):
            raise ActionApprovalPreconditionFailed("active lifecycle and scheduler are required")
        if binding is not None and (
                binding.scheduler_run_id != scheduler_run_id
                or binding.scheduler_owner_id != scheduler_owner_id
                or binding.scheduler_parent_run_id != scheduler_lease.get("parent_run_id")
                or binding.lifecycle_run_id != lifecycle_run_id
                or binding.lifecycle_owner != lifecycle_lease.get("owner")):
            raise ActionApprovalPreconditionFailed("proposal lifecycle binding is stale")
        fresh = (
            ("autonomy:lease", lifecycle_run_id, "owner", lifecycle_lease["owner"]),
            ("scheduler:lease", scheduler_run_id, "owner_id", scheduler_owner_id),
        )
        return snapshots, fresh

    def _workflow_guard(self, goal: Goal, action_id: str, arguments_sha256: str, *,
                        expected_context: dict[str, Any] | None = None,
                        proposing: bool = False) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        if goal.kind != GoalKind.NOTE_WORKFLOW:
            return None, {}
        if self.workflow_repository is None or not goal.goal_id.startswith("note-workflow:"):
            raise ActionApprovalPreconditionFailed("workflow approval context unavailable")
        workflow_id = goal.goal_id.removeprefix("note-workflow:")
        try:
            current = self.workflow_repository.current_save_binding(workflow_id,
                action_id=None if proposing else action_id, arguments_sha256=arguments_sha256)
            source_kind = current.get("source_kind", "note")
            if source_kind == "uploaded_file":
                source_fields = ("source_kind", "source_id", "source_revision", "source_sha256")
            elif source_kind == "note":
                # Preserve the durable M22 approval-binding shape for old and new
                # verified-note workflows. Its source ID is the verified note ID.
                source_fields = ("source_note_id", "source_sha256")
            else:
                raise ValueError("unknown workflow source kind")
            context = {field: current[field] for field in ("workflow_id", "goal_id",
                *source_fields, "candidate_revision", "candidate_sha256", "filename")}
            if context["goal_id"] != goal.goal_id:
                raise ValueError("workflow goal mismatch")
            body_hash = _sha256(_canonical_json({"filename": current["filename"], "content": current["content"]}))
            if body_hash != arguments_sha256 or (not proposing and context != expected_context):
                raise ValueError("workflow candidate binding mismatch")
            snapshot = current["_workflow_snapshot"]
            if not isinstance(snapshot, tuple) or len(snapshot) != 2:
                raise ValueError("workflow snapshot missing")
            return context, {"note-workflow:" + workflow_id: snapshot}
        except Exception as exc:
            raise ActionApprovalPreconditionFailed("workflow save binding is stale") from exc

    def propose(self, goal: Goal, action_id: str, tool: Any,
                arguments: dict[str, Any], *, cycle: int) -> ApprovalBinding:
        if type(action_id) is not str or type(tool.name) is not str:
            raise ActionApprovalError("invalid action proposal")
        _request_id(action_id)
        projector = getattr(tool, "approval_safe_projection", None)
        if tool.name not in {"desktop_set_value", "workspace_create_note"} or not callable(projector):
            raise ActionApprovalPreconditionFailed("tool has no approved safe approval projection")
        if goal.kind in {GoalKind.NOTE, GoalKind.NOTE_WORKFLOW} and tool.name != "workspace_create_note":
            raise ActionApprovalPreconditionFailed("note goals may only create a note")
        projection = validate_action_projection(tool.name, projector(arguments))
        if projection is None:
            raise ActionApprovalPreconditionFailed("approval projection is invalid")
        if goal.status is not GoalStatus.IN_PROGRESS:
            raise ActionApprovalPreconditionFailed("goal is not in progress")
        arguments_json = _canonical_json(arguments)
        arguments_hash = _sha256(arguments_json)
        snapshots, fresh = self._live_snapshots()
        workflow_context, workflow_expected = self._workflow_guard(goal, action_id, arguments_hash,
                                                                  proposing=True)
        lifecycle = snapshots["autonomy:run"][0]
        lifecycle_lease = snapshots["autonomy:lease"][0]
        scheduler_lease = snapshots["scheduler:lease"][0]
        binding = ApprovalBinding(goal.goal_id, goal.version, goal.status.value,
            action_id, tool.name, arguments_hash, scheduler_lease["run_id"],
            scheduler_lease["owner_id"], scheduler_lease["parent_run_id"],
            lifecycle["run_id"], lifecycle_lease["owner"])
        proposal_key = f"action-approval:{action_id}"
        if self.store.get_state(proposal_key) is not None:
            raise ActionApprovalPreconditionFailed("action id already has a proposal")
        goal_key = self.goals._key(goal.goal_id)
        goal_data, goal_version = self._state(self.store, goal_key)
        if (goal_data is None or goal_version != goal.version
                or goal_data.get("status") != GoalStatus.IN_PROGRESS.value):
            raise ActionApprovalPreconditionFailed("goal changed before proposal")
        runtime_key = f"runtime:{goal.goal_id}"
        runtime_data, runtime_version = self._state(self.store, runtime_key)
        runtime_expected = (runtime_data, runtime_version)
        if not runtime_data:
            runtime_data = {"goal_id": goal.goal_id, "revision": 0}
        proposal = {"action_id": action_id, "binding": asdict(binding),
                    "safe_projection": projection,
                    "status": "pending", "proposed_at": datetime.now(timezone.utc).isoformat()}
        if workflow_context is not None:
            proposal["workflow_binding"] = workflow_context
        new_goal = {**goal_data, "status": GoalStatus.AWAITING_CONFIRMATION.value}
        last_action = {"action_id": action_id, "tool": tool.name,
                       "arguments_sha256": arguments_hash, "cycle": cycle,
                       "status": "awaiting_confirmation"}
        new_runtime = {**runtime_data, "last_action": last_action,
                       "revision": runtime_version + 1}
        event_id = f"action-approval-proposed:{action_id}"
        payload = {"action_id": action_id, "goal_id": goal.goal_id,
                   "goal_version": goal.version, "tool": tool.name,
                   "arguments_sha256": arguments_hash,
                   "scheduler_run_id": binding.scheduler_run_id,
                   "safe_projection": projection}
        try:
            self.store.update_states_with_idempotent_event(
                event_id=event_id, event_type="runtime.action_approval_proposed",
                event_payload=payload, idempotency_payload=payload,
                correlation_id=action_id,
                expected_states={**snapshots, **workflow_expected,
                    proposal_key: (None, 0), goal_key: (goal_data, goal_version),
                    runtime_key: runtime_expected},
                state_updates={proposal_key: proposal, goal_key: new_goal,
                               runtime_key: new_runtime},
                receipt_state_key=proposal_key, fresh_leases=fresh)
        except (IdempotencyConflict, StateSnapshotConflict, StateVersionConflict) as exc:
            raise ActionApprovalPreconditionFailed("proposal state changed concurrently") from exc
        with self._lock:
            self._pending[action_id] = _PendingAction(tool, arguments_json, arguments_hash, binding)
        return binding

    def get_proposal(self, action_id: str) -> dict[str, Any] | None:
        found = self.store.get_state(f"action-approval:{action_id}")
        return found[0] if found else None

    def binding_is_active(self, action_id: str) -> bool:
        """Public, fail-closed liveness check for the approved binding during a wait/tool call."""
        found = self.store.get_state(f"action-approval:{action_id}")
        if not found:
            return False
        proposal, _version = found
        status = proposal.get("status")
        if status not in {"claimed", "executing"}:
            return False
        try:
            binding = ApprovalBinding(**proposal["binding"])
            self._live_snapshots(binding)
            self._workflow_guard(self.goals.get(binding.goal_id), action_id,
                binding.arguments_sha256, expected_context=proposal.get("workflow_binding"))
            goal_data, goal_version = self._state(self.store, self.goals._key(binding.goal_id))
            runtime_data, _runtime_version = self._state(
                self.store, f"runtime:{binding.goal_id}")
            last = (runtime_data or {}).get("last_action") or {}
            if status == "claimed":
                pre_execution = (
                    goal_version == binding.goal_version + 2
                    and last.get("status") in {"awaiting_confirmation", "waiting_for_target"})
                prepared = (goal_version == binding.goal_version + 3
                            and last.get("status") == "prepared")
                return (goal_data is not None and (pre_execution or prepared)
                        and goal_data.get("status") == GoalStatus.IN_PROGRESS.value
                        and last.get("action_id") == action_id
                        and last.get("tool") == binding.tool
                        and last.get("arguments_sha256") == binding.arguments_sha256)
            return (goal_data is not None and goal_version == binding.goal_version + 3
                    and goal_data.get("status") == GoalStatus.IN_PROGRESS.value
                    and last.get("status") == "prepared"
                    and last.get("action_id") == action_id
                    and last.get("tool") == binding.tool
                    and last.get("arguments_sha256") == binding.arguments_sha256)
        except Exception:
            return False

    def decide(self, decision: str, *, request_id: str, action_id: str,
               binding: ApprovalBinding) -> dict[str, Any]:
        request_id = _request_id(request_id)
        if (decision not in {"approve", "deny"} or type(binding) is not ApprovalBinding
                or type(action_id) is not str):
            raise ActionApprovalError("invalid approval decision")
        _request_id(action_id)
        request_payload = {"request_id": request_id, "decision": decision,
                           "action_id": action_id, "binding": asdict(binding)}
        fingerprint = _sha256(_canonical_json(request_payload))
        event_id = f"action-approval-decision:{request_id}"
        receipt_key = self.RECEIPT_PREFIX + request_id
        try:
            replay = self.store.get_idempotent_event_receipt(
                event_id=event_id, idempotency_payload=request_payload,
                correlation_id=request_id, receipt_state_key=receipt_key)
        except IdempotencyConflict as exc:
            raise ActionApprovalIdempotencyConflict(
                "request id was used with another payload") from exc
        if replay:
            return replay[1]
        proposal_key = f"action-approval:{action_id}"
        proposal_data, proposal_version = self._state(self.store, proposal_key)
        if (not proposal_data or proposal_data.get("action_id") != action_id
                or proposal_data.get("binding") != asdict(binding)
                or proposal_data.get("status") != "pending"):
            raise ActionApprovalPreconditionFailed("proposal binding is stale or mismatched")
        snapshots, fresh = self._live_snapshots(binding)
        goal = self.goals.get(binding.goal_id)
        _, workflow_expected = self._workflow_guard(goal, action_id,
            binding.arguments_sha256, expected_context=proposal_data.get("workflow_binding"))
        workflow_updates = {}
        if decision == "deny" and goal.kind == GoalKind.NOTE_WORKFLOW:
            try:
                denial_snapshot, cancelled_workflow = self.workflow_repository.denial_guard_update(
                    goal.goal_id.removeprefix("note-workflow:"), action_id)
            except Exception as exc:
                raise ActionApprovalPreconditionFailed("workflow save binding is stale") from exc
            workflow_key = goal.goal_id
            if workflow_expected.get(workflow_key) != denial_snapshot:
                raise ActionApprovalPreconditionFailed("workflow changed during denial validation")
            workflow_updates[workflow_key] = cancelled_workflow
        goal_key = self.goals._key(binding.goal_id)
        goal_data, goal_version = self._state(self.store, goal_key)
        runtime_key = f"runtime:{binding.goal_id}"
        runtime_data, runtime_version = self._state(self.store, runtime_key)
        last_action = (runtime_data or {}).get("last_action") or {}
        if (goal_data is None or goal_version != binding.goal_version + 1
                or goal_data.get("status") != GoalStatus.AWAITING_CONFIRMATION.value
                or last_action.get("action_id") != action_id
                or last_action.get("tool") != binding.tool
                or last_action.get("arguments_sha256") != binding.arguments_sha256
                or last_action.get("status") != "awaiting_confirmation"):
            raise ActionApprovalPreconditionFailed("goal state changed after proposal")
        result_status = "accepted" if decision == "approve" else "denied"
        next_goal_status = GoalStatus.IN_PROGRESS.value if decision == "approve" else GoalStatus.CANCELLED.value
        new_goal = {**goal_data, "status": next_goal_status}
        new_proposal = {**proposal_data, "status": result_status,
                        "decision": decision, "request_id": request_id,
                        "request_fingerprint": fingerprint,
                        "decided_at": datetime.now(timezone.utc).isoformat()}
        receipt = {"request_id": request_id, "action_id": action_id,
                   "goal_id": binding.goal_id, "decision": decision,
                   "status": result_status, "request_fingerprint": fingerprint,
                   "arguments_sha256": binding.arguments_sha256}
        payload = {"request_id": request_id, "action_id": action_id,
                   "goal_id": binding.goal_id, "decision": decision,
                   "arguments_sha256": binding.arguments_sha256,
                   "scheduler_run_id": binding.scheduler_run_id}
        try:
            self.store.update_states_with_idempotent_event(
                event_id=event_id,
                event_type="runtime.action_approved" if decision == "approve" else "runtime.action_denied",
                event_payload=payload, idempotency_payload=request_payload,
                correlation_id=request_id,
                expected_states={**snapshots, **workflow_expected, proposal_key: (proposal_data, proposal_version),
                                 goal_key: (goal_data, goal_version),
                                 runtime_key: (runtime_data, runtime_version),
                                 receipt_key: (None, 0)},
                state_updates={proposal_key: new_proposal, goal_key: new_goal,
                               **workflow_updates, receipt_key: receipt}, receipt_state_key=receipt_key,
                fresh_leases=fresh)
        except IdempotencyConflict as exc:
            raise ActionApprovalIdempotencyConflict("request id was used with another payload") from exc
        except (StateSnapshotConflict, StateVersionConflict) as exc:
            raise ActionApprovalPreconditionFailed("approval preconditions changed concurrently") from exc
        if decision == "deny":
            with self._lock:
                self._pending.pop(action_id, None)
        return receipt

    def approve(self, **kwargs: Any) -> dict[str, Any]:
        return self.decide("approve", **kwargs)

    def deny(self, **kwargs: Any) -> dict[str, Any]:
        return self.decide("deny", **kwargs)

    def claim(self, action_id: str, tools: dict[str, Any]) -> ClaimedAction | None:
        proposal_key = f"action-approval:{action_id}"
        proposal_data, proposal_version = self._state(self.store, proposal_key)
        if not proposal_data or proposal_data.get("status") not in {"accepted", "claimed"}:
            return None
        binding = ApprovalBinding(**proposal_data["binding"])
        with self._lock:
            pending = self._pending.get(action_id)
        if proposal_data.get("status") == "claimed":
            if pending is None:
                self._mark_missing(action_id, proposal_data, proposal_version,
                                   uncertain=True)
            return None
        if pending is None:
            self._mark_missing(action_id, proposal_data, proposal_version,
                               uncertain=False)
            return None
        if (pending.binding != binding or pending.arguments_sha256 != binding.arguments_sha256
                or pending.tool is not tools.get(binding.tool)
                or _sha256(pending.arguments_json) != binding.arguments_sha256):
            self._mark_missing(action_id, proposal_data, proposal_version,
                               uncertain=False)
            return None
        snapshots, fresh = self._live_snapshots(binding)
        try:
            _, workflow_expected = self._workflow_guard(self.goals.get(binding.goal_id), action_id,
                binding.arguments_sha256, expected_context=proposal_data.get("workflow_binding"))
        except ActionApprovalPreconditionFailed:
            self._mark_missing(action_id, proposal_data, proposal_version, uncertain=False)
            return None
        goal_key = self.goals._key(binding.goal_id)
        goal_data, goal_version = self._state(self.store, goal_key)
        runtime_key = f"runtime:{binding.goal_id}"
        runtime_data, runtime_version = self._state(self.store, runtime_key)
        last_action = (runtime_data or {}).get("last_action") or {}
        if (goal_data is None or goal_version != binding.goal_version + 2
                or goal_data.get("status") != GoalStatus.IN_PROGRESS.value
                or last_action.get("action_id") != action_id
                or last_action.get("tool") != binding.tool
                or last_action.get("arguments_sha256") != binding.arguments_sha256
                or last_action.get("status") != "awaiting_confirmation"):
            self._mark_missing(action_id, proposal_data, proposal_version, uncertain=False)
            return None
        new_proposal = {**proposal_data, "status": "claimed",
                        "claimed_at": datetime.now(timezone.utc).isoformat()}
        payload = {"action_id": action_id, "goal_id": binding.goal_id,
                   "arguments_sha256": binding.arguments_sha256,
                   "scheduler_run_id": binding.scheduler_run_id}
        try:
            self.store.update_states_with_idempotent_event(
                event_id=f"action-approval-claim:{action_id}",
                event_type="runtime.action_approval_claimed", event_payload=payload,
                idempotency_payload=payload, correlation_id=action_id,
                expected_states={**snapshots, **workflow_expected, proposal_key: (proposal_data, proposal_version),
                                 goal_key: (goal_data, goal_version),
                                 runtime_key: (runtime_data, runtime_version)},
                state_updates={proposal_key: new_proposal},
                receipt_state_key=proposal_key, fresh_leases=fresh)
        except (IdempotencyConflict, StateSnapshotConflict, StateVersionConflict):
            return None
        arguments = json.loads(pending.arguments_json)
        return ClaimedAction(action_id, pending.tool, arguments,
                             pending.arguments_sha256, binding)

    def begin_execution(self, action_id: str) -> None:
        """Final durable gate immediately before the tool call; never replayable."""
        key = f"action-approval:{action_id}"
        proposal, proposal_version = self._state(self.store, key)
        if not proposal or proposal.get("status") != "claimed":
            raise ActionApprovalPreconditionFailed("approval claim is no longer executable")
        binding = ApprovalBinding(**proposal["binding"])
        snapshots, fresh = self._live_snapshots(binding)
        _, workflow_expected = self._workflow_guard(self.goals.get(binding.goal_id), action_id,
            binding.arguments_sha256, expected_context=proposal.get("workflow_binding"))
        workflow_updates = {}
        if self.goals.get(binding.goal_id).kind == GoalKind.NOTE_WORKFLOW:
            workflow_id = binding.goal_id.removeprefix("note-workflow:")
            try:
                snapshot, workflow_update = self.workflow_repository.execution_guard_update(workflow_id, action_id)
            except Exception as exc:
                raise ActionApprovalPreconditionFailed("workflow cannot enter execution") from exc
            workflow_key = "note-workflow:" + workflow_id
            if workflow_expected.get(workflow_key) != snapshot:
                raise ActionApprovalPreconditionFailed("workflow changed before execution freeze")
            workflow_updates[workflow_key] = workflow_update
        goal_key = self.goals._key(binding.goal_id)
        goal_data, goal_version = self._state(self.store, goal_key)
        runtime_key = f"runtime:{binding.goal_id}"
        runtime_data, runtime_version = self._state(self.store, runtime_key)
        last_action = (runtime_data or {}).get("last_action") or {}
        if (goal_data is None or goal_version != binding.goal_version + 3
                or goal_data.get("status") != GoalStatus.IN_PROGRESS.value
                or last_action.get("action_id") != action_id
                or last_action.get("tool") != binding.tool
                or last_action.get("arguments_sha256") != binding.arguments_sha256
                or last_action.get("status") != "prepared"):
            raise ActionApprovalPreconditionFailed("prepared action binding is stale")
        updated = {**proposal, "status": "executing",
                   "execution_started_at": datetime.now(timezone.utc).isoformat()}
        payload = {"action_id": action_id, "goal_id": binding.goal_id,
                   "arguments_sha256": binding.arguments_sha256,
                   "scheduler_run_id": binding.scheduler_run_id}
        try:
            self.store.update_states_with_idempotent_event(
                event_id=f"action-approval-executing:{action_id}",
                event_type="runtime.action_approval_execution_started",
                event_payload=payload, idempotency_payload=payload,
                correlation_id=action_id,
                expected_states={**snapshots, **workflow_expected, key: (proposal, proposal_version),
                                 goal_key: (goal_data, goal_version),
                                 runtime_key: (runtime_data, runtime_version)},
                state_updates={key: updated, **workflow_updates}, receipt_state_key=key,
                fresh_leases=fresh)
        except (IdempotencyConflict, StateSnapshotConflict, StateVersionConflict) as exc:
            raise ActionApprovalPreconditionFailed("execution preconditions changed concurrently") from exc

    def _mark_missing(self, action_id: str, proposal: dict[str, Any],
                      version: int, *, uncertain: bool) -> None:
        key = f"action-approval:{action_id}"
        status = "uncertain" if uncertain else "unexecutable"
        updated = {**proposal, "status": status,
                   "resolved_at": datetime.now(timezone.utc).isoformat()}
        payload = {"action_id": action_id, "goal_id": proposal["binding"]["goal_id"],
                   "status": status, "arguments_sha256": proposal["binding"]["arguments_sha256"]}
        try:
            goal_id = proposal["binding"]["goal_id"]
            goal_key = self.goals._key(goal_id)
            goal_data, goal_version = self._state(self.store, goal_key)
            runtime_key = f"runtime:{goal_id}"
            runtime_data, runtime_version = self._state(self.store, runtime_key)
            updates = {key: updated}
            expected = {key: (proposal, version)}
            if goal_data is not None and goal_data.get("status") == GoalStatus.IN_PROGRESS.value:
                updates[goal_key] = {**goal_data,
                    "status": GoalStatus.AWAITING_CONFIRMATION.value}
                expected[goal_key] = (goal_data, goal_version)
            if runtime_data is not None:
                last_action = runtime_data.get("last_action") or {}
                if last_action.get("action_id") == action_id:
                    next_action_status = "uncertain" if uncertain else "approval_unexecutable"
                    updates[runtime_key] = {**runtime_data,
                        "last_action": {**last_action, "status": next_action_status},
                        "revision": runtime_version + 1}
                    expected[runtime_key] = (runtime_data, runtime_version)
            self.store.update_states_with_idempotent_event(
                event_id=f"action-approval-{status}:{action_id}",
                event_type=f"runtime.action_approval_{status}", event_payload=payload,
                idempotency_payload=payload, correlation_id=action_id,
                expected_states=expected, state_updates=updates,
                receipt_state_key=key)
        except (IdempotencyConflict, StateSnapshotConflict, StateVersionConflict):
            return
        with self._lock:
            self._pending.pop(action_id, None)

    def invalidate_claim(self, action_id: str) -> None:
        found = self.store.get_state(f"action-approval:{action_id}")
        if found and found[0].get("status") == "claimed":
            self._mark_missing(action_id, found[0], found[1], uncertain=False)

    def mark_execution_uncertain(self, action_id: str) -> None:
        key = f"action-approval:{action_id}"
        found = self.store.get_state(key)
        if not found or found[0].get("status") not in {"claimed", "executing"}:
            return
        value = {**found[0], "status": "uncertain",
                 "resolved_at": datetime.now(timezone.utc).isoformat()}
        self.store.update_state(key, value,
            event_type="runtime.action_approval_execution_uncertain",
            event_payload={"action_id": action_id,
                           "arguments_sha256": found[0]["binding"]["arguments_sha256"]},
            expected_version=found[1], event_id=f"action-approval-execution-uncertain:{action_id}")

    def mark_execution_verified(self, action_id: str, result_sha256: str) -> None:
        """Consume a successful action durably, then release its volatile parameters."""
        if type(result_sha256) is not str or not re.fullmatch(r"[0-9a-f]{64}", result_sha256):
            raise ActionApprovalError("result_sha256 must be a lowercase SHA-256 digest")
        key = f"action-approval:{action_id}"
        found = self.store.get_state(key)
        if not found:
            raise ActionApprovalPreconditionFailed("action proposal is missing")
        proposal, version = found
        if proposal.get("status") == "verified":
            if proposal.get("result_sha256") != result_sha256:
                raise ActionApprovalIdempotencyConflict("verified result digest changed")
            with self._lock:
                self._pending.pop(action_id, None)
            return
        if proposal.get("status") != "executing":
            raise ActionApprovalPreconditionFailed("action is not executing")
        binding = proposal["binding"]
        updated = {**proposal, "status": "verified", "result_sha256": result_sha256,
                   "verified_at": datetime.now(timezone.utc).isoformat()}
        payload = {"action_id": action_id, "goal_id": binding["goal_id"],
                   "arguments_sha256": binding["arguments_sha256"],
                   "result_sha256": result_sha256,
                   "scheduler_run_id": binding["scheduler_run_id"]}
        try:
            self.store.update_states_with_idempotent_event(
                event_id=f"action-approval-verified:{action_id}",
                event_type="runtime.action_approval_execution_verified",
                event_payload=payload, idempotency_payload=payload,
                correlation_id=action_id,
                expected_states={key: (proposal, version)},
                state_updates={key: updated}, receipt_state_key=key)
        except IdempotencyConflict as exc:
            raise ActionApprovalIdempotencyConflict("verified action result conflicts") from exc
        except (StateSnapshotConflict, StateVersionConflict) as exc:
            raise ActionApprovalPreconditionFailed("verified action state changed concurrently") from exc
        with self._lock:
            self._pending.pop(action_id, None)

