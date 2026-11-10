"""Subprocess crash/reopen acceptance for committed SQLite state."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from autonomous_ai.store import SQLiteStore


class ProcessRecoveryTests(unittest.TestCase):
    START_TIMEOUT = 10.0
    PROCESS_TIMEOUT = 10.0

    def test_committed_events_state_and_checkpoint_survive_forced_process_exit(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            database = root / "recovery.sqlite3"
            ready = root / "ready"
            first_code = r'''
import sys, time
from pathlib import Path
from autonomous_ai.store import SQLiteStore

database, ready = sys.argv[1:]
store = SQLiteStore(database)
store.append_event("recovery.seed", {"ordinal": 1}, event_id="seed-1")
store.update_state("recovery:session", {"phase": "seeded"},
                   event_type="recovery.state", event_payload={"phase": "seeded"},
                   expected_version=0, event_id="seed-state")
store.update_state("runtime:recovery-probe", {
    "goal_id": "recovery-probe", "revision": 1,
    "last_action": {"action_id": "checkpoint-1", "status": "prepared",
                    "arguments_sha256": "abc123"}},
    event_type="runtime.action_prepared",
    event_payload={"goal_id": "recovery-probe", "action_id": "checkpoint-1"},
    expected_version=0, event_id="checkpoint-event")
Path(ready).write_text("ready", encoding="utf-8")
sys.stdin.read()  # Parent forcibly terminates us before normal store cleanup.
'''
            first = subprocess.Popen(
                [sys.executable, "-c", first_code, str(database), str(ready)],
                cwd=Path(__file__).resolve().parents[1], stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            )
            try:
                deadline = time.monotonic() + self.START_TIMEOUT
                while not ready.exists() and time.monotonic() < deadline:
                    if first.poll() is not None:
                        stderr = first.stderr.read().decode("utf-8", errors="replace")
                        self.fail(f"writer subprocess exited before ready: {stderr}")
                    time.sleep(0.02)
                self.assertTrue(ready.exists(), "writer subprocess did not signal ready in time")

                first.terminate()
                try:
                    first.wait(timeout=self.PROCESS_TIMEOUT)
                except subprocess.TimeoutExpired:
                    first.kill()
                    first.wait(timeout=self.PROCESS_TIMEOUT)
                    self.fail("writer subprocess did not exit after terminate/kill")
                self.assertIsNotNone(first.returncode)
                self.assertNotEqual(0, first.returncode,
                                    "writer unexpectedly exited normally instead of forced termination")

                recover_code = r'''
import json, sys
from autonomous_ai.store import SQLiteStore

database = sys.argv[1]
with SQLiteStore(database) as store:
    rows = store.list_events_with_sequence(limit=100)
    events = [(seq, event.event_id, event.event_type) for seq, event in rows]
    assert [event_id for _, event_id, _ in events] == ["seed-1", "seed-state", "checkpoint-event"], events
    assert [seq for seq, _, _ in events] == sorted(set(seq for seq, _, _ in events)), events
    assert store.get_state("recovery:session") == ({"phase": "seeded"}, 1)
    checkpoint, checkpoint_version = store.get_state("runtime:recovery-probe")
    assert checkpoint_version == 1, checkpoint_version
    assert checkpoint["last_action"]["action_id"] == "checkpoint-1", checkpoint
    assert checkpoint["last_action"]["status"] == "prepared", checkpoint
    store.append_event("recovery.continued", {"ordinal": 2}, event_id="continued-1")
    store.update_state("recovery:session", {"phase": "continued"},
        event_type="recovery.continued_state", event_payload={"phase": "continued"},
        expected_version=1, event_id="continued-state")
    continued = store.list_events_with_sequence(limit=100)
    assert [event.event_id for _, event in continued] == [
        "seed-1", "seed-state", "checkpoint-event", "continued-1", "continued-state"]
    assert continued[-1][0] > rows[-1][0]
    assert store.get_state("recovery:session") == ({"phase": "continued"}, 2)
    print(json.dumps({"before": [(seq, event_id) for seq, event_id, _ in events],
                      "after": [(seq, event.event_id) for seq, event in continued],
                      "state": store.get_state("recovery:session"),
                      "checkpoint_version": checkpoint_version}))
'''
                recovered = subprocess.run(
                    [sys.executable, "-c", recover_code, str(database)],
                    cwd=Path(__file__).resolve().parents[1], capture_output=True,
                    text=True, timeout=self.PROCESS_TIMEOUT, check=False,
                )
                self.assertEqual(0, recovered.returncode,
                                 f"recovery subprocess failed: {recovered.stderr}")
                report = json.loads(recovered.stdout.strip().splitlines()[-1])
                self.assertEqual(3, len(report["before"]))
                self.assertEqual(5, len(report["after"]))
                self.assertGreater(report["after"][-1][0], report["before"][-1][0])

                with SQLiteStore(database) as final_store:
                    rows = final_store.list_events_with_sequence(limit=100)
                    self.assertEqual(
                        ["seed-1", "seed-state", "checkpoint-event", "continued-1", "continued-state"],
                        [event.event_id for _, event in rows],
                    )
                    self.assertEqual(5, len({event.event_id for _, event in rows}))
                    self.assertEqual({"phase": "continued"},
                                     final_store.get_state("recovery:session")[0])
            finally:
                if first.stdin:
                    first.stdin.close()
                if first.poll() is None:
                    first.kill()
                    try:
                        first.wait(timeout=self.PROCESS_TIMEOUT)
                    except subprocess.TimeoutExpired:
                        self.fail("writer subprocess remained alive after cleanup")
                if first.stderr:
                    first.stderr.close()


if __name__ == "__main__":
    unittest.main()
