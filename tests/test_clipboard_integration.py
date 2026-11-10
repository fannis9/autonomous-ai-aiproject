from __future__ import annotations

import hashlib
import http.client
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from autonomous_ai.assistant_host import AssistantApplication
from autonomous_ai.clipboard import ClipboardResult
from autonomous_ai.clipboard_bridge import ClipboardBridge
from autonomous_ai.clipboard_coordinator import ClipboardCoordinator, OPERATION
from autonomous_ai.config import Settings
from autonomous_ai.goals import GoalManager, GoalStatus
from autonomous_ai.runtime import RuntimeResult
from autonomous_ai.scheduler import PersistentGoalScheduler
from autonomous_ai.store import SQLiteStore
from autonomous_ai.dashboard import DashboardServerHandle


SENTINEL = "M24B_E2E_PRIVATE_SENTINEL_秘密\nsecond line"


class RecordingFakeAdapter:
    def __init__(self):
        self.calls = []
        self.lock = threading.Lock()

    def set_text(self, text, *, action_id, confirmed, non_sensitive_attested, cancel_check=None):
        with self.lock:
            self.calls.append((text, action_id))
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return ClipboardResult(action_id, "verified", True, digest, len(text),
            len(text.encode("utf-8")), 1, 1, "complete", "2026-11-04T00:00:00+00:00",
            "2026-11-04T00:00:00+00:00")


class RecordingBridge(ClipboardBridge):
    def __init__(self, events):
        super().__init__(timeout_seconds=3.0)
        self.events = events

    def revoke(self):
        self.events.append("bridge_revoke")
        super().revoke()


class ClipboardFakeIntegrationTests(unittest.TestCase):
    def test_assistant_dashboard_http_bridge_coordinator_end_to_end(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "integration.sqlite3"
            env = {"AUTONOMOUS_AI_DB": str(database),
                "AUTONOMOUS_AI_CLOUD_ENABLED": "false",
                "AUTONOMOUS_AI_REFLECTION_ENABLED": "false",
                "AUTONOMOUS_AI_AUTONOMOUS_READONLY_GOALS": "false",
                "AUTONOMOUS_AI_MODEL_AUTORESTART": "false",
                "AUTONOMOUS_AI_PERSIST_OBSERVATIONS": "false"}
            with patch.dict(os.environ, env, clear=True):
                settings = Settings.from_env()

            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                port = reservation.getsockname()[1]

            life_id = str(uuid4())
            goal_id = f"clipboard-action-{uuid4()}"
            lifecycle_owner = "e2e-lifecycle-owner"
            runner_ready = threading.Event()
            host_stop = threading.Event()
            bridge_events = []
            bridge = RecordingBridge(bridge_events)
            adapter = RecordingFakeAdapter()
            handle_box = {}
            scheduler_errors = []

            def autonomy_runner(stop_event):
                # This connection, coordinator and scheduler all belong to the
                # same host-owned actor thread.
                with SQLiteStore(database) as store:
                    def put(key, value, event_id):
                        store.update_state(key, value, event_type="test.seed",
                            event_payload={}, expected_version=0, event_id=event_id)
                    put("autonomy:run", {"run_id": life_id, "status": "running",
                        "owner": lifecycle_owner}, "e2e:life")
                    put("autonomy:lease", {"run_id": life_id, "owner": lifecycle_owner,
                        "expires_at": time.time()+600}, "e2e:life-lease")
                    put("autonomy:control", {"command": "run"}, "e2e:life-control")
                    goals = GoalManager(store)
                    scheduler = None
                    coordinator = ClipboardCoordinator(store, lifecycle_run_id=life_id,
                        scheduler_identity=lambda: scheduler.action_approval_identity()
                            if scheduler is not None else {}, adapter=adapter,
                        host_epoch=bridge.generation,
                        current_host_epoch=bridge.current_generation)
                    bridge.bind(coordinator)

                    def run_one(goal, *, cancel_check):
                        while bridge.generation == 0 and not stop_event.is_set():
                            bridge.scheduler_sleep(0.01)
                        return RuntimeResult(goal, "stopped", 0, 0,
                            termination_reason="integration_stop")

                    scheduler = PersistentGoalScheduler(store, goals, run_one,
                        poll_interval=0.01, lease_seconds=30.0, parent_run_id=life_id,
                        sleep=bridge.scheduler_sleep)
                    runner_ready.set()
                    try:
                        return scheduler.run(wait=True, stop_event=stop_event)
                    except BaseException as error:
                        scheduler_errors.append(type(error).__name__)
                        raise
                    finally:
                        bridge.unbind()

            def dashboard_factory():
                handle = DashboardServerHandle(settings, port=port)
                handle_box["handle"] = handle
                original_shutdown = handle.shutdown
                def tracked_shutdown():
                    bridge_events.append("dashboard_shutdown")
                    original_shutdown()
                handle.shutdown = tracked_shutdown
                return handle

            def readiness_probe():
                if not runner_ready.is_set():
                    return False
                try:
                    with SQLiteStore(database) as store:
                        run = store.get_state("autonomy:run")
                        lease = store.get_state("scheduler:lease")
                        sched = store.get_state("scheduler:run")
                        return bool(run and run[0].get("status") == "running"
                            and lease and lease[0].get("owner_id")
                            and lease[0].get("parent_run_id") == life_id
                            and sched and sched[0].get("status") in {
                                "dispatching", "running", "idle", "resting"})
                except Exception:
                    return False

            app = AssistantApplication(autonomy_runner=autonomy_runner,
                readiness_probe=readiness_probe, dashboard_factory=dashboard_factory,
                clipboard_bridge=bridge, readiness_timeout=5, join_timeout=3,
                poll_interval=0.005, handler_drain_timeout=2)
            host_result = []
            host_thread = threading.Thread(target=lambda: host_result.append(
                app.run(stop_event=host_stop)), daemon=True)
            host_thread.start()
            self.assertTrue(runner_ready.wait(2), "scheduler actor did not initialize")
            deadline = time.monotonic()+5
            while "handle" not in handle_box and time.monotonic() < deadline:
                time.sleep(.005)
            self.assertIn("handle", handle_box, "Dashboard did not start")
            handle = handle_box["handle"]
            capability = handle.service.clipboard_capability
            self.assertIsNotNone(capability)

            def request(path, payload=None, *, method="POST"):
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
                headers = {"Host": f"127.0.0.1:{port}",
                    "Origin": f"http://127.0.0.1:{port}",
                    "X-Control-Token": handle.server.control_token,
                    "Content-Type": "application/json"}
                try:
                    connection.request(method, path, body=body, headers=headers)
                    response = connection.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    connection.close()

            try:
                status, prepared_goal = request("/api/clipboard/goal", {
                    "request_id": str(uuid4()), "goal_id": goal_id})
                self.assertEqual(200, status)
                self.assertEqual("paused", prepared_goal["result"]["status"])
                self.assertEqual(1, prepared_goal["result"]["max_tool_calls"])
                request_id = str(uuid4())
                status, proposal = request("/api/clipboard/proposal", {
                    "request_id": request_id, "operation": OPERATION,
                    "goal_id": goal_id, "text": SENTINEL})
                self.assertEqual(200, status)
                preview = proposal["result"]
                self.assertEqual(SENTINEL, preview["text"])
                self.assertEqual(request_id, preview["request_id"])
                confirm_body = {key: preview[key] for key in (
                    "request_id", "action_id", "goal_id", "operation", "content_sha256",
                    "content_chars", "content_utf8_bytes")}
                confirm_body.update({"confirmed": True, "non_sensitive_attested": True})
                status, confirmed = request("/api/clipboard/confirm", confirm_body)
                self.assertEqual(200, status)
                result = confirmed["result"]
                self.assertEqual("verified", result["status"])
                self.assertNotIn("text", result)
                status, repeated = request("/api/clipboard/confirm", confirm_body)
                self.assertEqual(200, status)
                self.assertEqual("verified", repeated["result"]["status"])
                status, looked_up = request("/api/clipboard/status", {"request_id": request_id})
                self.assertEqual(200, status)
                self.assertEqual("verified", looked_up["result"]["status"])
                self.assertNotIn("text", looked_up["result"])
                status, looked_up_again = request("/api/clipboard/status", {"action_id": preview["action_id"]})
                self.assertEqual(200, status)
                self.assertEqual("verified", looked_up_again["result"]["status"])
                self.assertEqual(1, len(adapter.calls))
                self.assertEqual(SENTINEL, adapter.calls[0][0])
                with SQLiteStore(database) as store:
                    goal = GoalManager(store).get(goal_id)
                    self.assertEqual(1, goal.tool_calls_used)
                    self.assertEqual(GoalStatus.COMPLETED, goal.status)
                    durable = json.dumps([store.list_states(),
                        [event.payload for event in store.list_events()]], ensure_ascii=False)
                self.assertNotIn(SENTINEL, durable)
                status, snapshot = request("/api/snapshot", method="GET")
                self.assertEqual(200, status)
                self.assertNotIn(SENTINEL, json.dumps(snapshot, ensure_ascii=False))
            finally:
                host_stop.set()
                host_thread.join(6)
            self.assertFalse(host_thread.is_alive())
            self.assertEqual([], scheduler_errors)
            self.assertTrue(host_result)
            self.assertIn("bridge_revoke", bridge_events)
            self.assertLess(bridge_events.index("bridge_revoke"),
                            bridge_events.index("dashboard_shutdown"))
            with SQLiteStore(database) as store:
                after_stop = json.dumps([store.list_states(),
                    [event.payload for event in store.list_events()]], ensure_ascii=False)
            self.assertNotIn(SENTINEL, after_stop)


if __name__ == "__main__":
    unittest.main()
