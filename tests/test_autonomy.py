"""Tests for the unified long-lived autonomy lifecycle."""

import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from autonomous_ai.autonomy import (AutonomyLeaseHeld, PersistentAutonomyService,
                                     AutonomyControlIdempotencyConflict,
                                     AutonomyControlInvalidRequest,
                                     AutonomyControlInvalidTransition,
                                     AutonomyControlPreconditionFailed,
                                     autonomy_status, request_autonomy_control,
                                     request_autonomy_control_checked)
from autonomous_ai.store import SQLiteStore


class AutonomyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "autonomy.sqlite3"
        self._control_timer_failure = threading.Event()
        self._control_timer_errors = []
        self._control_timers = []

    def tearDown(self):
        try:
            self._finish_control_timers(*self._control_timers)
        finally:
            self.temp.cleanup()

    def _finish_control_timers(self, *timers):
        for timer in timers:
            timer.cancel()
        for timer in timers:
            timer.join(timeout=5)
            self.assertFalse(timer.is_alive(), "control timer did not finish")
        if self._control_timer_errors:
            error = self._control_timer_errors.pop(0)
            raise error.with_traceback(error.__traceback__)

    def _request_later(self, command, delay):
        def request():
            try:
                with SQLiteStore(self.db_path) as control_store:
                    request_autonomy_control(control_store, command, source="test")
            except BaseException as exc:
                self._control_timer_errors.append(exc)
                # A failed stop writer must not leave the lifecycle spinning forever.
                self._control_timer_failure.set()

        timer = threading.Timer(delay, request)
        timer.daemon = True
        self._control_timers.append(timer)
        timer.start()
        return timer

    @staticmethod
    def _waiting_worker(name, observations=None):
        def worker(stop_event):
            while not stop_event.wait(0.005):
                if observations is not None:
                    observations.append(name)
            return {"status": "stopped", "worker": name}

        return worker

    def test_unified_stop_reaches_both_workers_and_releases_lease(self):
        timer = self._request_later("stop", 0.05)
        try:
            with SQLiteStore(self.db_path) as store:
                service = PersistentAutonomyService(store,
                    self._waiting_worker("supervisor"),
                    self._waiting_worker("scheduler"),
                    model_guardian_worker=self._waiting_worker("model_guardian"),
                    reminder_worker=self._waiting_worker("reminders"),
                    heartbeat_seconds=0.02, lease_seconds=1, poll_interval=0.005)
                result = service.run(stop_event=self._control_timer_failure)
                status = autonomy_status(store)
        finally:
            self._finish_control_timers(timer)

        self.assertEqual("stopped", result["status"])
        self.assertEqual("requested", result["reason"])
        self.assertEqual("returned", result["workers"]["supervisor"]["outcome"])
        self.assertEqual("returned", result["workers"]["scheduler"]["outcome"])
        self.assertEqual("returned", result["workers"]["model_guardian"]["outcome"])
        self.assertEqual("returned", result["workers"]["reminders"]["outcome"])
        self.assertIsNone(status["lease"]["owner"])
        self.assertEqual("stop", status["supervisor"]["control"]["command"])
        self.assertEqual("stop", status["scheduler"]["control"]["command"])

    def test_timed_control_open_failure_stops_lifecycle_and_reraises_on_test_thread(self):
        # Open the lifecycle store first only in this explicit fault-injection test.
        # Ordinary timer tests still exercise concurrent first-open construction.
        with SQLiteStore(self.db_path) as store:
            service = PersistentAutonomyService(store, self._waiting_worker("supervisor"),
                self._waiting_worker("scheduler"), heartbeat_seconds=0.1,
                lease_seconds=5, poll_interval=0.005)
            injected = RuntimeError("injected control-store open failure")
            watchdog_used = threading.Event()
            def watchdog_stop():
                watchdog_used.set()
                self._control_timer_failure.set()
            watchdog = threading.Timer(2, watchdog_stop)
            watchdog.daemon = True
            with patch(__name__ + ".SQLiteStore", side_effect=injected):
                timer = self._request_later("stop", 0.01)
                watchdog.start()
                try:
                    result = service.run(stop_event=self._control_timer_failure)
                finally:
                    watchdog.cancel()
                    watchdog.join(timeout=3)
                with self.assertRaisesRegex(RuntimeError, "injected control-store open failure") as raised:
                    self._finish_control_timers(timer)
            self.assertFalse(watchdog_used.is_set(), "timer failure did not stop lifecycle before watchdog")
            self.assertIs(injected, raised.exception)
            self.assertEqual("stopped", result["status"])
            self.assertEqual("external_stop", result["reason"])
            self.assertIsNone(store.get_state("autonomy:lease")[0]["owner"])
            self.assertTrue(all(worker["outcome"] == "returned" for worker in result["workers"].values()))

    def test_fresh_start_atomically_publishes_run_control_before_workers(self):
        timer = self._request_later("stop", 0.05)
        observed = []

        def worker(_stop_event):
            with SQLiteStore(self.db_path) as worker_store:
                control = worker_store.get_state(PersistentAutonomyService.CONTROL_KEY)[0]
                run = worker_store.get_state(PersistentAutonomyService.RUN_KEY)[0]
                lease = worker_store.get_state(PersistentAutonomyService.LEASE_KEY)[0]
                if not observed:
                    observed.append((control, run, lease))
            _stop_event.wait(1)
            return {"status": "stopped"}

        try:
            with SQLiteStore(self.db_path) as store:
                result = PersistentAutonomyService(store, worker, worker,
                    heartbeat_seconds=0.02, lease_seconds=1,
                    poll_interval=0.005).run(stop_event=self._control_timer_failure)
        finally:
            self._finish_control_timers(timer)

        self.assertEqual("stopped", result["status"])
        self.assertEqual(1, len(observed))
        control, run, lease = observed[0]
        self.assertEqual("run", control["command"])
        self.assertEqual("autonomy_start", control["source"])
        self.assertEqual(result["run_id"], run["run_id"])
        self.assertEqual("running", run["status"])
        self.assertEqual(result["run_id"], lease["run_id"])

    def test_initial_start_preserves_existing_pause_or_stop_control(self):
        for command in ("pause", "stop"):
            observed = []
            with self.subTest(command=command), SQLiteStore(self.db_path) as store:
                request_autonomy_control(store, command, source="preexisting")

                def worker(stop_event):
                    with SQLiteStore(self.db_path) as worker_store:
                        observed.append(worker_store.get_state(
                            PersistentAutonomyService.CONTROL_KEY)[0])
                    stop_event.wait(0.2)

                service = PersistentAutonomyService(store,
                    worker, worker,
                    heartbeat_seconds=0.02, lease_seconds=1,
                    poll_interval=0.005)
                timer = self._request_later("stop", 0.05) if command == "pause" else None
                try:
                    result = service.run(stop_event=self._control_timer_failure)
                finally:
                    if timer is not None:
                        self._finish_control_timers(timer)
                control = store.get_state(PersistentAutonomyService.CONTROL_KEY)[0]
                self.assertEqual(command, observed[0]["command"])
                if command == "pause":
                    self.assertEqual("stop", control["command"])
                else:
                    self.assertEqual("preexisting", control["source"])
                self.assertEqual("stopped", result["status"])

    def test_initial_state_transaction_failure_releases_lease_and_starts_no_workers(self):
        calls = []

        def worker(_stop_event):
            calls.append("started")

        with SQLiteStore(self.db_path) as store:
            service = PersistentAutonomyService(store, worker, worker,
                heartbeat_seconds=0.02, lease_seconds=1, poll_interval=0.005)
            with patch.object(store, "update_states_with_idempotent_event",
                              side_effect=RuntimeError("injected transaction failure")):
                with self.assertRaisesRegex(RuntimeError, "injected transaction failure"):
                    service.run(stop_event=self._control_timer_failure)
            self.assertEqual([], calls)
            self.assertIsNone(store.get_state(PersistentAutonomyService.CONTROL_KEY))
            self.assertIsNone(store.get_state(PersistentAutonomyService.RUN_KEY))
            lease = store.get_state(PersistentAutonomyService.LEASE_KEY)[0]
            self.assertIsNone(lease["owner"])

    def test_worker_fault_stops_peer_and_persists_fault_without_exception_text(self):
        stopped = threading.Event()

        def broken(_stop_event):
            raise RuntimeError("private exception details must not be persisted")

        def peer(stop_event):
            stop_event.wait(1)
            stopped.set()
            return {"status": "stopped"}

        with SQLiteStore(self.db_path) as store:
            result = PersistentAutonomyService(store, broken, peer,
                heartbeat_seconds=0.02, lease_seconds=1,
                poll_interval=0.005).run(stop_event=self._control_timer_failure)
            persisted = str(autonomy_status(store))

        self.assertEqual("faulted", result["status"])
        self.assertEqual("supervisor_faulted", result["reason"])
        self.assertTrue(stopped.is_set())
        self.assertIn("RuntimeError", persisted)
        self.assertNotIn("private exception details", persisted)

    def test_absent_optional_reminder_worker_is_not_advertised(self):
        with SQLiteStore(self.db_path) as store:
            request_autonomy_control(store, "stop", source="test")
            result = PersistentAutonomyService(store, self._waiting_worker("supervisor"),
                self._waiting_worker("scheduler"), poll_interval=0.005).run(stop_event=self._control_timer_failure)
            self.assertNotIn("reminders", result["workers"])
            self.assertNotIn("reminders", store.get_state("autonomy:run")[0]["workers"])

    def test_reminder_worker_fault_stops_peers_and_redacts_exception(self):
        peers_stopped = []
        def peer(stop_event):
            stop_event.wait(2)
            peers_stopped.append(True)
            return {"status": "stopped"}
        def broken(_stop_event):
            raise RuntimeError("PRIVATE REMINDER TITLE")
        with SQLiteStore(self.db_path) as store:
            result = PersistentAutonomyService(store, peer, peer, reminder_worker=broken,
                heartbeat_seconds=0.02, lease_seconds=1, poll_interval=0.005).run(stop_event=self._control_timer_failure)
            persisted = str(autonomy_status(store))
            self.assertIsNone(store.get_state("autonomy:lease")[0]["owner"])
        self.assertEqual("faulted", result["status"])
        self.assertEqual("reminders_faulted", result["reason"])
        self.assertEqual(2, len(peers_stopped))
        self.assertEqual({"outcome": "faulted", "detail": "RuntimeError"}, result["workers"]["reminders"])
        self.assertNotIn("PRIVATE REMINDER TITLE", persisted)

    def test_real_reminder_worker_gates_pause_then_fires_without_model_and_stops(self):
        from uuid import uuid4
        from autonomous_ai.reminders import ReminderRepository, ReminderWorker
        reminder_id = str(uuid4())
        errors = []
        paused_tick = threading.Event()
        with SQLiteStore(self.db_path) as store:
            now = datetime.now(timezone.utc)
            ReminderRepository(store, clock=lambda: now - timedelta(seconds=2)).create_checked(
                reminder_id, "PRIVATE REMINDER TITLE", now - timedelta(seconds=1),
                request_id=str(uuid4()), confirmed=True)
            request_autonomy_control(store, "pause", source="test")
        def reminders(stop_event):
            with SQLiteStore(self.db_path) as worker_store:
                worker = ReminderWorker(worker_store, service.run_id, poll_interval=0.005)
                fire_due = worker.repository.fire_due
                def checked(**kwargs):
                    tick = fire_due(**kwargs)
                    if tick["state"] == "paused":
                        paused_tick.set()
                    return tick
                worker.repository.fire_due = checked
                return worker.run(stop_event)
        def wait_until(control_store, predicate, phase):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                if predicate():
                    return
                time.sleep(0.005)
            run = control_store.get_state("autonomy:run")
            worker = control_store.get_state("reminders:worker")
            reminder = control_store.get_state(f"reminder:{reminder_id}")
            self.fail(f"reminder lifecycle {phase} timed out; "
                      f"parent_status={run[0].get('status') if run else None}; "
                      f"worker={worker[0] if worker else None}; "
                      f"reminder_status={reminder[0].get('status') if reminder else None}")
        def controller():
            try:
                with SQLiteStore(self.db_path) as control_store:
                    # Worker-status CAS can lose a race with a parent heartbeat.
                    # Synchronize on the actual gated tick, not telemetry publication.
                    self.assertTrue(paused_tick.wait(5), "reminder never checked paused parent")
                    self.assertEqual("scheduled", control_store.get_state(f"reminder:{reminder_id}")[0]["status"])
                    self.assertEqual("paused", control_store.get_state("autonomy:run")[0]["status"])
                    request_autonomy_control(control_store, "run", source="test")
                    wait_until(control_store, lambda: control_store.get_state(f"reminder:{reminder_id}")[0]["status"] == "fired", "due delivery")
            except BaseException as exc:
                errors.append(exc)
            finally:
                with SQLiteStore(self.db_path) as control_store:
                    request_autonomy_control(control_store, "stop", source="test")
        driver = threading.Thread(target=controller, daemon=True)
        driver.start()
        try:
            with SQLiteStore(self.db_path) as store:
                service = PersistentAutonomyService(store, self._waiting_worker("supervisor"),
                    self._waiting_worker("scheduler"), reminder_worker=reminders,
                    heartbeat_seconds=0.1, lease_seconds=5, poll_interval=0.005)
                result = service.run(stop_event=self._control_timer_failure)
                fired = [e for e in store.list_events() if e.event_type == "reminder.fired"]
                durable_metadata = str([e.payload for e in store.list_events()]) + str(store.get_state("reminders:worker"))
        finally:
            driver.join(timeout=5)
        self.assertEqual([], errors, f"lifecycle result: {result}")
        self.assertEqual(1, len(fired))
        self.assertEqual("stopped", result["status"])
        self.assertEqual("returned", result["workers"]["reminders"]["outcome"])
        self.assertEqual(1, result["workers"]["reminders"]["detail"]["fired_count"])
        self.assertNotIn("PRIVATE REMINDER TITLE", durable_metadata)

    def test_unexpired_lease_prevents_second_lifecycle(self):
        with SQLiteStore(self.db_path) as store:
            now = datetime.now(timezone.utc)
            store.update_state(PersistentAutonomyService.LEASE_KEY,
                {"owner": "other", "expires_at": now.timestamp() + 60},
                event_type="test.lease_seeded", event_payload={})
            service = PersistentAutonomyService(store,
                self._waiting_worker("supervisor"),
                self._waiting_worker("scheduler"),
                heartbeat_seconds=0.02, lease_seconds=1,
                poll_interval=0.005)
            with self.assertRaises(AutonomyLeaseHeld):
                service.run(stop_event=self._control_timer_failure)

    def test_expired_crash_lease_is_recovered_by_next_lifecycle(self):
        with SQLiteStore(self.db_path) as store:
            store.update_state(PersistentAutonomyService.LEASE_KEY,
                {"owner": "crashed-process", "run_id": "old-run", "expires_at": 1},
                event_type="test.crash_lease_seeded", event_payload={})
            request_autonomy_control(store, "stop", source="crashed-process")
        timer = self._request_later("stop", 0.05)
        try:
            with SQLiteStore(self.db_path) as store:
                result = PersistentAutonomyService(store,
                    self._waiting_worker("supervisor"),
                    self._waiting_worker("scheduler"),
                    heartbeat_seconds=0.02, lease_seconds=1,
                    poll_interval=0.005).run(stop_event=self._control_timer_failure)
                status = autonomy_status(store)
                acquired = [event for event in store.list_events()
                            if event.event_type == "autonomy.lease_acquired"]
        finally:
            self._finish_control_timers(timer)

        self.assertEqual("stopped", result["status"])
        self.assertNotEqual("old-run", result["run_id"])
        self.assertIsNone(status["lease"]["owner"])
        self.assertEqual(1, len(acquired))

    def test_pause_resume_and_stop_are_reflected_in_durable_events(self):
        timers = [self._request_later("pause", 0.03),
                  self._request_later("run", 0.08),
                  self._request_later("stop", 0.13)]
        try:
            with SQLiteStore(self.db_path) as store:
                result = PersistentAutonomyService(store,
                    self._waiting_worker("supervisor"),
                    self._waiting_worker("scheduler"),
                    heartbeat_seconds=0.02, lease_seconds=1,
                    poll_interval=0.005).run(stop_event=self._control_timer_failure)
                event_types = [event.event_type for event in store.list_events()]
        finally:
            self._finish_control_timers(*timers)

        self.assertEqual("stopped", result["status"])
        self.assertIn("autonomy.run_paused", event_types)
        self.assertGreaterEqual(event_types.count("autonomy.run_running"), 2)

    def test_keyboard_interrupt_persists_unified_pause(self):
        with SQLiteStore(self.db_path) as store:
            service = PersistentAutonomyService(store,
                self._waiting_worker("supervisor"),
                self._waiting_worker("scheduler"),
                heartbeat_seconds=0.02, lease_seconds=1,
                poll_interval=0.005)
            service._control = Mock(side_effect=["run", KeyboardInterrupt()])
            with self.assertRaises(KeyboardInterrupt):
                service.run(stop_event=self._control_timer_failure)
            status = autonomy_status(store)

        self.assertEqual("pause", status["control"]["command"])
        self.assertEqual("keyboard_interrupt", status["control"]["source"])
        self.assertEqual("paused", status["run"]["status"])
        self.assertIsNone(status["lease"]["owner"])

    def _seed_dashboard_lifecycle(self, store, status="running"):
        store.update_state(PersistentAutonomyService.RUN_KEY,
            {"run_id": "run-1", "status": status},
            event_type="test.run_seeded", event_payload={})
        store.update_state(PersistentAutonomyService.LEASE_KEY,
            {"owner": "owner-1", "run_id": "run-1",
             "expires_at": datetime.now(timezone.utc).timestamp() + 60},
            event_type="test.lease_seeded", event_payload={})

    def test_dashboard_control_is_durable_idempotent_and_conflict_checked(self):
        request_id = "00000000-0000-4000-8000-000000000001"
        payload = dict(request_id=request_id, expected_run_id="run-1",
                       expected_status="running")
        with SQLiteStore(self.db_path) as store:
            self._seed_dashboard_lifecycle(store)
            accepted = request_autonomy_control_checked(store, "pause", **payload)
            control = store.get_state(PersistentAutonomyService.CONTROL_KEY)[0]
            run = store.get_state(PersistentAutonomyService.RUN_KEY)[0]
            event_count = len(store.list_events())
            replayed = request_autonomy_control_checked(store, "pause", **payload)

            self.assertEqual("accepted", accepted["status"])
            self.assertEqual("pause_requested", accepted["state"])
            self.assertEqual(request_id, accepted["event_id"])
            self.assertEqual("dashboard", control["source"])
            self.assertEqual(request_id, control["request_id"])
            self.assertEqual("running", run["status"])
            self.assertEqual("replayed", replayed["status"])
            self.assertEqual(accepted["receipt"], replayed["receipt"])
            self.assertEqual(event_count, len(store.list_events()))

            # Lifecycle advancement makes the original precondition stale, but
            # an exact retry still returns its durable result first.
            store.update_state(PersistentAutonomyService.RUN_KEY,
                {**run, "status": "paused"}, event_type="test.run_advanced",
                event_payload={})
            stale_replay = request_autonomy_control_checked(store, "pause", **payload)
            self.assertEqual("replayed", stale_replay["status"])
            self.assertEqual(accepted["receipt"], stale_replay["receipt"])

            with self.assertRaises(AutonomyControlIdempotencyConflict):
                request_autonomy_control_checked(store, "stop", **payload)

    def test_dashboard_control_noop_has_durable_receipt_and_stop_is_only_requested(self):
        with SQLiteStore(self.db_path) as store:
            self._seed_dashboard_lifecycle(store)
            store.update_state(PersistentAutonomyService.CONTROL_KEY,
                {"command": "pause", "run_id": "run-1"},
                event_type="test.pause_seeded", event_payload={})
            noop_id = "00000000-0000-4000-8000-000000000002"
            noop = request_autonomy_control_checked(store, "pause",
                request_id=noop_id, expected_run_id="run-1", expected_status="running")
            self.assertEqual("no_op", noop["status"])
            self.assertEqual("pause_requested", noop["state"])
            self.assertEqual("running", store.get_state(PersistentAutonomyService.RUN_KEY)[0]["status"])

        # A pending resume must be replaced by pause even when the run snapshot
        # already says paused; otherwise the next lifecycle poll resumes it.
        with SQLiteStore(self.db_path) as store:
            self._seed_dashboard_lifecycle(store, status="paused")
            store.update_state(PersistentAutonomyService.CONTROL_KEY,
                {"command": "run", "run_id": "run-1"},
                event_type="test.resume_seeded", event_payload={})
            result = request_autonomy_control_checked(store, "pause",
                request_id="00000000-0000-4000-8000-000000000006",
                expected_run_id="run-1", expected_status="paused")
            self.assertEqual("accepted", result["status"])
            self.assertEqual("pause", store.get_state(PersistentAutonomyService.CONTROL_KEY)[0]["command"])

        # Symmetric pending pause is replaced by resume while the run snapshot
        # still says running.
        with SQLiteStore(self.db_path) as store:
            self._seed_dashboard_lifecycle(store, status="running")
            store.update_state(PersistentAutonomyService.CONTROL_KEY,
                {"command": "pause", "run_id": "run-1"},
                event_type="test.pause_seeded", event_payload={})
            result = request_autonomy_control_checked(store, "resume",
                request_id="00000000-0000-4000-8000-000000000007",
                expected_run_id="run-1", expected_status="running")
            self.assertEqual("accepted", result["status"])
            self.assertEqual("run", store.get_state(PersistentAutonomyService.CONTROL_KEY)[0]["command"])

        with SQLiteStore(self.db_path) as store:
            store.update_state(PersistentAutonomyService.RUN_KEY,
                {"run_id": "run-1", "status": "running"},
                event_type="test.run_seeded", event_payload={})
            store.update_state(PersistentAutonomyService.LEASE_KEY,
                {"owner": "owner-1", "run_id": "run-1",
                 "expires_at": datetime.now(timezone.utc).timestamp() + 60},
                event_type="test.lease_seeded", event_payload={})
            stopped = request_autonomy_control_checked(store, "stop",
                request_id="00000000-0000-4000-8000-000000000003",
                expected_run_id="run-1", expected_status="running")
            self.assertEqual("accepted", stopped["status"])
            self.assertEqual("stop_requested", stopped["state"])
            self.assertEqual("running", store.get_state(PersistentAutonomyService.RUN_KEY)[0]["status"])
            stop_id = "00000000-0000-4000-8000-000000000008"
            stop_replay = request_autonomy_control_checked(store, "stop",
                request_id=stop_id, expected_run_id="run-1", expected_status="running")
            store.update_state(PersistentAutonomyService.RUN_KEY,
                {"run_id": "run-1", "status": "stopped"},
                event_type="test.run_stopped", event_payload={})
            store.update_state(PersistentAutonomyService.LEASE_KEY,
                {"owner": None, "run_id": "run-1", "expires_at": 0},
                event_type="test.lease_released", event_payload={})
            self.assertEqual("replayed", request_autonomy_control_checked(store, "stop",
                request_id=stop_id, expected_run_id="run-1",
                expected_status="running")["status"])
            stop_noop = request_autonomy_control_checked(store, "stop",
                request_id="00000000-0000-4000-8000-000000000009",
                expected_run_id="run-1", expected_status="stopped")
            self.assertEqual("no_op", stop_noop["status"])
            self.assertEqual("stop_requested", stop_noop["state"])

    def test_dashboard_control_validates_request_and_lifecycle_preconditions(self):
        with SQLiteStore(self.db_path) as store:
            with self.assertRaises(AutonomyControlInvalidRequest):
                request_autonomy_control_checked(store, "pause", request_id="UPPER",
                    expected_run_id="run-1", expected_status="running")
            with self.assertRaises(AutonomyControlPreconditionFailed):
                request_autonomy_control_checked(store, "pause",
                    request_id="00000000-0000-4000-8000-000000000004",
                    expected_run_id="run-1", expected_status="running")
            self._seed_dashboard_lifecycle(store, status="faulted")
            with self.assertRaises(AutonomyControlInvalidTransition):
                request_autonomy_control_checked(store, "pause",
                    request_id="00000000-0000-4000-8000-000000000005",
                    expected_run_id="run-1", expected_status="faulted")

    def test_dashboard_commit_rejects_lease_expired_at_transaction_time(self):
        with SQLiteStore(self.db_path) as store:
            self._seed_dashboard_lifecycle(store)
            now = datetime.now(timezone.utc)
            store.update_state(PersistentAutonomyService.LEASE_KEY,
                {"owner": "owner-1", "run_id": "run-1",
                 "expires_at": now.timestamp() + 60},
                event_type="test.lease_refreshed", event_payload={})
            event_count = len(store.list_events())
            versions = {
                key: store.get_state(key)[1]
                for key in (PersistentAutonomyService.RUN_KEY,
                            PersistentAutonomyService.LEASE_KEY)
            }
            with patch.object(store, "_utc_now",
                              return_value=now + timedelta(seconds=61)):
                with self.assertRaises(AutonomyControlPreconditionFailed):
                    request_autonomy_control_checked(store, "pause",
                        request_id="00000000-0000-4000-8000-000000000010",
                        expected_run_id="run-1", expected_status="running")
            self.assertEqual(event_count, len(store.list_events()))
            self.assertEqual(versions[PersistentAutonomyService.RUN_KEY],
                             store.get_state(PersistentAutonomyService.RUN_KEY)[1])
            self.assertEqual(versions[PersistentAutonomyService.LEASE_KEY],
                             store.get_state(PersistentAutonomyService.LEASE_KEY)[1])
            self.assertIsNone(store.get_state(PersistentAutonomyService.CONTROL_KEY))
            self.assertEqual([], store.list_states(prefix="autonomy:dashboard-control-receipt:"))

    def test_pending_stop_dominates_new_pause_resume_but_not_exact_replay(self):
        with SQLiteStore(self.db_path) as store:
            self._seed_dashboard_lifecycle(store)
            request_id = "00000000-0000-4000-8000-000000000011"
            original = request_autonomy_control_checked(store, "pause",
                request_id=request_id, expected_run_id="run-1", expected_status="running")
            store.update_state(PersistentAutonomyService.CONTROL_KEY,
                {"command": "stop", "run_id": "run-1", "source": "dashboard"},
                event_type="test.stop_pending", event_payload={})
            before_events = len(store.list_events())
            self.assertEqual("replayed", request_autonomy_control_checked(store, "pause",
                request_id=request_id, expected_run_id="run-1",
                expected_status="running")["status"])
            for action, next_id in (("pause", "00000000-0000-4000-8000-000000000012"),
                                    ("resume", "00000000-0000-4000-8000-000000000013")):
                with self.assertRaises(AutonomyControlInvalidTransition):
                    request_autonomy_control_checked(store, action,
                        request_id=next_id, expected_run_id="run-1",
                        expected_status="running")
            self.assertEqual("stop", store.get_state(PersistentAutonomyService.CONTROL_KEY)[0]["command"])
            self.assertEqual(before_events, len(store.list_events()))
            self.assertEqual(original["receipt"], store.get_state(
                "autonomy:dashboard-control-receipt:" + request_id)[0])


if __name__ == "__main__":
    unittest.main()
