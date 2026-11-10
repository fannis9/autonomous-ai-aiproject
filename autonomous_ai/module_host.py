"""Private, in-process M15-1a host for the fixed built-in catalogue.

This module deliberately has no production wiring. Its fixed conversation entry
accepts only an explicitly supplied service reference through a revocable host
binding; Dashboard composition remains outside this module.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Protocol


class HostLifecycle(str, Enum):
    NEW = "NEW"
    VALIDATING = "VALIDATING"
    RUNNING = "RUNNING"
    DEGRADED = "DEGRADED"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"


class ModuleLifecycle(str, Enum):
    NEW = "NEW"
    CONSTRUCTING = "CONSTRUCTING"
    CONSTRUCTED = "CONSTRUCTED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"
    QUARANTINED = "QUARANTINED"


class CallbackKind(str, Enum):
    NONE = "NONE"
    FACTORY = "FACTORY"
    START = "START"
    HEALTH = "HEALTH"
    STOP = "STOP"


class HostErrorCode(str, Enum):
    NONE = "NONE"
    CATALOGUE_INVALID = "CATALOGUE_INVALID"
    SPEC_INVALID = "SPEC_INVALID"
    DEPENDENCY_INVALID = "DEPENDENCY_INVALID"
    GRANT_INVALID = "GRANT_INVALID"
    MANIFEST_MISMATCH = "MANIFEST_MISMATCH"
    INVALID_TRANSITION = "INVALID_TRANSITION"
    FACTORY_ERROR = "FACTORY_ERROR"
    FACTORY_TIMEOUT = "FACTORY_TIMEOUT"
    START_ERROR = "START_ERROR"
    START_TIMEOUT = "START_TIMEOUT"
    HEALTH_ERROR = "HEALTH_ERROR"
    HEALTH_TIMEOUT = "HEALTH_TIMEOUT"
    HEALTH_UNAVAILABLE = "HEALTH_UNAVAILABLE"
    STOP_ERROR = "STOP_ERROR"
    STOP_TIMEOUT = "STOP_TIMEOUT"
    CLEANUP_ERROR = "CLEANUP_ERROR"
    CLEANUP_TIMEOUT = "CLEANUP_TIMEOUT"


class CleanupOutcome(str, Enum):
    NOT_REQUIRED = "NOT_REQUIRED"
    NOT_ATTEMPTED = "NOT_ATTEMPTED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    UNCONFIRMED = "UNCONFIRMED"


class ModuleHealth(str, Enum):
    HEALTHY = "HEALTHY"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class ModuleManifest:
    manifest_schema_version: int
    module_id: str
    module_version: str
    display_name: str
    declared_dependencies: tuple[str, ...]
    declared_capabilities: tuple[str, ...]


@dataclass(frozen=True)
class ServiceBindingSpec:
    binding_id: str


@dataclass(frozen=True)
class CapabilityGrantSpec:
    capability_id: str


@dataclass(frozen=True)
class BuiltinModuleSpec:
    module_id: str
    expected_manifest: ModuleManifest
    factory: object
    dependency_ids: tuple[str, ...]
    criticality: str
    service_bindings: tuple[ServiceBindingSpec, ...]
    capability_grants: tuple[CapabilityGrantSpec, ...]
    config_source: str
    lifecycle_policy: str


@dataclass(frozen=True)
class HostTransitionResult:
    module_id: str
    host_state: HostLifecycle
    module_state: ModuleLifecycle
    generation: int
    callback: CallbackKind
    error_code: HostErrorCode
    binding_revoked: bool
    cleanup_outcome: CleanupOutcome


class CancellationToken:
    """Small cooperative token; timeout itself never claims to kill a worker."""

    def __init__(self) -> None:
        self._event = threading.Event()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def _cancel(self) -> None:
        self._event.set()


class ModuleServiceView:
    """Read-only view of host-issued, revocable binding handles."""

    def __init__(self, bindings: Mapping[str, "RevocableServiceBinding"]) -> None:
        self._bindings = MappingProxyType(dict(bindings))

    def get_handle(self, binding_id: str) -> "RevocableServiceBinding | None":
        return self._bindings.get(binding_id)


class RevocableServiceBinding:
    """Host-owned capability handle; a resolved object is valid for one generation."""

    def __init__(self, service: object | None, generation: int) -> None:
        self._lock = threading.Lock()
        self._service = service
        self._generation = generation
        self._active = False
        self._revoked = False

    def resolve(self, generation: int) -> object | None:
        with self._lock:
            if (type(generation) is not int or generation != self._generation
                    or not self._active or self._revoked):
                return None
            return self._service

    def _activate(self) -> None:
        with self._lock:
            if not self._revoked:
                self._active = True

    def _set_generation(self, generation: int) -> None:
        with self._lock:
            if not self._active and not self._revoked:
                self._generation = generation

    def _revoke(self) -> None:
        with self._lock:
            self._active = False
            self._revoked = True
            self._service = None


@dataclass(frozen=True)
class ModuleContext:
    module_id: str
    generation: int
    cancellation: CancellationToken
    services: ModuleServiceView


class Module(Protocol):
    manifest: ModuleManifest

    def start(self, context: ModuleContext) -> None: ...
    def health(self, context: ModuleContext) -> ModuleHealth: ...
    def stop(self, context: ModuleContext) -> None: ...


def _conversation_factory() -> Module:
    from .builtin_modules.conversation import ConversationModule

    return ConversationModule()


def _fixed_conversation_factory() -> Module:
    """Stable spec reference with a private test seam behind it."""
    return _conversation_factory()


_EXPECTED_MANIFEST = ModuleManifest(1, "conversation", "1.0.0", "Conversation", (), ())
_BUILTIN_CATALOGUE: tuple[BuiltinModuleSpec, ...] = (
    BuiltinModuleSpec(
        module_id="conversation",
        expected_manifest=_EXPECTED_MANIFEST,
        factory=_fixed_conversation_factory,
        dependency_ids=(),
        criticality="optional",
        service_bindings=(ServiceBindingSpec("conversation.service"),),
        capability_grants=(),
        config_source="none",
        lifecycle_policy="m15-fixed-v1",
    ),
)

_BUDGETS = MappingProxyType({
    CallbackKind.FACTORY: 1.0,
    CallbackKind.START: 5.0,
    CallbackKind.HEALTH: 1.0,
    CallbackKind.STOP: 5.0,
})
_MODULE_ID = re.compile(r"^[a-z][a-z0-9_]{0,31}$", re.ASCII)
_SEMVER = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$", re.ASCII)
_TERMINAL = {ModuleLifecycle.STOPPED, ModuleLifecycle.FAILED, ModuleLifecycle.QUARANTINED}


def _valid_manifest(value: object) -> bool:
    if type(value) is not ModuleManifest:
        return False
    if type(value.manifest_schema_version) is not int or value.manifest_schema_version != 1:
        return False
    if type(value.module_id) is not str or not _MODULE_ID.fullmatch(value.module_id):
        return False
    if type(value.module_version) is not str or len(value.module_version.encode("utf-8")) > 32:
        return False
    if not _SEMVER.fullmatch(value.module_version):
        return False
    if type(value.display_name) is not str or not (1 <= len(value.display_name) <= 64):
        return False
    if any(ord(ch) < 0x20 or ord(ch) > 0x7E for ch in value.display_name):
        return False
    for items in (value.declared_dependencies, value.declared_capabilities):
        if type(items) is not tuple or any(type(item) is not str for item in items):
            return False
    # Closed descriptions for this single M15-1a fixture.
    return value.declared_dependencies == () and value.declared_capabilities == ()


def _manifest_equal(actual: object, expected: ModuleManifest) -> bool:
    if type(actual) is not ModuleManifest or not _valid_manifest(actual):
        return False
    return all(
        type(getattr(actual, name)) is type(getattr(expected, name))
        and getattr(actual, name) == getattr(expected, name)
        for name in ModuleManifest.__dataclass_fields__
    )


def _validate_catalogue(catalogue: object) -> HostErrorCode:
    if type(catalogue) is not tuple or len(catalogue) != 1:
        return HostErrorCode.CATALOGUE_INVALID
    spec = catalogue[0]
    if type(spec) is not BuiltinModuleSpec:
        return HostErrorCode.SPEC_INVALID
    if (type(spec.module_id) is not str or spec.module_id != "conversation"
            or not _valid_manifest(spec.expected_manifest)
            or not _manifest_equal(spec.expected_manifest, _EXPECTED_MANIFEST)
            or spec.expected_manifest.module_id != spec.module_id
            or type(spec.criticality) is not str
            or spec.criticality != "optional"
            or type(spec.config_source) is not str
            or spec.config_source != "none"
            or type(spec.lifecycle_policy) is not str
            or spec.lifecycle_policy != "m15-fixed-v1"
            or not callable(spec.factory)):
        return HostErrorCode.SPEC_INVALID
    if type(spec.dependency_ids) is not tuple or spec.dependency_ids:
        return HostErrorCode.DEPENDENCY_INVALID
    if (type(spec.service_bindings) is not tuple or len(spec.service_bindings) != 1
            or type(spec.service_bindings[0]) is not ServiceBindingSpec
            or type(spec.service_bindings[0].binding_id) is not str
            or spec.service_bindings[0].binding_id != "conversation.service"):
        return HostErrorCode.GRANT_INVALID
    if type(spec.capability_grants) is not tuple or spec.capability_grants:
        return HostErrorCode.GRANT_INVALID
    return HostErrorCode.NONE


class BuiltinModuleRegistry:
    """Read-only view of the source-coded catalogue; no registration API."""

    def __init__(self) -> None:
        self.__specs = _BUILTIN_CATALOGUE

    def validate(self) -> HostErrorCode:
        return _validate_catalogue(self.__specs)

    def _fixed_specs(self) -> tuple[BuiltinModuleSpec, ...]:
        return self.__specs


class _Operation:
    def __init__(self, generation: int, sequence: int) -> None:
        self.generation = generation
        self.sequence = sequence
        self.invalidated = threading.Event()


class _Invocation:
    def __init__(self, worker: threading.Thread, done: threading.Event,
                 values: list[tuple[bool, object | None]], deadline: float,
                 operation: _Operation) -> None:
        self.worker = worker
        self.done = done
        self.values = values
        self.deadline = deadline
        self.operation = operation


class _ModuleRecord:
    def __init__(self, spec: BuiltinModuleSpec, conversation_service: object | None) -> None:
        self.spec = spec
        self.state = ModuleLifecycle.NEW
        self.generation = 0
        self.module: Module | None = None
        self.token = CancellationToken()
        self.binding_revoked = True
        self.binding_handle = RevocableServiceBinding(conversation_service, 0)
        self.stop_attempted = False
        self.health_attempted = False
        self.worker: threading.Thread | None = None
        self.active_operation: _Operation | None = None
        self.last_result: HostTransitionResult | None = None
        self.last_cleanup_outcome = CleanupOutcome.NOT_REQUIRED


class ModuleHost:
    """Fixed host whose state lock is never held while waiting for callbacks."""

    def __init__(self, *, conversation_service: object | None = None) -> None:
        self._state_lock = threading.Lock()
        self._host_state = HostLifecycle.NEW
        self._records: dict[str, _ModuleRecord] = {}
        self._registry = BuiltinModuleRegistry()
        self._conversation_service = conversation_service
        self._shutdown_requested = False
        self._operation_sequence = 0

    def _next_operation_locked(self, record: _ModuleRecord) -> _Operation:
        self._operation_sequence += 1
        operation = _Operation(record.generation, self._operation_sequence)
        record.active_operation = operation
        return operation

    def _result_locked(self, record: _ModuleRecord, callback: CallbackKind,
                       error: HostErrorCode = HostErrorCode.NONE,
                       cleanup: CleanupOutcome = CleanupOutcome.NOT_REQUIRED,
                       *, retain_cleanup: bool = True) -> HostTransitionResult:
        result = HostTransitionResult(record.spec.module_id, self._host_state,
                                      record.state, record.generation, callback,
                                      error, record.binding_revoked, cleanup)
        record.last_result = result
        if retain_cleanup and cleanup is not CleanupOutcome.NOT_ATTEMPTED:
            record.last_cleanup_outcome = cleanup
        return result

    def _invalid_locked(self, record: _ModuleRecord,
                        error: HostErrorCode = HostErrorCode.INVALID_TRANSITION) -> HostTransitionResult:
        return self._result_locked(record, CallbackKind.NONE, error,
                                   CleanupOutcome.NOT_ATTEMPTED, retain_cleanup=False)

    def _fallback_record_locked(self) -> _ModuleRecord:
        catalogue = _BUILTIN_CATALOGUE
        spec = catalogue[0] if type(catalogue) is tuple and catalogue and type(catalogue[0]) is BuiltinModuleSpec else _EXPECTED_SPEC_FALLBACK
        record = _ModuleRecord(spec, self._conversation_service)
        self._conversation_service = None
        self._revoke_binding_locked(record)
        self._records["conversation"] = record
        return record

    def _validate_locked(self) -> tuple[_ModuleRecord, HostErrorCode]:
        self._host_state = HostLifecycle.VALIDATING
        error = self._registry.validate()
        if error is HostErrorCode.NONE:
            self._records = {spec.module_id: _ModuleRecord(spec, self._conversation_service)
                             for spec in self._registry._fixed_specs()}
            self._conversation_service = None
            return self._records["conversation"], error
        self._host_state = HostLifecycle.DEGRADED
        record = self._fallback_record_locked()
        record.state = ModuleLifecycle.FAILED
        record.last_cleanup_outcome = CleanupOutcome.NOT_ATTEMPTED
        return record, error

    def _record_locked(self, module_id: object) -> _ModuleRecord | None:
        if type(module_id) is not str:
            return None
        return self._records.get(module_id)

    def _launch_locked(self, record: _ModuleRecord, operation: _Operation,
                       callback: CallbackKind, target: object,
                       args: tuple[object, ...]) -> _Invocation:
        done = threading.Event()
        values: list[tuple[bool, object | None]] = []

        def run() -> None:
            try:
                value = target(*args)  # type: ignore[operator]
                values.append((True, value))
            except BaseException:
                values.append((False, None))
            finally:
                done.set()

        deadline = time.monotonic() + _BUDGETS[callback]
        worker = threading.Thread(target=run, name=f"m15-{callback.value.lower()}", daemon=True)
        record.worker = worker
        worker.start()
        return _Invocation(worker, done, values, deadline, operation)

    @staticmethod
    def _wait(invocation: _Invocation) -> tuple[str, object | None]:
        while True:
            if invocation.done.is_set():
                invocation.worker.join()
                ok, value = invocation.values[0]
                return ("ok", value) if ok else ("error", None)
            if invocation.operation.invalidated.is_set():
                return "invalidated", None
            remaining = invocation.deadline - time.monotonic()
            if remaining <= 0:
                return "timeout", None
            invocation.done.wait(min(remaining, 0.01))

    def _operation_current_locked(self, record: _ModuleRecord,
                                  operation: _Operation) -> bool:
        return (record.active_operation is operation
                and record.generation == operation.generation
                and not operation.invalidated.is_set())

    def _finish_locked(self, record: _ModuleRecord, operation: _Operation,
                      callback: CallbackKind, error: HostErrorCode,
                      cleanup: CleanupOutcome) -> HostTransitionResult:
        if not self._operation_current_locked(record, operation):
            return self._stale_result_locked(record)
        record.active_operation = None
        return self._result_locked(record, callback, error, cleanup)

    def _stale_result_locked(self, record: _ModuleRecord) -> HostTransitionResult:
        """A superseded caller gets a value without publishing late state."""
        return HostTransitionResult(record.spec.module_id, self._host_state,
                                    record.state, record.generation,
                                    CallbackKind.NONE, HostErrorCode.INVALID_TRANSITION,
                                    record.binding_revoked, CleanupOutcome.NOT_ATTEMPTED)

    def _start_cleanup_locked(self, record: _ModuleRecord,
                              operation: _Operation) -> _Invocation:
        record.stop_attempted = True
        return self._launch_locked(record, operation, CallbackKind.STOP,
                                   record.module.stop, (self._context(record),))  # type: ignore[union-attr]

    def construct(self, module_id: str = "conversation") -> HostTransitionResult:
        with self._state_lock:
            if type(module_id) is not str or module_id != "conversation" or self._shutdown_requested:
                return self._unknown_result_locked()
            if self._host_state is HostLifecycle.NEW:
                record, validation_error = self._validate_locked()
                if validation_error is not HostErrorCode.NONE:
                    return self._result_locked(record, CallbackKind.NONE, validation_error,
                                               CleanupOutcome.NOT_ATTEMPTED)
            else:
                record = self._record_locked(module_id)  # type: ignore[assignment]
            if record is None or record.active_operation is not None or record.state is not ModuleLifecycle.NEW:
                return self._invalid_locked(record) if record is not None else self._unknown_result_locked()
            record.generation += 1
            record.binding_handle._set_generation(record.generation)
            record.state = ModuleLifecycle.CONSTRUCTING
            operation = self._next_operation_locked(record)
            invocation = self._launch_locked(record, operation, CallbackKind.FACTORY,
                                             record.spec.factory, ())

        outcome, obj = self._wait(invocation)
        with self._state_lock:
            if not self._operation_current_locked(record, operation):
                return self._stale_result_locked(record)
            if outcome == "timeout":
                record.state = ModuleLifecycle.QUARANTINED
                self._revoke_binding_locked(record)
                record.token._cancel()
                self._host_state = HostLifecycle.STOPPING if self._shutdown_requested else HostLifecycle.DEGRADED
                return self._finish_locked(record, operation, CallbackKind.FACTORY,
                                           HostErrorCode.FACTORY_TIMEOUT,
                                           CleanupOutcome.UNCONFIRMED)
            if outcome == "error":
                record.state = ModuleLifecycle.FAILED
                self._revoke_binding_locked(record)
                self._host_state = HostLifecycle.DEGRADED
                return self._finish_locked(record, operation, CallbackKind.FACTORY,
                                           HostErrorCode.FACTORY_ERROR,
                                           CleanupOutcome.NOT_REQUIRED)
            try:
                actual_manifest = obj.manifest  # type: ignore[union-attr]
            except BaseException:
                actual_manifest = None
            if not _manifest_equal(actual_manifest, record.spec.expected_manifest):
                record.state = ModuleLifecycle.FAILED
                self._revoke_binding_locked(record)
                self._host_state = HostLifecycle.DEGRADED
                return self._finish_locked(record, operation, CallbackKind.FACTORY,
                                           HostErrorCode.MANIFEST_MISMATCH,
                                           CleanupOutcome.NOT_REQUIRED)
            record.module = obj  # type: ignore[assignment]
            record.state = ModuleLifecycle.CONSTRUCTED
            return self._finish_locked(record, operation, CallbackKind.FACTORY,
                                       HostErrorCode.NONE, CleanupOutcome.NOT_REQUIRED)

    def start(self, module_id: str = "conversation") -> HostTransitionResult:
        with self._state_lock:
            record = self._record_locked(module_id)
            if (record is None or self._shutdown_requested or record.active_operation is not None
                    or record.state is not ModuleLifecycle.CONSTRUCTED):
                return self._invalid_locked(record) if record is not None else self._unknown_result_locked()
            record.state = ModuleLifecycle.STARTING
            record.binding_handle._activate()
            operation = self._next_operation_locked(record)
            invocation = self._launch_locked(record, operation, CallbackKind.START,
                                             record.module.start, (self._context(record),))  # type: ignore[union-attr]

        outcome, _ = self._wait(invocation)
        if outcome in ("invalidated", "timeout"):
            with self._state_lock:
                if not self._operation_current_locked(record, operation):
                    return self._stale_result_locked(record)
                self._revoke_binding_locked(record)
                record.token._cancel()
                record.state = ModuleLifecycle.QUARANTINED
                self._host_state = HostLifecycle.STOPPING if self._shutdown_requested else HostLifecycle.DEGRADED
                error = HostErrorCode.START_TIMEOUT if outcome == "timeout" else HostErrorCode.INVALID_TRANSITION
                cleanup = CleanupOutcome.UNCONFIRMED if outcome == "timeout" else CleanupOutcome.NOT_ATTEMPTED
                return self._finish_locked(record, operation, CallbackKind.START, error, cleanup)

        if outcome == "ok":
            with self._state_lock:
                if not self._operation_current_locked(record, operation):
                    return self._stale_result_locked(record)
                record.state = ModuleLifecycle.RUNNING
                record.binding_revoked = False
                self._host_state = HostLifecycle.RUNNING
                return self._finish_locked(record, operation, CallbackKind.START,
                                           HostErrorCode.NONE, CleanupOutcome.NOT_REQUIRED)

        with self._state_lock:
            if not self._operation_current_locked(record, operation):
                return self._stale_result_locked(record)
            self._revoke_binding_locked(record)
            record.token._cancel()
            cleanup_invocation = self._start_cleanup_locked(record, operation)
        cleanup_status, _ = self._wait(cleanup_invocation)
        with self._state_lock:
            if not self._operation_current_locked(record, operation):
                return self._stale_result_locked(record)
            if cleanup_status == "ok":
                record.state = ModuleLifecycle.FAILED
                self._host_state = HostLifecycle.DEGRADED
                return self._finish_locked(record, operation, CallbackKind.START,
                                           HostErrorCode.START_ERROR, CleanupOutcome.COMPLETED)
            if cleanup_status == "timeout":
                record.state = ModuleLifecycle.QUARANTINED
                self._host_state = HostLifecycle.DEGRADED
                return self._finish_locked(record, operation, CallbackKind.START,
                                           HostErrorCode.CLEANUP_TIMEOUT, CleanupOutcome.UNCONFIRMED)
            record.state = ModuleLifecycle.FAILED
            self._host_state = HostLifecycle.DEGRADED
            return self._finish_locked(record, operation, CallbackKind.START,
                                       HostErrorCode.CLEANUP_ERROR, CleanupOutcome.FAILED)

    def health(self, module_id: str = "conversation") -> HostTransitionResult:
        with self._state_lock:
            record = self._record_locked(module_id)
            if (record is None or self._shutdown_requested or record.active_operation is not None
                    or record.state is not ModuleLifecycle.RUNNING or record.health_attempted):
                return self._invalid_locked(record) if record is not None else self._unknown_result_locked()
            record.health_attempted = True
            operation = self._next_operation_locked(record)
            invocation = self._launch_locked(record, operation, CallbackKind.HEALTH,
                                             record.module.health, (self._context(record),))  # type: ignore[union-attr]

        outcome, value = self._wait(invocation)
        if outcome == "ok" and value is ModuleHealth.HEALTHY:
            with self._state_lock:
                if not self._operation_current_locked(record, operation):
                    return self._stale_result_locked(record)
                return self._finish_locked(record, operation, CallbackKind.HEALTH,
                                           HostErrorCode.NONE, CleanupOutcome.NOT_REQUIRED)
        if outcome == "timeout":
            with self._state_lock:
                if not self._operation_current_locked(record, operation):
                    return self._stale_result_locked(record)
                self._revoke_binding_locked(record)
                record.token._cancel()
                record.state = ModuleLifecycle.QUARANTINED
                self._host_state = HostLifecycle.DEGRADED
                return self._finish_locked(record, operation, CallbackKind.HEALTH,
                                           HostErrorCode.HEALTH_TIMEOUT, CleanupOutcome.UNCONFIRMED)

        primary_error = (HostErrorCode.HEALTH_ERROR if outcome == "error"
                         else HostErrorCode.HEALTH_UNAVAILABLE)
        with self._state_lock:
            if not self._operation_current_locked(record, operation):
                return self._stale_result_locked(record)
            self._revoke_binding_locked(record)
            record.token._cancel()
            cleanup_invocation = self._start_cleanup_locked(record, operation)
        cleanup_status, _ = self._wait(cleanup_invocation)
        with self._state_lock:
            if not self._operation_current_locked(record, operation):
                return self._stale_result_locked(record)
            if cleanup_status == "ok":
                record.state = ModuleLifecycle.FAILED
                self._host_state = HostLifecycle.DEGRADED
                return self._finish_locked(record, operation, CallbackKind.HEALTH,
                                           primary_error, CleanupOutcome.COMPLETED)
            if cleanup_status == "timeout":
                record.state = ModuleLifecycle.QUARANTINED
                self._host_state = HostLifecycle.DEGRADED
                return self._finish_locked(record, operation, CallbackKind.HEALTH,
                                           HostErrorCode.CLEANUP_TIMEOUT, CleanupOutcome.UNCONFIRMED)
            record.state = ModuleLifecycle.FAILED
            self._host_state = HostLifecycle.DEGRADED
            return self._finish_locked(record, operation, CallbackKind.HEALTH,
                                       HostErrorCode.CLEANUP_ERROR, CleanupOutcome.FAILED)

    def stop(self, module_id: str = "conversation") -> HostTransitionResult:
        with self._state_lock:
            record = self._record_locked(module_id)
            if (record is None or self._shutdown_requested or record.active_operation is not None
                    or record.state is not ModuleLifecycle.RUNNING):
                return self._invalid_locked(record) if record is not None else self._unknown_result_locked()
            self._revoke_binding_locked(record)
            record.state = ModuleLifecycle.STOPPING
            record.stop_attempted = True
            operation = self._next_operation_locked(record)
            invocation = self._launch_locked(record, operation, CallbackKind.STOP,
                                             record.module.stop, (self._context(record),))  # type: ignore[union-attr]

        outcome, _ = self._wait(invocation)
        with self._state_lock:
            if not self._operation_current_locked(record, operation):
                return self._stale_result_locked(record)
            if outcome == "ok":
                record.state = ModuleLifecycle.STOPPED
                self._host_state = HostLifecycle.DEGRADED
                return self._finish_locked(record, operation, CallbackKind.STOP,
                                           HostErrorCode.NONE, CleanupOutcome.COMPLETED)
            if outcome == "timeout":
                record.state = ModuleLifecycle.QUARANTINED
                self._host_state = HostLifecycle.DEGRADED
                return self._finish_locked(record, operation, CallbackKind.STOP,
                                           HostErrorCode.STOP_TIMEOUT, CleanupOutcome.UNCONFIRMED)
            record.state = ModuleLifecycle.FAILED
            self._host_state = HostLifecycle.DEGRADED
            return self._finish_locked(record, operation, CallbackKind.STOP,
                                       HostErrorCode.STOP_ERROR, CleanupOutcome.FAILED)

    def shutdown(self) -> tuple[HostTransitionResult, ...]:
        """Request/finalize aggregate shutdown without waiting under the state lock."""
        invocation: _Invocation | None = None
        record_for_stop: _ModuleRecord | None = None
        operation_for_stop: _Operation | None = None
        with self._state_lock:
            self._shutdown_requested = True
            if self._host_state is HostLifecycle.NEW and not self._records:
                self._conversation_service = None
                self._host_state = HostLifecycle.STOPPED
                return ()

            active_record = next((item for item in self._records.values()
                                  if item.active_operation is not None), None)
            if active_record is not None:
                active = active_record.active_operation
                assert active is not None
                active.invalidated.set()
                active_record.active_operation = None
                active_record.generation += 1
                self._revoke_binding_locked(active_record)
                active_record.token._cancel()
                active_record.state = ModuleLifecycle.QUARANTINED
                active_record.last_cleanup_outcome = CleanupOutcome.UNCONFIRMED
                self._host_state = HostLifecycle.STOPPING
                result = self._result_locked(active_record, CallbackKind.NONE,
                                             HostErrorCode.INVALID_TRANSITION,
                                             CleanupOutcome.UNCONFIRMED)
                return (result,)

            if not self._records:
                self._conversation_service = None
                self._host_state = HostLifecycle.STOPPED
                return ()

            self._host_state = HostLifecycle.STOPPING
            record_for_stop = next((item for item in reversed(tuple(self._records.values()))
                                    if item.state is ModuleLifecycle.RUNNING), None)
            if record_for_stop is not None:
                self._revoke_binding_locked(record_for_stop)
                record_for_stop.state = ModuleLifecycle.STOPPING
                record_for_stop.stop_attempted = True
                operation_for_stop = self._next_operation_locked(record_for_stop)
                invocation = self._launch_locked(
                    record_for_stop, operation_for_stop, CallbackKind.STOP,
                    record_for_stop.module.stop, (self._context(record_for_stop),)  # type: ignore[union-attr]
                )
            else:
                for item in self._records.values():
                    if item.state is ModuleLifecycle.CONSTRUCTED:
                        self._revoke_binding_locked(item)
                        item.state = ModuleLifecycle.STOPPED
                        item.last_cleanup_outcome = CleanupOutcome.NOT_REQUIRED
                return self._finalize_shutdown_locked()

        assert invocation is not None and record_for_stop is not None and operation_for_stop is not None
        outcome, _ = self._wait(invocation)
        with self._state_lock:
            if not self._operation_current_locked(record_for_stop, operation_for_stop):
                return self._snapshot_results_locked()
            if outcome == "ok":
                record_for_stop.state = ModuleLifecycle.STOPPED
                record_for_stop.last_cleanup_outcome = CleanupOutcome.COMPLETED
                self._finish_locked(record_for_stop, operation_for_stop, CallbackKind.STOP,
                                    HostErrorCode.NONE, CleanupOutcome.COMPLETED)
            elif outcome == "timeout":
                record_for_stop.state = ModuleLifecycle.QUARANTINED
                record_for_stop.last_cleanup_outcome = CleanupOutcome.UNCONFIRMED
                self._finish_locked(record_for_stop, operation_for_stop, CallbackKind.STOP,
                                    HostErrorCode.STOP_TIMEOUT, CleanupOutcome.UNCONFIRMED)
            else:
                record_for_stop.state = ModuleLifecycle.FAILED
                record_for_stop.last_cleanup_outcome = CleanupOutcome.FAILED
                self._finish_locked(record_for_stop, operation_for_stop, CallbackKind.STOP,
                                    HostErrorCode.STOP_ERROR, CleanupOutcome.FAILED)
            return self._finalize_shutdown_locked()

    def _finalize_shutdown_locked(self) -> tuple[HostTransitionResult, ...]:
        alive = any(record.worker is not None and record.worker.is_alive()
                    for record in self._records.values())
        terminal = all(record.state in _TERMINAL for record in self._records.values())
        cleanup_clean = all(record.last_cleanup_outcome in
                            (CleanupOutcome.COMPLETED, CleanupOutcome.NOT_REQUIRED)
                            for record in self._records.values())
        if alive:
            self._host_state = HostLifecycle.STOPPING
        elif terminal and cleanup_clean:
            self._host_state = HostLifecycle.STOPPED
        else:
            self._host_state = HostLifecycle.DEGRADED
        return self._snapshot_results_locked()

    def _snapshot_results_locked(self) -> tuple[HostTransitionResult, ...]:
        return tuple(
            self._result_locked(record, CallbackKind.NONE,
                                HostErrorCode.NONE,
                                record.last_cleanup_outcome,
                                retain_cleanup=False)
            for record in self._records.values()
        )

    def _context(self, record: _ModuleRecord) -> ModuleContext:
        handles = {item.binding_id: record.binding_handle for item in record.spec.service_bindings}
        return ModuleContext(record.spec.module_id, record.generation,
                             record.token, ModuleServiceView(handles))

    @staticmethod
    def _revoke_binding_locked(record: _ModuleRecord) -> None:
        record.binding_handle._revoke()
        record.binding_revoked = True

    def _unknown_result_locked(self) -> HostTransitionResult:
        return HostTransitionResult("conversation", self._host_state, ModuleLifecycle.NEW, 0,
                                    CallbackKind.NONE, HostErrorCode.INVALID_TRANSITION,
                                    True, CleanupOutcome.NOT_ATTEMPTED)


_EXPECTED_SPEC_FALLBACK = BuiltinModuleSpec(
    "conversation", _EXPECTED_MANIFEST, _fixed_conversation_factory, (), "optional", (), (), "none", "m15-fixed-v1"
)
