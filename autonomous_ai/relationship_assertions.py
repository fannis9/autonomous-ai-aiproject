"""Volatile, closed-vocabulary user relationship assertions.

This module has no persistence, model, runtime, logging, or I/O dependencies.
Authority enters only through host-injected capability object identities.
"""

from __future__ import annotations

from dataclasses import dataclass, field as dataclass_field
from datetime import datetime, timezone
from enum import StrEnum
import json
import re
import secrets
import threading
from typing import Callable, Iterable, Mapping


SCOPE = "user_agent_pair"
PRIVACY_CLASS = "sensitive_user_assertion"
RETENTION_CLASS = "volatile_process_only"
MAX_EVIDENCE_REFS = 16
MAX_ASSERTIONS = 10_000
_OPAQUE_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z", re.ASCII)
_CODES = {
    "interaction_boundary": frozenset({"no_unsolicited_desktop_action", "ask_before_external_side_effect",
                                       "no_sensitive_detail_recall"}),
    "communication_preference": frozenset({"concise_responses", "ask_one_question_at_a_time",
                                            "avoid_unsolicited_follow_up"}),
    "user_agent_commitment": frozenset({"provide_status_update", "review_user_supplied_material",
                                         "complete_user_defined_checklist"}),
}


class Kind(StrEnum):
    INTERACTION_BOUNDARY = "interaction_boundary"
    COMMUNICATION_PREFERENCE = "communication_preference"
    USER_AGENT_COMMITMENT = "user_agent_commitment"


class Status(StrEnum):
    CANDIDATE = "candidate"
    PENDING_CONFIRMATION = "pending_confirmation"
    ACTIVE = "active"
    CORRECTED = "corrected"
    SUPERSEDED = "superseded"
    REVOKED = "revoked"
    EXPIRED = "expired"
    REJECTED = "rejected"
    ABANDONED = "abandoned"
    DELETED = "deleted"


class CapabilityKind(StrEnum):
    DIRECT_USER_AUTHOR = "direct_user_author"
    USER_DRAFT = "user_draft"
    EXACT_USER_CONFIRMATION = "exact_user_confirmation"


class ResultCode(StrEnum):
    ACCEPTED = "accepted"
    CONFIRMED = "confirmed"
    REVOKED = "revoked"
    DELETED = "deleted"
    EXPIRED = "expired"
    REJECTED = "rejected"
    INVALID_REQUEST = "invalid_request"
    UNAUTHORIZED = "unauthorized"
    CONFIRMATION_MISMATCH = "confirmation_mismatch"
    CONFIRMATION_USED = "confirmation_used"
    ASSERTION_NOT_FOUND = "assertion_not_found"
    STATE_CONFLICT = "state_conflict"
    ASSERTION_CONFLICT = "assertion_conflict"
    IDEMPOTENCY_CONFLICT = "idempotency_conflict"
    LIMIT_EXCEEDED = "limit_exceeded"


class AssertionValueError(ValueError):
    """Closed, content-free validation error."""

    def __init__(self, code: str = "invalid_request") -> None:
        self.code = code if code in {item.value for item in ResultCode} else "invalid_request"
        super().__init__(self.code)


@dataclass(frozen=True)
class AssertionValue:
    code: str
    setting: str | None = None
    owner: str | None = None

    def as_mapping(self, kind: Kind) -> dict[str, str]:
        if kind is Kind.INTERACTION_BOUNDARY:
            return {"boundary_code": self.code, "setting": self.setting or ""}
        if kind is Kind.COMMUNICATION_PREFERENCE:
            return {"preference_code": self.code, "setting": self.setting or ""}
        return {"commitment_code": self.code, "owner": self.owner or ""}


@dataclass(frozen=True)
class AuthorityContext:
    """Opaque host-held object capability; processor checks identity, not fields."""

    capability: CapabilityKind
    nonce: object = dataclass_field(repr=False)


@dataclass(frozen=True)
class ConfirmationCapability:
    """Host-issued, one-use confirmation bound to one canonical command."""

    nonce: str = dataclass_field(repr=False)
    scope: str
    kind: Kind
    value: AssertionValue
    valid_from: str | None
    valid_until: str | None
    expires_at: str | None
    request_id: str
    predecessor_assertion_id: str | None = None
    command_type: str = "confirm"


@dataclass(frozen=True)
class Assertion:
    lineage_id: str
    assertion_id: str
    scope: str
    kind: Kind
    value: AssertionValue
    authority: str
    source_class: str
    evidence_refs: tuple[str, ...]
    created_at: str
    confirmed_at: str | None
    valid_from: str | None
    valid_until: str | None
    expires_at: str | None
    revoked_at: str | None
    deleted_at: str | None
    revision: int
    status: Status
    privacy_class: str
    retention_class: str
    predecessor_assertion_id: str | None


@dataclass(frozen=True)
class CommandResult:
    code: ResultCode
    assertion: Assertion | None = None
    replayed: bool = False


@dataclass(frozen=True)
class _ConsumedConfirmation:
    capability: ConfirmationCapability = dataclass_field(repr=False, compare=False)
    signature: tuple[object, ...] | None = None
    result: CommandResult | None = None
    request_id: str | None = None


def parse_value(kind: Kind | str, value: Mapping[str, object]) -> AssertionValue:
    """Validate exact value keys and enums; never include caller data in errors."""
    try:
        selected = kind if isinstance(kind, Kind) else Kind(kind)
    except (ValueError, TypeError):
        raise AssertionValueError() from None
    if not isinstance(value, Mapping):
        raise AssertionValueError()
    try:
        raw = dict(value)
    except Exception:
        raise AssertionValueError() from None
    if selected is Kind.INTERACTION_BOUNDARY:
        if set(raw) != {"boundary_code", "setting"}:
            raise AssertionValueError()
        code, setting, owner = raw["boundary_code"], raw["setting"], None
    elif selected is Kind.COMMUNICATION_PREFERENCE:
        if set(raw) != {"preference_code", "setting"}:
            raise AssertionValueError()
        code, setting, owner = raw["preference_code"], raw["setting"], None
    else:
        if set(raw) != {"commitment_code", "owner"}:
            raise AssertionValueError()
        code, setting, owner = raw["commitment_code"], None, raw["owner"]
    if type(code) is not str or code not in _CODES[selected.value]:
        raise AssertionValueError()
    if setting is not None and (type(setting) is not str or setting not in {"enabled", "disabled"}):
        raise AssertionValueError()
    if owner is not None and (type(owner) is not str or owner not in {"user", "agent", "both"}):
        raise AssertionValueError()
    return AssertionValue(code, setting, owner)


def _opaque_id(value: object) -> bool:
    return type(value) is str and _OPAQUE_ID.fullmatch(value) is not None


def _utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    try:
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise AssertionValueError()
        return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    except Exception:
        raise AssertionValueError() from None


def _parse_utc(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value[:-1] + "+00:00")


def _time_fields(valid_from: datetime | None, valid_until: datetime | None,
                 expires_at: datetime | None) -> tuple[str | None, str | None, str | None]:
    lower, upper, expiry = _utc(valid_from), _utc(valid_until), _utc(expires_at)
    if lower is not None and upper is not None and _parse_utc(upper) <= _parse_utc(lower):
        raise AssertionValueError()
    return lower, upper, expiry


def _canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _value_key(value: AssertionValue) -> tuple[str, str | None, str | None]:
    return value.code, value.setting, value.owner


def _effective(record: Assertion, now: datetime) -> bool:
    if record.status is not Status.ACTIVE or record.confirmed_at is None:
        return False
    instant = _parse_utc(_utc(now))
    lower, upper, expiry = map(_parse_utc, (record.valid_from, record.valid_until, record.expires_at))
    return ((lower is None or instant >= lower) and (upper is None or instant < upper)
            and (expiry is None or instant < expiry) and record.revoked_at is None and record.deleted_at is None)


class AssertionProcessor:
    """Single-user volatile processor; all transitions serialize under one lock."""

    def __init__(self, *, direct_authority: AuthorityContext, draft_authority: AuthorityContext,
                 confirmation_authority: AuthorityContext, clock: Callable[[], datetime],
                 id_factory: Callable[[], str] | None = None, max_records: int = MAX_ASSERTIONS) -> None:
        expected = ((direct_authority, CapabilityKind.DIRECT_USER_AUTHOR),
                    (draft_authority, CapabilityKind.USER_DRAFT),
                    (confirmation_authority, CapabilityKind.EXACT_USER_CONFIRMATION))
        if any(not isinstance(ctx, AuthorityContext) or ctx.capability is not cap for ctx, cap in expected):
            raise ValueError("invalid_authority_context")
        if len({id(ctx) for ctx, _ in expected}) != len(expected):
            raise ValueError("invalid_authority_context")
        if not callable(clock) or isinstance(max_records, bool) or not isinstance(max_records, int) or not 1 <= max_records <= MAX_ASSERTIONS:
            raise ValueError("invalid_processor_config")
        self._authorities = {cap: ctx for ctx, cap in expected}
        self._clock = clock
        self._id_factory = id_factory or (lambda: secrets.token_hex(16))
        self._max_records = max_records
        self._lock = threading.RLock()
        self._records: dict[str, Assertion] = {}
        self._tombstones: dict[str, bool] = {}
        self._confirmations: dict[str, ConfirmationCapability] = {}
        self._confirmation_identities: dict[int, ConfirmationCapability] = {}
        self._consumed_confirmation_identities: dict[int, _ConsumedConfirmation] = {}
        self._used_confirmations: set[str] = set()
        self._replays: dict[str, tuple[str | None, CommandResult]] = {}
        self._last_now: datetime | None = None

    def _now(self) -> datetime:
        try:
            now = self._clock()
            stamp = _utc(now)
            instant = _parse_utc(stamp)
            if self._last_now is not None and instant < self._last_now:
                instant = self._last_now
            self._last_now = instant
            return instant
        except Exception:
            raise AssertionValueError() from None

    def _authorized(self, ctx: object, capability: CapabilityKind) -> bool:
        return ctx is self._authorities[capability]

    @staticmethod
    def _safe_confirmation_fields(capability: ConfirmationCapability) -> bool:
        value = capability.value
        return (type(capability.scope) is str and type(capability.kind) is Kind
                and type(value) is AssertionValue and type(value.code) is str
                and (value.setting is None or type(value.setting) is str)
                and (value.owner is None or type(value.owner) is str)
                and _opaque_id(capability.request_id)
                and (capability.predecessor_assertion_id is None
                     or type(capability.predecessor_assertion_id) is str)
                and type(capability.command_type) is str
                and all(item is None or type(item) is str for item in
                        (capability.valid_from, capability.valid_until, capability.expires_at)))

    def _consume_confirmation(self, capability: ConfirmationCapability, nonce: str) -> None:
        registered_nonces = tuple(key for key, registered in self._confirmations.items()
                                  if registered is capability)
        for key in registered_nonces:
            self._confirmations.pop(key, None)
        self._confirmation_identities.pop(id(capability), None)
        if type(nonce) is str:
            self._used_confirmations.add(nonce)
        self._used_confirmations.update(registered_nonces)
        self._consumed_confirmation_identities[id(capability)] = _ConsumedConfirmation(capability)

    def _registered_nonce(self, capability: ConfirmationCapability) -> str | None:
        for nonce, registered in self._confirmations.items():
            if registered is capability:
                return nonce
        return None

    def _remember_consumed_result(self, capability: ConfirmationCapability,
                                  signature: tuple[object, ...], result: CommandResult,
                                  request_id: str) -> None:
        self._consumed_confirmation_identities[id(capability)] = _ConsumedConfirmation(
            capability, signature, result, request_id)

    @staticmethod
    def _consumed_replay(consumed: _ConsumedConfirmation,
                         signature: tuple[object, ...]) -> CommandResult | None:
        if consumed.signature == signature and consumed.result is not None:
            return CommandResult(consumed.result.code, consumed.result.assertion, True)
        return None

    @staticmethod
    def _refs(evidence_refs: Iterable[str]) -> tuple[str, ...]:
        if isinstance(evidence_refs, (str, bytes)):
            raise AssertionValueError()
        try:
            refs = tuple(evidence_refs)
        except Exception:
            raise AssertionValueError() from None
        if len(refs) > MAX_EVIDENCE_REFS or any(not _opaque_id(ref) for ref in refs) or len(set(refs)) != len(refs):
            raise AssertionValueError()
        return tuple(sorted(refs))

    def _fingerprint(self, *, request_id: str, command_type: str, lineage_id: str | None,
                     target_assertion_id: str | None, expected_revision: int | None,
                     predecessor_assertion_id: str | None, kind: Kind | None,
                     value: AssertionValue | None, times: tuple[str | None, str | None, str | None],
                     nonce: str | None, refs: tuple[str, ...]) -> str:
        return _canonical({"request_id": request_id, "command_type": command_type,
                           "lineage_id": lineage_id, "target_assertion_id": target_assertion_id,
                           "expected_revision": expected_revision,
                           "predecessor_assertion_id": predecessor_assertion_id,
                           "scope": SCOPE if kind else None, "kind": kind.value if kind else None,
                           "value": _value_key(value) if value else None,
                           "valid_from": times[0], "valid_until": times[1], "expires_at": times[2],
                           "authority_capability_nonce": nonce, "evidence_refs": refs})

    def _replay(self, request_id: str, fingerprint: str) -> CommandResult | None:
        old = self._replays.get(request_id)
        if old is None:
            return None
        if old[0] is None:
            return CommandResult(ResultCode.DELETED, replayed=True)
        if old[0] != fingerprint:
            return CommandResult(ResultCode.IDEMPOTENCY_CONFLICT)
        return CommandResult(old[1].code, old[1].assertion, True)

    def _deleted_replay(self, request_id: object) -> CommandResult | None:
        if not _opaque_id(request_id):
            return None
        with self._lock:
            old = self._replays.get(request_id)
            if old is not None and old[0] is None:
                return CommandResult(ResultCode.DELETED, replayed=True)
        return None

    def _remember(self, request_id: str, fingerprint: str, result: CommandResult) -> CommandResult:
        self._replays[request_id] = (fingerprint, result)
        return result

    def _valid_request(self, request_id: object) -> bool:
        return _opaque_id(request_id)

    @staticmethod
    def _valid_revision(revision: object) -> bool:
        return type(revision) is int and revision >= 1

    def _expire_due(self, now: datetime) -> None:
        for aid, record in tuple(self._records.items()):
            if record.status in {Status.ACTIVE, Status.CANDIDATE, Status.PENDING_CONFIRMATION}:
                upper = _parse_utc(record.valid_until)
                expiry = _parse_utc(record.expires_at)
                if (upper is not None and now >= upper) or (expiry is not None and now >= expiry):
                    self._records[aid] = Assertion(**{**record.__dict__, "status": Status.EXPIRED})

    def _conflicts(self, kind: Kind, value: AssertionValue, times: tuple[str | None, str | None, str | None],
                   *, exclude: frozenset[str] = frozenset()) -> bool:
        lower, upper, expiry = map(_parse_utc, times)
        effective_upper = min((x for x in (upper, expiry) if x is not None), default=None)
        family = 0 if kind is Kind.INTERACTION_BOUNDARY else 1 if kind is Kind.COMMUNICATION_PREFERENCE else 2
        for record in self._records.values():
            if record.assertion_id in exclude or record.scope != SCOPE or record.status is not Status.ACTIVE:
                continue
            other_family = (0 if record.kind is Kind.INTERACTION_BOUNDARY else
                            1 if record.kind is Kind.COMMUNICATION_PREFERENCE else 2)
            if family != other_family or record.value.code != value.code:
                continue
            other_lower = _parse_utc(record.valid_from)
            other_upper = min((x for x in (_parse_utc(record.valid_until), _parse_utc(record.expires_at))
                               if x is not None), default=None)
            overlaps = ((effective_upper is None or other_lower is None or other_lower < effective_upper)
                        and (other_upper is None or lower is None or lower < other_upper))
            if overlaps:
                return True
        return False

    def issue_confirmation(self, *, authority_context: object, request_id: str,
                           kind: Kind | str, value: Mapping[str, object],
                           valid_from: datetime | None = None, valid_until: datetime | None = None,
                           expires_at: datetime | None = None,
                           predecessor_assertion_id: str | None = None,
                           command_type: str = "confirm") -> ConfirmationCapability | None:
        """Register a host confirmation only after checking its host authority identity."""
        if not self._authorized(authority_context, CapabilityKind.EXACT_USER_CONFIRMATION):
            return None
        try:
            parsed_kind = kind if isinstance(kind, Kind) else Kind(kind)
            parsed_value = parse_value(parsed_kind, value)
            times = _time_fields(valid_from, valid_until, expires_at)
            if (not self._valid_request(request_id)
                    or command_type not in {"confirm", "replace_corrected", "replace_superseded"}
                    or (command_type == "confirm") != (predecessor_assertion_id is None)):
                raise AssertionValueError()
            if predecessor_assertion_id is not None and not _opaque_id(predecessor_assertion_id):
                raise AssertionValueError()
            cap = ConfirmationCapability(secrets.token_hex(24), SCOPE, parsed_kind, parsed_value,
                                         *times, request_id, predecessor_assertion_id, command_type)
            with self._lock:
                prior = self._replays.get(request_id)
                if (prior is not None and prior[0] is None) or cap.nonce in self._confirmations:
                    return None
                self._confirmations[cap.nonce] = cap
                self._confirmation_identities[id(cap)] = cap
                self._consumed_confirmation_identities.pop(id(cap), None)
            return cap
        except Exception:
            return None

    def submit(self, *, request_id: str, authority_context: object, kind: Kind | str,
               value: Mapping[str, object], valid_from: datetime | None = None,
               valid_until: datetime | None = None, expires_at: datetime | None = None,
               evidence_refs: Iterable[str] = ()) -> CommandResult:
        cap_kind = (CapabilityKind.DIRECT_USER_AUTHOR if authority_context is self._authorities[CapabilityKind.DIRECT_USER_AUTHOR]
                    else CapabilityKind.USER_DRAFT)
        if not self._authorized(authority_context, cap_kind):
            return CommandResult(ResultCode.UNAUTHORIZED)
        deleted_replay = self._deleted_replay(request_id)
        if deleted_replay:
            return deleted_replay
        try:
            selected = kind if isinstance(kind, Kind) else Kind(kind)
            parsed = parse_value(selected, value)
            times = _time_fields(valid_from, valid_until, expires_at)
            refs = self._refs(evidence_refs)
            if not self._valid_request(request_id):
                raise AssertionValueError()
        except Exception:
            return CommandResult(ResultCode.INVALID_REQUEST)
        command = "submit_direct" if cap_kind is CapabilityKind.DIRECT_USER_AUTHOR else "submit_draft"
        fingerprint = self._fingerprint(request_id=request_id, command_type=command, lineage_id=None,
                                        target_assertion_id=None, expected_revision=None,
                                        predecessor_assertion_id=None, kind=selected, value=parsed,
                                        times=times, nonce=None, refs=refs)
        with self._lock:
            replay = self._replay(request_id, fingerprint)
            if replay:
                return replay
            if len(self._records) >= self._max_records:
                return self._remember(request_id, fingerprint, CommandResult(ResultCode.LIMIT_EXCEEDED))
            now = self._now()
            self._expire_due(now)
            status = Status.ACTIVE if cap_kind is CapabilityKind.DIRECT_USER_AUTHOR else Status.PENDING_CONFIRMATION
            upper = min((instant for instant in (_parse_utc(times[1]), _parse_utc(times[2]))
                         if instant is not None), default=None)
            already_expired = upper is not None and now >= upper
            if status is Status.ACTIVE and not already_expired and self._conflicts(selected, parsed, times):
                return self._remember(request_id, fingerprint, CommandResult(ResultCode.ASSERTION_CONFLICT))
            if already_expired:
                status = Status.EXPIRED
            lineage, aid = self._new_id(), self._new_assertion_id()
            record = Assertion(lineage, aid, SCOPE, selected, parsed,
                               "user_authored" if status is Status.ACTIVE else "user_authored",
                               "direct_user_entry" if status is Status.ACTIVE else "direct_user_entry",
                               refs, _utc(now), _utc(now) if cap_kind is CapabilityKind.DIRECT_USER_AUTHOR else None,
                               *times, None, None, 1, status, PRIVACY_CLASS, RETENTION_CLASS, None)
            self._records[aid] = record
            if already_expired:
                return self._remember(request_id, fingerprint, CommandResult(ResultCode.EXPIRED))
            return self._remember(request_id, fingerprint,
                                  CommandResult(ResultCode.ACCEPTED, record))

    def confirm(self, *, assertion_id: str, expected_revision: int,
                capability: ConfirmationCapability) -> CommandResult:
        if type(capability) is not ConfirmationCapability:
            return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
        with self._lock:
            identity = id(capability)
            registered = self._confirmation_identities.get(identity)
            if registered is not capability:
                consumed = self._consumed_confirmation_identities.get(identity)
                if consumed is None or consumed.capability is not capability:
                    return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
                if not _opaque_id(assertion_id) or not self._valid_revision(expected_revision):
                    return CommandResult(ResultCode.CONFIRMATION_USED)
                replay = self._consumed_replay(consumed, ("confirm", assertion_id, expected_revision))
                return replay or CommandResult(ResultCode.CONFIRMATION_USED)
            registered_nonce = self._registered_nonce(capability)
            nonce = capability.nonce
            if registered_nonce is None:
                return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
            if type(nonce) is not str or nonce != registered_nonce:
                self._consume_confirmation(capability, registered_nonce)
                return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
            nonce = registered_nonce
            if not self._safe_confirmation_fields(capability):
                self._consume_confirmation(capability, nonce)
                return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
            if not _opaque_id(assertion_id) or not self._valid_revision(expected_revision):
                self._consume_confirmation(capability, nonce)
                return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
            record = self._records.get(assertion_id)
            if record is None:
                self._consume_confirmation(capability, nonce)
                return CommandResult(ResultCode.ASSERTION_NOT_FOUND)
            fingerprint = self._fingerprint(request_id=capability.request_id, command_type="confirm",
                                            lineage_id=record.lineage_id, target_assertion_id=assertion_id,
                                            expected_revision=expected_revision, predecessor_assertion_id=None,
                                            kind=capability.kind, value=capability.value,
                                            times=(capability.valid_from, capability.valid_until, capability.expires_at),
                                            nonce=capability.nonce, refs=record.evidence_refs)
            replay = self._replay(capability.request_id, fingerprint)
            if replay and replay.replayed:
                return replay
            if nonce in self._used_confirmations:
                return CommandResult(ResultCode.CONFIRMATION_USED)
            self._consume_confirmation(capability, nonce)
            if replay:
                return replay
            if capability.command_type != "confirm":
                return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
            if (capability.scope != record.scope or capability.kind is not record.kind
                    or capability.value != record.value
                    or (capability.valid_from, capability.valid_until, capability.expires_at)
                    != (record.valid_from, record.valid_until, record.expires_at)):
                return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
            if record.status is not Status.PENDING_CONFIRMATION or record.revision != expected_revision:
                return CommandResult(ResultCode.STATE_CONFLICT)
            now = self._now()
            self._expire_due(now)
            if self._records[assertion_id].status is Status.EXPIRED:
                result = self._remember(capability.request_id, fingerprint, CommandResult(ResultCode.EXPIRED))
                self._remember_consumed_result(capability, ("confirm", assertion_id, expected_revision), result,
                                               capability.request_id)
                return result
            if self._conflicts(record.kind, record.value,
                               (record.valid_from, record.valid_until, record.expires_at)):
                result = self._remember(capability.request_id, fingerprint,
                                        CommandResult(ResultCode.ASSERTION_CONFLICT))
                self._remember_consumed_result(capability, ("confirm", assertion_id, expected_revision), result,
                                               capability.request_id)
                return result
            updated = Assertion(**{**record.__dict__, "status": Status.ACTIVE,
                                   "authority": "user_confirmed", "source_class": "explicit_confirmation",
                                   "confirmed_at": _utc(now), "revision": record.revision + 1})
            self._records[assertion_id] = updated
            result = self._remember(capability.request_id, fingerprint,
                                    CommandResult(ResultCode.CONFIRMED, updated))
            self._remember_consumed_result(capability, ("confirm", assertion_id, expected_revision), result,
                                           capability.request_id)
            return result

    def replace(self, *, assertion_id: str, expected_revision: int, request_id: str,
                kind: Kind | str, value: Mapping[str, object], capability: ConfirmationCapability,
                mode: Status, valid_from: datetime | None = None, valid_until: datetime | None = None,
                expires_at: datetime | None = None, evidence_refs: Iterable[str] = ()) -> CommandResult:
        if type(capability) is not ConfirmationCapability:
            return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
        with self._lock:
            identity = id(capability)
            registered = self._confirmation_identities.get(identity)
            if registered is not capability:
                consumed = self._consumed_confirmation_identities.get(identity)
                if consumed is None or consumed.capability is not capability:
                    return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
                try:
                    selected = kind if isinstance(kind, Kind) else Kind(kind)
                    parsed = parse_value(selected, value)
                    times = _time_fields(valid_from, valid_until, expires_at)
                    refs = self._refs(evidence_refs)
                    if (type(mode) is not Status or mode not in {Status.CORRECTED, Status.SUPERSEDED}
                            or not self._valid_request(request_id) or not _opaque_id(assertion_id)
                            or not self._valid_revision(expected_revision)):
                        raise AssertionValueError()
                except Exception:
                    return CommandResult(ResultCode.CONFIRMATION_USED)
                signature = ("replace", assertion_id, expected_revision, request_id,
                             selected, parsed, times, refs, mode)
                replay = self._consumed_replay(consumed, signature)
                if replay:
                    return replay
                if consumed.result is not None and consumed.request_id == request_id:
                    return CommandResult(ResultCode.IDEMPOTENCY_CONFLICT)
                return CommandResult(ResultCode.CONFIRMATION_USED)
            registered_nonce = self._registered_nonce(capability)
            nonce = capability.nonce
            if registered_nonce is None:
                return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
            if type(nonce) is not str or nonce != registered_nonce:
                self._consume_confirmation(capability, registered_nonce)
                return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
            nonce = registered_nonce
            if not self._safe_confirmation_fields(capability):
                self._consume_confirmation(capability, nonce)
                return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
            try:
                selected = kind if isinstance(kind, Kind) else Kind(kind)
                parsed = parse_value(selected, value)
                times = _time_fields(valid_from, valid_until, expires_at)
                refs = self._refs(evidence_refs)
                if (type(mode) is not Status or mode not in {Status.CORRECTED, Status.SUPERSEDED}
                        or not self._valid_request(request_id) or not _opaque_id(assertion_id)
                        or not self._valid_revision(expected_revision)):
                    raise AssertionValueError()
            except Exception:
                self._consume_confirmation(capability, nonce)
                return CommandResult(ResultCode.INVALID_REQUEST)
            signature = ("replace", assertion_id, expected_revision, request_id,
                         selected, parsed, times, refs, mode)
            predecessor = self._records.get(assertion_id)
            if predecessor is None:
                self._consume_confirmation(capability, nonce)
                return CommandResult(ResultCode.ASSERTION_NOT_FOUND)
            command_type = f"replace_{mode.value}"
            fp = self._fingerprint(request_id=request_id, command_type=command_type,
                                   lineage_id=predecessor.lineage_id, target_assertion_id=assertion_id,
                                   expected_revision=expected_revision, predecessor_assertion_id=assertion_id,
                                   kind=selected, value=parsed, times=times,
                                   nonce=nonce, refs=refs)
            replay = self._replay(request_id, fp)
            if replay and replay.replayed:
                return replay
            if nonce in self._used_confirmations:
                return CommandResult(ResultCode.CONFIRMATION_USED)
            self._consume_confirmation(capability, nonce)
            if replay:
                return replay
            if (capability.scope != SCOPE or capability.command_type != command_type
                    or capability.predecessor_assertion_id != assertion_id
                    or capability.request_id != request_id or capability.kind is not selected
                    or capability.value != parsed
                    or (capability.valid_from, capability.valid_until, capability.expires_at) != times):
                return CommandResult(ResultCode.CONFIRMATION_MISMATCH)
            now = self._now()
            upper = min((instant for instant in (_parse_utc(times[1]), _parse_utc(times[2]))
                         if instant is not None), default=None)
            if upper is not None and now >= upper:
                result = self._remember(request_id, fp, CommandResult(ResultCode.EXPIRED))
                self._remember_consumed_result(capability, signature, result, request_id)
                return result
            if predecessor.status is not Status.ACTIVE or predecessor.revision != expected_revision:
                return CommandResult(ResultCode.STATE_CONFLICT)
            self._expire_due(now)
            predecessor = self._records[assertion_id]
            if predecessor.status is not Status.ACTIVE:
                return CommandResult(ResultCode.STATE_CONFLICT)
            if self._conflicts(selected, parsed, times, exclude=frozenset({assertion_id})):
                result = self._remember(request_id, fp, CommandResult(ResultCode.ASSERTION_CONFLICT))
                self._remember_consumed_result(capability, signature, result, request_id)
                return result
            if len(self._records) >= self._max_records:
                return CommandResult(ResultCode.LIMIT_EXCEEDED)
            successor_id = self._new_assertion_id()
            successor = Assertion(predecessor.lineage_id, successor_id, SCOPE, selected, parsed,
                                  "user_confirmed", "explicit_confirmation", refs, _utc(now), _utc(now),
                                  *times, None, None, 1, Status.ACTIVE,
                                  PRIVACY_CLASS, RETENTION_CLASS, assertion_id)
            terminal = Status.CORRECTED if mode is Status.CORRECTED else Status.SUPERSEDED
            self._records[assertion_id] = Assertion(**{**predecessor.__dict__, "status": terminal,
                                                       "revision": predecessor.revision + 1})
            self._records[successor_id] = successor
            result = self._remember(request_id, fp, CommandResult(ResultCode.CONFIRMED, successor))
            self._remember_consumed_result(capability, signature, result, request_id)
            return result

    def revoke(self, *, assertion_id: str, expected_revision: int, request_id: str,
               authority_context: object) -> CommandResult:
        if not self._authorized(authority_context, CapabilityKind.DIRECT_USER_AUTHOR):
            return CommandResult(ResultCode.UNAUTHORIZED)
        if not _opaque_id(assertion_id) or not self._valid_request(request_id) or not self._valid_revision(expected_revision):
            return CommandResult(ResultCode.INVALID_REQUEST)
        deleted_replay = self._deleted_replay(request_id)
        if deleted_replay:
            return deleted_replay
        with self._lock:
            record = self._records.get(assertion_id)
            if record is None:
                return CommandResult(ResultCode.ASSERTION_NOT_FOUND)
            fp = self._fingerprint(request_id=request_id, command_type="revoke", lineage_id=record.lineage_id,
                                   target_assertion_id=assertion_id, expected_revision=expected_revision,
                                   predecessor_assertion_id=None, kind=record.kind, value=record.value,
                                   times=(record.valid_from, record.valid_until, record.expires_at),
                                   nonce=None, refs=record.evidence_refs)
            replay = self._replay(request_id, fp)
            if replay:
                return replay
            if record.status is not Status.ACTIVE or record.revision != expected_revision:
                return CommandResult(ResultCode.STATE_CONFLICT)
            now = self._now()
            updated = Assertion(**{**record.__dict__, "status": Status.REVOKED,
                                   "revoked_at": _utc(now), "revision": record.revision + 1})
            self._records[assertion_id] = updated
            return self._remember(request_id, fp, CommandResult(ResultCode.REVOKED, updated))

    def reject_or_abandon(self, *, assertion_id: str, expected_revision: int, request_id: str,
                          status: Status, authority_context: object) -> CommandResult:
        if not self._authorized(authority_context, CapabilityKind.DIRECT_USER_AUTHOR) or status not in {Status.REJECTED, Status.ABANDONED}:
            return CommandResult(ResultCode.UNAUTHORIZED)
        if not _opaque_id(assertion_id) or not self._valid_request(request_id) or not self._valid_revision(expected_revision):
            return CommandResult(ResultCode.INVALID_REQUEST)
        deleted_replay = self._deleted_replay(request_id)
        if deleted_replay:
            return deleted_replay
        with self._lock:
            record = self._records.get(assertion_id)
            if record is None:
                return CommandResult(ResultCode.ASSERTION_NOT_FOUND)
            fp = self._fingerprint(request_id=request_id, command_type=status.value,
                                   lineage_id=record.lineage_id, target_assertion_id=assertion_id,
                                   expected_revision=expected_revision, predecessor_assertion_id=None,
                                   kind=record.kind, value=record.value,
                                   times=(record.valid_from, record.valid_until, record.expires_at),
                                   nonce=None, refs=record.evidence_refs)
            replay = self._replay(request_id, fp)
            if replay:
                return replay
            if record.status not in {Status.CANDIDATE, Status.PENDING_CONFIRMATION} or record.revision != expected_revision:
                return CommandResult(ResultCode.STATE_CONFLICT)
            now = self._now()
            updated = Assertion(**{**record.__dict__, "status": status, "evidence_refs": (),
                                   "revision": record.revision + 1})
            self._records[assertion_id] = updated
            return self._remember(request_id, fp, CommandResult(ResultCode.REJECTED, updated))

    def observe_expiry(self) -> tuple[str, ...]:
        with self._lock:
            before = {aid for aid, rec in self._records.items() if rec.status is Status.EXPIRED}
            self._expire_due(self._now())
            return tuple(sorted(aid for aid, rec in self._records.items()
                                if rec.status is Status.EXPIRED and aid not in before))

    def delete(self, *, assertion_id: str, expected_revision: int, request_id: str,
               authority_context: object) -> CommandResult:
        if not self._authorized(authority_context, CapabilityKind.DIRECT_USER_AUTHOR):
            return CommandResult(ResultCode.UNAUTHORIZED)
        if not _opaque_id(assertion_id) or not self._valid_request(request_id) or not self._valid_revision(expected_revision):
            return CommandResult(ResultCode.INVALID_REQUEST)
        deleted_replay = self._deleted_replay(request_id)
        if deleted_replay:
            return deleted_replay
        with self._lock:
            record = self._records.get(assertion_id)
            if record is None:
                tombstone = self._tombstones.get(assertion_id)
                if tombstone:
                    return CommandResult(ResultCode.DELETED)
                return CommandResult(ResultCode.ASSERTION_NOT_FOUND)
            fp = self._fingerprint(request_id=request_id, command_type="delete", lineage_id=record.lineage_id,
                                   target_assertion_id=assertion_id, expected_revision=expected_revision,
                                   predecessor_assertion_id=None, kind=record.kind, value=record.value,
                                   times=(record.valid_from, record.valid_until, record.expires_at),
                                   nonce=None, refs=record.evidence_refs)
            replay = self._replay(request_id, fp)
            if replay:
                return replay
            if record.revision != expected_revision or record.status is Status.DELETED:
                return CommandResult(ResultCode.STATE_CONFLICT)
            self._now()
            self._tombstones[assertion_id] = True
            del self._records[assertion_id]
            deleted = CommandResult(ResultCode.DELETED)
            self._replays = {prior_request: (None, deleted)
                             for prior_request in self._replays}
            self._replays[request_id] = (None, deleted)
            self._confirmations.clear()
            self._confirmation_identities.clear()
            self._consumed_confirmation_identities.clear()
            self._used_confirmations.clear()
            return deleted

    def get(self, assertion_id: str) -> Assertion | None:
        if not _opaque_id(assertion_id):
            return None
        with self._lock:
            self._expire_due(self._now())
            return self._records.get(assertion_id)

    def effective_active(self, assertion_id: str) -> bool:
        if not _opaque_id(assertion_id):
            return False
        with self._lock:
            now = self._now()
            self._expire_due(now)
            record = self._records.get(assertion_id)
            return record is not None and _effective(record, now)

    def list_assertions(self) -> tuple[Assertion, ...]:
        with self._lock:
            self._expire_due(self._now())
            return tuple(sorted(self._records.values(), key=lambda rec: (rec.lineage_id, rec.revision)))

    def _new_id(self) -> str:
        try:
            value = self._id_factory()
        except Exception:
            raise AssertionValueError() from None
        if not _opaque_id(value):
            raise AssertionValueError()
        return value

    def _new_assertion_id(self) -> str:
        for _ in range(8):
            value = self._new_id()
            if value not in self._records and value not in self._tombstones:
                return value
        raise AssertionValueError()
