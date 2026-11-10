"""Real process crash and takeover coverage for the top-level autonomy lease."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from autonomous_ai.autonomy import PersistentAutonomyService
from autonomous_ai.store import SQLiteStore


class AutonomyProcessRecoveryTests(unittest.TestCase):
    START_TIMEOUT = 10.0
    EXIT_TIMEOUT = 10.0
    LEASE_EXPIRY_TIMEOUT = 5.0
    LEASE_SECONDS = 0.8
    HEARTBEAT_SECONDS = 0.1
    POLL_INTERVAL = 0.01

    def test_expired_top_level_lease_is_taken_over_after_forced_process_exit(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            database = root / "autonomy.sqlite3"
            first_ready = root / "first-worker-ready"
            second_ready = root / "second-worker-ready"
            with SQLiteStore(database):
                pass

            first_code = r'''
import sys, time
from pathlib import Path
from autonomous_ai.autonomy import PersistentAutonomyService
from autonomous_ai.store import SQLiteStore

database, ready = sys.argv[1:]
def worker(stop_event):
    Path(ready).write_text("worker-started", encoding="utf-8")
    stop_event.wait()
    return {"status": "stopped"}

store = SQLiteStore(database)
service = PersistentAutonomyService(store, worker, worker,
    heartbeat_seconds=0.1, lease_seconds=0.8, poll_interval=0.01)
service.run()
'''
            first = subprocess.Popen(
                [sys.executable, "-c", first_code, str(database), str(first_ready)],
                cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            )
            second: subprocess.Popen[str] | None = None
            try:
                deadline = time.monotonic() + self.START_TIMEOUT
                while not first_ready.exists() and time.monotonic() < deadline:
                    if first.poll() is not None:
                        stderr = first.stderr.read().decode("utf-8", errors="replace")
                        self.fail(f"first lifecycle subprocess exited before ready: {stderr}")
                    time.sleep(0.02)
                self.assertTrue(first_ready.exists(), "first lifecycle did not signal ready")

                start_deadline = time.monotonic() + self.START_TIMEOUT
                with SQLiteStore(database) as store:
                    while True:
                        found = store.get_state(PersistentAutonomyService.LEASE_KEY)
                        run = store.get_state(PersistentAutonomyService.RUN_KEY)
                        if (found and run and found[0].get("owner")
                                and run[0].get("status") == "running"
                                and run[0].get("run_id") == found[0].get("run_id")):
                            break
                        if first.poll() is not None:
                            stderr = first.stderr.read().decode("utf-8", errors="replace")
                            self.fail(f"first lifecycle exited before durable running state: {stderr}")
                        self.assertLess(time.monotonic(), start_deadline,
                                        "first lifecycle did not persist running lease state")
                        time.sleep(0.02)
                    lease, _ = found
                    first_owner, first_run_id = lease["owner"], lease["run_id"]
                    first_expiry = float(lease["expires_at"])

                first.terminate()
                try:
                    first.wait(timeout=self.EXIT_TIMEOUT)
                except subprocess.TimeoutExpired:
                    first.kill()
                    first.wait(timeout=self.EXIT_TIMEOUT)
                    self.fail("first lifecycle did not exit after terminate/kill")
                self.assertNotEqual(0, first.returncode,
                                    "first lifecycle exited normally instead of forced termination")

                expiry_deadline = time.monotonic() + self.LEASE_EXPIRY_TIMEOUT
                while datetime.now(timezone.utc).timestamp() <= first_expiry:
                    self.assertLess(time.monotonic(), expiry_deadline,
                                    "real top-level lease did not expire before timeout")
                    time.sleep(0.02)

                second_code = r'''
import json, sys, threading
from pathlib import Path
from autonomous_ai.autonomy import PersistentAutonomyService
from autonomous_ai.store import SQLiteStore

database, ready = sys.argv[1:]
def worker(stop_event):
    Path(ready).write_text("worker-started", encoding="utf-8")
    stop_event.wait()
    return {"status": "stopped"}

store = SQLiteStore(database)
stop = threading.Event()
timer = threading.Timer(0.15, stop.set)
timer.start()
try:
    service = PersistentAutonomyService(store, worker, worker,
        heartbeat_seconds=0.1, lease_seconds=0.8, poll_interval=0.01)
    result = service.run(stop_event=stop)
    events = store.list_events(limit=1000)
    print(json.dumps({"result": result,
        "lease": store.get_state(PersistentAutonomyService.LEASE_KEY),
        "run": store.get_state(PersistentAutonomyService.RUN_KEY),
        "events": [{"event_type": event.event_type,
                    "owner": event.payload.get("owner"),
                    "run_id": event.payload.get("run_id")}
                   for event in events if event.event_type.startswith("autonomy.")]}))
finally:
    timer.cancel()
    store.close()
'''
                second = subprocess.Popen(
                    [sys.executable, "-c", second_code, str(database), str(second_ready)],
                    cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                try:
                    output, error = second.communicate(timeout=self.EXIT_TIMEOUT)
                except subprocess.TimeoutExpired:
                    second.kill()
                    output, error = second.communicate(timeout=self.EXIT_TIMEOUT)
                    self.fail(f"second lifecycle timed out; stdout={output!r}, stderr={error!r}")
                self.assertEqual(0, second.returncode, f"second lifecycle failed: {error}")
                self.assertTrue(second_ready.exists(), "second workers did not signal ready")
                report = json.loads(output.strip().splitlines()[-1])
                second_run_id = report["result"]["run_id"]
                self.assertNotEqual(first_run_id, second_run_id)
                self.assertEqual("stopped", report["result"]["status"])
                self.assertEqual("external_stop", report["result"]["reason"])
                self.assertIsNone(report["lease"][0]["owner"])
                self.assertEqual(second_run_id, report["lease"][0]["run_id"])
                self.assertEqual("stopped", report["run"][0]["status"])
                acquired = [event for event in report["events"]
                            if event["event_type"] == "autonomy.lease_acquired"]
                released = [event for event in report["events"]
                            if event["event_type"] == "autonomy.lease_released"]
                self.assertEqual([first_run_id, second_run_id],
                                 [event["run_id"] for event in acquired])
                self.assertEqual([second_run_id], [event["run_id"] for event in released])
                self.assertNotEqual(first_owner, acquired[1]["owner"])

                with SQLiteStore(database) as store:
                    lease = store.get_state(PersistentAutonomyService.LEASE_KEY)[0]
                    self.assertIsNone(lease["owner"])
                    events = store.list_events(limit=1000)
                    types = [event.event_type for event in events]
                    self.assertEqual(2, types.count("autonomy.lease_acquired"))
                    self.assertEqual(1, types.count("autonomy.lease_released"))
                    self.assertIn("autonomy.run_running", types)
                    self.assertIn("autonomy.run_stopped", types)
            finally:
                for process in (first, second):
                    if process is not None and process.poll() is None:
                        process.kill()
                        try:
                            process.wait(timeout=self.EXIT_TIMEOUT)
                        except subprocess.TimeoutExpired:
                            self.fail("lifecycle subprocess remained alive after cleanup")
                if first.stderr:
                    first.stderr.close()


if __name__ == "__main__":
    unittest.main()
