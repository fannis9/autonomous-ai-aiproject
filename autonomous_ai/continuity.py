"""Read-only, deterministic continuity projection over durable goal records.

This module deliberately returns only fixed labels, timestamps, and bounded
opaque evidence IDs. It does not return event payloads or user/model content.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Any


PROJECTION_VERSION = 1
MAX_EVENT_SCAN = 10_000
MAX_EVIDENCE = 12
_GOAL_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\Z")
_GOAL_STATUSES = {"pending", "in_progress", "waiting", "awaiting_confirmation", "paused",
                  "completed", "cancelled", "failed", "budget_exhausted"}
_WORKFLOW_STATES = {"source_selected", "source_authorized", "candidate_ready",
                    "awaiting_save_approval", "saved_verified", "needs_attention", "cancelled"}
_APPROVAL_STATES = {"pending", "accepted", "denied", "claimed", "executing", "verified",
                    "uncertain", "unexecutable", "cancelled", "missing", "execution_uncertain"}
_ACTION_STATES = {"awaiting_confirmation", "prepared", "waiting_for_target", "verified",
                  "uncertain", "approval_unexecutable", "manually_resolved", "manually_reviewed"}
_EVENT_TYPES = frozenset({
    "goal.created", "goal.in_progress", "goal.paused", "goal.resumed", "goal.cancelled", "goal.completed",
    "goal.failed", "goal.waiting", "goal.woken", "goal.budget_exhausted", "goal.awaiting_confirmation",
    "goal.step_completed", "goal.cycle_reserved", "goal.tool_call_reserved",
    "runtime.goal_completion_decided", "runtime.terminated", "runtime.planned", "runtime.observed",
    "runtime.model_error", "runtime.planning_error", "runtime.observer_error", "runtime.tool_rejected",
    "runtime.tool_error", "runtime.action_awaiting_confirmation", "runtime.action_prepared",
    "runtime.action_waiting_for_target", "runtime.action_target_wait_unexecutable",
    "runtime.action_verified", "runtime.action_uncertain", "runtime.action_recovered",
    "runtime.action_recovery_required", "runtime.action_manually_resolved", "runtime.action_manually_reviewed",
    "runtime.action_approval_proposed", "runtime.action_approved", "runtime.action_denied",
    "runtime.action_approval_claimed", "runtime.action_approval_execution_started",
    "runtime.action_approval_execution_uncertain", "runtime.action_approval_execution_verified",
    "runtime.action_approval_cancelled_before_execute", "runtime.action_approval_unexecutable",
    "runtime.action_approval_uncertain",
    "runtime.action_approval_consume_uncertain", "note_workflow.source_stage_intent",
    "note_workflow.source_staged", "note_workflow.draft_prepared", "note_workflow.select_source",
    "note_workflow.authorize_source",
    "note_workflow.claim_generation", "note_workflow.write_candidate", "note_workflow.prepare_save",
    "note_workflow.bind_action", "note_workflow.saved_verified", "note_workflow.attention",
    "note_workflow.recover_generation", "note_workflow.pause", "note_workflow.continue",
    "note_workflow.cancel",
})
_TERMINAL = {"completed", "cancelled"}


@dataclass(frozen=True)
class EvidenceReference:
    source: str
    record_id: str
    event_type: str | None = None
    occurred_at: str | None = None


@dataclass(frozen=True)
class GoalContinuity:
    projection_version: int
    goal_id: str
    status: str
    last_completed: str
    pending: str
    blocker: str
    next_required_action: str
    updated_at: str
    evidence: tuple[EvidenceReference, ...]
    unknown: tuple[str, ...]


def _timestamp(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except (ValueError, TypeError, OverflowError):
        return None


def _state(store: Any, key: str) -> tuple[dict[str, Any] | None, int | None]:
    try:
        found = store.get_state(key)
    except Exception:
        return None, None
    if found is None:
        return None, None
    value, version = found
    if not isinstance(value, dict) or isinstance(version, bool) or not isinstance(version, int):
        return None, None
    return value, version


class GoalContinuityService:
    """Build an immutable projection from the current SQLite state and event journal."""

    def __init__(self, store: Any, *, max_event_scan: int = MAX_EVENT_SCAN,
                 max_evidence: int = MAX_EVIDENCE):
        if type(max_event_scan) is not int or not 1 <= max_event_scan <= MAX_EVENT_SCAN:
            raise ValueError("max_event_scan outside fixed bounds")
        if type(max_evidence) is not int or not 1 <= max_evidence <= MAX_EVIDENCE:
            raise ValueError("max_evidence outside fixed bounds")
        self._store = store
        self._max_event_scan = max_event_scan
        self._max_evidence = max_evidence

    def project(self, goal_id: str) -> GoalContinuity:
        if not isinstance(goal_id, str) or not _GOAL_ID.fullmatch(goal_id):
            raise ValueError("invalid goal_id")
        unknown: set[str] = set()
        evidence: list[EvidenceReference] = []
        times: list[str] = []
        explicit_update_times: list[str] = []
        goal, goal_version = _state(self._store, f"goal:{goal_id}")
        if goal is None:
            unknown.add("goal_state_missing_or_invalid")
        elif goal.get("goal_id") != goal_id or goal.get("status") not in _GOAL_STATUSES:
            goal = None
            unknown.add("goal_state_conflict_or_invalid")
        else:
            evidence.append(EvidenceReference("goal_state", f"goal:{goal_id}"))
            stamp = _timestamp(goal.get("updated_at")) or _timestamp(goal.get("created_at"))
            if stamp:
                times.append(stamp)
            update_stamp = _timestamp(goal.get("updated_at"))
            if update_stamp:
                explicit_update_times.append(update_stamp)

        runtime, _runtime_version = _state(self._store, f"runtime:{goal_id}")
        if runtime is not None:
            if runtime.get("goal_id") != goal_id:
                runtime = None
                unknown.add("runtime_checkpoint_conflict")
            else:
                evidence.append(EvidenceReference("runtime_checkpoint", f"runtime:{goal_id}"))
        else:
            unknown.add("runtime_checkpoint_missing_or_invalid")

        workflow = None
        workflow_id = goal_id.removeprefix("note-workflow:") if goal_id.startswith("note-workflow:") else None
        if workflow_id is not None:
            if not _UUID.fullmatch(workflow_id):
                unknown.add("note_workflow_id_invalid")
            else:
                workflow, _workflow_version = _state(self._store, f"note-workflow:{workflow_id}")
                if workflow is None or workflow.get("workflow_id") != workflow_id or workflow.get("state") not in _WORKFLOW_STATES:
                    workflow = None
                    unknown.add("note_workflow_missing_or_invalid")
                else:
                    evidence.append(EvidenceReference("note_workflow", f"note-workflow:{workflow_id}"))
                    stamp = _timestamp(workflow.get("updated_at")) or _timestamp(workflow.get("created_at"))
                    if stamp:
                        times.append(stamp)
                    update_stamp = _timestamp(workflow.get("updated_at"))
                    if update_stamp:
                        explicit_update_times.append(update_stamp)
                    if workflow.get("goal_id") != goal_id:
                        workflow = None
                        unknown.add("goal_workflow_state_conflict")

        last_action = runtime.get("last_action") if runtime else None
        if last_action is not None and not isinstance(last_action, dict):
            last_action = None
            unknown.add("runtime_action_invalid")
        if isinstance(last_action, dict) and last_action.get("status") not in _ACTION_STATES:
            last_action = None
            unknown.add("runtime_action_status_unknown")

        approval = None
        action_id = None
        if isinstance(last_action, dict):
            candidate = last_action.get("action_id")
            if isinstance(candidate, str) and _UUID.fullmatch(candidate):
                action_id = candidate
        if action_id is None and workflow and isinstance(workflow.get("action_id"), str):
            candidate = workflow["action_id"]
            if _UUID.fullmatch(candidate):
                action_id = candidate
        if action_id:
            approval, _approval_version = _state(self._store, f"action-approval:{action_id}")
            if approval is not None:
                binding = approval.get("binding")
                if (approval.get("action_id") != action_id or not isinstance(binding, dict)
                        or binding.get("goal_id") != goal_id or approval.get("status") not in _APPROVAL_STATES):
                    approval = None
                    unknown.add("action_approval_conflict_or_invalid")
                else:
                    evidence.append(EvidenceReference("action_approval", action_id))
                    stamp = _timestamp(approval.get("decided_at")) or _timestamp(approval.get("created_at"))
                    if stamp:
                        times.append(stamp)
            else:
                unknown.add("action_approval_missing_or_invalid")

        event_evidence, overflow, latest_event_at = self._event_evidence(goal_id, workflow_id)
        evidence.extend(event_evidence)
        times.extend(ref.occurred_at for ref in event_evidence if ref.occurred_at)
        if overflow:
            unknown.add("event_evidence_scan_limit")

        # Conflicting durable workflow and goal statuses invalidate inferred progress.
        status = goal.get("status") if goal else "unknown"
        if goal and workflow:
            expected = {
                "saved_verified": "completed", "cancelled": "cancelled",
                "candidate_ready": "awaiting_confirmation", "awaiting_save_approval": "awaiting_confirmation",
                "needs_attention": "paused", "source_selected": "pending", "source_authorized": "pending",
            }.get(workflow["state"])
            if workflow["state"] == "awaiting_save_approval" and workflow.get("action_id") is None:
                expected = "in_progress"
            if expected and status != expected:
                status = "unknown"
                unknown.add("goal_workflow_status_conflict")
        elif goal and goal.get("kind") == "note_workflow":
            status = "unknown"
            unknown.add("note_workflow_state_required")

        completed_steps = goal.get("completed_steps") if goal else None
        if isinstance(completed_steps, list) and all(isinstance(item, str) for item in completed_steps):
            last_completed = "goal_step_recorded" if completed_steps else "none_recorded"
        else:
            last_completed = "unknown"
            unknown.add("completed_steps_unknown")
        if isinstance(last_action, dict) and last_action.get("status") == "verified":
            last_completed = "action_verified"

        pending = "unknown"
        blocker = "unknown"
        next_action = "unknown"
        if status in _TERMINAL:
            pending, blocker, next_action = "none", "none", "none"
        elif status == "awaiting_confirmation":
            if approval and approval.get("status") == "pending":
                pending, blocker, next_action = "action_confirmation", "user_confirmation_required", "review_action"
            elif approval and approval.get("status") == "unexecutable":
                pending, blocker, next_action = "action_reproposal", "action_not_executable", "review_action_before_reproposal"
            elif approval and approval.get("status") == "uncertain":
                pending, blocker, next_action = "action_outcome", "action_outcome_uncertain", "review_action_outcome"
            elif isinstance(last_action, dict) and last_action.get("status") == "awaiting_confirmation":
                unknown.add("action_approval_missing_or_invalid")
            else:
                unknown.add("confirmation_binding_unknown")
        elif status == "waiting":
            pending, blocker, next_action = "wake_time", "waiting_for_wake_time", "wait_until_wake_time"
        elif status == "paused":
            pending, blocker, next_action = "resume_or_review", "goal_paused", "review_and_resume_goal"
        elif status == "pending":
            pending, blocker, next_action = "goal_start", "none", "start_goal"
        elif status == "in_progress":
            if isinstance(last_action, dict) and last_action.get("status") == "approval_unexecutable":
                pending, blocker, next_action = "action_reproposal", "action_not_executable", "review_action_before_reproposal"
            elif (isinstance(last_action, dict) and last_action.get("status") == "awaiting_confirmation"
                    and approval and approval.get("status") == "accepted"):
                pending, blocker, next_action = "approved_action_execution", "none", "continue_goal"
            elif approval and approval.get("status") in {"claimed", "executing"}:
                pending, blocker, next_action = "action_execution", "action_in_progress", "wait_for_action_result"
            elif isinstance(last_action, dict) and last_action.get("status") in {"prepared", "uncertain"}:
                pending, blocker, next_action = "action_outcome", "action_outcome_requires_review", "review_action_outcome"
            elif isinstance(last_action, dict) and last_action.get("status") == "waiting_for_target":
                pending, blocker, next_action = "target_availability", "waiting_for_target", "review_target_availability"
            else:
                pending, blocker, next_action = "goal_work", "none", "continue_goal"
        elif status == "failed":
            pending, blocker, next_action = "failure_review", "goal_failed", "review_failure_before_resume"
        elif status == "budget_exhausted":
            pending, blocker, next_action = "budget_decision", "goal_budget_exhausted", "review_budget_or_stop"

        if workflow and workflow.get("state") == "needs_attention":
            err = workflow.get("error_code")
            if err in {"workflow_draft_uncertain", "workflow_save_uncertain", "workflow_source_stage_uncertain"}:
                pending, blocker, next_action = "uncertain_workflow_outcome", "workflow_outcome_uncertain", "review_workflow_outcome"
            elif err in {"workflow_context_exceeded", "workflow_context_preflight_unavailable"}:
                pending, blocker, next_action = "context_preflight", err, "review_context_limits"
            else:
                pending, blocker, next_action = "workflow_review", "workflow_needs_attention", "review_workflow"

        evidence = sorted(set(evidence), key=lambda item: (item.occurred_at or "", item.source, item.record_id))
        evidence = evidence[-self._max_evidence:]
        if overflow:
            updated_at = max(explicit_update_times) if explicit_update_times else "unknown"
        elif explicit_update_times:
            updated_at = max(explicit_update_times)
        elif latest_event_at:
            updated_at = latest_event_at
        else:
            updated_at = max(times) if times else "unknown"
        if updated_at == "unknown":
            unknown.add("updated_at_unavailable")
        return GoalContinuity(PROJECTION_VERSION, goal_id, status, last_completed, pending,
            blocker, next_action, updated_at, tuple(evidence), tuple(sorted(unknown)))

    def _event_evidence(self, goal_id: str, workflow_id: str | None
                        ) -> tuple[list[EvidenceReference], bool, str | None]:
        try:
            rows = self._store.list_events_with_sequence(after_sequence=0, limit=self._max_event_scan + 1)
        except Exception:
            return [], True, None
        if not isinstance(rows, list) or len(rows) > self._max_event_scan:
            return [], True, None
        result: list[EvidenceReference] = []
        latest_event_at = None
        for _sequence, event in rows:
            try:
                if event.event_type not in _EVENT_TYPES or not isinstance(event.payload, dict):
                    continue
                payload_goal = event.payload.get("goal_id")
                payload_workflow = event.payload.get("workflow_id")
                if payload_goal != goal_id and not (workflow_id and payload_workflow == workflow_id):
                    continue
                event_id = event.event_id
                stamp = _timestamp(event.occurred_at.isoformat())
                if not isinstance(event_id, str) or not event_id or len(event_id) > 256:
                    continue
                result.append(EvidenceReference("event", event_id, event.event_type, stamp))
                latest_event_at = stamp
            except Exception:
                continue
        result.sort(key=lambda item: (item.occurred_at or "", item.record_id))
        return result[-self._max_evidence:], False, latest_event_at


def project_goal_continuity(store: Any, goal_id: str) -> GoalContinuity:
    """Convenience function for one deterministic read-only projection."""
    return GoalContinuityService(store).project(goal_id)


__all__ = ["EvidenceReference", "GoalContinuity", "GoalContinuityService",
           "PROJECTION_VERSION", "project_goal_continuity"]
