from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from autonomous_ai import __main__ as cli
from autonomous_ai.autonomy import PersistentAutonomyService, request_autonomy_control
from autonomous_ai.goals import GoalManager
from autonomous_ai.scheduler import PersistentGoalScheduler
from autonomous_ai.store import SQLiteStore
from autonomous_ai.supervisor import PersistentSupervisor
from autonomous_ai.synthetic_acceptance import acceptance_root, _validate_no_other_runnable_goals


class AutonomyCliLiteralRecoveryTests(unittest.TestCase):
    START_TIMEOUT = 20.0
    FORCED_EXIT_TIMEOUT = 8.0
    PARENT_EXPIRY_TIMEOUT = 75.0
    SECOND_READY_TIMEOUT = 25.0
    DEPLOYMENT_READY_TIMEOUT = 20.0
    STOP_TIMEOUT = 15.0
    CLEANUP_TIMEOUT = 8.0

    def test_selector_validation_and_environment_cannot_enable_or_redirect_mode(self):
        acceptance_id = str(uuid4())
        self.assertNotEqual(acceptance_id.upper(), acceptance_id)
        with self.assertRaisesRegex(ValueError, "canonical UUID"):
            acceptance_root(acceptance_id.upper())
        invalid_values = (acceptance_id.upper(), "not-a-uuid",
                          str(Path(tempfile.gettempdir()) / "outside.sqlite3"),
                          "{" + acceptance_id + "}")
        for value in invalid_values:
            error = io.StringIO()
            with self.subTest(value=value), contextlib.redirect_stderr(error):
                self.assertEqual(2, cli.main([
                    "autonomy-run", "--synthetic-acceptance-id", value,
                    "--synthetic-acceptance-phase", "first",
                ]))
            self.assertIn("canonical UUID", error.getvalue())

        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            self.assertEqual(2, cli.main([
                "autonomy-run", "--synthetic-acceptance-id", acceptance_id,
            ]))
        self.assertIn("must be used together", error.getvalue())

        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            self.assertEqual(2, cli.main([
                "autonomy-run", "--synthetic-acceptance-phase", "first",
            ]))
        self.assertIn("must be used together", error.getvalue())

        error = io.StringIO()
        with contextlib.redirect_stderr(error), self.assertRaises(SystemExit) as raised:
            cli.main([
                "autonomy-run", "--synthetic-acceptance-id", acceptance_id,
                "--synthetic-acceptance-phase", "third",
            ])
        self.assertEqual(2, raised.exception.code)

        error = io.StringIO()
        with contextlib.redirect_stderr(error), self.assertRaises(SystemExit) as raised:
            cli.main(["demo", "--synthetic-acceptance-id", acceptance_id,
                      "--synthetic-acceptance-phase", "first"])
        self.assertEqual(2, raised.exception.code)

        temp_root = Path(tempfile.mkdtemp(prefix="literal-cli-selector-"))
        redirected_db = temp_root / "environment-selected.sqlite3"
        error = io.StringIO()
        with contextlib.redirect_stderr(error), patch_env({
            "AUTONOMOUS_AI_DB": str(redirected_db),
            "AUTONOMOUS_AI_SYNTHETIC_ACCEPTANCE_ID": acceptance_id,
            "AUTONOMOUS_AI_SYNTHETIC_ACCEPTANCE_PHASE": "first",
            "AUTONOMOUS_AI_CLOUD_ENABLED": "true",
            "AUTONOMOUS_AI_MODEL_AUTORESTART": "false",
        }):
            self.assertEqual(2, cli.main(["autonomy-run"]))
        self.assertIn("Configure AUTONOMOUS_AI_MODEL_URL", error.getvalue())
        self.assertFalse(acceptance_root(acceptance_id).exists(),
                         "environment selectors activated the synthetic mode without CLI flags")
        shutil.rmtree(temp_root)

    def test_second_phase_fails_closed_without_first_phase_durable_state(self):
        acceptance_id = str(uuid4())
        root = acceptance_root(acceptance_id)
        self.assertFalse(root.exists())
        redirected_db = root.parent / f"environment-selected-{acceptance_id}.sqlite3"
        process = self._start_host(acceptance_id, "second", redirected_db)
        try:
            output, error = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            output, error = process.communicate(timeout=self.CLEANUP_TIMEOUT)
            self.fail(f"unpaired second phase did not reject promptly; {output!r} {error!r}")
        self.assertNotEqual(0, process.returncode)
        host_error = root / "markers" / "second" / "host-error.json"
        self.assertTrue(host_error.exists())
        self.assertIn("prepared first-phase database",
                      json.loads(host_error.read_text(encoding="utf-8"))["error"])
        self.assertFalse((root / "autonomy.sqlite3").exists())
        self.assertFalse(redirected_db.exists())
        self._assert_forbidden_zero(self._read_counters(root / "markers" / "second"))
        shutil.rmtree(root)

    def test_deployment_phase_rejects_existing_uuid_directory_without_touching_it(self):
        acceptance_id = str(uuid4())
        root = acceptance_root(acceptance_id)
        root.mkdir(parents=True, exist_ok=False)
        sentinel_file = root / "preexisting-marker"
        sentinel_file.write_text("preserve", encoding="utf-8")
        redirected_db = root.parent / f"environment-selected-{acceptance_id}.sqlite3"
        process = self._start_host(acceptance_id, "deployment", redirected_db)
        try:
            output, error = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            output, error = process.communicate(timeout=self.CLEANUP_TIMEOUT)
            self.fail(f"deployment selector did not reject existing state: {output!r} {error!r}")
        self.assertNotEqual(0, process.returncode)
        self.assertEqual("", output)
        self.assertIn("requires a fresh UUID directory", error)
        self.assertEqual("preserve", sentinel_file.read_text(encoding="utf-8"))
        self.assertEqual([sentinel_file], list(root.iterdir()))
        self.assertFalse(redirected_db.exists())

    def test_non_sentinel_runnable_goal_fails_closed_before_service_start(self):
        with tempfile.TemporaryDirectory(prefix="literal-cli-goal-guard-") as directory:
            database = Path(directory) / "autonomy.sqlite3"
            with SQLiteStore(database) as store:
                GoalManager(store).create("unexpected-goal", "Must remain undispatched",
                                          max_cycles=1, max_tool_calls=0)
            with self.assertRaisesRegex(RuntimeError, "non-sentinel runnable goal"):
                _validate_no_other_runnable_goals(database)

    def test_deployment_phase_waits_for_durable_stop_and_rejects_uuid_reuse(self):
        acceptance_id = str(uuid4())
        root = acceptance_root(acceptance_id)
        self.assertFalse(root.exists(), "deployment acceptance requires a fresh UUID directory")
        redirected_db = root.parent / f"environment-selected-{acceptance_id}.sqlite3"
        processes: list[subprocess.Popen[str]] = []
        succeeded = False
        failure: BaseException | None = None
        try:
            deployment = self._start_host(acceptance_id, "deployment", redirected_db)
            processes.append(deployment)
            states = self._await_deployment_ready(deployment, root)
            metadata = json.loads((root / "markers" / "deployment" / "host-metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(acceptance_id, metadata["acceptance_id"])
            self.assertEqual("deployment", metadata["phase"])
            self.assertEqual(deployment.pid, metadata["pid"])
            self.assertEqual(str(Path(sys.executable).resolve()), metadata["executable"])
            self.assertEqual(str(Path(__file__).resolve().parents[1]), metadata["cwd"])
            self.assertIn("autonomy-run", metadata["argv"])
            parent_lease = states[PersistentAutonomyService.LEASE_KEY]
            parent_run = states[PersistentAutonomyService.RUN_KEY]
            deployment_id = parent_lease["run_id"]
            self.assertEqual("running", parent_run["status"])
            self.assertEqual({"supervisor", "scheduler", "model_guardian"}, set(parent_run["workers"]))
            self.assertTrue(all(value == "running" for value in parent_run["workers"].values()))
            self.assertEqual("monitoring", states[PersistentSupervisor.RUN_KEY]["status"])
            self.assertEqual("idle", states[PersistentGoalScheduler.RUN_KEY]["status"])
            self.assertEqual(1, states[PersistentGoalScheduler.RUN_KEY]["dispatches"])
            self.assertEqual(0, states[PersistentGoalScheduler.CHECKPOINT_KEY]["result"]["tool_calls_used"])
            self.assertEqual("completed", states["goal:literal-cli-recovery-zero-tool-sentinel"]["status"])
            self.assertEqual("processed", states[PersistentSupervisor.CHECKPOINT_KEY]["status"])
            self.assertEqual("healthy", states["model-health:local"]["status"])
            counters = self._read_counters(root / "markers" / "deployment")
            self.assertGreater(counters["observe"], 0)
            self.assertEqual(1, counters["interpret"])
            self.assertEqual(1, counters["runner"])
            self.assertGreater(counters["probe"], 0)
            self._assert_forbidden_zero(counters)

            time.sleep(0.3)
            self.assertIsNone(deployment.poll(), "deployment host exited before durable stop")
            self.assertEqual(1, self._read_counters(root / "markers" / "deployment")["interpret"],
                             "deployment mode repeated synthetic interpretation")
            self.assertEqual(1, self._read_counters(root / "markers" / "deployment")["runner"],
                             "deployment mode dispatched the sentinel more than once")

            duplicate = self._start_host(acceptance_id, "deployment", redirected_db)
            processes.append(duplicate)
            try:
                duplicate_output, duplicate_error = duplicate.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                duplicate.kill()
                duplicate_output, duplicate_error = duplicate.communicate(timeout=self.CLEANUP_TIMEOUT)
                self.fail(f"same UUID deployment instance did not fail promptly: {duplicate_output!r} {duplicate_error!r}")
            self.assertNotEqual(0, duplicate.returncode)
            self.assertEqual("", duplicate_output)
            self.assertIn("requires a fresh UUID directory", duplicate_error)
            self.assertIsNone(deployment.poll(), "duplicate instance affected the active deployment host")
            self.assertEqual(deployment_id,
                             self._database_snapshot(root / "autonomy.sqlite3")[PersistentAutonomyService.LEASE_KEY]["run_id"])
            self.assertEqual(1, self._read_counters(root / "markers" / "deployment")["runner"])
            self.assertFalse(redirected_db.exists(), "environment-selected database was created")

            with SQLiteStore(root / "autonomy.sqlite3") as controller:
                request_autonomy_control(controller, "stop", source="literal_deployment_acceptance_test")
            self._await_clean_stop(deployment, root / "autonomy.sqlite3")
            self._finish_normally(deployment)
            self.assertEqual(0, deployment.returncode, self._diagnostics(deployment))
            report = json.loads((root / "markers" / "deployment" / "host-report.json").read_text(encoding="utf-8"))
            self.assertEqual(0, report["main_exit_code"])
            self.assertEqual(1, report["counters"]["runner"])
            self._assert_forbidden_zero(report["counters"])

            with SQLiteStore(root / "autonomy.sqlite3") as store:
                states = self._snapshot(store)
                parent_lease = states[PersistentAutonomyService.LEASE_KEY]
                parent_run = states[PersistentAutonomyService.RUN_KEY]
                supervisor_lease = states[PersistentSupervisor.LEASE_KEY]
                scheduler_lease = states[PersistentGoalScheduler.LEASE_KEY]
                self.assertEqual("stopped", parent_run["status"])
                self.assertEqual(deployment_id, parent_run["run_id"])
                self.assertTrue(all(worker.get("outcome") == "returned"
                                    for worker in parent_run["workers"].values()))
                self.assertIsNone(parent_lease["owner"])
                self.assertEqual("stopped", states[PersistentSupervisor.RUN_KEY]["status"])
                self.assertEqual("stopped", states[PersistentGoalScheduler.RUN_KEY]["status"])
                self.assertIsNone(supervisor_lease["owner"])
                self.assertIsNone(scheduler_lease["owner_id"])
                self.assertEqual(deployment_id, supervisor_lease["parent_run_id"])
                self.assertEqual(deployment_id, scheduler_lease["parent_run_id"])
                self.assertEqual(1, states[PersistentGoalScheduler.RUN_KEY]["dispatches"])
                events = store.list_events(after_sequence=0, limit=1000)
                cursors = store.list_events_with_sequence(after_sequence=0, limit=1000)
                sequences = [sequence for sequence, _event in cursors]
                self.assertEqual(sorted(sequences), sequences)
                self.assertEqual(1, sum(event.event_type == "scheduler.goal_dispatched" for event in events))
                raw_free = json.dumps({"states": store.list_states(),
                                       "events": [event.payload for event in events]}, sort_keys=True)
                self.assertNotIn("SYNTHETIC PRIVATE OBSERVATION MUST NEVER PERSIST", raw_free)
                self.assertEqual("literal_deployment_acceptance_test",
                                 states[PersistentAutonomyService.CONTROL_KEY]["source"])
            self.assertTrue(root.exists(), "deployment acceptance state must remain available for inspection")
            succeeded = True
        except BaseException as exc:
            failure = exc
        finally:
            cleanup_error = self._cleanup(processes)
            if cleanup_error is not None and failure is None:
                failure = cleanup_error

        if failure is not None:
            report_path = self._write_failure_report(root, processes, failure)
            raise AssertionError(f"deployment acceptance failed; retained diagnostics at {report_path}") from failure
        self.assertTrue(succeeded)

    def test_literal_module_entrypoint_recovers_and_stops_with_fixed_no_io_collaborators(self):
        acceptance_id = str(uuid4())
        root = acceptance_root(acceptance_id)
        self.assertFalse(root.exists(), "fresh UUID unexpectedly already has acceptance data")
        redirected_db = root.parent / f"environment-selected-{acceptance_id}.sqlite3"
        processes: list[subprocess.Popen[str]] = []
        succeeded = False
        failure: BaseException | None = None
        try:
            first = self._start_host(acceptance_id, "first", redirected_db)
            processes.append(first)
            first_state = self._await_first_ready(first, root)
            parent_lease = first_state[PersistentAutonomyService.LEASE_KEY]
            parent_run = first_state[PersistentAutonomyService.RUN_KEY]
            supervisor_lease = first_state[PersistentSupervisor.LEASE_KEY]
            scheduler_lease = first_state[PersistentGoalScheduler.LEASE_KEY]
            first_parent_id = parent_lease["run_id"]
            first_owner = parent_lease["owner"]
            first_supervisor_id = supervisor_lease["run_id"]
            first_scheduler_id = scheduler_lease["run_id"]
            first_pending = first_state[PersistentSupervisor.CHECKPOINT_KEY]["pending_event_id"]

            self.assertEqual("running", parent_run["status"])
            self.assertEqual(first_parent_id, parent_run["run_id"])
            self.assertEqual({"supervisor", "scheduler", "model_guardian"}, set(parent_run["workers"]))
            self.assertTrue(all(value == "running" for value in parent_run["workers"].values()))
            self.assertEqual(first_parent_id, supervisor_lease["parent_run_id"])
            self.assertEqual(first_parent_id, scheduler_lease["parent_run_id"])
            self.assertEqual("thinking", first_state[PersistentSupervisor.CHECKPOINT_KEY]["status"])
            self.assertEqual(1, first_state[PersistentGoalScheduler.RUN_KEY]["dispatches"])
            self.assertEqual(0, first_state[PersistentGoalScheduler.CHECKPOINT_KEY]["result"]["tool_calls_used"])
            self.assertEqual("healthy", first_state["model-health:local"]["status"])
            first_counts = self._read_counters(root / "markers" / "first")
            self.assertGreater(first_counts["observe"], 0)
            self.assertEqual(1, first_counts["interpret"])
            self.assertEqual(1, first_counts["runner"])
            self.assertGreater(first_counts["probe"], 0)
            self._assert_forbidden_zero(first_counts)

            crash_started = time.monotonic()
            first.terminate()
            self._finish_terminated(first)
            self.assertNotEqual(0, first.returncode,
                                "first module-entrypoint host exited normally instead of forced termination")
            expiry = float(parent_lease["expires_at"])
            deadline = time.monotonic() + self.PARENT_EXPIRY_TIMEOUT
            while datetime.now().timestamp() <= expiry:
                self.assertLess(time.monotonic(), deadline,
                                "actual parent lease did not expire within the bounded wait")
                time.sleep(0.1)
            expiry_wait = time.monotonic() - crash_started
            self.assertGreaterEqual(expiry_wait, 55.0,
                                    f"parent lease expired too soon after forced termination ({expiry_wait:.2f}s)")
            self.assertGreater(float(supervisor_lease["expires_at"]), time.time(),
                               "supervisor child lease expired before the second host started")
            self.assertGreater(float(scheduler_lease["expires_at"]), time.time(),
                               "scheduler child lease expired before the second host started")

            second = self._start_host(acceptance_id, "second", redirected_db)
            processes.append(second)
            second_state = self._await_second_ready(second, root, first_parent_id,
                                                    first_supervisor_id, first_scheduler_id)
            second_parent_lease = second_state[PersistentAutonomyService.LEASE_KEY]
            second_parent_run = second_state[PersistentAutonomyService.RUN_KEY]
            second_supervisor_lease = second_state[PersistentSupervisor.LEASE_KEY]
            second_scheduler_lease = second_state[PersistentGoalScheduler.LEASE_KEY]
            second_parent_id = second_parent_lease["run_id"]
            self.assertNotEqual(first_parent_id, second_parent_id)
            self.assertNotEqual(first_owner, second_parent_lease["owner"])
            self.assertEqual("running", second_parent_run["status"])
            self.assertNotEqual(first_supervisor_id, second_supervisor_lease["run_id"])
            self.assertNotEqual(first_scheduler_id, second_scheduler_lease["run_id"])
            self.assertEqual(second_parent_id, second_supervisor_lease["parent_run_id"])
            self.assertEqual(second_parent_id, second_scheduler_lease["parent_run_id"])
            checkpoint = second_state[PersistentSupervisor.CHECKPOINT_KEY]
            self.assertEqual("processed", checkpoint["status"])
            self.assertIsNone(checkpoint["pending_event_id"])
            self.assertEqual(0, second_state[PersistentGoalScheduler.RUN_KEY]["dispatches"])
            self.assertEqual("completed", second_state["goal:literal-cli-recovery-zero-tool-sentinel"]["status"])
            self.assertEqual("healthy", second_state["model-health:local"]["status"])
            checked_at = datetime.fromisoformat(second_state["model-health:local"]["checked_at"])
            self.assertLess(time.time() - checked_at.timestamp(), 120)
            second_counts = self._read_counters(root / "markers" / "second")
            self.assertGreater(second_counts["observe"], 0)
            self.assertEqual(1, second_counts["interpret"])
            self.assertEqual(0, second_counts["runner"], "second host dispatched sentinel a second time")
            self.assertGreater(second_counts["probe"], 0)
            self._assert_forbidden_zero(second_counts)

            with SQLiteStore(root / "autonomy.sqlite3") as controller:
                request_autonomy_control(controller, "stop", source="literal_cli_recovery_test")
            self._await_clean_stop(second, root / "autonomy.sqlite3")
            self._finish_normally(second)
            self.assertEqual(0, second.returncode, self._diagnostics(second))
            report = json.loads((root / "markers" / "second" / "host-report.json").read_text(encoding="utf-8"))
            self.assertEqual(0, report["main_exit_code"])
            self.assertEqual(0, report["counters"]["runner"])
            self._assert_forbidden_zero(report["counters"])
            self.assertFalse(redirected_db.exists(), "environment-selected database was created")

            with SQLiteStore(root / "autonomy.sqlite3") as store:
                states = self._snapshot(store)
                self._assert_final_state(states, second_parent_id)
                events = store.list_events(after_sequence=0, limit=1000)
                event_cursors = store.list_events_with_sequence(after_sequence=0, limit=1000)
                sequence_numbers = [sequence for sequence, _event in event_cursors]
                self.assertEqual(sorted(sequence_numbers), sequence_numbers)
                persisted_text = json.dumps({
                    "states": store.list_states(),
                    "events": [event.payload for event in events],
                }, sort_keys=True)
                self.assertNotIn("SYNTHETIC PRIVATE OBSERVATION MUST NEVER PERSIST", persisted_text)
                observed = [event.payload.get("observation_event_id") for event in events
                            if event.event_type == "supervisor.observation_changed"]
                self.assertEqual(2, len(observed))
                self.assertEqual(2, len(set(observed)))
                self.assertIn(first_pending, [event.payload.get("observation_event_id") for event in events
                                              if event.event_type == "supervisor.pending_abandoned"])
                self.assertEqual(1, sum(event.event_type == "scheduler.goal_dispatched" for event in events))
                self.assertEqual([first_parent_id, second_parent_id], [
                    event.payload.get("run_id") for event in events
                    if event.event_type == "autonomy.lease_acquired"])
                self.assertEqual([second_parent_id], [
                    event.payload.get("run_id") for event in events
                    if event.event_type == "autonomy.lease_released"])
                self.assertEqual([second_supervisor_lease["run_id"]], [
                    event.payload.get("run_id") for event in events
                    if event.event_type == "supervisor.lease_released"])
                self.assertEqual([second_scheduler_lease["run_id"]], [
                    event.payload.get("run_id") for event in events
                    if event.event_type == "scheduler.lease_released"])
            succeeded = True
        except BaseException as exc:
            failure = exc
        finally:
            cleanup_error = self._cleanup(processes)
            if cleanup_error is not None and failure is None:
                failure = cleanup_error

        if failure is not None:
            report_path = self._write_failure_report(root, processes, failure)
            raise AssertionError(f"literal CLI recovery failed; retained diagnostics at {report_path}") from failure
        self.assertTrue(succeeded)
        self.assertEqual(root.parent, (Path(tempfile.gettempdir()) / "autonomous-ai-synthetic-acceptance").resolve())
        shutil.rmtree(root)

    def _start_host(self, acceptance_id: str, phase: str, redirected_db: Path):
        child_env = os.environ.copy()
        for name in tuple(child_env):
            if name.startswith("AUTONOMOUS_AI_") or name == "PYTHONPATH":
                child_env.pop(name, None)
        child_env.update({
            "AUTONOMOUS_AI_DB": str(redirected_db),
            "AUTONOMOUS_AI_MODEL_URL": "http://127.0.0.1:1/v1",
            "AUTONOMOUS_AI_MODEL_NAME": "must-not-be-used",
            "AUTONOMOUS_AI_CLOUD_ENABLED": "true",
            "AUTONOMOUS_AI_CLOUD_MODEL_URL": "http://127.0.0.1:1/v1",
            "AUTONOMOUS_AI_CLOUD_MODEL_NAME": "must-not-be-used",
            "AUTONOMOUS_AI_REFLECTION_ENABLED": "true",
            "AUTONOMOUS_AI_AUTONOMOUS_READONLY_GOALS": "true",
            "AUTONOMOUS_AI_MODEL_AUTORESTART": "true",
            "AUTONOMOUS_AI_MODEL_RESTART_SCRIPT": str(redirected_db.parent / "must-not-run.ps1"),
            "AUTONOMOUS_AI_PERSIST_OBSERVATIONS": "true",
        })
        return subprocess.Popen(
            [sys.executable, "-m", "autonomous_ai", "autonomy-run",
             "--synthetic-acceptance-id", acceptance_id,
             "--synthetic-acceptance-phase", phase],
            cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=child_env,
        )

    def _await_first_ready(self, process, root: Path) -> dict[str, dict]:
        deadline = time.monotonic() + self.START_TIMEOUT
        while time.monotonic() < deadline:
            states = self._database_snapshot(root / "autonomy.sqlite3")
            if states:
                parent_lease = states.get(PersistentAutonomyService.LEASE_KEY)
                parent_run = states.get(PersistentAutonomyService.RUN_KEY)
                supervisor_run = states.get(PersistentSupervisor.RUN_KEY)
                supervisor_checkpoint = states.get(PersistentSupervisor.CHECKPOINT_KEY)
                scheduler_run = states.get(PersistentGoalScheduler.RUN_KEY)
                scheduler_checkpoint = states.get(PersistentGoalScheduler.CHECKPOINT_KEY)
                counters = self._read_counters(root / "markers" / "first")
                if (parent_lease and parent_run and parent_run.get("status") == "running"
                        and set(parent_run.get("workers", {})) == {"supervisor", "scheduler", "model_guardian"}
                        and supervisor_run and supervisor_run.get("status") == "monitoring"
                        and supervisor_checkpoint and supervisor_checkpoint.get("status") == "thinking"
                        and supervisor_checkpoint.get("pending_event_id")
                        and scheduler_run and scheduler_run.get("dispatches") == 1
                        and scheduler_checkpoint and scheduler_checkpoint.get("result", {}).get("tool_calls_used") == 0
                        and states.get("model-health:local", {}).get("status") == "healthy"
                        and counters.get("interpret") == 1 and counters.get("runner") == 1
                        and counters.get("probe", 0) > 0
                        and (root / "markers" / "first" / "first-interpreter-entered").exists()):
                    return states
            self._assert_alive(process, "first literal CLI host")
            time.sleep(0.05)
        self.fail("first literal CLI host did not reach durable pending state")

    def _await_deployment_ready(self, process, root: Path) -> dict[str, dict]:
        deadline = time.monotonic() + self.DEPLOYMENT_READY_TIMEOUT
        while time.monotonic() < deadline:
            states = self._database_snapshot(root / "autonomy.sqlite3")
            if states:
                parent_run = states.get(PersistentAutonomyService.RUN_KEY)
                supervisor_run = states.get(PersistentSupervisor.RUN_KEY)
                supervisor_checkpoint = states.get(PersistentSupervisor.CHECKPOINT_KEY)
                scheduler_run = states.get(PersistentGoalScheduler.RUN_KEY)
                scheduler_checkpoint = states.get(PersistentGoalScheduler.CHECKPOINT_KEY)
                counters = self._read_counters(root / "markers" / "deployment")
                if (parent_run and parent_run.get("status") == "running"
                        and set(parent_run.get("workers", {})) == {"supervisor", "scheduler", "model_guardian"}
                        and all(value == "running" for value in parent_run["workers"].values())
                        and supervisor_run and supervisor_run.get("status") == "monitoring"
                        and supervisor_checkpoint and supervisor_checkpoint.get("status") == "processed"
                        and supervisor_checkpoint.get("pending_event_id") is None
                        and scheduler_run and scheduler_run.get("status") == "idle"
                        and scheduler_run.get("dispatches") == 1
                        and scheduler_checkpoint
                        and scheduler_checkpoint.get("result", {}).get("tool_calls_used") == 0
                        and states.get("goal:literal-cli-recovery-zero-tool-sentinel", {}).get("status") == "completed"
                        and states.get("model-health:local", {}).get("status") == "healthy"
                        and counters.get("interpret") == 1 and counters.get("runner") == 1
                        and counters.get("probe", 0) > 0
                        and (root / "markers" / "deployment" / "deployment-interpreter-entered").exists()):
                    return states
            self._assert_alive(process, "literal deployment host")
            time.sleep(0.05)
        self.fail("deployment host did not reach running/healthy/one-dispatch durable readiness")

    def _await_second_ready(self, process, root: Path, first_parent_id: str,
                            first_supervisor_id: str, first_scheduler_id: str) -> dict[str, dict]:
        deadline = time.monotonic() + self.SECOND_READY_TIMEOUT
        while time.monotonic() < deadline:
            states = self._database_snapshot(root / "autonomy.sqlite3")
            if states:
                parent_lease = states.get(PersistentAutonomyService.LEASE_KEY)
                supervisor_lease = states.get(PersistentSupervisor.LEASE_KEY)
                supervisor_run = states.get(PersistentSupervisor.RUN_KEY)
                checkpoint = states.get(PersistentSupervisor.CHECKPOINT_KEY)
                scheduler_lease = states.get(PersistentGoalScheduler.LEASE_KEY)
                scheduler_run = states.get(PersistentGoalScheduler.RUN_KEY)
                counters = self._read_counters(root / "markers" / "second")
                if (parent_lease and parent_lease.get("run_id") != first_parent_id
                        and supervisor_lease and supervisor_lease.get("run_id") != first_supervisor_id
                        and supervisor_lease.get("parent_run_id") == parent_lease.get("run_id")
                        and supervisor_run and supervisor_run.get("status") == "monitoring"
                        and checkpoint and checkpoint.get("status") == "processed"
                        and checkpoint.get("pending_event_id") is None
                        and scheduler_lease and scheduler_lease.get("run_id") != first_scheduler_id
                        and scheduler_lease.get("parent_run_id") == parent_lease.get("run_id")
                        and scheduler_run and scheduler_run.get("dispatches") == 0
                        and states.get("model-health:local", {}).get("status") == "healthy"
                        and counters.get("interpret") == 1 and counters.get("runner", 0) == 0
                        and counters.get("probe", 0) > 0
                        and (root / "markers" / "second" / "second-interpreter-entered").exists()):
                    return states
            self._assert_alive(process, "second literal CLI host")
            time.sleep(0.05)
        self.fail("second literal CLI host did not finish takeover/recovery before timeout")

    def _await_clean_stop(self, process, database: Path) -> None:
        deadline = time.monotonic() + self.STOP_TIMEOUT
        while time.monotonic() < deadline:
            states = self._database_snapshot(database)
            parent = states.get(PersistentAutonomyService.RUN_KEY) if states else None
            supervisor = states.get(PersistentSupervisor.RUN_KEY) if states else None
            scheduler = states.get(PersistentGoalScheduler.RUN_KEY) if states else None
            supervisor_lease = states.get(PersistentSupervisor.LEASE_KEY) if states else None
            scheduler_lease = states.get(PersistentGoalScheduler.LEASE_KEY) if states else None
            if (parent and parent.get("status") == "stopped"
                    and supervisor and supervisor.get("status") == "stopped"
                    and scheduler and scheduler.get("status") == "stopped"
                    and supervisor_lease and supervisor_lease.get("owner") is None
                    and scheduler_lease and scheduler_lease.get("owner_id") is None):
                return
            self._assert_alive(process, "second host during durable stop")
            time.sleep(0.05)
        self.fail("durable stop did not stop all services and release child leases")

    def _assert_final_state(self, states: dict[str, dict], parent_id: str) -> None:
        parent_lease = states[PersistentAutonomyService.LEASE_KEY]
        parent_run = states[PersistentAutonomyService.RUN_KEY]
        supervisor_lease = states[PersistentSupervisor.LEASE_KEY]
        scheduler_lease = states[PersistentGoalScheduler.LEASE_KEY]
        self.assertIsNone(parent_lease["owner"])
        self.assertEqual(parent_id, parent_lease["run_id"])
        self.assertEqual("stopped", parent_run["status"])
        self.assertTrue(all(worker.get("outcome") == "returned"
                            for worker in parent_run["workers"].values()))
        self.assertEqual("stopped", states[PersistentSupervisor.RUN_KEY]["status"])
        self.assertEqual("stopped", states[PersistentGoalScheduler.RUN_KEY]["status"])
        self.assertIsNone(supervisor_lease["owner"])
        self.assertIsNone(scheduler_lease["owner_id"])
        self.assertEqual(parent_id, supervisor_lease["parent_run_id"])
        self.assertEqual(parent_id, scheduler_lease["parent_run_id"])
        self.assertEqual(0, states[PersistentGoalScheduler.RUN_KEY]["dispatches"])
        self.assertEqual("processed", states[PersistentSupervisor.CHECKPOINT_KEY]["status"])
        self.assertEqual("literal_cli_recovery_test",
                         states[PersistentAutonomyService.CONTROL_KEY]["source"])

    def _database_snapshot(self, database: Path) -> dict[str, dict]:
        if (not database.exists()
                or not (database.parent / "database-initialized").exists()):
            return {}
        try:
            with SQLiteStore(database) as store:
                return self._snapshot(store)
        except sqlite3.OperationalError as exc:
            transient = str(exc).lower()
            if ("locked" in transient or "busy" in transient
                    or "table events already exists" in transient):
                return {}
            raise

    @staticmethod
    def _snapshot(store: SQLiteStore) -> dict[str, dict]:
        return {key: value for key, value, _version in store.list_states()}

    @staticmethod
    def _read_counters(markers: Path) -> dict[str, int]:
        path = markers / "counters.json"
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

    def _assert_forbidden_zero(self, counters: dict[str, int]) -> None:
        for name in ("launcher", "cloud", "model", "network", "tool", "desktop"):
            self.assertEqual(0, counters.get(name), f"forbidden side effect: {name}")

    def _assert_alive(self, process, label: str) -> None:
        if process.poll() is not None:
            output, error = process.communicate(timeout=1)
            self.fail(f"{label} exited {process.returncode}: stdout={output[-4000:]!r}; stderr={error[-4000:]!r}")

    def _finish_terminated(self, process) -> None:
        try:
            process.communicate(timeout=self.FORCED_EXIT_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=self.CLEANUP_TIMEOUT)
            self.fail(f"first host did not terminate; {self._diagnostics(process)}")

    def _finish_normally(self, process) -> None:
        try:
            process.communicate(timeout=self.STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.communicate(timeout=self.CLEANUP_TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=self.CLEANUP_TIMEOUT)
            self.fail(f"second host did not exit after durable stop; {self._diagnostics(process)}")

    @staticmethod
    def _diagnostics(process) -> str:
        if process.poll() is None:
            return "process still running"
        try:
            stdout, stderr = process.communicate(timeout=1)
        except subprocess.TimeoutExpired:
            return "bounded process output wait timed out"
        return f"exit={process.returncode}; stdout={stdout[-4000:]!r}; stderr={stderr[-4000:]!r}"

    def _cleanup(self, processes: list[subprocess.Popen[str]]) -> BaseException | None:
        try:
            for process in processes:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.communicate(timeout=self.CLEANUP_TIMEOUT)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.communicate(timeout=self.CLEANUP_TIMEOUT)
                if process.stdout:
                    process.stdout.close()
                if process.stderr:
                    process.stderr.close()
            return None
        except BaseException as exc:
            return exc

    def _write_failure_report(self, root: Path, processes, failure: BaseException) -> Path:
        database = root / "autonomy.sqlite3"
        states = self._database_snapshot(database) if database.exists() else {}
        summary = {
            key: {field: value.get(field) for field in (
                "status", "run_id", "owner", "owner_id", "parent_run_id", "expires_at",
                "dispatches", "pending_event_id", "raw_observation_persisted") if field in value}
            for key, value in states.items()
        }
        report = {
            "error_type": type(failure).__name__, "error": str(failure),
            "database": str(database), "state_summary": summary,
            "counters": {
                phase: self._read_counters(root / "markers" / phase)
                for phase in ("first", "second", "deployment")
            },
            "processes": [self._diagnostics(process) for process in processes],
        }
        path = root / "failure-report.json"
        path.write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
        return path


def patch_env(values: dict[str, str]):
    """Context manager that supplies a minimal configuration for the no-selector check."""
    return _PatchEnvironment(values)


class _PatchEnvironment:
    def __init__(self, values: dict[str, str]):
        self.values = values
        self.saved: dict[str, str | None] = {}

    def __enter__(self):
        names = {name for name in os.environ if name.startswith("AUTONOMOUS_AI_")} | set(self.values)
        self.saved = {name: os.environ.get(name) for name in names}
        for name in names:
            os.environ.pop(name, None)
        os.environ.update(self.values)
        return self

    def __exit__(self, *_args):
        for name in set(self.saved):
            os.environ.pop(name, None)
        os.environ.update({name: value for name, value in self.saved.items() if value is not None})


if __name__ == "__main__":
    unittest.main()
