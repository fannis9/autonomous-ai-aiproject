from __future__ import annotations

import dataclasses
import io
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from autonomous_ai import module_host as host_module
from autonomous_ai.builtin_modules.conversation import ConversationModule
from autonomous_ai.local_conversation import LocalConversationService
from autonomous_ai.module_host import (
    BuiltinModuleRegistry,
    CallbackKind,
    CleanupOutcome,
    HostErrorCode,
    HostLifecycle,
    HostTransitionResult,
    ModuleHost,
    ModuleLifecycle,
    ModuleManifest,
    ModuleServiceView,
    ModuleHealth,
)


class FakeModule:
    def __init__(self, manifest: object | None = None) -> None:
        self.manifest = manifest or ModuleManifest(1, "conversation", "1.0.0", "Conversation", (), ())
        self.start_fn = lambda context: None
        self.health_fn = lambda context: ModuleHealth.HEALTHY
        self.stop_fn = lambda context: None
        self.calls: list[str] = []

    def start(self, context: object) -> object:
        self.calls.append("start")
        return self.start_fn(context)

    def health(self, context: object) -> object:
        self.calls.append("health")
        return self.health_fn(context)

    def stop(self, context: object) -> object:
        self.calls.append("stop")
        return self.stop_fn(context)


class HostTestAdapter:
    transport_model_selector = "test-selector"
    public_model_id = "test-model"

    def generate(self, messages: object, **kwargs: object) -> str:
        return "unused"


class ModuleHostTests(unittest.TestCase):
    def test_registry_has_no_mutation_surface_and_fixed_deadlines(self) -> None:
        registry = BuiltinModuleRegistry()
        self.assertEqual(HostErrorCode.NONE, registry.validate())
        self.assertFalse(hasattr(registry, "register"))
        self.assertFalse(hasattr(registry, "add"))
        self.assertEqual(
            {CallbackKind.FACTORY: 1.0, CallbackKind.START: 5.0,
             CallbackKind.HEALTH: 1.0, CallbackKind.STOP: 5.0},
            dict(host_module._BUDGETS),
        )

    def short_budgets(self) -> dict[CallbackKind, float]:
        return {key: 0.03 for key in host_module._BUDGETS}

    def host_with(self, fake: FakeModule) -> ModuleHost:
        with patch.object(host_module, "_conversation_factory", return_value=fake):
            host = ModuleHost(conversation_service=object())
            result = host.construct()
        self.assertEqual(HostErrorCode.NONE, result.error_code)
        return host

    def make_service(self) -> LocalConversationService:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        database_path = Path(temp.name) / "conversation.sqlite3"
        connection = sqlite3.connect(database_path)
        try:
            connection.execute("PRAGMA user_version = 1")
        finally:
            connection.close()
        service = LocalConversationService(database_path, HostTestAdapter())
        # unittest cleanups are LIFO: close service before deleting its DB directory.
        self.addCleanup(service.close)
        return service

    def test_fixed_fixture_runs_construct_start_health_stop(self) -> None:
        service = self.make_service()
        host = ModuleHost(conversation_service=service)
        constructed = host.construct()
        self.assertIsNone(host._conversation_service)
        self.assertEqual("conversation", constructed.module_id)
        self.assertEqual(1, constructed.generation)
        self.assertEqual(ModuleLifecycle.CONSTRUCTED, constructed.module_state)
        self.assertEqual(ModuleLifecycle.RUNNING, host.start().module_state)
        self.assertEqual(HostLifecycle.RUNNING, host.health().host_state)
        stopped = host.stop()
        self.assertEqual(ModuleLifecycle.STOPPED, stopped.module_state)
        self.assertEqual(CleanupOutcome.COMPLETED, stopped.cleanup_outcome)
        self.assertNotEqual(HostLifecycle.STOPPED, stopped.host_state)
        finalized = host.shutdown()[0]
        self.assertEqual(HostLifecycle.STOPPED, finalized.host_state)

    def test_real_conversation_wrapper_resolves_and_revokes_without_closing_owner(self) -> None:
        service = self.make_service()
        host = ModuleHost(conversation_service=service)
        constructed = host.construct()
        handle = host._records["conversation"].binding_handle
        self.assertIsNone(handle.resolve(constructed.generation))
        self.assertEqual(ModuleLifecycle.RUNNING, host.start().module_state)
        self.assertIs(service, handle.resolve(constructed.generation))
        with patch.object(service, "status", side_effect=AssertionError("must remain untouched")):
            self.assertEqual(HostErrorCode.NONE, host.health().error_code)
        stopped = host.stop()
        self.assertEqual(ModuleLifecycle.STOPPED, stopped.module_state)
        self.assertIsNone(handle.resolve(constructed.generation))
        self.assertFalse(service._shutdown.is_set())
        self.assertIsInstance(host._records["conversation"].module, ConversationModule)
        self.assertIsNone(host._records["conversation"].module._binding_handle)

    def test_missing_and_wrong_conversation_service_fail_closed(self) -> None:
        for supplied in (None, object()):
            with self.subTest(supplied_type=type(supplied).__name__):
                host = ModuleHost(conversation_service=supplied)
                host.construct()
                result = host.start()
                self.assertEqual(HostErrorCode.START_ERROR, result.error_code)
                self.assertEqual(CleanupOutcome.COMPLETED, result.cleanup_outcome)
                self.assertTrue(result.binding_revoked)
                self.assertIsNone(host._records["conversation"].binding_handle.resolve(1))

    def test_late_conversation_start_cannot_restore_revoked_binding(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        entered = threading.Event()
        service = self.make_service()

        class BlockingConversation(ConversationModule):
            def start(self, context: object) -> None:
                super().start(context)
                entered.set()
                release.wait()

        module = BlockingConversation()
        with patch.object(host_module, "_conversation_factory", return_value=module):
            host = ModuleHost(conversation_service=service)
            host.construct()
        record = host._records["conversation"]
        handle = record.binding_handle
        generation = record.generation
        with patch.object(host_module, "_BUDGETS", {
            CallbackKind.FACTORY: 1.0, CallbackKind.START: 2.0,
            CallbackKind.HEALTH: 1.0, CallbackKind.STOP: 1.0,
        }):
            results: list[object] = []
            starter = threading.Thread(target=lambda: results.append(host.start()))
            starter.start()
            self.assertTrue(entered.wait(1))
            shutdown_result = host.shutdown()[0]
            self.assertEqual(HostLifecycle.STOPPING, shutdown_result.host_state)
            self.assertTrue(shutdown_result.binding_revoked)
            self.assertIsNone(handle.resolve(generation))
            self.assertTrue(record.token.cancelled)
            release.set()
            record.worker.join(1)
            starter.join(1)
            self.assertFalse(starter.is_alive())
            final = host.shutdown()[0]
        self.assertEqual(HostLifecycle.DEGRADED, final.host_state)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, final.cleanup_outcome)
        self.assertIsNone(handle.resolve(generation))
        self.assertNotEqual(ModuleLifecycle.RUNNING, results[0].module_state)
        self.assertFalse(service._shutdown.is_set())

    def test_unknown_module_id_is_rejected_without_echoing_input(self) -> None:
        result = ModuleHost().construct("secret-module-name")
        self.assertEqual("conversation", result.module_id)
        self.assertEqual(HostErrorCode.INVALID_TRANSITION, result.error_code)
        self.assertEqual(CallbackKind.NONE, result.callback)

    def test_fixed_catalogue_and_zero_callback_validation_failure(self) -> None:
        spec = host_module._BUILTIN_CATALOGUE[0]
        factory = Mock(return_value=FakeModule())
        with patch.object(host_module, "_conversation_factory", factory), patch.object(
            host_module, "_BUILTIN_CATALOGUE", (spec, spec)
        ):
            host = ModuleHost()
            result = host.construct()
        self.assertEqual(HostErrorCode.CATALOGUE_INVALID, result.error_code)
        self.assertEqual(CallbackKind.NONE, result.callback)
        self.assertEqual(ModuleLifecycle.FAILED, result.module_state)
        self.assertTrue(result.binding_revoked)
        factory.assert_not_called()

    def test_invalid_spec_and_manifest_types_fail_before_factory(self) -> None:
        spec = host_module._BUILTIN_CATALOGUE[0]
        cases = (
            (object(), HostErrorCode.SPEC_INVALID),
            (dataclasses.replace(spec, expected_manifest=object()), HostErrorCode.SPEC_INVALID),
            (dataclasses.replace(spec, expected_manifest=ModuleManifest(True, "conversation", "1.0.0", "Conversation", (), ())), HostErrorCode.SPEC_INVALID),
            (dataclasses.replace(spec, dependency_ids=["missing"]), HostErrorCode.DEPENDENCY_INVALID),
            (dataclasses.replace(spec, service_bindings=(host_module.ServiceBindingSpec("anything"),)), HostErrorCode.GRANT_INVALID),
            (dataclasses.replace(spec, capability_grants=[host_module.CapabilityGrantSpec("anything")]), HostErrorCode.GRANT_INVALID),
            (dataclasses.replace(spec, factory=object()), HostErrorCode.SPEC_INVALID),
        )
        for bad_spec, expected_error in cases:
            with self.subTest(bad_spec=bad_spec):
                factory = Mock(return_value=FakeModule())
                catalogue = (bad_spec,)
                with patch.object(host_module, "_BUILTIN_CATALOGUE", catalogue), patch.object(
                    host_module, "_conversation_factory", factory
                ):
                    result = ModuleHost().construct()
                self.assertEqual(expected_error, result.error_code)
                self.assertEqual(CallbackKind.NONE, result.callback)
                factory.assert_not_called()

    def test_manifest_requires_exact_type_and_field_values_before_callbacks(self) -> None:
        expected = ModuleManifest(1, "conversation", "1.0.0", "Conversation", (), ())

        class DerivedManifest(ModuleManifest):
            pass

        for manifest in (
            DerivedManifest(1, "conversation", "1.0.0", "Conversation", (), ()),
            ModuleManifest(1, "conversation", "1.0.0", "conversation", (), ()),
            ModuleManifest(True, "conversation", "1.0.0", "Conversation", (), ()),
        ):
            with self.subTest(manifest=manifest):
                fake = FakeModule(manifest)
                with patch.object(host_module, "_conversation_factory", return_value=fake):
                    result = ModuleHost().construct()
                self.assertEqual(HostErrorCode.MANIFEST_MISMATCH, result.error_code)
                self.assertEqual([], fake.calls)
        self.assertTrue(host_module._manifest_equal(expected, expected))

    def test_factory_exception_and_timeout_late_return(self) -> None:
        with patch.object(host_module, "_conversation_factory", side_effect=RuntimeError("secret")):
            result = ModuleHost().construct()
        self.assertEqual(HostErrorCode.FACTORY_ERROR, result.error_code)

        release = threading.Event()
        self.addCleanup(release.set)
        late = FakeModule()

        def slow_factory() -> FakeModule:
            release.wait()
            return late

        with patch.object(host_module, "_BUDGETS", self.short_budgets()), patch.object(
            host_module, "_conversation_factory", side_effect=slow_factory
        ):
            host = ModuleHost()
            result = host.construct()
            self.assertEqual(HostErrorCode.FACTORY_TIMEOUT, result.error_code)
            self.assertEqual(CleanupOutcome.UNCONFIRMED, result.cleanup_outcome)
            release.set()
            host._records["conversation"].worker.join(1)
            again = host.start()
            after_exit = host.shutdown()[0]
        self.assertEqual(ModuleLifecycle.QUARANTINED, again.module_state)
        self.assertEqual([], late.calls)
        self.assertTrue(result.binding_revoked)
        self.assertEqual(HostLifecycle.DEGRADED, after_exit.host_state)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, after_exit.cleanup_outcome)

    def test_start_exception_runs_one_cleanup_and_revokes_binding(self) -> None:
        fake = FakeModule()
        fake.start_fn = lambda context: (_ for _ in ()).throw(RuntimeError("private"))
        host = self.host_with(fake)
        result = host.start()
        self.assertEqual(HostErrorCode.START_ERROR, result.error_code)
        self.assertEqual(CleanupOutcome.COMPLETED, result.cleanup_outcome)
        self.assertEqual(ModuleLifecycle.FAILED, result.module_state)
        self.assertTrue(result.binding_revoked)
        self.assertEqual(["start", "stop"], fake.calls)

    def test_start_timeout_late_return_is_ignored_and_concurrent_retry_denied(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        entered = threading.Event()
        fake = FakeModule()

        def slow_start(context: object) -> None:
            entered.set()
            release.wait()

        fake.start_fn = slow_start
        host = self.host_with(fake)
        with patch.object(host_module, "_BUDGETS", self.short_budgets()):
            first_holder: list[object] = []
            first = threading.Thread(target=lambda: first_holder.append(host.start()))
            first.start()
            self.assertTrue(entered.wait(1))
            first.join(1)
            result = first_holder[0]
            retry = host.start()
            release.set()
            host._records["conversation"].worker.join(1)
            after_late = host.start()
            final = host.shutdown()[0]
        self.assertEqual(HostErrorCode.START_TIMEOUT, result.error_code)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, result.cleanup_outcome)
        self.assertEqual(HostErrorCode.INVALID_TRANSITION, retry.error_code)
        self.assertEqual(ModuleLifecycle.QUARANTINED, after_late.module_state)
        self.assertNotEqual(HostLifecycle.RUNNING, after_late.host_state)
        self.assertEqual(HostLifecycle.DEGRADED, final.host_state)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, final.cleanup_outcome)
        self.assertEqual(["start"], fake.calls)

    def test_blocked_start_rejects_competing_calls_and_shutdown_immediately(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        entered = threading.Event()
        contexts: list[object] = []
        fake = FakeModule()

        def blocked_start(context: object) -> None:
            contexts.append(context)
            entered.set()
            release.wait()

        fake.start_fn = blocked_start
        host = self.host_with(fake)
        with patch.object(host_module, "_BUDGETS", {
            CallbackKind.FACTORY: 1.0, CallbackKind.START: 2.0,
            CallbackKind.HEALTH: 1.0, CallbackKind.STOP: 1.0,
        }):
            results: list[object] = []
            starter = threading.Thread(target=lambda: results.append(host.start()))
            starter.start()
            self.assertTrue(entered.wait(1))
            for operation in (host.start, host.health, host.stop):
                started_at = time.monotonic()
                rejected = operation()
                self.assertLess(time.monotonic() - started_at, 0.25)
                self.assertEqual(HostErrorCode.INVALID_TRANSITION, rejected.error_code)
                self.assertEqual(CallbackKind.NONE, rejected.callback)
            started_at = time.monotonic()
            shutdown_result = host.shutdown()[0]
            self.assertLess(time.monotonic() - started_at, 0.25)
            self.assertEqual(HostLifecycle.STOPPING, shutdown_result.host_state)
            self.assertEqual(ModuleLifecycle.QUARANTINED, shutdown_result.module_state)
            self.assertEqual(2, shutdown_result.generation)
            self.assertEqual(CleanupOutcome.UNCONFIRMED, shutdown_result.cleanup_outcome)
            self.assertTrue(contexts[0].cancellation.cancelled)
            release.set()
            host._records["conversation"].worker.join(1)
            starter.join(1)
            self.assertFalse(starter.is_alive())
            final = host.shutdown()[0]
        self.assertEqual(HostErrorCode.INVALID_TRANSITION, results[0].error_code)
        self.assertEqual(ModuleLifecycle.QUARANTINED, results[0].module_state)
        self.assertEqual(HostLifecycle.DEGRADED, final.host_state)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, final.cleanup_outcome)
        self.assertEqual(["start"], fake.calls)

    def test_health_success_and_exception_cleanup(self) -> None:
        healthy = FakeModule()
        host = self.host_with(healthy)
        self.assertEqual(ModuleLifecycle.RUNNING, host.start().module_state)
        self.assertEqual(HostErrorCode.NONE, host.health().error_code)
        self.assertEqual(HostErrorCode.INVALID_TRANSITION, host.health().error_code)

        failing = FakeModule()
        failing.health_fn = lambda context: (_ for _ in ()).throw(RuntimeError("private"))
        host = self.host_with(failing)
        host.start()
        result = host.health()
        self.assertEqual(HostErrorCode.HEALTH_ERROR, result.error_code)
        self.assertEqual(CleanupOutcome.COMPLETED, result.cleanup_outcome)
        self.assertTrue(result.binding_revoked)
        self.assertEqual(["start", "health", "stop"], failing.calls)

        unhealthy = FakeModule()
        unhealthy.health_fn = lambda context: ModuleHealth.UNAVAILABLE
        host = self.host_with(unhealthy)
        host.start()
        result = host.health()
        self.assertEqual(HostErrorCode.HEALTH_UNAVAILABLE, result.error_code)
        self.assertEqual(CleanupOutcome.COMPLETED, result.cleanup_outcome)

    def test_start_cleanup_exception_and_timeout_have_fixed_outcomes(self) -> None:
        failing_cleanup = FakeModule()
        failing_cleanup.start_fn = lambda context: (_ for _ in ()).throw(RuntimeError())
        failing_cleanup.stop_fn = lambda context: (_ for _ in ()).throw(RuntimeError())
        host = self.host_with(failing_cleanup)
        result = host.start()
        self.assertEqual(HostErrorCode.CLEANUP_ERROR, result.error_code)
        self.assertEqual(CleanupOutcome.FAILED, result.cleanup_outcome)
        self.assertEqual(HostLifecycle.DEGRADED, host.shutdown()[0].host_state)

        release = threading.Event()
        self.addCleanup(release.set)
        timed_cleanup = FakeModule()
        timed_cleanup.start_fn = lambda context: (_ for _ in ()).throw(RuntimeError())
        timed_cleanup.stop_fn = lambda context: release.wait()
        host = self.host_with(timed_cleanup)
        with patch.object(host_module, "_BUDGETS", self.short_budgets()):
            result = host.start()
        self.assertEqual(HostErrorCode.CLEANUP_TIMEOUT, result.error_code)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, result.cleanup_outcome)
        self.assertEqual(ModuleLifecycle.QUARANTINED, result.module_state)
        release.set()
        host._records["conversation"].worker.join(1)
        after_exit = host.shutdown()[0]
        self.assertEqual(HostLifecycle.DEGRADED, after_exit.host_state)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, after_exit.cleanup_outcome)

    def test_health_timeout_late_return_never_runs_cleanup(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        entered = threading.Event()
        fake = FakeModule()

        def slow_health(context: object) -> ModuleHealth:
            entered.set()
            release.wait()
            return ModuleHealth.HEALTHY

        fake.health_fn = slow_health
        host = self.host_with(fake)
        host.start()
        with patch.object(host_module, "_BUDGETS", self.short_budgets()):
            holder: list[object] = []
            worker = threading.Thread(target=lambda: holder.append(host.health()))
            worker.start()
            self.assertTrue(entered.wait(1))
            worker.join(1)
            result = holder[0]
            release.set()
            host._records["conversation"].worker.join(1)
            final = host.shutdown()[0]
        self.assertEqual(HostErrorCode.HEALTH_TIMEOUT, result.error_code)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, result.cleanup_outcome)
        self.assertEqual(ModuleLifecycle.QUARANTINED, final.module_state)
        self.assertEqual(HostLifecycle.DEGRADED, final.host_state)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, final.cleanup_outcome)
        self.assertEqual(["start", "health"], fake.calls)

    def test_health_cleanup_error_and_timeout_remain_nonclean(self) -> None:
        failing = FakeModule()
        failing.health_fn = lambda context: (_ for _ in ()).throw(RuntimeError())
        failing.stop_fn = lambda context: (_ for _ in ()).throw(RuntimeError())
        host = self.host_with(failing)
        host.start()
        result = host.health()
        self.assertEqual(CleanupOutcome.FAILED, result.cleanup_outcome)
        self.assertEqual(HostErrorCode.CLEANUP_ERROR, result.error_code)
        self.assertEqual(HostLifecycle.DEGRADED, host.shutdown()[0].host_state)

        release = threading.Event()
        self.addCleanup(release.set)
        timed = FakeModule()
        timed.health_fn = lambda context: (_ for _ in ()).throw(RuntimeError())
        timed.stop_fn = lambda context: release.wait()
        host = self.host_with(timed)
        host.start()
        with patch.object(host_module, "_BUDGETS", self.short_budgets()):
            result = host.health()
        self.assertEqual(CleanupOutcome.UNCONFIRMED, result.cleanup_outcome)
        release.set()
        host._records["conversation"].worker.join(1)
        after_exit = host.shutdown()[0]
        self.assertEqual(HostLifecycle.DEGRADED, after_exit.host_state)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, after_exit.cleanup_outcome)

    def test_stop_exception_and_timeout_with_released_worker(self) -> None:
        failing = FakeModule()
        failing.stop_fn = lambda context: (_ for _ in ()).throw(RuntimeError("private"))
        host = self.host_with(failing)
        host.start()
        result = host.stop()
        self.assertEqual(HostErrorCode.STOP_ERROR, result.error_code)
        self.assertEqual(ModuleLifecycle.FAILED, result.module_state)
        self.assertTrue(result.binding_revoked)
        self.assertEqual(HostLifecycle.DEGRADED, host.shutdown()[0].host_state)

        release = threading.Event()
        self.addCleanup(release.set)
        entered = threading.Event()
        slow = FakeModule()

        def slow_stop(context: object) -> None:
            entered.set()
            release.wait()

        slow.stop_fn = slow_stop
        host = self.host_with(slow)
        host.start()
        with patch.object(host_module, "_BUDGETS", self.short_budgets()):
            holder: list[object] = []
            worker = threading.Thread(target=lambda: holder.append(host.stop()))
            worker.start()
            self.assertTrue(entered.wait(1))
            worker.join(1)
            result = holder[0]
            self.assertEqual(CleanupOutcome.UNCONFIRMED, result.cleanup_outcome)
            release.set()
            host._records["conversation"].worker.join(1)
            final = host.shutdown()[0]
        self.assertEqual(HostErrorCode.STOP_TIMEOUT, result.error_code)
        self.assertEqual(ModuleLifecycle.QUARANTINED, final.module_state)
        self.assertEqual(HostLifecycle.DEGRADED, final.host_state)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, final.cleanup_outcome)
        self.assertEqual(["start", "stop"], slow.calls)

    def test_blocked_stop_shutdown_cancels_without_second_callback(self) -> None:
        release = threading.Event()
        self.addCleanup(release.set)
        entered = threading.Event()
        contexts: list[object] = []
        fake = FakeModule()

        def blocked_stop(context: object) -> None:
            contexts.append(context)
            entered.set()
            release.wait()

        fake.stop_fn = blocked_stop
        host = self.host_with(fake)
        host.start()
        with patch.object(host_module, "_BUDGETS", {
            CallbackKind.FACTORY: 1.0, CallbackKind.START: 1.0,
            CallbackKind.HEALTH: 1.0, CallbackKind.STOP: 2.0,
        }):
            results: list[object] = []
            stopper = threading.Thread(target=lambda: results.append(host.stop()))
            stopper.start()
            self.assertTrue(entered.wait(1))
            started_at = time.monotonic()
            shutdown_result = host.shutdown()[0]
            self.assertLess(time.monotonic() - started_at, 0.25)
            self.assertEqual(HostLifecycle.STOPPING, shutdown_result.host_state)
            self.assertEqual(CleanupOutcome.UNCONFIRMED, shutdown_result.cleanup_outcome)
            self.assertTrue(contexts[0].cancellation.cancelled)
            release.set()
            stopper.join(1)
            self.assertFalse(stopper.is_alive())
            host._records["conversation"].worker.join(1)
            final = host.shutdown()[0]
        self.assertEqual(HostErrorCode.INVALID_TRANSITION, results[0].error_code)
        self.assertEqual(HostLifecycle.DEGRADED, final.host_state)
        self.assertEqual(CleanupOutcome.UNCONFIRMED, final.cleanup_outcome)
        self.assertEqual(["start", "stop"], fake.calls)

    def test_deny_by_default_bindings_result_shape_and_import_quiet(self) -> None:
        self.assertEqual(
            ("module_id", "host_state", "module_state", "generation", "callback",
             "error_code", "binding_revoked", "cleanup_outcome"),
            tuple(field.name for field in dataclasses.fields(HostTransitionResult)),
        )
        self.assertEqual((), tuple(ModuleServiceView({})._bindings.keys()))
        output = io.StringIO()
        with redirect_stdout(output):
            __import__("autonomous_ai.module_host")
        self.assertEqual("", output.getvalue())
        self.assertFalse(hasattr(ModuleHost, "status"))


if __name__ == "__main__":
    unittest.main()
