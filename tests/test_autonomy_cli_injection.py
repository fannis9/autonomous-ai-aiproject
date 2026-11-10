from __future__ import annotations

import io
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from autonomous_ai import __main__ as cli
from autonomous_ai.autonomy import request_autonomy_control
from autonomous_ai.contracts import ModelResponse
from autonomous_ai.goals import GoalManager, GoalStatus
from autonomous_ai.runtime import RuntimeResult
from autonomous_ai.store import SQLiteStore
from autonomous_ai.supervisor import EventAnalysis, ObservationSnapshot


class _Source:
    def __init__(self, counters):
        self.counters = counters

    def observe(self):
        self.counters["observe"] += 1
        return ObservationSnapshot("synthetic", "fixed-fingerprint", "RAW SYNTHETIC PRIVATE TEXT")


class _Interpreter:
    timeout_seconds = 0.05

    def __init__(self, counters):
        self.counters = counters

    def interpret(self, snapshot, *, memories=()):
        self.counters["interpret"] += 1
        response = ModelResponse("synthetic-request", "", "in-memory-fake", "test")
        analysis = EventAnalysis("none", "simple", "sensitive", 0.1,
                                 "synthetic event", None, "in-memory-fake", "test", None)
        return analysis, response


class AutonomyCliInjectionTests(unittest.TestCase):
    def test_native_clipboard_is_an_explicit_assistant_run_flag(self):
        disabled = cli._parser().parse_args(["assistant-run"])
        enabled = cli._parser().parse_args([
            "assistant-run", "--enable-native-clipboard", "--no-observation",
            "--manual-actions-only"])
        self.assertFalse(disabled.enable_native_clipboard)
        self.assertFalse(disabled.no_observation)
        self.assertFalse(disabled.manual_actions_only)
        self.assertTrue(enabled.enable_native_clipboard)
        self.assertTrue(enabled.no_observation)
        self.assertTrue(enabled.manual_actions_only)
        self.assertIs(cli.WindowsClipboardAdapter,
            cli._clipboard_adapter_factory("assistant-run", native_enabled=True, injected=None))
        self.assertIsNone(cli._clipboard_adapter_factory(
            "assistant-run", native_enabled=False, injected=None))

    def test_native_clipboard_rejects_injected_test_dependencies(self):
        dependencies = cli.AutonomyRunTestDependencies(
            observation_source_factory=lambda: None,
            interpreter_factory=lambda: None,
            scheduled_goal_runner_factory=lambda _goals: lambda *_args, **_kwargs: None,
            health_probe_factory=lambda: lambda: (True, None),
            disabled_launcher_factory=lambda: None)
        stderr = io.StringIO()
        with patch.dict(os.environ, {
                "AUTONOMOUS_AI_DB": "unused-test-db.sqlite",
                "AUTONOMOUS_AI_MODEL_AUTORESTART": "false"}, clear=True), \
                patch.object(sys, "stderr", stderr):
            result = cli.main(["assistant-run", "--enable-native-clipboard"],
                autonomy_test_dependencies=dependencies)
        self.assertEqual(2, result)
        self.assertIn("cannot be combined with injected test dependencies", stderr.getvalue())

    def test_production_path_still_requires_model_configuration(self):
        stderr = io.StringIO()
        with patch.dict(os.environ, {"AUTONOMOUS_AI_DB": "unused-test-db.sqlite"}, clear=True):
            with patch("sys.stdout"), patch.object(sys, "stderr", stderr):
                self.assertEqual(cli.main(["autonomy-run"]), 2)
        self.assertIn("AUTONOMOUS_AI_MODEL_URL", stderr.getvalue())

    def test_injected_main_runs_real_services_without_external_capabilities(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "autonomy.sqlite3"
            counters = {key: 0 for key in (
                "observe", "interpret", "runner", "probe", "launcher", "cloud", "model",
                "network", "tool", "desktop")}
            opened_stores: list[tuple[str, str]] = []
            real_store = SQLiteStore

            class TrackingStore(real_store):
                def __init__(self, path):
                    super().__init__(path)
                    opened_stores.append((threading.current_thread().name, str(path)))

            def runner_factory(goals: GoalManager):
                goal_id = "safe-test-sentinel"
                goals.create(goal_id, "Safe in-memory sentinel", max_cycles=1, max_tool_calls=0)

                def run_goal(actual_goal_id, *, cancel_check):
                    self.assertEqual(actual_goal_id, goal_id)
                    self.assertFalse(cancel_check())
                    counters["runner"] += 1
                    goals.transition(goal_id, GoalStatus.IN_PROGRESS,
                                     command_id="test-runner-start")
                    goals.transition(goal_id, GoalStatus.COMPLETED,
                                     command_id="test-runner-complete")
                    return RuntimeResult(goal_id, "completed", 1, 0,
                                         last_summary="synthetic completion")
                return run_goal

            dependencies = cli.AutonomyRunTestDependencies(
                observation_source_factory=lambda: _Source(counters),
                interpreter_factory=lambda: _Interpreter(counters),
                scheduled_goal_runner_factory=runner_factory,
                health_probe_factory=lambda: lambda: (counters.__setitem__("probe", counters["probe"] + 1) or (True, None)),
                disabled_launcher_factory=lambda: lambda: (counters.__setitem__("launcher", counters["launcher"] + 1) or True),
            )
            env = {
                "AUTONOMOUS_AI_DB": str(database),
                "AUTONOMOUS_AI_CLOUD_ENABLED": "false",
                "AUTONOMOUS_AI_REFLECTION_ENABLED": "false",
                "AUTONOMOUS_AI_AUTONOMOUS_READONLY_GOALS": "false",
                "AUTONOMOUS_AI_MODEL_AUTORESTART": "false",
                "AUTONOMOUS_AI_PERSIST_OBSERVATIONS": "false",
                "AUTONOMOUS_AI_MODEL_HEALTH_INTERVAL": "0.1",
            }
            finished = threading.Event()
            result: list[int] = []
            errors: list[BaseException] = []

            def run_cli():
                try:
                    with patch.dict(os.environ, env, clear=True), patch.object(cli, "SQLiteStore", TrackingStore):
                        result.append(cli.main([
                            "autonomy-run", "--monitor-interval", "0.1",
                            "--scheduler-poll", "0.1", "--dispatch-runtime-limit", "1",
                        ], autonomy_test_dependencies=dependencies))
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    finished.set()

            with patch("sys.stdout"):
                host = threading.Thread(target=run_cli, name="test-autonomy-cli")
                host.start()
                deadline = time.monotonic() + 8
                stop_requested = False
                while time.monotonic() < deadline and not finished.is_set():
                    if database.exists():
                        try:
                            with real_store(database) as control_store:
                                run = control_store.get_state("autonomy:run")
                                checkpoint = control_store.get_state("supervisor:checkpoint")
                                scheduler_checkpoint = control_store.get_state("scheduler:checkpoint")
                                health = control_store.get_state("model-health:local")
                                if (run and run[0].get("status") in {"running", "stopping"}
                                        and checkpoint and checkpoint[0].get("status") == "processed"
                                        and scheduler_checkpoint and health
                                        and counters["interpret"] >= 1
                                        and counters["runner"] >= 1
                                        and counters["probe"] >= 1):
                                    request_autonomy_control(control_store, "stop", source="injection_test")
                                    stop_requested = True
                                    break
                        except Exception:
                            pass
                    time.sleep(0.03)
                if not stop_requested and not finished.is_set():
                    self.fail("autonomy lifecycle did not become ready before timeout")
                host.join(timeout=8)
            self.assertFalse(host.is_alive(), "autonomy-run did not exit after durable stop")
            self.assertEqual(errors, [])
            self.assertEqual(result, [0])
            self.assertTrue(stop_requested)
            self.assertGreater(counters["observe"], 0)
            self.assertGreater(counters["interpret"], 0)
            self.assertGreater(counters["runner"], 0)
            self.assertGreater(counters["probe"], 0)
            for key in ("launcher", "cloud", "model", "network", "tool", "desktop"):
                self.assertEqual(counters[key], 0, key)
            worker_names = {name for name, path in opened_stores if path == str(database)}
            self.assertTrue({"autonomous-ai-supervisor", "autonomous-ai-scheduler",
                             "autonomous-ai-model-guardian"}.issubset(worker_names), worker_names)
            with real_store(database) as store:
                checkpoint = store.get_state("supervisor:checkpoint")[0]
                self.assertEqual(checkpoint["status"], "processed")
                self.assertFalse(checkpoint["raw_observation_persisted"])
                event_text = "\n".join(
                    event.event_type + " " + str(event.payload)
                    for event in store.list_events(after_sequence=0, limit=500))
                self.assertNotIn("RAW SYNTHETIC PRIVATE TEXT", event_text)
                self.assertEqual(store.get_state("autonomy:run")[0]["status"], "stopped")
                self.assertNotIn("reminders", store.get_state("autonomy:run")[0]["workers"])
                self.assertIsNone(store.get_state("reminders:worker"))

    def test_bundle_is_rejected_for_other_commands(self):
        dependencies = cli.AutonomyRunTestDependencies(lambda: None, lambda: None,
            lambda _goals: lambda *_args, **_kwargs: None,
            lambda: lambda: (True, None), lambda: None)
        stderr = io.StringIO()
        with patch.object(sys, "stderr", stderr):
            self.assertEqual(cli.main(["demo"], autonomy_test_dependencies=dependencies), 2)
        self.assertIn("only for autonomy-run", stderr.getvalue())

    def test_assistant_run_without_observation_opens_dashboard_after_readiness(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "assistant.sqlite3"
            dashboard_events = []
            dashboard_started = threading.Event()

            class FakeDashboard:
                def start(self):
                    with SQLiteStore(database) as store:
                        run = store.get_state("autonomy:run")[0]
                        lease = store.get_state("autonomy:lease")[0]
                        if (run.get("status") not in {"running", "paused"}
                                or lease.get("run_id") != run.get("run_id")
                                or not lease.get("owner")):
                            raise AssertionError("Dashboard started before lifecycle readiness")
                    dashboard_events.append("start")
                    dashboard_started.set()

                def wait(self, _timeout):
                    return False

                def shutdown(self):
                    dashboard_events.append("shutdown")

                def close(self):
                    dashboard_events.append("close")

            def runner_factory(goals):
                def run_goal(_goal_id, *, cancel_check):
                    return None
                return run_goal

            def forbidden_observation_source():
                raise AssertionError("no-observation mode constructed a foreground source")

            dependencies = cli.AutonomyRunTestDependencies(
                observation_source_factory=forbidden_observation_source,
                interpreter_factory=lambda: _Interpreter({"interpret": 0}),
                scheduled_goal_runner_factory=runner_factory,
                health_probe_factory=lambda: lambda: (True, None),
                disabled_launcher_factory=lambda: None)
            env = {"AUTONOMOUS_AI_DB": str(database),
                "AUTONOMOUS_AI_CLOUD_ENABLED": "false",
                "AUTONOMOUS_AI_REFLECTION_ENABLED": "false",
                "AUTONOMOUS_AI_AUTONOMOUS_READONLY_GOALS": "false",
                "AUTONOMOUS_AI_MODEL_AUTORESTART": "false",
                "AUTONOMOUS_AI_PERSIST_OBSERVATIONS": "false",
                "AUTONOMOUS_AI_MODEL_HEALTH_INTERVAL": "0.1"}
            result = []
            errors = []
            autonomy_errors = []
            original_run = cli.PersistentAutonomyService.run

            def observed_run(service, *, stop_event=None):
                try:
                    return original_run(service, stop_event=stop_event)
                except BaseException as exc:
                    autonomy_errors.append(repr(exc))
                    raise

            def run_cli():
                try:
                    with patch.dict(os.environ, env, clear=True), patch.object(
                            cli.PersistentAutonomyService, "run", observed_run), patch(
                            "autonomous_ai.__main__.ClipboardBridge",
                            side_effect=AssertionError("clipboard bridge must remain disabled without fake adapter injection")), patch(
                            "autonomous_ai.dashboard.create_dashboard_handle",
                            return_value=FakeDashboard()):
                        result.append(cli.main(["assistant-run", "--port", "8765",
                            "--no-observation",
                            "--monitor-interval", "0.1", "--scheduler-poll", "0.1",
                            "--dispatch-runtime-limit", "1"],
                            autonomy_test_dependencies=dependencies))
                except BaseException as exc:
                    errors.append(exc)

            host = threading.Thread(target=run_cli)
            host.start()
            self.assertTrue(dashboard_started.wait(5),
                            f"Dashboard did not start after lifecycle readiness: {autonomy_errors}")
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                try:
                    with SQLiteStore(database) as store:
                        request_autonomy_control(store, "stop", source="assistant_host_test")
                    break
                except Exception:
                    time.sleep(0.02)
            host.join(8)
            self.assertFalse(host.is_alive())
            self.assertEqual([], errors)
            # A durable stop issued out of band is an autonomy exit, so the
            # integrated host closes Dashboard and reports the unexpected exit.
            self.assertEqual([1], result)
            self.assertEqual(["start", "shutdown", "close"], dashboard_events)
            with SQLiteStore(database) as store:
                self.assertEqual("stopped", store.get_state("autonomy:run")[0]["status"])
                self.assertIsNone(store.get_state("supervisor:checkpoint"))

    def test_assistant_dashboard_start_failure_releases_lifecycle_lease(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "assistant-bind-failure.sqlite3"
            dashboard_events = []

            class FailedDashboard:
                def start(self):
                    dashboard_events.append("start")
                    raise OSError("private bind failure")

                def wait(self, _timeout):
                    return True

                def shutdown(self):
                    dashboard_events.append("shutdown")

                def close(self):
                    dashboard_events.append("close")

            dependencies = cli.AutonomyRunTestDependencies(
                observation_source_factory=lambda: _Source({"observe": 0}),
                interpreter_factory=lambda: _Interpreter({"interpret": 0}),
                scheduled_goal_runner_factory=lambda _goals: lambda *_args, **_kwargs: None,
                health_probe_factory=lambda: lambda: (True, None),
                disabled_launcher_factory=lambda: None)
            env = {"AUTONOMOUS_AI_DB": str(database),
                "AUTONOMOUS_AI_CLOUD_ENABLED": "false",
                "AUTONOMOUS_AI_REFLECTION_ENABLED": "false",
                "AUTONOMOUS_AI_AUTONOMOUS_READONLY_GOALS": "false",
                "AUTONOMOUS_AI_MODEL_AUTORESTART": "false",
                "AUTONOMOUS_AI_PERSIST_OBSERVATIONS": "false",
                "AUTONOMOUS_AI_MODEL_HEALTH_INTERVAL": "0.1"}
            with patch.dict(os.environ, env, clear=True), patch(
                    "autonomous_ai.dashboard.create_dashboard_handle",
                    return_value=FailedDashboard()), patch("sys.stdout", io.StringIO()):
                result = cli.main(["assistant-run", "--port", "8765",
                    "--monitor-interval", "0.1", "--scheduler-poll", "0.1",
                    "--dispatch-runtime-limit", "1"],
                    autonomy_test_dependencies=dependencies)
            self.assertEqual(1, result)
            self.assertEqual(["start", "shutdown", "close"], dashboard_events)
            with SQLiteStore(database) as store:
                lease = store.get_state("autonomy:lease")[0]
                self.assertIsNone(lease.get("owner"))

    def test_manual_actions_host_skips_runner_factory_and_automatic_goals(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "manual-actions.sqlite3"
            with SQLiteStore(database) as store:
                created = GoalManager(store).create(
                    "must-remain-pending", "Never dispatch automatically",
                    max_cycles=1, max_tool_calls=0)
            dashboard_events = []
            runner_factory_calls = []

            class StoppingDashboard:
                def start(self):
                    deadline = time.monotonic() + 4
                    while time.monotonic() < deadline:
                        with SQLiteStore(database) as store:
                            scheduler = store.get_state("scheduler:run")
                            if scheduler and scheduler[0].get("dispatch_scope") == "manual_actions_only":
                                self.assert_pending(store)
                                request_autonomy_control(store, "stop", source="manual_host_test")
                                dashboard_events.append("start")
                                return
                        time.sleep(0.02)
                    raise AssertionError("manual scheduler did not publish its dispatch scope")

                @staticmethod
                def assert_pending(store):
                    goal = GoalManager(store).get("must-remain-pending")
                    if (goal.status, goal.version) != (GoalStatus.PENDING, created.version):
                        raise AssertionError("manual host mutated an automatic goal")

                def wait(self, _timeout):
                    return False

                def shutdown(self):
                    dashboard_events.append("shutdown")

                def close(self):
                    dashboard_events.append("close")

            def forbidden_runner_factory(_goals):
                runner_factory_calls.append(True)
                raise AssertionError("manual host constructed an automatic goal runner")

            def forbidden_observation_source():
                raise AssertionError("manual no-observation host constructed a foreground source")

            dependencies = cli.AutonomyRunTestDependencies(
                observation_source_factory=forbidden_observation_source,
                interpreter_factory=lambda: _Interpreter({"interpret": 0}),
                scheduled_goal_runner_factory=forbidden_runner_factory,
                health_probe_factory=lambda: lambda: (True, None),
                disabled_launcher_factory=lambda: None)
            env = {"AUTONOMOUS_AI_DB": str(database),
                "AUTONOMOUS_AI_CLOUD_ENABLED": "false",
                "AUTONOMOUS_AI_REFLECTION_ENABLED": "true",
                "AUTONOMOUS_AI_AUTONOMOUS_READONLY_GOALS": "true",
                "AUTONOMOUS_AI_MODEL_AUTORESTART": "false",
                "AUTONOMOUS_AI_PERSIST_OBSERVATIONS": "false",
                "AUTONOMOUS_AI_MODEL_HEALTH_INTERVAL": "0.1"}
            output = io.StringIO()
            with patch.dict(os.environ, env, clear=True), patch(
                    "autonomous_ai.dashboard.create_dashboard_handle",
                    return_value=StoppingDashboard()), patch.object(sys, "stdout", output):
                result = cli.main(["assistant-run", "--port", "8765",
                    "--manual-actions-only", "--no-observation",
                    "--monitor-interval", "0.1", "--scheduler-poll", "0.1",
                    "--dispatch-runtime-limit", "1"],
                    autonomy_test_dependencies=dependencies)
            self.assertEqual(1, result)
            self.assertEqual([], runner_factory_calls)
            self.assertEqual(["start", "shutdown", "close"], dashboard_events)
            self.assertIn('"automatic_goal_dispatch": false', output.getvalue())
            self.assertIn('"dispatch_scope": "manual_actions_only"', output.getvalue())
            self.assertNotIn('"idle_reflection"', output.getvalue())
            with SQLiteStore(database) as store:
                goal = GoalManager(store).get("must-remain-pending")
                self.assertEqual((GoalStatus.PENDING, created.version),
                                 (goal.status, goal.version))
                self.assertEqual("manual_actions_only",
                                 store.get_state("scheduler:run")[0]["dispatch_scope"])
                self.assertIsNone(store.get_state("scheduler:checkpoint"))


if __name__ == "__main__":
    unittest.main()
