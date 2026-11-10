"""Durable, user-controlled foreground observation scope.

Rules are evaluated from minimal foreground metadata before the UI Automation
tree is read.  User-authored rule values are durable configuration; observed
application names and window titles are never stored in plaintext.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Sequence
from uuid import UUID

from .desktop import ForegroundWindowIdentity
from .store import (IdempotencyConflict, SQLiteStore, StateSnapshotConflict,
                    StateVersionConflict)


SCOPE_KEY = "supervisor:observation-scope"
ACTIVITY_KEY = "supervisor:observation-scope-activity"
RECEIPT_PREFIX = "supervisor:observation-scope-receipt:"
MAX_RULES = 40


class ObservationScopeError(ValueError):
    pass


class ObservationScopeInvalidRequest(ObservationScopeError):
    pass


class ObservationScopePreconditionFailed(ObservationScopeError):
    pass


class ObservationScopeIdempotencyConflict(ObservationScopeError):
    pass


class ObservationScopeBlocked(RuntimeError):
    def __init__(self, reason: str, *, policy_version: int,
                 matched_rule_ids: Sequence[str] = ()):
        super().__init__(reason)
        self.reason = reason
        self.policy_version = policy_version
        self.matched_rule_ids = tuple(matched_rule_ids)


@dataclass(frozen=True)
class ObservationScopeRule:
    rule_id: str
    effect: str
    target: str
    value: str

    def public_view(self) -> dict[str, str]:
        return {"rule_id": self.rule_id, "effect": self.effect,
                "target": self.target, "value": self.value}


@dataclass(frozen=True)
class ObservationScopePolicy:
    default_action: str
    rules: tuple[ObservationScopeRule, ...]
    version: int
    updated_at: str | None

    def public_view(self) -> dict[str, Any]:
        return {"schema_version": 1, "version": self.version,
                "default_action": self.default_action,
                "rules": [rule.public_view() for rule in self.rules],
                "updated_at": self.updated_at}


@dataclass(frozen=True)
class ObservationScopeDecision:
    allowed: bool
    reason: str
    policy_version: int
    matched_rule_ids: tuple[str, ...]


def _canonical_uuid(value: Any, *, field: str) -> str:
    if not isinstance(value, str):
        raise ObservationScopeInvalidRequest(f"{field} must be a canonical UUID")
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError, TypeError) as exc:
        raise ObservationScopeInvalidRequest(f"{field} must be a canonical UUID") from exc
    if str(parsed) != value:
        raise ObservationScopeInvalidRequest(f"{field} must be a canonical UUID")
    return value


def _normalize_rule(value: Any) -> ObservationScopeRule:
    if not isinstance(value, dict) or set(value) != {"rule_id", "effect", "target", "value"}:
        raise ObservationScopeInvalidRequest("scope rule fields are invalid")
    rule_id = _canonical_uuid(value["rule_id"], field="rule_id")
    effect = value["effect"]
    target = value["target"]
    pattern = value["value"]
    if effect not in {"allow", "deny"} or target not in {"application", "window_title"}:
        raise ObservationScopeInvalidRequest("scope rule effect or target is invalid")
    if not isinstance(pattern, str):
        raise ObservationScopeInvalidRequest("scope rule value must be text")
    pattern = pattern.strip()
    if not pattern or len(pattern) > 128 or any(ord(character) < 32 for character in pattern):
        raise ObservationScopeInvalidRequest("scope rule value must contain 1..128 printable characters")
    if target == "application":
        if ("/" in pattern or "\\" in pattern or ":" in pattern
                or not re.fullmatch(r"[^\s]+", pattern)):
            raise ObservationScopeInvalidRequest("application rules require one executable basename")
        pattern = pattern.casefold()
    return ObservationScopeRule(rule_id, effect, target, pattern)


def normalize_policy(default_action: Any, rules: Any, *, version: int = 0,
                     updated_at: str | None = None) -> ObservationScopePolicy:
    if default_action not in {"allow", "deny"}:
        raise ObservationScopeInvalidRequest("default_action must be allow or deny")
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise ObservationScopeInvalidRequest(f"rules must be a list with at most {MAX_RULES} entries")
    normalized = tuple(_normalize_rule(item) for item in rules)
    identifiers = [item.rule_id for item in normalized]
    if len(set(identifiers)) != len(identifiers):
        raise ObservationScopeInvalidRequest("scope rule IDs must be unique")
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        raise ObservationScopeInvalidRequest("scope version is invalid")
    if updated_at is not None and not isinstance(updated_at, str):
        raise ObservationScopeInvalidRequest("scope update timestamp is invalid")
    return ObservationScopePolicy(default_action, normalized, version, updated_at)


def evaluate_observation_scope(policy: ObservationScopePolicy,
                               identity: ForegroundWindowIdentity) -> ObservationScopeDecision:
    application_rules = [rule for rule in policy.rules if rule.target == "application"]
    if application_rules and not identity.process_name:
        return ObservationScopeDecision(False, "application_identity_unavailable",
                                        policy.version, ())
    matches: list[ObservationScopeRule] = []
    application = (identity.process_name or "").casefold()
    title = identity.window_title.casefold()
    for rule in policy.rules:
        if rule.target == "application" and application == rule.value.casefold():
            matches.append(rule)
        elif rule.target == "window_title" and rule.value.casefold() in title:
            matches.append(rule)
    denied = tuple(rule.rule_id for rule in matches if rule.effect == "deny")
    if denied:
        return ObservationScopeDecision(False, "matched_deny_rule", policy.version, denied)
    allowed = tuple(rule.rule_id for rule in matches if rule.effect == "allow")
    if allowed:
        return ObservationScopeDecision(True, "matched_allow_rule", policy.version, allowed)
    return ObservationScopeDecision(policy.default_action == "allow",
                                    f"default_{policy.default_action}", policy.version, ())


class ObservationScopeStore:
    def __init__(self, store: SQLiteStore):
        self.store = store

    def get_policy(self) -> ObservationScopePolicy:
        found = self.store.get_state(SCOPE_KEY)
        if found is None:
            return ObservationScopePolicy("allow", (), 0, None)
        value, version = found
        if not isinstance(value, dict) or value.get("schema_version") != 1:
            raise ObservationScopeInvalidRequest("stored observation scope is invalid")
        return normalize_policy(value.get("default_action"), value.get("rules"),
                                version=version, updated_at=value.get("updated_at"))

    def get_activity(self) -> dict[str, Any] | None:
        found = self.store.get_state(ACTIVITY_KEY)
        value = found[0] if found else None
        if not isinstance(value, dict) or value.get("schema_version") != 1:
            return None
        decision = value.get("decision")
        reason = value.get("reason")
        rule_ids = value.get("matched_rule_ids")
        if (decision not in {"allowed", "blocked"}
                or reason not in {"matched_deny_rule", "matched_allow_rule", "default_allow",
                                  "default_deny", "application_identity_unavailable"}
                or not isinstance(rule_ids, list)
                or any(not isinstance(item, str) for item in rule_ids)):
            return None
        return {"schema_version": 1, "decision": decision, "reason": reason,
                "policy_version": value.get("policy_version")
                if isinstance(value.get("policy_version"), int) else None,
                "matched_rule_ids": rule_ids[:MAX_RULES],
                "evaluated_at": value.get("evaluated_at")
                if isinstance(value.get("evaluated_at"), str) else None,
                "window_fingerprint": value.get("window_fingerprint")
                if isinstance(value.get("window_fingerprint"), str) else None,
                "application_sha256": value.get("application_sha256")
                if isinstance(value.get("application_sha256"), str) else None,
                "title_sha256": value.get("title_sha256")
                if isinstance(value.get("title_sha256"), str) else None}

    def evaluate(self, identity: ForegroundWindowIdentity) -> ObservationScopeDecision:
        return evaluate_observation_scope(self.get_policy(), identity)

    def record_activity(self, decision: ObservationScopeDecision,
                        identity: ForegroundWindowIdentity) -> None:
        value = {"schema_version": 1,
                 "decision": "allowed" if decision.allowed else "blocked",
                 "reason": decision.reason,
                 "policy_version": decision.policy_version,
                 "matched_rule_ids": list(decision.matched_rule_ids),
                 "evaluated_at": datetime.now(timezone.utc).isoformat(),
                 "window_fingerprint": identity.window_fingerprint,
                 "application_sha256": hashlib.sha256(
                     (identity.process_name or "").encode("utf-8")).hexdigest(),
                 "title_sha256": identity.title_sha256,
                 "raw_identity_persisted": False}
        for attempt in range(3):
            found = self.store.get_state(ACTIVITY_KEY)
            current, version = found if found else (None, 0)
            if (isinstance(current, dict)
                    and all(current.get(key) == value.get(key) for key in
                            ("decision", "reason", "policy_version", "matched_rule_ids",
                             "window_fingerprint", "application_sha256", "title_sha256"))):
                return
            try:
                self.store.update_state(ACTIVITY_KEY, value,
                    event_type="supervisor.observation_scope_evaluated",
                    event_payload={key: value[key] for key in
                                   ("decision", "reason", "policy_version", "matched_rule_ids",
                                    "window_fingerprint", "application_sha256", "title_sha256",
                                    "raw_identity_persisted")},
                    expected_version=version)
                return
            except StateVersionConflict:
                if attempt == 2:
                    raise

    def replace_checked(self, *, request_id: str, expected_version: int,
                        default_action: Any, rules: Any,
                        confirmed: bool) -> dict[str, Any]:
        request_id = _canonical_uuid(request_id, field="request_id")
        if (isinstance(expected_version, bool) or not isinstance(expected_version, int)
                or expected_version < 0 or confirmed is not True):
            raise ObservationScopeInvalidRequest("scope update preconditions are invalid")
        requested = normalize_policy(default_action, rules)
        found = self.store.get_state(SCOPE_KEY)
        current, current_version = found if found else (None, 0)
        receipt_key = RECEIPT_PREFIX + request_id
        receipt_found = self.store.get_state(receipt_key)
        receipt_current, receipt_version = receipt_found if receipt_found else (None, 0)
        if current_version != expected_version and receipt_found is None:
            raise ObservationScopePreconditionFailed("observation scope version changed")
        now = datetime.now(timezone.utc).isoformat()
        state = {"schema_version": 1, "default_action": requested.default_action,
                 "rules": [rule.public_view() for rule in requested.rules],
                 "updated_at": now, "request_id": request_id}
        event_id = f"supervisor-observation-scope:{request_id}"
        receipt = {"schema_version": 1, "request_id": request_id,
                   "action": "observation_scope_update", "status": "accepted",
                   "event_id": event_id, "receipt_id": request_id,
                   "previous_version": current_version, "new_version": current_version + 1,
                   "default_action": requested.default_action,
                   "rule_count": len(requested.rules), "updated_at": now}
        payload = {"request_id": request_id, "expected_version": expected_version,
                   "default_action": requested.default_action,
                   "rules": [rule.public_view() for rule in requested.rules]}
        try:
            _event, created, stored_receipt = self.store.update_states_with_idempotent_event(
                event_id=event_id,
                event_type="supervisor.observation_scope_updated",
                event_payload={**payload, "raw_observed_identity_persisted": False},
                idempotency_payload=payload,
                correlation_id=request_id,
                expected_states={SCOPE_KEY: (current, current_version),
                                 receipt_key: (receipt_current, receipt_version)},
                state_updates={SCOPE_KEY: state, receipt_key: receipt},
                receipt_state_key=receipt_key)
        except (StateVersionConflict, StateSnapshotConflict) as exc:
            raise ObservationScopePreconditionFailed("observation scope changed concurrently") from exc
        except IdempotencyConflict as exc:
            raise ObservationScopeIdempotencyConflict("scope request ID was reused") from exc
        return {**stored_receipt, "receipt_status": "accepted" if created else "replayed"}

    def lookup_receipt(self, request_id: str) -> dict[str, Any]:
        request_id = _canonical_uuid(request_id, field="request_id")
        found = self.store.get_state(RECEIPT_PREFIX + request_id)
        if found is None:
            return {"found": False, "request_id": request_id}
        value = found[0]
        if (not isinstance(value, dict) or value.get("schema_version") != 1
                or value.get("request_id") != request_id
                or value.get("action") != "observation_scope_update"):
            raise ObservationScopeInvalidRequest("stored scope receipt is invalid")
        return {"found": True, **value}

