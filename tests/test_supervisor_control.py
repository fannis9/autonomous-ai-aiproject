import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from autonomous_ai.store import SQLiteStore
from autonomous_ai.supervisor import (
    LocalEventInterpreter, PersistentSupervisor, SupervisorControlIdempotencyConflict,
    SupervisorControlInvalidTransition, SupervisorControlPreconditionFailed,
    request_supervisor_control_checked, supervisor_status,
)


class CheckedSupervisorControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "supervisor.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def seed(store, *, run_id="sensor-run", status="monitoring",
             command="run", lease_seconds=60):
        store.update_state(PersistentSupervisor.RUN_KEY,
            {"run_id": run_id, "status": status, "owner": "sensor-owner"},
            event_type="test.supervisor_run", event_payload={})
        store.update_state(PersistentSupervisor.LEASE_KEY,
            {"run_id": run_id, "owner": "sensor-owner",
             "expires_at": datetime.now(timezone.utc).timestamp() + lease_seconds},
            event_type="test.supervisor_lease", event_payload={})
        store.update_state(PersistentSupervisor.CONTROL_KEY,
            {"run_id": run_id, "command": command, "source": "fixture"},
            event_type="test.supervisor_control", event_payload={})

    def test_pause_is_durable_replayable_and_bound_to_run_snapshot(self):
        request_id = str(uuid4())
        with SQLiteStore(self.database) as store:
            self.seed(store)
            accepted = request_supervisor_control_checked(store, "pause",
                request_id=request_id, expected_run_id="sensor-run",
                expected_status="monitoring")
            self.assertEqual(("accepted", "pause_requested", "supervisor_pause"),
                (accepted["status"], accepted["state"], accepted["action"]))
            self.assertEqual("pause", store.get_state(PersistentSupervisor.CONTROL_KEY)[0]["command"])
            replay = request_supervisor_control_checked(store, "pause",
                request_id=request_id, expected_run_id="sensor-run",
                expected_status="monitoring")
            self.assertEqual("replayed", replay["status"])
            self.assertEqual(1, len([event for event in store.list_events()
                if event.event_id == request_id]))
            with self.assertRaises(SupervisorControlIdempotencyConflict):
                request_supervisor_control_checked(store, "resume",
                    request_id=request_id, expected_run_id="sensor-run",
                    expected_status="paused")

    def test_resume_and_already_paused_noop_have_durable_receipts(self):
        with SQLiteStore(self.database) as store:
            self.seed(store, status="paused", command="pause")
            no_op = request_supervisor_control_checked(store, "pause",
                request_id=str(uuid4()), expected_run_id="sensor-run",
                expected_status="paused")
            self.assertEqual(("no_op", "paused"), (no_op["status"], no_op["state"]))
            resumed = request_supervisor_control_checked(store, "resume",
                request_id=str(uuid4()), expected_run_id="sensor-run",
                expected_status="paused")
            self.assertEqual(("accepted", "run_requested"),
                             (resumed["status"], resumed["state"]))

    def test_stale_run_expired_lease_and_pending_stop_fail_closed(self):
        with SQLiteStore(self.database) as store:
            self.seed(store)
            with self.assertRaises(SupervisorControlPreconditionFailed):
                request_supervisor_control_checked(store, "pause",
                    request_id=str(uuid4()), expected_run_id="other-run",
                    expected_status="monitoring")

        with SQLiteStore(self.database.parent / "expired.sqlite3") as store:
            self.seed(store, lease_seconds=-1)
            with self.assertRaises(SupervisorControlPreconditionFailed):
                request_supervisor_control_checked(store, "pause",
                    request_id=str(uuid4()), expected_run_id="sensor-run",
                    expected_status="monitoring")

        with SQLiteStore(self.database.parent / "stop.sqlite3") as store:
            self.seed(store, command="stop")
            with self.assertRaises(SupervisorControlInvalidTransition):
                request_supervisor_control_checked(store, "pause",
                    request_id=str(uuid4()), expected_run_id="sensor-run",
                    expected_status="monitoring")

    def test_live_supervisor_stops_sampling_while_paused_and_returns_to_monitoring(self):
        class CountingFailingSource:
            def __init__(self):
                self.calls = 0
                self.lock = threading.Lock()

            def observe(self):
                with self.lock:
                    self.calls += 1
                raise RuntimeError("synthetic no observation")

            def count(self):
                with self.lock:
                    return self.calls

        class ModelMustNotRun:
            def generate(self, _request):
                raise AssertionError("sensor errors must not reach the model")

        source = CountingFailingSource()
        stop = threading.Event()
        result = []

        def worker():
            with SQLiteStore(self.database) as store:
                supervisor = PersistentSupervisor(store, source,
                    LocalEventInterpreter(ModelMustNotRun(), timeout_seconds=1),
                    poll_interval=0.1, stable_samples=1,
                    heartbeat_seconds=0.1, lease_seconds=5)
                result.append(supervisor.run(stop_event=stop))

        with SQLiteStore(self.database) as control_store:
            thread = threading.Thread(target=worker, daemon=True)
            thread.start()

            def wait_for_status(expected):
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    state = supervisor_status(control_store)
                    if state["run"] and state["run"].get("status") == expected:
                        return state
                    time.sleep(0.02)
                self.fail(f"supervisor did not reach {expected}")

            try:
                monitoring = wait_for_status("monitoring")
                request_supervisor_control_checked(control_store, "pause",
                    request_id=str(uuid4()), expected_run_id=monitoring["run"]["run_id"],
                    expected_status="monitoring")
                paused = wait_for_status("paused")
                paused_calls = source.count()
                time.sleep(0.25)
                self.assertEqual(paused_calls, source.count())

                request_supervisor_control_checked(control_store, "resume",
                    request_id=str(uuid4()), expected_run_id=paused["run"]["run_id"],
                    expected_status="paused")
                wait_for_status("monitoring")
                deadline = time.monotonic() + 2
                while source.count() == paused_calls and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertGreater(source.count(), paused_calls)
            finally:
                stop.set()
                thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual("stopped", result[0]["status"])


if __name__ == "__main__":
    unittest.main()
