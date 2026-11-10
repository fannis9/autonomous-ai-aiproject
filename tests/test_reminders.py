"""Durable reminder/todo transitions using real temporary SQLite and processes."""

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from autonomous_ai.reminders import (ReminderError, ReminderRepository, ReminderWorker,
                                    validate_reminder_creation)
from autonomous_ai.store import SQLiteStore


class ReminderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "reminders.sqlite"
        self.store = SQLiteStore(self.database)
        self.now = datetime.now(timezone.utc)
        self.repo = ReminderRepository(self.store, clock=lambda: self.now)
        self.parent_id = str(uuid4())
        self.title = "private reminder title 🪴"
        self.reminder_id = str(uuid4())
        self.request_id = str(uuid4())
        self.due = self.now + timedelta(seconds=60)
        self.parent("running", "run")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def state(self, key, value):
        found = self.store.get_state(key)
        self.store.update_state(key, value, event_type="test.state", event_payload={},
                                expected_version=found[1] if found else 0)

    def parent(self, status, command, *, expires=None, parent_id=None):
        parent_id = parent_id or self.parent_id
        self.state("autonomy:run", {"run_id": parent_id, "owner": "fixture", "status": status})
        self.state("autonomy:control", {"command": command})
        self.state("autonomy:lease", {"run_id": parent_id, "owner": "fixture",
                   "expires_at": expires if expires is not None else (self.now + timedelta(hours=1)).timestamp()})

    def create(self, *, due="default", reminder_id=None, request_id=None, title=None):
        return self.repo.create_checked(reminder_id or self.reminder_id, title or self.title,
            self.due if due == "default" else due,
            request_id=request_id or self.request_id, confirmed=True)

    def error(self, code, operation):
        with self.assertRaises(ReminderError) as caught:
            operation()
        self.assertEqual(code, caught.exception.code)
        self.assertEqual(code, str(caught.exception))

    def test_preview_is_pure_and_validates_time_and_confirmation(self):
        before = self.store.list_states()
        offset_due = self.due.astimezone(timezone(timedelta(hours=8))).isoformat()
        preview = validate_reminder_creation(self.reminder_id, self.title, offset_due, now=self.now)
        self.assertEqual(self.due.isoformat(), preview["due_at"])
        self.assertEqual(before, self.store.list_states())
        for bad in (self.now, self.now - timedelta(seconds=1), self.now + timedelta(days=366),
                    datetime.now(), "tomorrow", "2026-11-02T00:00:00"):
            self.error("reminder_invalid_due", lambda: validate_reminder_creation(self.reminder_id, self.title, bad, now=self.now))
        for bad_title in ("", " ", "x" * 301, "a\0b", "\ud800"):
            self.error("reminder_invalid_request", lambda: validate_reminder_creation(self.reminder_id, bad_title, None))
        self.error("reminder_invalid_request", lambda: validate_reminder_creation("../x", "title", None))
        self.error("reminder_confirmation_required", lambda: self.repo.create_checked(self.reminder_id, self.title, None, request_id=self.request_id, confirmed=1))
        self.assertEqual([], self.repo.list_reminders())

    def test_create_receipt_exact_retry_and_conflicting_payload(self):
        result = self.create()
        self.assertEqual({"operation", "request_id", "reminder"}, set(result))
        self.assertEqual({"schema_version", "reminder_id", "title", "due_at", "status", "created_at",
                          "fired_at", "acknowledged_at", "cancelled_at", "version"}, set(result["reminder"]))
        self.assertEqual(result, self.create())
        self.error("reminder_request_conflict", lambda: self.create(title="changed"))
        self.error("reminder_request_conflict", lambda: self.repo.cancel_checked(self.reminder_id,
            request_id=self.request_id, expected_version=1, expected_status="scheduled"))
        self.error("reminder_version_conflict", lambda: self.create(request_id=str(uuid4())))
        self.assertEqual(self.title, self.repo.list_reminders()[0]["title"])
        self.assertNotIn(self.title, json.dumps([e.payload for e in self.store.list_events()], ensure_ascii=False))

    def test_fire_and_acknowledge_are_distinct_durable_transitions(self):
        created = self.create()
        self.assertEqual(0, self.repo.fire_due(parent_run_id=self.parent_id)["fired_count"])
        self.now = self.due + timedelta(seconds=1)
        self.assertEqual(1, self.repo.fire_due(parent_run_id=self.parent_id)["fired_count"])
        fired = self.repo.list_reminders()[0]
        self.assertEqual("fired", fired["status"])
        self.assertEqual(2, fired["version"])
        self.assertIsNone(fired["acknowledged_at"])
        self.assertEqual(0, self.repo.fire_due(parent_run_id=self.parent_id)["fired_count"])
        # Creation replay retains its original receipt even after the deadline and firing.
        self.assertEqual(created, self.create())
        request_id = str(uuid4())
        acknowledged = self.repo.acknowledge_checked(self.reminder_id, request_id=request_id,
            expected_version=2, expected_status="fired")
        self.assertEqual("acknowledged", acknowledged["reminder"]["status"])
        self.assertEqual(acknowledged, self.repo.acknowledge_checked(self.reminder_id,
            request_id=request_id, expected_version=2, expected_status="fired"))
        events = [event for event in self.store.list_events() if event.event_type == "reminder.fired"]
        self.assertEqual(1, len(events))

    def test_cancel_scheduled_prevents_fire_and_terminal_records_do_not_resurrect(self):
        self.create()
        request_id = str(uuid4())
        cancelled = self.repo.cancel_checked(self.reminder_id, request_id=request_id,
            expected_version=1, expected_status="scheduled")
        self.assertEqual(cancelled, self.repo.cancel_checked(self.reminder_id,
            request_id=request_id, expected_version=1, expected_status="scheduled"))
        self.now = self.due + timedelta(seconds=1)
        self.assertEqual(0, self.repo.fire_due(parent_run_id=self.parent_id)["fired_count"])
        self.error("reminder_invalid_transition", lambda: self.repo.acknowledge_checked(self.reminder_id,
            request_id=str(uuid4()), expected_version=2, expected_status="cancelled"))
        self.error("reminder_version_conflict", lambda: self.repo.cancel_checked(self.reminder_id,
            request_id=str(uuid4()), expected_version=1, expected_status="scheduled"))

    def test_undated_todo_can_complete_without_firing(self):
        self.create(due=None)
        self.now += timedelta(days=30)
        self.assertEqual(0, self.repo.fire_due(parent_run_id=self.parent_id)["fired_count"])
        completed = self.repo.acknowledge_checked(self.reminder_id, request_id=str(uuid4()),
            expected_version=1, expected_status="scheduled")
        self.assertEqual("acknowledged", completed["reminder"]["status"])
        self.assertIsNone(completed["reminder"]["fired_at"])

    def test_future_reminder_cannot_acknowledge_and_fired_reminder_can_cancel(self):
        self.create()
        self.error("reminder_invalid_transition", lambda: self.repo.acknowledge_checked(self.reminder_id,
            request_id=str(uuid4()), expected_version=1, expected_status="scheduled"))
        self.now = self.due + timedelta(seconds=1)
        self.repo.fire_due(parent_run_id=self.parent_id)
        cancelled = self.repo.cancel_checked(self.reminder_id, request_id=str(uuid4()),
            expected_version=2, expected_status="fired")
        self.assertEqual("cancelled", cancelled["reminder"]["status"])
        self.assertIsNotNone(cancelled["reminder"]["fired_at"])

    def test_pause_stop_stale_mismatched_parent_block_firing_and_resume_catches_up(self):
        self.create()
        self.now = self.due + timedelta(seconds=1)
        for status, command, expected in (("paused", "pause", "paused"), ("running", "pause", "paused"),
                                          ("stopped", "stop", "stopped")):
            self.parent(status, command)
            result = self.repo.fire_due(parent_run_id=self.parent_id)
            self.assertEqual((expected, 0), (result["state"], result["fired_count"]))
        self.parent("running", "run", expires=self.now.timestamp() - 1)
        self.assertEqual("offline", self.repo.fire_due(parent_run_id=self.parent_id)["state"])
        self.parent("running", "run", parent_id=str(uuid4()))
        self.assertEqual(0, self.repo.fire_due(parent_run_id=self.parent_id)["fired_count"])
        self.parent("running", "run")
        self.assertEqual(1, self.repo.fire_due(parent_run_id=self.parent_id)["fired_count"])

    def test_pause_race_is_rechecked_inside_fire_transaction(self):
        self.create()
        self.now = self.due + timedelta(seconds=1)
        original = self.store.update_states_with_idempotent_event

        def race(**kwargs):
            if kwargs["event_type"] == "reminder.fired":
                self.state("autonomy:control", {"command": "pause"})
            return original(**kwargs)

        with patch.object(self.store, "update_states_with_idempotent_event", side_effect=race):
            self.assertEqual(0, self.repo.fire_due(parent_run_id=self.parent_id)["fired_count"])
        self.assertEqual("scheduled", self.repo.list_reminders()[0]["status"])
        self.assertFalse(any(event.event_type == "reminder.fired" for event in self.store.list_events()))

    def test_expiry_is_checked_at_commit_not_only_injected_clock(self):
        self.create()
        self.now = self.due + timedelta(seconds=1)
        expires = self.now + timedelta(seconds=30)
        self.parent("running", "run", expires=expires.timestamp())
        self.assertEqual("running", self.repo._parent(self.parent_id, self.now)[0])
        # Lease was fresh at the repository check, but expires before the atomic commit.
        with patch.object(self.store, "_utc_now", return_value=expires + timedelta(seconds=1)):
            self.assertEqual(0, self.repo.fire_due(parent_run_id=self.parent_id)["fired_count"])
        self.assertEqual("scheduled", self.repo.list_reminders()[0]["status"])

    def test_subprocess_restart_catches_overdue_once_and_acknowledgement_persists(self):
        self.create()
        self.store.close()
        code = """import json,sys
from datetime import datetime,timedelta,timezone
from autonomous_ai.store import SQLiteStore
from autonomous_ai.reminders import ReminderRepository
with SQLiteStore(sys.argv[1]) as store:
 repo=ReminderRepository(store)
 print(json.dumps(repo.fire_due(parent_run_id=sys.argv[2],now=datetime.now(timezone.utc)+timedelta(minutes=2))))
"""
        command = [sys.executable, "-c", code, str(self.database), self.parent_id]
        first = subprocess.run(command, capture_output=True, text=True, check=True)
        second = subprocess.run(command, capture_output=True, text=True, check=True)
        self.assertEqual(1, json.loads(first.stdout)["fired_count"])
        self.assertEqual(0, json.loads(second.stdout)["fired_count"])
        self.store = SQLiteStore(self.database)
        self.repo = ReminderRepository(self.store)
        self.repo.acknowledge_checked(self.reminder_id, request_id=str(uuid4()),
            expected_version=2, expected_status="fired")
        self.store.close()
        self.store = SQLiteStore(self.database)
        self.assertEqual("acknowledged", ReminderRepository(self.store).list_reminders()[0]["status"])

    def test_worker_startup_tick_and_cooperative_stop_without_browser_or_model(self):
        self.create()
        self.now = self.due + timedelta(seconds=1)
        worker = ReminderWorker(self.store, self.parent_id, poll_interval=0.01)
        worker.repository = self.repo
        stop = threading.Event()
        with patch.object(stop, "wait", side_effect=lambda seconds: stop.set()):
            result = worker.run(stop)
        self.assertEqual("stopped", result["state"])
        self.assertEqual(1, result["fired_count"])
        self.assertEqual({"schema_version", "parent_run_id", "state", "last_checked_at",
                          "fired_count", "last_fired_count"}, set(self.store.get_state("reminders:worker")[0]))
        self.assertNotIn(self.title, json.dumps(self.store.get_state("reminders:worker")[0], ensure_ascii=False))

    def test_worker_waits_for_starting_parent_barrier_without_firing_or_returning(self):
        self.create()
        self.now = self.due + timedelta(seconds=1)
        self.parent("starting", "run")
        worker = ReminderWorker(self.store, self.parent_id, poll_interval=0.01)
        worker.repository = self.repo
        stop = threading.Event()
        waits = []

        def barrier(seconds):
            waits.append(seconds)
            if len(waits) == 1:
                self.assertEqual("scheduled", self.repo.list_reminders()[0]["status"])
                self.assertEqual("offline", self.store.get_state("reminders:worker")[0]["state"])
                self.parent("running", "run")  # Only the parent can cross the start barrier.
            else:
                stop.set()

        with patch.object(stop, "wait", side_effect=barrier):
            result = worker.run(stop)
        self.assertEqual(2, len(waits))
        self.assertEqual(1, result["fired_count"])
        self.assertEqual("fired", self.repo.list_reminders()[0]["status"])

    def test_worker_does_not_wait_for_stale_starting_parent(self):
        self.parent("starting", "run", expires=self.now.timestamp() - 1)
        worker = ReminderWorker(self.store, self.parent_id)
        stop = threading.Event()
        with patch.object(stop, "wait") as wait:
            self.assertEqual("offline", worker.run(stop)["state"])
        wait.assert_not_called()


if __name__ == "__main__":
    unittest.main()
