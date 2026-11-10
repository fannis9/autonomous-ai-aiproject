"""Fixed, read-only projection of one pending proactive suggestion."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any, Callable
from uuid import UUID

from .reflection import PersistentReflectionEngine
from .store import (IdempotencyConflict, SQLiteStore, StateSnapshotConflict,
                    StateVersionConflict)


class SuggestionNotFound(LookupError):
    """Generic result for malformed, missing, expired, or ineligible items."""

    def __init__(self) -> None:
        super().__init__("not_found")


class SuggestionControlError(ValueError):
    pass


class SuggestionControlInvalidRequest(SuggestionControlError):
    pass


class SuggestionControlPreconditionFailed(SuggestionControlError):
    pass


class SuggestionControlIdempotencyConflict(SuggestionControlError):
    pass


_REFLECTION_GOAL_ID = re.compile(r"goal-[0-9a-f]{24}\Z", re.ASCII)
_REFLECTION_MEMORY_ID = re.compile(r"mem-[0-9a-f]{24}\Z", re.ASCII)
_SUPERVISOR_ID = re.compile(r"[0-9a-f]{24}\Z", re.ASCII)
_SUPERVISOR_CANDIDATE_PREFIX = "supervisor:candidate-goal:"
_SETTINGS_KEY = "proactive:settings"
_DECISION_PREFIX = "proactive:decision:"
_FEEDBACK_PREFIX = "proactive:feedback:"
_RECEIPT_PREFIX = "proactive:receipt:"
_SNOOZE_DURATIONS = frozenset({3600, 86400, 604800})
_QUIET_DURATIONS = frozenset({3600, 28800, 86400})
_FEEDBACK_RATINGS = frozenset({"useful", "not_useful"})
_MAX_PRESENTED = 1

_FIXED_PROJECTIONS: dict[tuple[str, str], tuple[str, str]] = {
    ("goal", "exploration"): ("GOAL_REVIEW", "有一项目标建议供你复核。"),
    ("goal", "system_maintenance"): ("GOAL_REVIEW", "有一项目标建议供你复核。"),
    ("memory", "semantic"): ("MEMORY_REVIEW", "有一条记忆建议供你复核。"),
    ("memory", "self_state"): ("MEMORY_REVIEW", "有一条记忆建议供你复核。"),
    ("memory", "prospective"): ("MEMORY_ORGANIZE", "有一条记忆建议值得整理。"),
    ("supervisor", "exploration"): ("SUPERVISOR_FOLLOW_UP", "有一项跟进建议供你复核。"),
}


def _utc_datetime(value: Any) -> datetime:
    if not isinstance(value, str) or not 1 <= len(value) <= 40 or not value.isascii():
        raise ValueError("invalid timestamp")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError as exc:
        raise ValueError("invalid timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError("timestamp must be UTC")
    return parsed.astimezone(timezone.utc)


def _confidence_bucket(value: Any) -> str:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not 0 <= value <= 1):
        raise ValueError("invalid confidence")
    if value < 0.8:
        return "low"
    if value < 0.9:
        return "medium"
    return "high"


def _source_for_id(candidate_id: Any) -> tuple[str, str, re.Pattern[str]]:
    if not isinstance(candidate_id, str) or not candidate_id.isascii() or len(candidate_id) > 29:
        raise SuggestionNotFound
    if _REFLECTION_GOAL_ID.fullmatch(candidate_id):
        return ("goal", PersistentReflectionEngine.GOAL_PREFIX + candidate_id,
                _REFLECTION_GOAL_ID)
    if _REFLECTION_MEMORY_ID.fullmatch(candidate_id):
        return ("memory", PersistentReflectionEngine.MEMORY_PREFIX + candidate_id,
                _REFLECTION_MEMORY_ID)
    if _SUPERVISOR_ID.fullmatch(candidate_id):
        return ("supervisor", f"{_SUPERVISOR_CANDIDATE_PREFIX}{candidate_id}",
                _SUPERVISOR_ID)
    raise SuggestionNotFound


def _canonical_uuid(value: Any) -> str:
    if not isinstance(value, str):
        raise SuggestionControlInvalidRequest("request_id must be a canonical UUID")
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError, TypeError) as exc:
        raise SuggestionControlInvalidRequest("request_id must be a canonical UUID") from exc
    if str(parsed) != value:
        raise SuggestionControlInvalidRequest("request_id must be a canonical UUID")
    return value


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise SuggestionControlInvalidRequest("clock must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()


class ProactiveInbox:
    """Fixed suggestion projection plus separate user presentation controls."""

    def __init__(self, store: SQLiteStore, *,
                 clock: Callable[[], datetime] | None = None):
        self.store = store
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def _project_with_version(self, candidate_id: str) -> tuple[dict[str, Any], int, str, Any]:
        source, state_key, id_pattern = _source_for_id(candidate_id)
        if not id_pattern.fullmatch(candidate_id):
            raise SuggestionNotFound

        found = self.store.get_state(state_key)
        if found is None:
            raise SuggestionNotFound
        candidate, version = found
        if not isinstance(candidate, dict):
            raise SuggestionNotFound
        if candidate.get("candidate_id") != candidate_id:
            raise SuggestionNotFound
        if candidate.get("status") != "awaiting_review":
            raise SuggestionNotFound

        try:
            if source == "goal":
                if candidate.get("candidate_type") != "goal":
                    raise ValueError("source/type mismatch")
                mapping_key = ("goal", candidate.get("kind"))
                expires_at = _utc_datetime(candidate.get("expires_at"))
            elif source == "memory":
                if candidate.get("candidate_type") != "memory":
                    raise ValueError("source/type mismatch")
                mapping_key = ("memory", candidate.get("category"))
                expires_at = _utc_datetime(candidate.get("expires_at"))
            else:
                stored_type = candidate.get("candidate_type")
                if stored_type is not None and stored_type != "supervisor":
                    raise ValueError("source/type mismatch")
                mapping_key = ("supervisor", candidate.get("kind"))
                expiry = candidate.get("expires_at")
                if (isinstance(expiry, bool) or not isinstance(expiry, (int, float))
                        or not math.isfinite(expiry)):
                    raise ValueError("invalid expiry")
                expires_at = datetime.fromtimestamp(expiry, timezone.utc)
            code, display_text = _FIXED_PROJECTIONS[mapping_key]
            created_at = _utc_datetime(candidate.get("created_at")).isoformat()
            confidence_bucket = _confidence_bucket(candidate.get("confidence"))
            current_time = self._clock()
            if (not isinstance(current_time, datetime) or current_time.tzinfo is None
                    or current_time.utcoffset() is None):
                raise ValueError("invalid lookup clock")
            current_time = current_time.astimezone(timezone.utc)
            if expires_at <= current_time:
                raise ValueError("candidate expired")
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            raise SuggestionNotFound from None

        return ({
            "candidate_id": candidate_id,
            "candidate_type": source,
            "suggestion_code": code,
            "display_text": display_text,
            "created_at": created_at,
            "confidence_bucket": confidence_bucket,
            "actionable": False,
        }, version, state_key, candidate)

    def _decision(self, candidate_id: str, candidate_version: int) -> dict[str, Any] | None:
        found = self.store.get_state(_DECISION_PREFIX + candidate_id)
        value = found[0] if found else None
        if (not isinstance(value, dict) or value.get("schema_version") != 1
                or value.get("candidate_id") != candidate_id
                or value.get("candidate_version") != candidate_version
                or value.get("status") not in {"snoozed", "rejected"}):
            return None
        return value

    def _feedback(self, candidate_id: str, candidate_version: int) -> dict[str, Any] | None:
        found = self.store.get_state(_FEEDBACK_PREFIX + candidate_id)
        value = found[0] if found else None
        if (not isinstance(value, dict) or value.get("schema_version") != 1
                or value.get("candidate_id") != candidate_id
                or value.get("candidate_version") != candidate_version
                or value.get("rating") not in _FEEDBACK_RATINGS):
            return None
        return value

    def get_suggestion(self, candidate_id: str) -> dict[str, Any]:
        """Return the fixed seven-field projection unless this version is suppressed."""
        projection, version, _state_key, _candidate = self._project_with_version(candidate_id)
        decision = self._decision(candidate_id, version)
        if decision is not None:
            if decision["status"] == "rejected":
                raise SuggestionNotFound
            try:
                if _utc_datetime(decision.get("snoozed_until")) > self._now():
                    raise SuggestionNotFound
            except ValueError:
                raise SuggestionNotFound from None
        return projection

    def _now(self) -> datetime:
        value = self._clock()
        if (not isinstance(value, datetime) or value.tzinfo is None
                or value.utcoffset() is None):
            raise SuggestionControlInvalidRequest("clock must be timezone-aware")
        return value.astimezone(timezone.utc)

    def settings(self) -> dict[str, Any]:
        found = self.store.get_state(_SETTINGS_KEY)
        if found is None:
            return {"schema_version": 1, "version": 0, "quiet_until": None,
                    "updated_at": None}
        value, version = found
        if (not isinstance(value, dict) or value.get("schema_version") != 1
                or (value.get("quiet_until") is not None
                    and not isinstance(value.get("quiet_until"), str))):
            raise SuggestionControlInvalidRequest("stored proactive settings are invalid")
        if value.get("quiet_until") is not None:
            _utc_datetime(value["quiet_until"])
        return {"schema_version": 1, "version": version,
                "quiet_until": value.get("quiet_until"),
                "updated_at": value.get("updated_at")
                if isinstance(value.get("updated_at"), str) else None}

    def queue_view(self, candidate_ids: list[str]) -> dict[str, Any]:
        """Return at most one presentation; backlog is represented only by counts."""
        settings = self.settings()
        now = self._now()
        quiet_until = (_utc_datetime(settings["quiet_until"])
                       if settings["quiet_until"] else None)
        quiet_active = bool(quiet_until and quiet_until > now)
        eligible: list[dict[str, Any]] = []
        snoozed = rejected = invalid = 0
        feedback_counts = {"useful": 0, "not_useful": 0}
        for candidate_id in dict.fromkeys(candidate_ids[:400]):
            try:
                projection, version, _state_key, _candidate = self._project_with_version(candidate_id)
            except SuggestionNotFound:
                invalid += 1
                continue
            feedback = self._feedback(candidate_id, version)
            rating = feedback["rating"] if feedback else None
            if rating is not None:
                feedback_counts[rating] += 1
            decision = self._decision(candidate_id, version)
            if decision is not None and decision["status"] == "rejected":
                rejected += 1
                continue
            if decision is not None and decision["status"] == "snoozed":
                try:
                    if _utc_datetime(decision.get("snoozed_until")) > now:
                        snoozed += 1
                        continue
                except ValueError:
                    invalid += 1
                    continue
            eligible.append({**projection, "candidate_version": version,
                             "feedback": rating})
        eligible.sort(key=lambda item: (item["created_at"], item["candidate_id"]))
        items = [] if quiet_active else eligible[:_MAX_PRESENTED]
        return {"schema_version": 1, "quiet_active": quiet_active,
                "quiet_until": quiet_until.isoformat() if quiet_active else None,
                "settings_version": settings["version"],
                "items": items, "presented_count": len(items),
                "queued_count": len(eligible),
                "hidden_backlog_count": len(eligible) - len(items),
                "snoozed_count": snoozed, "rejected_count": rejected,
                "invalid_count": invalid, "max_presented": _MAX_PRESENTED,
                "feedback_summary": {
                    "useful_count": feedback_counts["useful"],
                    "not_useful_count": feedback_counts["not_useful"],
                    "rated_count": sum(feedback_counts.values()),
                }}

    def feedback_checked(self, *, request_id: str, candidate_id: str,
                         expected_candidate_version: int, rating: str) -> dict[str, Any]:
        request_id = _canonical_uuid(request_id)
        if (isinstance(expected_candidate_version, bool)
                or not isinstance(expected_candidate_version, int)
                or expected_candidate_version < 1
                or rating not in _FEEDBACK_RATINGS):
            raise SuggestionControlInvalidRequest("suggestion feedback is invalid")
        source, candidate_key, _pattern = _source_for_id(candidate_id)
        receipt_key = _RECEIPT_PREFIX + request_id
        receipt_found = self.store.get_state(receipt_key)
        receipt_current, receipt_version = receipt_found if receipt_found else (None, 0)
        candidate_found = self.store.get_state(candidate_key)
        candidate, candidate_version = candidate_found if candidate_found else (None, 0)
        feedback_key = _FEEDBACK_PREFIX + candidate_id
        feedback_found = self.store.get_state(feedback_key)
        feedback_current, feedback_version = feedback_found if feedback_found else (None, 0)
        if receipt_found is None:
            if candidate_version != expected_candidate_version:
                raise SuggestionControlPreconditionFailed("candidate version changed")
            try:
                _projection, projected_version, _key, _value = self._project_with_version(candidate_id)
            except SuggestionNotFound as exc:
                raise SuggestionControlPreconditionFailed("candidate is unavailable") from exc
            if projected_version != expected_candidate_version:
                raise SuggestionControlPreconditionFailed("candidate version changed")
        previous_rating = (feedback_current.get("rating")
                           if isinstance(feedback_current, dict)
                           and feedback_current.get("candidate_version")
                           == expected_candidate_version
                           and feedback_current.get("rating") in _FEEDBACK_RATINGS else None)
        now = self._now()
        state = {"schema_version": 1, "candidate_id": candidate_id,
                 "candidate_version": expected_candidate_version,
                 "source": source, "rating": rating,
                 "updated_at": now.isoformat(), "request_id": request_id}
        event_id = f"proactive-feedback:{request_id}"
        receipt = {"schema_version": 1, "request_id": request_id,
                   "action": "suggestion_feedback", "status": "accepted",
                   "candidate_id": candidate_id,
                   "candidate_version": expected_candidate_version,
                   "rating": rating, "previous_rating": previous_rating,
                   "state": rating, "event_id": event_id,
                   "receipt_id": request_id, "updated_at": now.isoformat()}
        idempotency = {"request_id": request_id, "candidate_id": candidate_id,
                       "expected_candidate_version": expected_candidate_version,
                       "rating": rating}
        try:
            _event, created, stored = self.store.update_states_with_idempotent_event(
                event_id=event_id, event_type="proactive.suggestion_feedback_recorded",
                event_payload={**idempotency, "source": source,
                               "candidate_content_persisted": False},
                idempotency_payload=idempotency, correlation_id=request_id,
                expected_states={candidate_key: (candidate, candidate_version),
                                 feedback_key: (feedback_current, feedback_version),
                                 receipt_key: (receipt_current, receipt_version)},
                state_updates={feedback_key: state, receipt_key: receipt},
                receipt_state_key=receipt_key)
        except (StateVersionConflict, StateSnapshotConflict) as exc:
            raise SuggestionControlPreconditionFailed("suggestion feedback changed concurrently") from exc
        except IdempotencyConflict as exc:
            raise SuggestionControlIdempotencyConflict("feedback request ID was reused") from exc
        return {**stored, "receipt_status": "accepted" if created else "replayed"}

    def decide_checked(self, *, action: str, request_id: str, candidate_id: str,
                       expected_candidate_version: int,
                       duration_seconds: int | None = None) -> dict[str, Any]:
        if action not in {"snooze", "reject"}:
            raise SuggestionControlInvalidRequest("suggestion action is invalid")
        request_id = _canonical_uuid(request_id)
        if (isinstance(expected_candidate_version, bool)
                or not isinstance(expected_candidate_version, int)
                or expected_candidate_version < 1):
            raise SuggestionControlInvalidRequest("candidate version is invalid")
        if ((action == "snooze" and duration_seconds not in _SNOOZE_DURATIONS)
                or (action == "reject" and duration_seconds is not None)):
            raise SuggestionControlInvalidRequest("suggestion duration is invalid")
        source, candidate_key, _pattern = _source_for_id(candidate_id)
        receipt_key = _RECEIPT_PREFIX + request_id
        receipt_found = self.store.get_state(receipt_key)
        receipt_current, receipt_version = receipt_found if receipt_found else (None, 0)
        candidate_found = self.store.get_state(candidate_key)
        candidate, candidate_version = candidate_found if candidate_found else (None, 0)
        decision_key = _DECISION_PREFIX + candidate_id
        decision_found = self.store.get_state(decision_key)
        decision_current, decision_version = decision_found if decision_found else (None, 0)
        if receipt_found is None:
            if candidate_version != expected_candidate_version:
                raise SuggestionControlPreconditionFailed("candidate version changed")
            try:
                _projection, projected_version, _key, _value = self._project_with_version(candidate_id)
            except SuggestionNotFound as exc:
                raise SuggestionControlPreconditionFailed("candidate is unavailable") from exc
            if projected_version != expected_candidate_version:
                raise SuggestionControlPreconditionFailed("candidate version changed")
        now = self._now()
        snoozed_until = (_iso_utc(datetime.fromtimestamp(
            now.timestamp() + int(duration_seconds), timezone.utc))
            if action == "snooze" else None)
        state = {"schema_version": 1, "candidate_id": candidate_id,
                 "candidate_version": expected_candidate_version,
                 "source": source, "status": "snoozed" if action == "snooze" else "rejected",
                 "snoozed_until": snoozed_until, "updated_at": now.isoformat(),
                 "request_id": request_id}
        event_id = f"proactive-decision:{request_id}"
        receipt = {"schema_version": 1, "request_id": request_id,
                   "action": f"suggestion_{action}", "status": "accepted",
                   "candidate_id": candidate_id,
                   "candidate_version": expected_candidate_version,
                   "state": state["status"], "snoozed_until": snoozed_until,
                   "event_id": event_id, "receipt_id": request_id,
                   "updated_at": now.isoformat()}
        idempotency = {"request_id": request_id, "action": action,
                       "candidate_id": candidate_id,
                       "expected_candidate_version": expected_candidate_version,
                       "duration_seconds": duration_seconds}
        try:
            _event, created, stored = self.store.update_states_with_idempotent_event(
                event_id=event_id, event_type=f"proactive.suggestion_{state['status']}",
                event_payload={**idempotency, "source": source,
                               "snoozed_until": snoozed_until,
                               "candidate_content_persisted": False},
                idempotency_payload=idempotency, correlation_id=request_id,
                expected_states={candidate_key: (candidate, candidate_version),
                                 decision_key: (decision_current, decision_version),
                                 receipt_key: (receipt_current, receipt_version)},
                state_updates={decision_key: state, receipt_key: receipt},
                receipt_state_key=receipt_key)
        except (StateVersionConflict, StateSnapshotConflict) as exc:
            raise SuggestionControlPreconditionFailed("suggestion changed concurrently") from exc
        except IdempotencyConflict as exc:
            raise SuggestionControlIdempotencyConflict("suggestion request ID was reused") from exc
        return {**stored, "receipt_status": "accepted" if created else "replayed"}

    def set_quiet_checked(self, *, request_id: str, expected_version: int,
                          duration_seconds: int | None) -> dict[str, Any]:
        request_id = _canonical_uuid(request_id)
        if (isinstance(expected_version, bool) or not isinstance(expected_version, int)
                or expected_version < 0
                or duration_seconds not in {*_QUIET_DURATIONS, None}):
            raise SuggestionControlInvalidRequest("quiet request is invalid")
        found = self.store.get_state(_SETTINGS_KEY)
        current, current_version = found if found else (None, 0)
        receipt_key = _RECEIPT_PREFIX + request_id
        receipt_found = self.store.get_state(receipt_key)
        receipt_current, receipt_version = receipt_found if receipt_found else (None, 0)
        if current_version != expected_version and receipt_found is None:
            raise SuggestionControlPreconditionFailed("quiet settings version changed")
        now = self._now()
        quiet_until = (_iso_utc(datetime.fromtimestamp(
            now.timestamp() + int(duration_seconds), timezone.utc))
            if duration_seconds is not None else None)
        state = {"schema_version": 1, "quiet_until": quiet_until,
                 "updated_at": now.isoformat(), "request_id": request_id}
        action = "suggestion_quiet" if duration_seconds is not None else "suggestion_quiet_clear"
        event_id = f"proactive-control:{request_id}"
        receipt = {"schema_version": 1, "request_id": request_id,
                   "action": action, "status": "accepted",
                   "state": "quiet" if quiet_until else "active",
                   "quiet_until": quiet_until, "previous_version": current_version,
                   "new_version": current_version + 1,
                   "event_id": event_id, "receipt_id": request_id,
                   "updated_at": now.isoformat()}
        idempotency = {"request_id": request_id, "expected_version": expected_version,
                       "duration_seconds": duration_seconds}
        try:
            _event, created, stored = self.store.update_states_with_idempotent_event(
                event_id=event_id, event_type=("proactive.quiet_set" if quiet_until
                                               else "proactive.quiet_cleared"),
                event_payload={**idempotency, "quiet_until": quiet_until},
                idempotency_payload=idempotency, correlation_id=request_id,
                expected_states={_SETTINGS_KEY: (current, current_version),
                                 receipt_key: (receipt_current, receipt_version)},
                state_updates={_SETTINGS_KEY: state, receipt_key: receipt},
                receipt_state_key=receipt_key)
        except (StateVersionConflict, StateSnapshotConflict) as exc:
            raise SuggestionControlPreconditionFailed("quiet settings changed concurrently") from exc
        except IdempotencyConflict as exc:
            raise SuggestionControlIdempotencyConflict("quiet request ID was reused") from exc
        return {**stored, "receipt_status": "accepted" if created else "replayed"}

    def lookup_receipt(self, request_id: str) -> dict[str, Any]:
        request_id = _canonical_uuid(request_id)
        found = self.store.get_state(_RECEIPT_PREFIX + request_id)
        if found is None:
            return {"found": False, "request_id": request_id}
        value = found[0]
        if (not isinstance(value, dict) or value.get("schema_version") != 1
                or value.get("request_id") != request_id
                or value.get("action") not in {"suggestion_snooze", "suggestion_reject",
                                                "suggestion_quiet", "suggestion_quiet_clear",
                                                "suggestion_feedback"}):
            raise SuggestionControlInvalidRequest("stored proactive receipt is invalid")
        return {"found": True, **value}
