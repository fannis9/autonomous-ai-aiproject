from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from autonomous_ai.autonomy import PersistentAutonomyService, request_autonomy_control
from autonomous_ai.scheduler import PersistentGoalScheduler
from autonomous_ai.store import SQLiteStore
from autonomous_ai.supervisor import PersistentSupervisor


class AutonomyCliProcessRecoveryTests(unittest.TestCase):
    FIRST_READY_TIMEOUT = 15.0
    FORCED_EXIT_TIMEOUT = 8.0
    PARENT_EXPIRY_TIMEOUT = 75.0
    SECOND_READY_TIMEOUT = 25.0
    STOP_TIMEOUT = 15.0
    CLEANUP_TIMEOUT = 8.0
    PARENT_LEASE_SECONDS = 60.0
    SUPERVISOR_LEASE_SECONDS = 120.0
    SCHEDULER_LEASE_SECONDS = 600.0

    def test_cli_branch_recovers_after_host_termination_and_durable_stop(self):
        temp_root = Path(tempfile.mkdtemp(prefix="autonomy-cli-recovery-"))
        resolved_root = temp_root.resolve()
        database = temp_root / "autonomy.sqlite3"
        first_markers = temp_root / "first-markers"
        second_markers = temp_root / "second-markers"
        processes: list[subprocess.Popen[str]] = []
        succeeded = False
        try:
            with SQLiteStore(database):
                pass
            first = self._start_host("first", database, first_markers)
            processes.append(first)
            first_state = self._await_first_ready(first, database, first_markers)
            first_parent_lease = first_state[PersistentAutonomyService.LEASE_KEY]
            first_parent_run = first_state[PersistentAutonomyService.RUN_KEY]
            first_supervisor_lease = first_state[PersistentSupervisor.LEASE_KEY]
            first_scheduler_lease = first_state[PersistentGoalScheduler.LEASE_KEY]
            parent_expiry = float(first_parent_lease["expires_at"])
            first_owner, first_run_id = first_parent_lease["owner"], first_parent_lease["run_id"]
            first_supervisor_run = first_state[PersistentSupervisor.RUN_KEY]["run_id"]
            first_scheduler_run = first_state[PersistentGoalScheduler.RUN_KEY]["run_id"]

            self.assertEqual("running", first_parent_run["status"])
            self.assertEqual(first_run_id, first_parent_run["run_id"])
            self.assertEqual({"supervisor", "scheduler", "model_guardian"},
                             set(first_parent_run["workers"]))
            self.assertTrue(all(value == "running" for value in first_parent_run["workers"].values()))
            self.assertEqual(first_run_id, first_supervisor_lease["parent_run_id"])
            self.assertEqual(first_run_id, first_scheduler_lease["parent_run_id"])
            self.assertGreater(float(first_supervisor_lease["expires_at"]), parent_expiry)
            self.assertGreater(float(first_scheduler_lease["expires_at"]), parent_expiry)
            first_checkpoint = first_state[PersistentSupervisor.CHECKPOINT_KEY]
            first_pending_id = first_checkpoint["pending_event_id"]
            self.assertEqual("thinking", first_checkpoint["status"])
            self.assertTrue(first_pending_id)
            self.assertEqual(1, first_state[PersistentGoalScheduler.RUN_KEY]["dispatches"])
            self.assertEqual(0, first_state[PersistentGoalScheduler.CHECKPOINT_KEY]["result"]["tool_calls_used"])
            self.assertEqual("healthy", first_state["model-health:local"]["status"])
            first_counts = self._read_counters(first_markers)
            self.assertGreater(first_counts["observe"], 0)
            self.assertEqual(1, first_counts["interpret"])
            self.assertEqual(1, first_counts["runner"])
            self.assertGreater(first_counts["probe"], 0)
            self._assert_forbidden_counters_zero(first_counts)

            first.terminate()
            self._finish_terminated(first, self.FORCED_EXIT_TIMEOUT, "first CLI host")
            self.assertIsNotNone(first.returncode)
            self.assertNotEqual(0, first.returncode,
                                "first CLI host exited normally instead of forced termination")

            expiry_deadline = time.monotonic() + self.PARENT_EXPIRY_TIMEOUT
            while datetime.now(timezone.utc).timestamp() <= parent_expiry:
                self.assertLess(time.monotonic(), expiry_deadline,
                                "actual 60-second parent lease did not expire before timeout")
                time.sleep(0.1)
            now_timestamp = datetime.now(timezone.utc).timestamp()
            self.assertGreater(float(first_supervisor_lease["expires_at"]), now_timestamp,
                               "supervisor child lease expired before recovery began")
            self.assertGreater(float(first_scheduler_lease["expires_at"]), now_timestamp,
                               "scheduler child lease expired before recovery began")

            second = self._start_host("second", database, second_markers)
            processes.append(second)
            second_state = self._await_second_ready(second, database, second_markers,
                                                    first_run_id, first_supervisor_run,
                                                    first_scheduler_run)
            second_parent_lease = second_state[PersistentAutonomyService.LEASE_KEY]
            second_parent_run = second_state[PersistentAutonomyService.RUN_KEY]
            second_supervisor_lease = second_state[PersistentSupervisor.LEASE_KEY]
            second_scheduler_lease = second_state[PersistentGoalScheduler.LEASE_KEY]
            second_run_id = second_parent_lease["run_id"]
            self.assertNotEqual(first_run_id, second_run_id)
            self.assertNotEqual(first_owner, second_parent_lease["owner"])
            self.assertEqual("running", second_parent_run["status"])
            self.assertEqual(second_run_id, second_supervisor_lease["parent_run_id"])
            self.assertEqual(second_run_id, second_scheduler_lease["parent_run_id"])
            self.assertNotEqual(first_supervisor_run, second_supervisor_lease["run_id"])
            self.assertNotEqual(first_scheduler_run, second_scheduler_lease["run_id"])
            self.assertEqual("processed", second_state[PersistentSupervisor.CHECKPOINT_KEY]["status"])
            self.assertIsNone(second_state[PersistentSupervisor.CHECKPOINT_KEY]["pending_event_id"])
            self.assertEqual(0, second_state[PersistentGoalScheduler.RUN_KEY]["dispatches"])
            self.assertEqual(0, second_state[PersistentGoalScheduler.CHECKPOINT_KEY]["result"]["tool_calls_used"])
            self.assertEqual("completed", second_state["goal:cli-recovery-zero-tool-sentinel"]["status"])
            self.assertEqual("healthy", second_state["model-health:local"]["status"])
            checked_at = datetime.fromisoformat(second_state["model-health:local"]["checked_at"])
            self.assertLess(time.time() - checked_at.timestamp(), 120,
                            "persisted healthy probe state is not recent")
            second_counts = self._read_counters(second_markers)
            self.assertGreater(second_counts["observe"], 0)
            self.assertEqual(1, second_counts["interpret"])
            self.assertEqual(0, second_counts["runner"], "second host dispatched the sentinel twice")
            self.assertGreater(second_counts["probe"], 0)
            self._assert_forbidden_counters_zero(second_counts)

            with SQLiteStore(database) as controller:
                request_autonomy_control(controller, "stop", source="cli_process_recovery_test")
            self._await_clean_stop(second, database)
            self._finish_normally(second, self.STOP_TIMEOUT, "second CLI host")
            self.assertEqual(0, second.returncode, self._process_diagnostics(second))
            second_report = json.loads((second_markers / "host-report.json").read_text(encoding="utf-8"))
            self.assertEqual(0, second_report["main_exit_code"])
            self.assertEqual(0, second_report["counters"]["runner"])
            self._assert_forbidden_counters_zero(second_report["counters"])

            with SQLiteStore(database) as store:
                final = self._snapshot(store)
                self._assert_final_state(final, second_run_id)
                serialized = json.dumps({
                    "states": store.list_states(),
                    "events": [event.payload for event in store.list_events(after_sequence=0, limit=1000)],
                }, sort_keys=True)
                self.assertNotIn("RAW SYNTHETIC PRIVATE TEXT MUST NOT PERSIST", serialized)
                events = store.list_events(after_sequence=0, limit=1000)
                sequences = [sequence for sequence, _event in
                             store.list_events_with_sequence(after_sequence=0, limit=1000)]
                self.assertEqual(sorted(sequences), sequences)
                observation_events = [event.payload.get("observation_event_id") for event in events
                                      if event.event_type == "supervisor.observation_changed"]
                self.assertEqual(2, len(observation_events))
                self.assertEqual(2, len(set(observation_events)))
                abandoned = [event.payload.get("observation_event_id") for event in events
                             if event.event_type == "supervisor.pending_abandoned"]
                self.assertIn(first_pending_id, abandoned)
                self.assertEqual(1, sum(event.event_type == "scheduler.goal_dispatched" for event in events))
                acquired = [event.payload.get("run_id") for event in events
                            if event.event_type == "autonomy.lease_acquired"]
                released = [event.payload.get("run_id") for event in events
                            if event.event_type == "autonomy.lease_released"]
                self.assertEqual([first_run_id, second_run_id], acquired)
                self.assertEqual([second_run_id], released)
                self.assertEqual([second_supervisor_lease["run_id"]],
                                 [event.payload.get("run_id") for event in events
                                  if event.event_type == "supervisor.lease_released"])
                self.assertEqual([second_scheduler_lease["run_id"]],
                                 [event.payload.get("run_id") for event in events
                                  if event.event_type == "scheduler.lease_released"])
                self.assertTrue((second_markers / "second-interpreter-entered").exists())
                self._assert_forbidden_counters_zero(self._read_counters(second_markers))
            succeeded = True
        except BaseException as exc:
            diagnostic = self._write_failure_report(temp_root, database, processes, exc)
            raise AssertionError(
                f"CLI recovery acceptance failed; retained diagnostics at {temp_root}. {diagnostic}"
            ) from exc
        finally:
            self._cleanup_processes(processes)
            if succeeded:
                self.assertTrue(resolved_root.is_relative_to(Path(tempfile.gettempdir()).resolve()))
                shutil.rmtree(resolved_root)

    def _start_host(self, mode: str, database: Path, markers: Path) -> subprocess.Popen[str]:
        child_env = os.environ.copy()
        for name in tuple(child_env):
            if name.startswith("AUTONOMOUS_AI_") or name == "PYTHONPATH":
                child_env.pop(name, None)
        child_env.update({
            "AUTONOMOUS_AI_DB": str(database),
            "AUTONOMOUS_AI_CLOUD_ENABLED": "false",
            "AUTONOMOUS_AI_REFLECTION_ENABLED": "false",
            "AUTONOMOUS_AI_AUTONOMOUS_READONLY_GOALS": "false",
            "AUTONOMOUS_AI_MODEL_AUTORESTART": "false",
            "AUTONOMOUS_AI_PERSIST_OBSERVATIONS": "false",
            "AUTONOMOUS_AI_MODEL_HEALTH_INTERVAL": "0.1",
        })
        return subprocess.Popen(
            [sys.executable, "-m", "tests.fixtures.autonomy_cli_recovery_host",
             mode, str(database), str(markers)],
            cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=child_env,
        )

    def _await_first_ready(self, process: subprocess.Popen[str], database: Path,
                           markers: Path) -> dict[str, dict]:
        deadline = time.monotonic() + self.FIRST_READY_TIMEOUT
        while time.monotonic() < deadline:
            snapshot = self._database_snapshot(database)
            if snapshot:
                parent_lease = snapshot.get(PersistentAutonomyService.LEASE_KEY)
                parent_run = snapshot.get(PersistentAutonomyService.RUN_KEY)
                supervisor_lease = snapshot.get(PersistentSupervisor.LEASE_KEY)
                supervisor_run = snapshot.get(PersistentSupervisor.RUN_KEY)
                supervisor_checkpoint = snapshot.get(PersistentSupervisor.CHECKPOINT_KEY)
                scheduler_lease = snapshot.get(PersistentGoalScheduler.LEASE_KEY)
                scheduler_run = snapshot.get(PersistentGoalScheduler.RUN_KEY)
                scheduler_checkpoint = snapshot.get(PersistentGoalScheduler.CHECKPOINT_KEY)
                health = snapshot.get("model-health:local")
                counters = self._read_counters(markers)
                if (parent_lease and parent_run and parent_run.get("status") == "running"
                        and supervisor_lease and supervisor_run and supervisor_checkpoint
                        and supervisor_checkpoint.get("status") == "thinking"
                        and supervisor_checkpoint.get("pending_event_id")
                        and supervisor_run.get("status") == "monitoring"
                        and scheduler_lease and scheduler_run and scheduler_checkpoint
                        and scheduler_run.get("dispatches") == 1
                        and scheduler_checkpoint.get("result", {}).get("tool_calls_used") == 0
                        and health and health.get("status") == "healthy"
                        and counters.get("interpret") == 1 and counters.get("runner") == 1
                        and counters.get("probe", 0) > 0
                        and (markers / "first-interpreter-entered").exists()):
                    return snapshot
            self._assert_process_alive(process, "first CLI host")
            time.sleep(0.05)
        self.fail(f"first host durable readiness timed out; {self._process_diagnostics(process)}")

    def _await_second_ready(self, process: subprocess.Popen[str], database: Path,
                            markers: Path, first_run_id: str, first_supervisor_run: str,
                            first_scheduler_run: str) -> dict[str, dict]:
        deadline = time.monotonic() + self.SECOND_READY_TIMEOUT
        while time.monotonic() < deadline:
            snapshot = self._database_snapshot(database)
            if snapshot:
                parent_lease = snapshot.get(PersistentAutonomyService.LEASE_KEY)
                parent_run = snapshot.get(PersistentAutonomyService.RUN_KEY)
                supervisor_lease = snapshot.get(PersistentSupervisor.LEASE_KEY)
                supervisor_run = snapshot.get(PersistentSupervisor.RUN_KEY)
                supervisor_checkpoint = snapshot.get(PersistentSupervisor.CHECKPOINT_KEY)
                scheduler_lease = snapshot.get(PersistentGoalScheduler.LEASE_KEY)
                scheduler_run = snapshot.get(PersistentGoalScheduler.RUN_KEY)
                health = snapshot.get("model-health:local")
                counters = self._read_counters(markers)
                if (parent_lease and parent_run and parent_lease.get("run_id") != first_run_id
                        and parent_run.get("status") == "running"
                        and supervisor_lease and supervisor_lease.get("parent_run_id") == parent_lease.get("run_id")
                        and supervisor_lease.get("run_id") != first_supervisor_run
                        and supervisor_run and supervisor_run.get("status") in {"monitoring", "stopped"}
                        and supervisor_checkpoint and supervisor_checkpoint.get("status") == "processed"
                        and supervisor_checkpoint.get("pending_event_id") is None
                        and scheduler_lease and scheduler_lease.get("parent_run_id") == parent_lease.get("run_id")
                        and scheduler_lease.get("run_id") != first_scheduler_run
                        and scheduler_run and scheduler_run.get("dispatches") == 0
                        and health and health.get("status") == "healthy"
                        and counters.get("interpret") == 1 and counters.get("runner", 0) == 0
                        and counters.get("probe", 0) > 0
                        and (markers / "second-interpreter-entered").exists()):
                    return snapshot
            self._assert_process_alive(process, "second CLI host")
            time.sleep(0.05)
        self.fail(f"second host recovery readiness timed out; {self._process_diagnostics(process)}")

    def _await_clean_stop(self, process: subprocess.Popen[str], database: Path) -> None:
        deadline = time.monotonic() + self.STOP_TIMEOUT
        while time.monotonic() < deadline:
            snapshot = self._database_snapshot(database)
            parent_run = snapshot.get(PersistentAutonomyService.RUN_KEY) if snapshot else None
            supervisor_run = snapshot.get(PersistentSupervisor.RUN_KEY) if snapshot else None
            scheduler_run = snapshot.get(PersistentGoalScheduler.RUN_KEY) if snapshot else None
            supervisor_lease = snapshot.get(PersistentSupervisor.LEASE_KEY) if snapshot else None
            scheduler_lease = snapshot.get(PersistentGoalScheduler.LEASE_KEY) if snapshot else None
            if (parent_run and parent_run.get("status") == "stopped"
                    and supervisor_run and supervisor_run.get("status") == "stopped"
                    and scheduler_run and scheduler_run.get("status") == "stopped"
                    and supervisor_lease and supervisor_lease.get("owner") is None
                    and scheduler_lease and scheduler_lease.get("owner_id") is None):
                return
            self._assert_process_alive(process, "second CLI host during stop")
            time.sleep(0.05)
        self.fail("durable stop did not produce stopped child states and released leases")

    def _assert_final_state(self, states: dict[str, dict], second_run_id: str) -> None:
        parent_lease = states[PersistentAutonomyService.LEASE_KEY]
        parent_run = states[PersistentAutonomyService.RUN_KEY]
        supervisor_lease = states[PersistentSupervisor.LEASE_KEY]
        supervisor_run = states[PersistentSupervisor.RUN_KEY]
        scheduler_lease = states[PersistentGoalScheduler.LEASE_KEY]
        scheduler_run = states[PersistentGoalScheduler.RUN_KEY]
        self.assertIsNone(parent_lease["owner"])
        self.assertEqual(second_run_id, parent_lease["run_id"])
        self.assertEqual("stopped", parent_run["status"])
        self.assertEqual(second_run_id, parent_run["run_id"])
        self.assertEqual({"supervisor", "scheduler", "model_guardian"},
                         set(parent_run["workers"]))
        self.assertTrue(all(value.get("outcome") == "returned"
                            for value in parent_run["workers"].values()))
        self.assertEqual("stopped", supervisor_run["status"])
        self.assertEqual("stopped", scheduler_run["status"])
        self.assertIsNone(supervisor_lease["owner"])
        self.assertIsNone(scheduler_lease["owner_id"])
        self.assertEqual(second_run_id, supervisor_lease["parent_run_id"])
        self.assertEqual(second_run_id, scheduler_lease["parent_run_id"])
        self.assertEqual("processed", states[PersistentSupervisor.CHECKPOINT_KEY]["status"])
        self.assertIsNone(states[PersistentSupervisor.CHECKPOINT_KEY]["pending_event_id"])
        self.assertEqual("cli_process_recovery_test",
                         states[PersistentAutonomyService.CONTROL_KEY]["source"])
        self.assertEqual(0, scheduler_run["dispatches"])
        self.assertEqual("healthy", states["model-health:local"]["status"])
        checked_at = datetime.fromisoformat(states["model-health:local"]["checked_at"])
        self.assertLess(time.time() - checked_at.timestamp(), 120)

    @staticmethod
    def _snapshot(store: SQLiteStore) -> dict[str, dict]:
        return {key: value for key, value, _version in store.list_states()}

    def _database_snapshot(self, database: Path) -> dict[str, dict]:
        if not database.exists():
            return {}
        try:
            with SQLiteStore(database) as store:
                return self._snapshot(store)
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                return {}
            raise

    @staticmethod
    def _read_counters(markers: Path) -> dict[str, int]:
        path = markers / "counters.json"
        if not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}

    @staticmethod
    def _assert_forbidden_counters_zero(counters: dict[str, int]) -> None:
        for name in ("launcher", "cloud", "model", "network", "tool", "desktop"):
            if counters.get(name) != 0:
                raise AssertionError(f"forbidden side-effect counter {name}={counters.get(name)}")

    def _assert_process_alive(self, process: subprocess.Popen[str], name: str) -> None:
        if process.poll() is not None:
            output, error = process.communicate(timeout=1)
            self.fail(f"{name} exited unexpectedly with {process.returncode}; stdout={output!r}; stderr={error!r}")

    def _finish_terminated(self, process: subprocess.Popen[str], timeout: float, name: str) -> None:
        try:
            process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=self.CLEANUP_TIMEOUT)
            self.fail(f"{name} did not exit after terminate; {self._process_diagnostics(process)}")

    def _finish_normally(self, process: subprocess.Popen[str], timeout: float, name: str) -> None:
        try:
            process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.communicate(timeout=self.CLEANUP_TIMEOUT)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=self.CLEANUP_TIMEOUT)
            self.fail(f"{name} did not exit after durable stop; {self._process_diagnostics(process)}")

    @staticmethod
    def _process_diagnostics(process: subprocess.Popen[str]) -> str:
        if process.poll() is None:
            return "process still running"
        try:
            stdout, stderr = process.communicate(timeout=1)
        except subprocess.TimeoutExpired:
            return "process output unavailable after bounded wait"
        return f"exit={process.returncode}; stdout={stdout[-4000:]!r}; stderr={stderr[-4000:]!r}"

    def _write_failure_report(self, root: Path, database: Path,
                              processes: list[subprocess.Popen[str]], exc: BaseException) -> str:
        report = {
            "error_type": type(exc).__name__, "error": str(exc),
            "database": str(database),
            "states": self._database_snapshot(database) if database.exists() else {},
            "markers": {},
            "processes": [self._process_diagnostics(process) for process in processes],
        }
        for mode in ("first", "second"):
            marker = root / f"{mode}-markers"
            report["markers"][mode] = self._read_counters(marker)
        path = root / "failure-report.json"
        path.write_text(json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8")
        return str(path)

    def _cleanup_processes(self, processes: list[subprocess.Popen[str]]) -> None:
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


if __name__ == "__main__":
    unittest.main()
