"""Cross-process lifecycle recovery using real services and fake collaborators."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from autonomous_ai.goals import GoalManager, GoalStatus
from autonomous_ai.store import SQLiteStore


class AutonomyChildServiceRecoveryTests(unittest.TestCase):
    READY_TIMEOUT = 12.0
    EXPIRY_TIMEOUT = 10.0
    PROCESS_TIMEOUT = 12.0
    PARENT_LEASE_SECONDS = 0.8
    PARENT_HEARTBEAT_SECONDS = 0.1
    SUPERVISOR_LEASE_SECONDS = 3.5
    SCHEDULER_LEASE_SECONDS = 4.0

    CHILD_CODE = r'''
import json, os, sys, threading
from pathlib import Path
from autonomous_ai.autonomy import PersistentAutonomyService
from autonomous_ai.store import SQLiteStore

database, mode, root_text = sys.argv[1:]
root = Path(root_text)
launcher_calls = []
started_workers = set()
started_lock = threading.Lock()

def mark(name):
    (root / (mode + "-" + name + "-worker-started")).write_text("started", encoding="utf-8")
    with started_lock:
        started_workers.add(name)
        if started_workers == {"supervisor", "scheduler", "health"}:
            (root / (mode + "-ready")).write_text("all-workers-constructed", encoding="utf-8")

parent_store = SQLiteStore(database)

def supervisor_worker(stop_event):
    from autonomous_ai.supervisor import (EventAnalysis, ObservationSnapshot,
        PersistentSupervisor)

    class Source:
        def observe(self):
            return ObservationSnapshot("synthetic:" + mode, mode + "-window",
                                       "fixed harmless synthetic observation " + mode)

    class Interpreter:
        timeout_seconds = 0.01
        def interpret(self, snapshot, *, memories=()):
            (root / (mode + "-interpreter-entered")).write_text("entered", encoding="utf-8")
            if mode == "first":
                threading.Event().wait()
            return EventAnalysis("none", "simple", "unknown", 0.5,
                "Synthetic observation classified without external inference.", None,
                "fake-interpreter", "test", None), None

    store = SQLiteStore(database)
    try:
        supervisor = PersistentSupervisor(store, Source(), Interpreter(),
            poll_interval=0.1, stable_samples=1, heartbeat_seconds=0.05,
            lease_seconds=3.5, parent_run_id=service.run_id)
        mark("supervisor")
        return supervisor.run(stop_event=stop_event)
    finally:
        store.close()

def scheduler_worker(stop_event):
    from autonomous_ai.goals import GoalManager, GoalStatus
    from autonomous_ai.runtime import RuntimeResult
    from autonomous_ai.scheduler import PersistentGoalScheduler

    store = SQLiteStore(database)
    try:
        goals = GoalManager(store)
        def fake_runner(goal_id, *, cancel_check):
            if cancel_check():
                current = goals.get(goal_id)
                return RuntimeResult(goal_id, current.status.value, current.cycles_used,
                                     current.tool_calls_used, termination_reason="external_stop")
            current = goals.get(goal_id)
            if current.status == GoalStatus.PENDING:
                current = goals.transition(goal_id, GoalStatus.PAUSED,
                                           command_id="m13d-fake-runner-pauses-goal")
            return RuntimeResult(goal_id, current.status.value, current.cycles_used,
                                 current.tool_calls_used, termination_reason="fake_no_io_runner")
        scheduler = PersistentGoalScheduler(store, goals, fake_runner,
            poll_interval=0.02, lease_seconds=4.0,
            parent_run_id=service.run_id)
        mark("scheduler")
        return scheduler.run(wait=True, stop_event=stop_event)
    finally:
        store.close()

def health_worker(stop_event):
    from autonomous_ai.model_health import LocalModelGuardian

    store = SQLiteStore(database)
    try:
        def fake_probe():
            store.append_event("test.fake_health_probe", {
                "process_id": os.getpid(), "phase": mode, "healthy": True})
            return True, None
        def fake_launcher():
            launcher_calls.append(mode)
            store.append_event("test.fake_launcher_called", {"phase": mode})
            return True
        guardian = LocalModelGuardian(store, fake_probe,
            interval_seconds=0.05, failure_threshold=1, launcher=fake_launcher,
            restart_enabled=False, restart_cooldown_seconds=0,
            restart_daily_limit=0, heartbeat_seconds=0.05)
        mark("health")
        return guardian.run(stop_event)
    finally:
        store.close()

service = PersistentAutonomyService(parent_store, supervisor_worker,
    scheduler_worker, model_guardian_worker=health_worker,
    heartbeat_seconds=0.1, lease_seconds=0.8, poll_interval=0.01)

stop = threading.Event()
timer = None
try:
    if mode == "second":
        timer = threading.Timer(0.4, stop.set)
        timer.start()
    result = service.run(stop_event=stop if mode == "second" else None)
    states = {}
    for key in ("autonomy:lease", "autonomy:run", "supervisor:lease",
                "supervisor:run", "supervisor:checkpoint", "scheduler:lease",
                "scheduler:run", "scheduler:checkpoint", "model-health:local"):
        found = parent_store.get_state(key)
        states[key] = found[0] if found else None
    events = parent_store.list_events(limit=5000)
    selected = [{"event_id": e.event_id, "event_type": e.event_type,
                 "payload": e.payload} for e in events
        if e.event_type.startswith(("autonomy.", "supervisor.", "scheduler.",
                                    "model.health_", "test.fake_"))]
    print(json.dumps({"phase": mode, "pid": os.getpid(), "result": result,
        "autonomy_run_id": service.run_id, "states": states, "events": selected,
        "launcher_calls": launcher_calls}))
finally:
    if timer is not None:
        timer.cancel()
    parent_store.close()
'''

    def _wait_for(self, predicate, process, timeout, message):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if process.poll() is not None:
                error = process.stderr.read().decode("utf-8", errors="replace")
                self.fail(f"{message}; child exit={process.returncode}; stderr={error[-3000:]}")
            value = predicate()
            if value:
                return value
            time.sleep(0.02)
        self.fail(f"{message}; timed out after {timeout:.1f}s")

    def test_parent_expiry_allows_real_child_services_to_recover_and_stop(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            database = root / "child-recovery.sqlite3"
            with SQLiteStore(database) as store:
                GoalManager(store).create("m13d-safe-sentinel", "No I/O sentinel",
                    max_cycles=1, max_tool_calls=0)

            first = subprocess.Popen(
                [sys.executable, "-c", self.CHILD_CODE, str(database), "first", str(root)],
                cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            second = None
            try:
                first_ready = root / "first-ready"
                for name in ("supervisor", "scheduler", "health"):
                    self._wait_for(lambda n=name: (root / f"first-{n}-worker-started").exists(),
                                   first, self.READY_TIMEOUT, f"first {name} worker did not start")
                self._wait_for(lambda: first_ready.exists(), first, self.READY_TIMEOUT,
                               "first child did not finish constructing real service classes")

                def first_evidence():
                    with SQLiteStore(database) as store:
                        parent = store.get_state("autonomy:lease")
                        parent_run = store.get_state("autonomy:run")
                        supervisor_lease = store.get_state("supervisor:lease")
                        supervisor_run = store.get_state("supervisor:run")
                        checkpoint = store.get_state("supervisor:checkpoint")
                        scheduler_lease = store.get_state("scheduler:lease")
                        scheduler_run = store.get_state("scheduler:run")
                        scheduler_checkpoint = store.get_state("scheduler:checkpoint")
                        health = store.get_state("model-health:local")
                        probes = [e for e in store.list_events(limit=5000)
                                  if e.event_type == "test.fake_health_probe"
                                  and e.payload.get("phase") == "first"]
                    if not all((parent, parent_run, supervisor_lease, supervisor_run,
                                checkpoint, scheduler_lease, scheduler_run,
                                scheduler_checkpoint, health, probes)):
                        return None
                    p, pr = parent[0], parent_run[0]
                    sl, sr, sc = supervisor_lease[0], supervisor_run[0], checkpoint[0]
                    ql, qr, qc = scheduler_lease[0], scheduler_run[0], scheduler_checkpoint[0]
                    if not (p.get("owner") and p.get("run_id") == pr.get("run_id")
                            and pr.get("status") == "running"
                            and sl.get("owner") and sl.get("parent_run_id") == p["run_id"]
                            and sl.get("run_id") == sr.get("run_id")
                            and sc.get("status") == "thinking" and sc.get("pending_event_id")
                            and ql.get("owner_id") and ql.get("parent_run_id") == p["run_id"]
                            and ql.get("run_id") == qr.get("run_id")
                            and qr.get("status") in {"running", "idle"}
                            and qc.get("goal_id") == "m13d-safe-sentinel"
                            and qc.get("result", {}).get("tool_calls_used") == 0
                            and health[0].get("status") == "healthy"
                            and health[0].get("restart_enabled") is False
                            and health[0].get("restart_count") == 0):
                        return None
                    return {"parent": p, "parent_run": pr,
                            "supervisor_lease": sl, "supervisor_run": sr,
                            "supervisor_checkpoint": sc, "scheduler_lease": ql,
                            "scheduler_run": qr, "scheduler_checkpoint": qc,
                            "health": health[0], "probe_count": len(probes)}

                old = self._wait_for(first_evidence, first, self.READY_TIMEOUT,
                                     "first process durable child-service evidence incomplete")
                self._wait_for(lambda: (root / "first-interpreter-entered").exists(), first,
                               self.READY_TIMEOUT, "supervisor did not enter fake interpreter")
                pending_id = old["supervisor_checkpoint"]["pending_event_id"]
                first_expiry = float(old["parent"]["expires_at"])
                supervisor_expiry = float(old["supervisor_lease"]["expires_at"])
                scheduler_expiry = float(old["scheduler_lease"]["expires_at"])

                first.terminate()
                try:
                    first.wait(timeout=self.PROCESS_TIMEOUT)
                except subprocess.TimeoutExpired:
                    first.kill()
                    first.wait(timeout=self.PROCESS_TIMEOUT)
                    self.fail("first services process did not exit after terminate/kill")
                self.assertNotEqual(0, first.returncode,
                                    "first services process exited normally instead of forced termination")

                expiry_deadline = time.monotonic() + self.EXPIRY_TIMEOUT
                while datetime.now(timezone.utc).timestamp() <= first_expiry:
                    self.assertLess(time.monotonic(), expiry_deadline,
                                    "top-level lease did not reach real expiry before deadline")
                    time.sleep(0.02)
                now = datetime.now(timezone.utc).timestamp()
                self.assertGreater(supervisor_expiry, now,
                                   "supervisor child lease expired before parent takeover")
                self.assertGreater(scheduler_expiry, now,
                                   "scheduler child lease expired before parent takeover")

                second = subprocess.Popen(
                    [sys.executable, "-c", self.CHILD_CODE, str(database), "second", str(root)],
                    cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                output, error = second.communicate(timeout=self.PROCESS_TIMEOUT)
                self.assertEqual(0, second.returncode,
                                 f"second services process failed: {error.decode(errors='replace')[-3000:]}")
                report = json.loads(output.decode("utf-8").strip().splitlines()[-1])
                self.assertEqual([], report["launcher_calls"])
                self.assertEqual("stopped", report["result"]["status"])
                self.assertEqual("external_stop", report["result"]["reason"])
                self.assertTrue(all(report["result"]["workers"][n]["outcome"] == "returned"
                                    for n in ("supervisor", "scheduler", "model_guardian")))

                states, events = report["states"], report["events"]
                parent_run_id = report["autonomy_run_id"]
                self.assertNotEqual(old["parent"]["run_id"], parent_run_id)
                self.assertEqual("stopped", states["autonomy:run"]["status"])
                self.assertIsNone(states["autonomy:lease"]["owner"])
                self.assertEqual(parent_run_id, states["autonomy:lease"]["run_id"])

                parent_lease_events = [e for e in events
                    if e["event_type"] == "autonomy.lease_acquired"]
                parent_release_events = [e for e in events
                    if e["event_type"] == "autonomy.lease_released"]
                self.assertEqual(2, len(parent_lease_events))
                self.assertEqual([old["parent"]["run_id"], parent_run_id],
                                 [e["payload"]["run_id"] for e in parent_lease_events])
                self.assertNotEqual(parent_lease_events[0]["payload"]["owner"],
                                    parent_lease_events[1]["payload"]["owner"])
                self.assertEqual([parent_run_id],
                                 [e["payload"]["run_id"] for e in parent_release_events])

                supervisor_lease_events = [e for e in events
                    if e["event_type"] == "supervisor.lease_acquired"]
                scheduler_lease_events = [e for e in events
                    if e["event_type"] == "scheduler.lease_acquired"]
                self.assertEqual(2, len(supervisor_lease_events))
                self.assertEqual(2, len(scheduler_lease_events))
                second_supervisor_run_id = supervisor_lease_events[1]["payload"]["run_id"]
                self.assertEqual([old["parent"]["run_id"], parent_run_id],
                    [e["payload"]["parent_run_id"] for e in supervisor_lease_events])
                supervisor_release_events = [e for e in events
                    if e["event_type"] == "supervisor.lease_released"]
                self.assertEqual([second_supervisor_run_id],
                    [e["payload"]["run_id"] for e in supervisor_release_events])
                self.assertEqual([old["parent"]["run_id"], parent_run_id],
                    [e["payload"]["parent_run_id"] for e in scheduler_lease_events])
                scheduler_release_events = [e for e in events
                    if e["event_type"] == "scheduler.lease_released"]
                self.assertEqual([scheduler_lease_events[1]["payload"]["run_id"]],
                    [e["payload"]["run_id"] for e in scheduler_release_events])
                self.assertNotEqual(supervisor_lease_events[0]["payload"]["owner"],
                                    supervisor_lease_events[1]["payload"]["owner"])
                self.assertNotEqual(scheduler_lease_events[0]["payload"]["owner_id"],
                                    scheduler_lease_events[1]["payload"]["owner_id"])

                supervisor_lease = states["supervisor:lease"]
                self.assertIsNone(supervisor_lease["owner"])
                self.assertEqual(parent_run_id, supervisor_lease["parent_run_id"])
                self.assertEqual("stopped", states["supervisor:run"]["status"])
                checkpoint = states["supervisor:checkpoint"]
                self.assertEqual("processed", checkpoint["status"])
                self.assertIsNone(checkpoint["pending_event_id"])
                self.assertEqual("synthetic:second", checkpoint["last_source"])
                self.assertEqual("second-window", checkpoint["last_fingerprint"])
                self.assertFalse(checkpoint["raw_observation_persisted"])
                self.assertTrue(any(e["event_type"] == "supervisor.pending_abandoned"
                                    and e["payload"].get("observation_event_id") == pending_id
                                    for e in events))
                self.assertTrue(any(e["event_type"] == "supervisor.observation_pending"
                                    and e["payload"].get("observation_event_id") != pending_id
                                    for e in events))
                self.assertTrue(any(e["event_type"] == "supervisor.event_processed"
                                    and e["payload"].get("run_id") == second_supervisor_run_id
                                    for e in events))

                scheduler_lease = states["scheduler:lease"]
                self.assertIsNone(scheduler_lease["owner_id"])
                self.assertEqual(parent_run_id, scheduler_lease["parent_run_id"])
                self.assertEqual("stopped", states["scheduler:run"]["status"])
                self.assertEqual("m13d-safe-sentinel", states["scheduler:checkpoint"]["goal_id"])
                self.assertEqual("fake_no_io_runner",
                                 states["scheduler:checkpoint"]["result"]["termination_reason"])
                self.assertEqual(0, states["scheduler:checkpoint"]["result"]["tool_calls_used"])
                self.assertEqual(1, len([e for e in events
                    if e["event_type"] == "scheduler.goal_dispatched"]))

                health = states["model-health:local"]
                self.assertEqual("healthy", health["status"])
                self.assertFalse(health["restart_enabled"])
                self.assertEqual(0, health["restart_count"])
                self.assertIsNone(health["error_code"])
                checked_at = datetime.fromisoformat(health["checked_at"])
                self.assertLess(abs((datetime.now(timezone.utc) - checked_at).total_seconds()), 5)
                probe_phases = [e["payload"]["phase"] for e in events
                                if e["event_type"] == "test.fake_health_probe"]
                self.assertIn("first", probe_phases)
                self.assertIn("second", probe_phases)
                self.assertFalse(any(e["event_type"] == "test.fake_launcher_called"
                                     for e in events))

                with SQLiteStore(database) as final_store:
                    final_events = final_store.list_events_with_sequence(limit=5000)
                    sequences = [sequence for sequence, _ in final_events]
                    self.assertEqual(sequences, sorted(set(sequences)))
                    durable_summary = json.dumps({
                        "states": final_store.list_states(),
                        "events": [event.payload for _, event in final_events],
                    }, ensure_ascii=False)
                    self.assertNotIn("fixed harmless synthetic observation first", durable_summary)
                    self.assertNotIn("fixed harmless synthetic observation second", durable_summary)
                    self.assertEqual("processed",
                        final_store.get_state("supervisor:checkpoint")[0]["status"])
                    self.assertIsNone(final_store.get_state("autonomy:lease")[0]["owner"])
            finally:
                for child in (first, second):
                    if child is not None and child.poll() is None:
                        child.kill()
                        try:
                            child.wait(timeout=self.PROCESS_TIMEOUT)
                        except subprocess.TimeoutExpired:
                            self.fail("service process remained alive after final cleanup")
                    if child is not None:
                        for pipe in (child.stdout, child.stderr):
                            if pipe:
                                pipe.close()


if __name__ == "__main__":
    unittest.main()
