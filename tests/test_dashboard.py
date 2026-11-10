"""Tests for the local-only control dashboard and its write boundary."""

import json
import io
import os
import re
import http.client
import socket
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

from autonomous_ai.config import Settings
from autonomous_ai.dashboard import (DashboardActionError, DashboardHTTPServer,
                                    DashboardHandler, DashboardServerHandle, DashboardService,
                                    _constant_time_token_matches,
                                    serve_dashboard)
from autonomous_ai.goals import GoalManager, GoalStatus
from autonomous_ai.store import SQLiteStore
from autonomous_ai.supervisor import PersistentSupervisor


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "dashboard.sqlite3"
        with patch.dict(os.environ, {"AUTONOMOUS_AI_DB": str(self.db_path)}, clear=True):
            self.settings = Settings.from_env()

    def tearDown(self):
        self.temp.cleanup()

    def seed_verified_note(self, *, content="M20_PRIVATE_NOTE_BODY\n<script>alert(1)</script>", filename="verified.md"):
        import hashlib
        from autonomous_ai.notes import NotesRepository
        note_id = str(uuid4())
        root = self.db_path.parent / "notes"
        root.mkdir(exist_ok=True)
        (root / filename).write_bytes(content.encode("utf-8"))
        with SQLiteStore(self.db_path) as store:
            metadata = {"schema_version": 1, "note_id": note_id, "filename": filename,
                "directory_id": NotesRepository(store, root).directory_id,
                "content_chars": len(content), "content_utf8_bytes": len(content.encode("utf-8")),
                "content_sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                "status": "verified", "created_at": datetime.now(timezone.utc).isoformat()}
            store.update_state(f"note:{note_id}", metadata, event_type="test.note_metadata", event_payload={})
        return note_id, content, metadata

    def test_notes_catalog_reopens_verified_metadata_without_content(self):
        note_id, content, metadata = self.seed_verified_note()
        first = DashboardService(self.settings).snapshot()
        reopened = DashboardService(self.settings).snapshot()
        self.assertEqual([{**metadata, "verified": True}], reopened["notes"])
        self.assertEqual(first["notes"], reopened["notes"])
        self.assertNotIn(content, json.dumps(reopened))
        self.assertNotIn("M20_PRIVATE_NOTE_BODY", json.dumps(reopened))
        self.assertNotIn("content", reopened["notes"][0])
        # Catalog is bounded even when the repository has more verified records.
        with SQLiteStore(self.db_path) as store:
            for _ in range(51):
                extra_id = str(uuid4())
                store.update_state(f"note:{extra_id}", {**metadata, "note_id": extra_id},
                                   event_type="test.note_metadata", event_payload={})
        self.assertEqual(50, len(DashboardService(self.settings).snapshot()["notes"]))
        (self.db_path.parent / "notes" / metadata["filename"]).write_text("changed", encoding="utf-8")
        self.assertEqual([], DashboardService(self.settings).snapshot()["notes"])

    def test_notes_read_raw_http_auth_exact_body_known_id_and_file_verification(self):
        note_id, content, metadata = self.seed_verified_note()
        service = DashboardService(self.settings)
        service.action = Mock(side_effect=AssertionError("read cannot execute a control action"))
        server = DashboardHTTPServer(("127.0.0.1", 0), service)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_port
        headers = [("Host", f"127.0.0.1:{port}"), ("Origin", f"http://127.0.0.1:{port}"),
                   ("X-Control-Token", server.control_token), ("Content-Type", "application/json")]
        body = json.dumps({"note_id": note_id}).encode()

        def request(raw=body, *, fields=None, method="POST", path="/api/notes/read"):
            fields = headers + [("Content-Length", str(len(raw)))] if fields is None else fields
            wire = (f"{method} {path} HTTP/1.1\r\n" +
                    "".join(f"{key}: {value}\r\n" for key, value in fields) +
                    "Connection: close\r\n\r\n").encode() + raw
            with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
                client.settimeout(7)
                client.sendall(wire)
                chunks = []
                while True:
                    try: chunk = client.recv(8192)
                    except ConnectionResetError: break
                    if not chunk: break
                    chunks.append(chunk)
            head, payload = b"".join(chunks).split(b"\r\n\r\n", 1)
            return int(head.split()[1]), head, payload

        try:
            status, head, payload = request()
            self.assertEqual(200, status)
            self.assertIn(b"Cache-Control: no-store", head)
            self.assertEqual({"note_id": note_id, "filename": metadata["filename"], "content": content,
                              "content_sha256": metadata["content_sha256"], "verified": True},
                             json.loads(payload)["result"])
            for field in ("Host", "Origin", "X-Control-Token"):
                for variant in ([(key, value) for key, value in headers if key != field],
                                headers + [(field, dict(headers)[field])],
                                [(key, "wrong" if key == field else value) for key, value in headers]):
                    status, _, payload = request(fields=variant + [("Content-Length", str(len(body)))])
                    self.assertEqual(403, status, field)
                    self.assertNotIn(b"M20_PRIVATE_NOTE_BODY", payload)
            invalid_bodies = [b'{"note_id":"' + note_id.encode() + b'","note_id":"' + note_id.encode() + b'"}',
                json.dumps({"note_id": note_id, "filename": "verified.md"}).encode(),
                b'{"note_id":"../verified.md"}', b'{"note_id":true}', b'{"note_id":NaN}', b'[]']
            for raw in invalid_bodies:
                self.assertEqual(400, request(raw)[0])
            for extra in ([("Content-Length", str(len(body)))], [("Transfer-Encoding", "chunked")],
                          [("Content-Type", "application/json")]):
                self.assertEqual(400, request(fields=headers + [("Content-Length", str(len(body)))] + extra)[0])
            self.assertEqual(413, request(b"x" * 1025)[0])
            self.assertEqual(405, request(method="GET")[0])
            self.assertEqual(405, request(method="OPTIONS")[0])
            self.assertEqual(404, request(path="/api/notes/read?note_id=" + note_id)[0])
            for options in ({"method": "POST M20_PRIVATE_NOTE_BODY"},
                            {"path": "/api/notes/read?M20_PRIVATE_NOTE_BODY=" + "x" * 2048},
                            {"fields": headers + [("Content-Length", str(len(body))), ("X-Long", "x" * 2048)]}):
                status, _, payload = request(**options)
                self.assertGreaterEqual(status, 400)
                self.assertNotIn(b"M20_PRIVATE_NOTE_BODY", payload)
                self.assertNotIn(b"<!DOCTYPE", payload)
            # Merely placing a file in notes never grants read authority.
            (self.db_path.parent / "notes" / "unregistered.md").write_text("UNREGISTERED_SECRET")
            status, _, payload = request(json.dumps({"note_id": str(uuid4())}).encode())
            self.assertEqual(404, status)
            self.assertEqual("notes_unknown", json.loads(payload)["error"]["code"])
            self.assertNotIn(b"UNREGISTERED_SECRET", payload)
            (self.db_path.parent / "notes" / metadata["filename"]).write_text("TAMPERED_SECRET")
            status, _, payload = request()
            self.assertEqual(409, status)
            self.assertEqual("notes_modified", json.loads(payload)["error"]["code"])
            self.assertNotIn(b"TAMPERED_SECRET", payload)
            self.assertNotIn(str(self.db_path.parent).encode(), payload)
            self.assertEqual(0, service.action.call_count)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2); service.close()

    @staticmethod
    def confirmed_goal_create(service, body, *, confirmed=True):
        preview_fields = {key: body[key] for key in (
            "request_id", "goal_id", "title", "kind", "priority",
            "max_cycles", "max_tool_calls", "deadline_at")}
        preview = service.action({"action": "goal_create_preview", **preview_fields})
        return {**body, "confirmation_token": preview["confirmation_token"],
                "confirmed": confirmed}

    def seed_lifecycle(self, *, status="running", control=None, lease_active=True):
        run_id = str(uuid4())
        with SQLiteStore(self.db_path) as store:
            store.update_state("autonomy:run", {"run_id": run_id, "status": status,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "workers": {"scheduler": {"status": "running"}}},
                event_type="test.lifecycle", event_payload={})
            store.update_state("autonomy:lease", {"owner": "test-owner" if lease_active else None,
                "run_id": run_id, "expires_at": time.time() + 600 if lease_active else 0},
                event_type="test.lifecycle", event_payload={})
            if control:
                store.update_state("autonomy:control", {"command": control,
                    "run_id": run_id, "requested_at": datetime.now(timezone.utc).isoformat()},
                    event_type="test.lifecycle", event_payload={})
        return run_id

    def seed_action_approval(self, suffix="one", *, note=False):
        import hashlib
        from uuid import uuid4
        from autonomous_ai.action_approval import ActionApprovalService
        from autonomous_ai.goals import GoalKind, GoalStatus

        lifecycle_run_id = "m18c-lifecycle-run"
        lifecycle_owner = "m18c-private-lifecycle-owner"
        scheduler_run_id = "m18c-scheduler-run"
        scheduler_owner = "m18c-private-scheduler-owner"
        expires_at = time.time() + 600
        with SQLiteStore(self.db_path) as store:
            initial = {
                "autonomy:run": {"run_id": lifecycle_run_id, "status": "running"},
                "autonomy:lease": {"run_id": lifecycle_run_id, "owner": lifecycle_owner,
                                   "expires_at": expires_at},
                "autonomy:control": {"command": "run"},
                "scheduler:run": {"run_id": scheduler_run_id, "status": "dispatching"},
                "scheduler:lease": {"run_id": scheduler_run_id, "owner_id": scheduler_owner,
                                    "parent_run_id": lifecycle_run_id, "expires_at": expires_at},
                "scheduler:control": {"command": "run"},
            }
            for key, value in initial.items():
                if store.get_state(key) is None:
                    store.update_state(key, value, event_type="test.action_approval_seeded",
                                       event_payload={})
            goals = GoalManager(store)
            goal = goals.create(f"m18c-goal-{suffix}", f"M18C PRIVATE GOAL TITLE {suffix}",
                                max_cycles=3, max_tool_calls=1,
                                kind=GoalKind.NOTE if note else GoalKind.USER_TASK)
            goal = goals.transition(goal.goal_id, GoalStatus.IN_PROGRESS,
                                    command_id=f"m18c-start-{suffix}")

            class FakeSetValueTool:
                name = "desktop_set_value"
                def __init__(self): self.calls = []
                def approval_safe_projection(self, arguments):
                    return {
                        "schema_version": 1, "operation": self.name,
                        "window_fingerprint": arguments["window_fingerprint"],
                        "automation_id_sha256": hashlib.sha256(arguments["automation_id"].encode()).hexdigest(),
                        "name_sha256": hashlib.sha256(arguments["name"].encode()).hexdigest(),
                        "value_chars": len(arguments["value"]),
                        "value_sha256": hashlib.sha256(arguments["value"].encode()).hexdigest(),
                    }
                def execute(self, arguments, **_kwargs):
                    self.calls.append(dict(arguments))

            tool = FakeSetValueTool()
            arguments = {"window_fingerprint": "0123456789abcdef",
                         "automation_id": f"private-automation-{suffix}",
                         "name": f"private-name-{suffix}",
                         "value": f"M18C_PRIVATE_VALUE_{suffix}"}
            if note:
                from autonomous_ai.notes import WorkspaceCreateNoteTool
                tool = WorkspaceCreateNoteTool(store, self.db_path.parent / "notes")
                arguments = {"filename": "approved.md", "content": "M20_UNEXECUTED_PRIVATE_BODY"}
            identity = lambda: {"run_id": scheduler_run_id, "owner_id": scheduler_owner,
                                "parent_run_id": lifecycle_run_id}
            binding = ActionApprovalService(store, goals, identity).propose(
                goal, str(uuid4()), tool, arguments, cycle=1)
        return binding, tool, arguments

    def test_snapshot_is_bounded_and_never_contains_event_payloads(self):
        secret = "raw observation must not reach dashboard"
        with SQLiteStore(self.db_path) as store:
            store.append_event("test.private", {"raw_text": secret})
            GoalManager(store).create("review", "Review workspace", max_tool_calls=0)
        snapshot = DashboardService(self.settings).snapshot()
        encoded = json.dumps(snapshot, ensure_ascii=False)
        self.assertNotIn(secret, encoded)
        self.assertNotIn("raw_text", encoded)
        self.assertEqual(1, snapshot["metrics"]["goal_count"])
        self.assertIn("test.private", [event["event_type"] for event in snapshot["events"]])
        self.assertEqual("not_configured", snapshot["model_live"]["status"])
        self.assertEqual(1, snapshot["schema_version"])
        self.assertIn("storage", snapshot)

    def test_runtime_health_uses_persisted_model_probe_without_dashboard_network_call(self):
        from dataclasses import replace
        from autonomous_ai.model_health import HTTPModelHealthProbe

        settings = replace(self.settings, model_url="https://private-model.example/v1?token=DO_NOT_EXPOSE",
                           model_name="safe-model", model_api_key="PRIVATE_API_KEY")
        with patch.object(HTTPModelHealthProbe, "__call__", side_effect=AssertionError("network probe forbidden")):
            snapshot = DashboardService(settings).snapshot()
        self.assertEqual("unknown", snapshot["model_live"]["status"])
        self.assertEqual("remote", snapshot["model_live"]["endpoint_scope"])
        self.assertEqual("https", snapshot["model_live"]["endpoint_scheme"])
        self.assertEqual("no_persisted_check", snapshot["model_live"]["health_source"])
        self.assertTrue(snapshot["model_live"]["stale"])
        serialized = json.dumps(snapshot, ensure_ascii=False)
        for forbidden in ("private-model.example", "DO_NOT_EXPOSE", "PRIVATE_API_KEY"):
            self.assertNotIn(forbidden, serialized)

    def test_runtime_health_projects_activity_errors_budgets_approvals_and_event_cursor(self):
        from dataclasses import replace

        _binding, _tool, _arguments = self.seed_action_approval("health")
        now = datetime.now(timezone.utc)
        fresh = now.isoformat()
        earlier = (now - timedelta(seconds=22)).isoformat()
        with SQLiteStore(self.db_path) as store:
            goal = GoalManager(store).get("m18c-goal-health")
            for key, value in {
                "autonomy:run": {"run_id": "runtime-health-run", "status": "running",
                    "updated_at": fresh, "workers": {"scheduler": "running"}},
                "autonomy:lease": {"run_id": "runtime-health-run", "owner": "PRIVATE_OWNER",
                    "heartbeat_at": fresh, "expires_at": time.time() + 300},
                "scheduler:run": {"run_id": "scheduler-health-run", "status": "dispatching",
                    "current_goal_id": goal.goal_id, "updated_at": fresh},
                "scheduler:lease": {"run_id": "scheduler-health-run", "owner_id": "PRIVATE_OWNER",
                    "heartbeat_at": fresh, "expires_at": time.time() + 300},
                "scheduler:checkpoint": {"run_id": "scheduler-health-run", "goal_id": goal.goal_id,
                    "completed_at": earlier, "result": {"status": "failed", "cycles_used": 2,
                    "tool_calls_used": 1, "termination_reason": "max_cycles",
                    "private_summary": "MODEL RESPONSE BODY"}},
                "supervisor:run": {"run_id": "supervisor-health-run", "status": "monitoring",
                    "reason": "local_analysis_failed", "updated_at": earlier},
                "supervisor:checkpoint": {"status": "analysis_failed", "last_error_type": "ModelError",
                    "private_response": "MODEL RESPONSE BODY"},
                "model-health:local": {"status": "healthy", "checked_at": fresh,
                    "error_code": None, "restart_enabled": False, "restart_count": 0},
            }.items():
                store.update_state(key, value, event_type="test.runtime_health", event_payload={})

        settings = replace(self.settings, model_url="http://127.0.0.1:12345/v1",
                           model_name="safe-model")
        snapshot = DashboardService(settings).snapshot()
        health = snapshot["runtime_health"]
        self.assertEqual("active", health["components"]["scheduler"]["activity"])
        self.assertEqual("active", health["components"]["runtime"]["activity"])
        self.assertEqual("stale", health["components"]["supervisor"]["activity"])
        self.assertEqual("ModelError", health["last_error"]["error_type"])
        self.assertEqual("supervisor", health["last_error"]["component"])
        self.assertEqual(1, health["pending_action_approvals"])
        self.assertEqual(goal.goal_id, health["current_target"]["goal_id"])
        self.assertEqual(3, health["current_target"]["cycles_budget"])
        self.assertEqual(3, health["current_target"]["cycles_remaining"])
        self.assertEqual(1, health["current_target"]["tool_calls_budget"])
        self.assertEqual(1, health["current_target"]["tool_calls_remaining"])
        self.assertEqual(goal.goal_id, health["last_target"]["goal_id"])
        self.assertGreater(health["latest_event_sequence"], 0)
        self.assertIsNotNone(health["data_updated_at"])
        stale_heartbeat = (now - timedelta(seconds=100)).isoformat()
        stale_component = DashboardService._component_activity(
            {"status": "running", "updated_at": stale_heartbeat},
            {"active": True, "heartbeat_at": stale_heartbeat,
             "expires_at": (now + timedelta(seconds=10)).timestamp()}, now=now)
        self.assertEqual("stale", stale_component["activity"])
        serialized = json.dumps(snapshot, ensure_ascii=False)
        health_serialized = json.dumps(health, ensure_ascii=False)
        self.assertNotIn("PRIVATE_OWNER", health_serialized)
        for forbidden in ("MODEL RESPONSE BODY", "private_response", "127.0.0.1"):
            self.assertNotIn(forbidden, serialized)

    def test_snapshot_module_catalog_is_fixed_safe_and_uses_existing_lifecycle_view(self):
        class FakeAdapter:
            transport_model_selector = "private-selector"
            public_model_id = "local"
            def generate(self, *_args, **_kwargs):
                return "unused"

        disabled = DashboardService(self.settings)
        disabled_snapshot = disabled.snapshot()
        self.assertEqual([{"module_id": "conversation", "module_version": "1.0.0",
                           "module_type": "built_in", "enabled": False,
                           "readiness": "disabled", "lifecycle_owner": "dashboard_process"}],
                         disabled_snapshot["modules"])
        self.assertEqual(1, disabled_snapshot["schema_version"])
        self.assertIn("lifecycle", disabled_snapshot)
        self.assertIn("capabilities", disabled_snapshot)

        adapter = FakeAdapter()
        service = DashboardService(self.settings, conversation_adapter=adapter)
        try:
            for status, readiness in (("running", "available"), ("stopped", "waiting_for_lifecycle"),
                                      (None, "waiting_for_lifecycle")):
                if status is not None:
                    self.seed_lifecycle(status=status)
                snapshot = service.snapshot()
                row = snapshot["modules"][0]
                self.assertEqual({"module_id", "module_version", "module_type", "enabled",
                                  "readiness", "lifecycle_owner"}, set(row))
                self.assertTrue(row["enabled"])
                self.assertEqual(readiness, row["readiness"])
                self.assertEqual(1, len(snapshot["modules"]))
                encoded = json.dumps(snapshot)
                for forbidden in ("private-selector", "transport_model_selector",
                                  "transcript", "request_body", "session_id", str(self.db_path)):
                    self.assertNotIn(forbidden, encoded)
                self.assertIsNone(snapshot["model_live"]["endpoint_scheme"])
                self.assertNotIn("AUTONOMOUS_AI_MODEL_URL", encoded)
        finally:
            service.close()

        static = Path(__file__).resolve().parents[1] / "autonomous_ai" / "dashboard_static"
        app_js = (static / "app.js").read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", app_js)
        self.assertNotIn("localStorage", app_js)
        self.assertNotIn("sessionStorage", app_js)
        self.assertIn('id="module-catalog"', (static / "index.html").read_text(encoding="utf-8"))

    def test_snapshot_exposes_only_bounded_safe_pending_action_approval_projection(self):
        import dataclasses
        from uuid import uuid4

        binding, _tool, arguments = self.seed_action_approval()
        service = DashboardService(self.settings)
        snapshot = service.snapshot()
        rows = snapshot["pending_action_approvals"]
        self.assertEqual(1, len(rows))
        row = rows[0]
        self.assertEqual({"action_id", "goal_id", "goal_version", "goal_status", "tool",
                          "arguments_sha256", "safe_projection", "proposed_at"}, set(row))
        self.assertEqual("in_progress", row["goal_status"])
        self.assertEqual({"schema_version", "operation", "window_fingerprint",
                          "automation_id_sha256", "name_sha256", "value_chars", "value_sha256"},
                         set(row["safe_projection"]))
        encoded = json.dumps(snapshot, ensure_ascii=False)
        for private in (arguments["value"], arguments["automation_id"], arguments["name"],
                        "M18C PRIVATE GOAL TITLE"):
            self.assertNotIn(private, encoded)
        safe_row = json.dumps(rows, ensure_ascii=False)
        self.assertNotIn("m18c-private-lifecycle-owner", safe_row)
        self.assertNotIn("m18c-private-scheduler-owner", safe_row)
        self.assertNotIn("scheduler_owner_id", safe_row)
        self.assertNotIn("lifecycle_owner", safe_row)
        self.assertEqual(0, snapshot["metrics"]["pending_action_reviews"])

        binding_data = dataclasses.asdict(binding)
        proposals = []
        for index in range(51):
            action_id = str(uuid4())
            current_binding = {**binding_data, "action_id": action_id}
            proposal = {"action_id": action_id, "binding": current_binding,
                        "safe_projection": row["safe_projection"], "status": "pending",
                        "proposed_at": row["proposed_at"]}
            proposals.append((f"action-approval:{action_id}", proposal, 1))
        mocked_store = Mock()
        mocked_store.list_states.return_value = proposals
        bounded = DashboardService._pending_action_approval_views(mocked_store)
        self.assertEqual(50, len(bounded))
        self.assertEqual(51, DashboardService._pending_action_approval_count(mocked_store))

    def test_note_goal_signed_confirmation_and_note_approval_do_not_create_files(self):
        from autonomous_ai.goals import GoalKind
        service = DashboardService(self.settings)
        instruction = '把“保留这段用户原文”保存到新的笔记中'
        goal_body = {"action": "goal_create", "request_id": str(uuid4()),
                     "goal_id": "m20-note-form", "title": instruction, "kind": "note", "priority": 80,
                     "max_cycles": 5, "max_tool_calls": 1, "deadline_at": None}
        confirmed = self.confirmed_goal_create(service, goal_body)
        self.assertFalse((self.db_path.parent / "notes").exists())
        self.assertEqual("accepted", service.action(confirmed)["status"])
        with SQLiteStore(self.db_path) as store:
            goal = GoalManager(store).get(goal_body["goal_id"])
        self.assertEqual(GoalKind.NOTE, goal.kind)
        self.assertEqual(instruction, goal.title, "user task titles still persist under the goal contract")
        binding, _tool, arguments = self.seed_action_approval("note", note=True)
        snapshot = service.snapshot()
        row = snapshot["pending_action_approvals"][0]
        self.assertEqual("workspace_create_note", row["tool"])
        self.assertEqual(arguments["filename"], row["safe_projection"]["filename"])
        self.assertEqual("project_notes", row["safe_projection"]["directory"])
        self.assertNotIn(arguments["content"], json.dumps(snapshot))
        self.assertFalse((self.db_path.parent / "notes").exists())
        server = DashboardHTTPServer(("127.0.0.1", 0), service)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            request_id = str(uuid4())
            payload = {"decision": "approve", "request_id": request_id, "action_id": binding.action_id,
                "goal_id": binding.goal_id, "goal_version": binding.goal_version, "goal_status": binding.goal_status,
                "tool": binding.tool, "arguments_sha256": binding.arguments_sha256,
                "confirmation": f"APPROVE action {binding.action_id}"}
            def send(value):
                client = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                try:
                    client.request("POST", "/api/actions/decision", json.dumps(value), headers={
                        "Origin": f"http://127.0.0.1:{server.server_port}", "X-Control-Token": server.control_token,
                        "Content-Type": "application/json"})
                    response = client.getresponse()
                    return response.status, json.loads(response.read())
                finally: client.close()
            status, result = send(payload)
            self.assertEqual(200, status)
            self.assertEqual("accepted", result["result"]["status"])
            self.assertFalse((self.db_path.parent / "notes").exists(), "acceptance alone never executes the tool")
            outcome = service.snapshot()["recent_action_outcomes"][0]
            self.assertEqual("accepted", outcome["decision_status"])
            self.assertEqual("awaiting_confirmation", outcome["status"])
            self.assertEqual(arguments["filename"], outcome["safe_projection"]["filename"])
            self.assertEqual([], service.snapshot()["notes"])
            self.assertEqual(200, send(payload)[0], "exact replay uses the same receipt")
            self.assertEqual(409, send({**payload, "tool": "desktop_set_value"})[0])
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2); service.close()

    def test_snapshot_projects_recent_action_outcomes_with_fixed_safe_fields(self):
        from uuid import uuid4

        digest = "a" * 64
        fingerprint = "0123456789abcdef"
        now = datetime.now(timezone.utc)
        earlier = (now - timedelta(seconds=30)).isoformat()
        fixtures = [
            ("waiting", "waiting_for_target", "accepted", {
                "wait_started_at": now.isoformat(),
                "wait_deadline_at": (now + timedelta(seconds=20)).isoformat()}),
            ("verified", "verified", "verified", {
                "result_sha256": "b" * 64}),
            ("uncertain", "uncertain", "uncertain", {"error_code": "helper_timeout"}),
            ("unexecutable", "approval_unexecutable", "unexecutable",
             {"error_code": "foreground_wait_unavailable"}),
        ]
        expected_ids = {}
        with SQLiteStore(self.db_path) as store:
            for suffix, runtime_status, proposal_status, extra in fixtures:
                goal_id = f"m18i-{suffix}"
                action_id = str(uuid4())
                expected_ids[suffix] = action_id
                last_action = {"action_id": action_id, "tool": "desktop_set_value",
                    "arguments_sha256": digest, "status": runtime_status, **extra,
                    "arguments": {"value": "PRIVATE_ACTION_VALUE"},
                    "automation_id": "PRIVATE_SELECTOR", "observation": "PRIVATE_OBSERVATION"}
                runtime_state = {"goal_id": goal_id, "last_action": last_action,
                    "last_error": "PRIVATE_MODEL_RESPONSE"}
                binding = {"goal_id": goal_id, "action_id": action_id,
                    "tool": "desktop_set_value", "arguments_sha256": digest}
                projection = {"schema_version": 1, "operation": "desktop_set_value",
                    "window_fingerprint": fingerprint, "automation_id_sha256": "c" * 64,
                    "name_sha256": "d" * 64, "value_chars": 12, "value_sha256": "e" * 64}
                proposal = {"action_id": action_id, "binding": binding,
                    "safe_projection": projection, "status": proposal_status,
                    "verified_at": earlier, "resolved_at": earlier}
                store.update_state(f"runtime:{goal_id}", runtime_state,
                    event_type="test.m18i_runtime_state", event_payload={})
                store.update_state(f"action-approval:{action_id}", proposal,
                    event_type="test.m18i_approval_state", event_payload={})

        snapshot = DashboardService(self.settings).snapshot()
        outcomes = snapshot["recent_action_outcomes"]
        by_status = {row["status"]: row for row in outcomes}
        self.assertEqual({"waiting_for_target", "verified", "uncertain", "approval_unexecutable"},
                         set(by_status))
        self.assertEqual(expected_ids["waiting"], by_status["waiting_for_target"]["action_id"])
        self.assertEqual("accepted", by_status["waiting_for_target"]["decision_status"])
        self.assertEqual(fingerprint, by_status["waiting_for_target"]["window_fingerprint"])
        self.assertEqual(now.isoformat(), by_status["waiting_for_target"]["wait_started_at"])
        self.assertEqual(now.isoformat(), by_status["waiting_for_target"]["occurred_at"])
        self.assertEqual((now + timedelta(seconds=20)).isoformat(),
                         by_status["waiting_for_target"]["wait_deadline_at"])
        self.assertEqual("b" * 64, by_status["verified"]["result_sha256"])
        self.assertEqual("helper_timeout", by_status["uncertain"]["error_code"])
        self.assertEqual("unexecutable", by_status["approval_unexecutable"]["decision_status"])
        self.assertEqual("foreground_wait_unavailable", by_status["approval_unexecutable"]["error_code"])
        self.assertEqual({"action_id", "goal_id", "tool", "status", "decision_status",
                          "arguments_sha256", "result_sha256", "window_fingerprint", "error_code",
                          "wait_started_at", "wait_deadline_at", "occurred_at"}, set(outcomes[0]))
        serialized = json.dumps(snapshot, ensure_ascii=False)
        for forbidden in ("PRIVATE_ACTION_VALUE", "PRIVATE_SELECTOR", "PRIVATE_OBSERVATION",
                          "PRIVATE_MODEL_RESPONSE"):
            self.assertNotIn(forbidden, serialized)

    def test_action_approval_decision_raw_http_security_binding_replay_and_deny(self):
        from uuid import uuid4

        approve_binding, approve_tool, approve_args = self.seed_action_approval("approve")
        deny_binding, deny_tool, deny_args = self.seed_action_approval("deny")
        service = DashboardService(self.settings)
        service.action = Mock(side_effect=AssertionError("dedicated route must not use /api/action"))
        server = DashboardHTTPServer(("127.0.0.1", 0), service)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_port
        base_headers = [
            ("Host", f"127.0.0.1:{port}"),
            ("Origin", f"http://127.0.0.1:{port}"),
            ("X-Control-Token", server.control_token),
            ("Content-Type", "application/json"),
        ]

        def raw_request(method="POST", path="/api/actions/decision", *, headers=None, body=b""):
            fields = (base_headers + [("Content-Length", str(len(body)))] if headers is None else headers)
            fields = fields + [("Connection", "close")]
            request = (f"{method} {path} HTTP/1.1\r\n" +
                       "".join(f"{name}: {value}\r\n" for name, value in fields) +
                       "\r\n").encode("ascii") + body
            with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
                client.settimeout(7)
                client.sendall(request)
                chunks = []
                while True:
                    try:
                        chunk = client.recv(8192)
                    except ConnectionResetError:
                        break
                    if not chunk:
                        break
                    chunks.append(chunk)
            response = b"".join(chunks)
            head, payload = response.split(b"\r\n\r\n", 1)
            lines = head.decode("latin1").split("\r\n")
            response_headers = {}
            for line in lines[1:]:
                name, value = line.split(":", 1)
                response_headers[name.lower()] = value.strip()
            return int(lines[0].split()[1]), response_headers, payload

        def decision_body(binding, decision, request_id=None):
            return {"decision": decision, "request_id": request_id or str(uuid4()),
                    "action_id": binding.action_id, "goal_id": binding.goal_id,
                    "goal_version": binding.goal_version, "goal_status": binding.goal_status,
                    "tool": binding.tool, "arguments_sha256": binding.arguments_sha256,
                    "confirmation": f"{decision.upper()} action {binding.action_id}"}

        def send(value, *, body=None, headers=None):
            raw = (json.dumps(value, separators=(",", ":")).encode("utf-8")
                   if body is None else body)
            fields = (base_headers + [("Content-Length", str(len(raw)))]
                      if headers is None else headers)
            return raw_request(headers=fields, body=raw)

        def assert_error(result, status, code):
            self.assertEqual(status, result[0])
            self.assertEqual({"ok": False, "error": code}, json.loads(result[2].decode("utf-8")))

        try:
            request_id = str(uuid4())
            valid = decision_body(approve_binding, "approve", request_id)
            valid_bytes = json.dumps(valid, separators=(",", ":")).encode("utf-8")

            auth_cases = [
                [item for item in base_headers if item[0] != "Host"],
                [("Host", "localhost:" + str(port)), *base_headers[1:]],
                [*base_headers, ("Host", f"127.0.0.1:{port}")],
                [item for item in base_headers if item[0] != "Origin"],
                [*base_headers, ("Origin", f"http://127.0.0.1:{port}")],
                [*base_headers, ("X-Control-Token", "wrong")],
                [item for item in base_headers if item[0] != "X-Control-Token"],
            ]
            for headers in auth_cases:
                assert_error(raw_request(headers=headers + [("Content-Length", str(len(valid_bytes)))],
                                         body=valid_bytes), 403, "control_request_rejected")

            assert_error(raw_request("GET", body=b""), 404, "not_found")
            assert_error(raw_request("PUT", body=valid_bytes), 404, "not_found")
            assert_error(raw_request("POST", "/api/actions/decision?x=1", body=valid_bytes),
                         404, "not_found")
            assert_error(raw_request("POST", "/api/actions/decision/", body=valid_bytes),
                         404, "not_found")

            malformed = [
                (valid, {"extra": True}),
                ({**valid, "decision": "execute"}, {}),
                ({**valid, "confirmation": "wrong"}, {}),
            ]
            for value, extra in malformed:
                assert_error(send({**value, **extra}), 400, "invalid_request")
            duplicate_key_body = (b'{"decision":"approve","decision":"deny",' +
                json.dumps({key: value for key, value in valid.items() if key != "decision"},
                           separators=(",", ":")).encode() [1:])
            assert_error(send(valid, body=duplicate_key_body), 400, "invalid_request")

            for field, replacement in (
                ("goal_id", "different-goal"),
                ("goal_version", approve_binding.goal_version + 1),
                ("goal_status", "paused"),
                ("tool", "another_tool"),
                ("arguments_sha256", "0" * 64),
            ):
                tampered = {**valid, field: replacement}
                assert_error(send(tampered), 409, "state_conflict")
            with SQLiteStore(self.db_path) as store:
                self.assertEqual("pending", store.get_state(f"action-approval:{approve_binding.action_id}")[0]["status"])

            framing_cases = [
                base_headers + [("Content-Length", "0")],
                base_headers + [("Content-Length", str(len(valid_bytes)))] * 2,
                base_headers + [("Content-Length", str(len(valid_bytes))), ("Content-Length", "1")],
                base_headers + [("Content-Length", "0" + str(len(valid_bytes)))],
                base_headers + [("Content-Length", str(len(valid_bytes)) + "," + str(len(valid_bytes)))],
                base_headers + [("Content-Length", str(len(valid_bytes))), ("Transfer-Encoding", "chunked")],
                base_headers + [("Transfer-Encoding", "chunked")],
                base_headers + [("Content-Type", "application/json"),
                                ("Content-Length", str(len(valid_bytes)))],
            ]
            for headers in framing_cases:
                assert_error(raw_request(headers=headers, body=valid_bytes), 400, "invalid_request")
            assert_error(raw_request(headers=base_headers, body=valid_bytes), 400, "invalid_request")
            oversized = b" " * 4097
            assert_error(raw_request(headers=base_headers + [("Content-Length", str(len(oversized)))],
                                     body=oversized), 413, "request_too_large")

            success = send(valid)
            self.assertEqual(200, success[0])
            self.assertEqual("no-store", success[1]["cache-control"])
            result = json.loads(success[2].decode("utf-8"))["result"]
            self.assertEqual({"request_id", "action_id", "goal_id", "decision", "status",
                              "receipt_id", "event_id"}, set(result))
            self.assertEqual("accepted", result["status"])
            for secret in (approve_args["value"], approve_args["automation_id"], approve_args["name"],
                           "m18c-private-lifecycle-owner", "m18c-private-scheduler-owner"):
                self.assertNotIn(secret, success[2].decode("utf-8"))
            with SQLiteStore(self.db_path) as store:
                sequence_after_approve = store.latest_event_sequence()
                self.assertEqual("accepted", store.get_state(
                    f"action-approval:{approve_binding.action_id}")[0]["status"])

            replay = send(valid)
            self.assertEqual(200, replay[0])
            self.assertEqual(result, json.loads(replay[2].decode("utf-8"))["result"])
            with SQLiteStore(self.db_path) as store:
                self.assertEqual(sequence_after_approve, store.latest_event_sequence())
            conflict = send(decision_body(approve_binding, "deny", request_id))
            assert_error(conflict, 409, "idempotency_conflict")

            denied_body = decision_body(deny_binding, "deny")
            denied = send(denied_body)
            self.assertEqual(200, denied[0])
            self.assertEqual("denied", json.loads(denied[2].decode("utf-8"))["result"]["status"])
            self.assertEqual([], approve_tool.calls)
            self.assertEqual([], deny_tool.calls)
            service.action.assert_not_called()

            snapshot_response = raw_request("GET", "/api/snapshot", body=b"")
            self.assertEqual(200, snapshot_response[0])
            snapshot_text = snapshot_response[2].decode("utf-8")
            self.assertNotIn(approve_args["value"], snapshot_text)
            self.assertNotIn(deny_args["value"], snapshot_text)
            self.assertNotIn("M18C PRIVATE GOAL TITLE", snapshot_text)
            self.assertEqual([], json.loads(snapshot_text)["pending_action_approvals"])
            page = raw_request("GET", "/", body=b"")[2].decode("utf-8")
            self.assertNotIn(approve_args["value"], page)
            self.assertNotIn("m18c-private-lifecycle-owner", page)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            service.close()

    def test_action_approval_ui_is_text_only_and_requires_inline_confirmation(self):
        static = Path(__file__).resolve().parents[1] / "autonomous_ai" / "dashboard_static"
        app_js = (static / "app.js").read_text(encoding="utf-8")
        index_html = (static / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="action-approvals"', index_html)
        self.assertIn('id="pending-action-approvals"', index_html)
        self.assertIn('id="recent-action-outcomes"', index_html)
        self.assertIn("不代表桌面动作成功", index_html)
        self.assertIn('id="runtime-health"', index_html)
        self.assertIn('id="runtime-health-components"', index_html)
        self.assertIn('id="model-endpoint-meta"', index_html)
        self.assertIn("批准仅记录决定", index_html)
        self.assertIn("内容原文不展示", app_js)
        self.assertIn('id="action-decision-form"', index_html)
        self.assertIn('id="action-decision-input"', index_html)
        self.assertIn("confirmActionApprovalDecision", app_js)
        self.assertIn("waiting_for_target", app_js)
        self.assertIn("20 秒内切回获批目标窗口", app_js)
        self.assertIn("结果不确定 · 需要人工复核", app_js)
        self.assertIn("foreground_wait_failed", app_js)
        self.assertIn("前台等待未能完成；动作未执行。", app_js)
        self.assertIn("执行状态另行显示", app_js)
        self.assertIn("/api/actions/decision", app_js)
        self.assertIn("使用相同 request ID 重试", app_js)
        self.assertIn("result.receipt_id", app_js)
        self.assertIn("renderRuntimeHealth", app_js)
        self.assertIn("health_source", (Path(__file__).resolve().parents[1]
                                         / "autonomous_ai" / "dashboard.py").read_text(encoding="utf-8"))
        self.assertNotIn("innerHTML", app_js)
        self.assertNotIn("localStorage", app_js)
        self.assertNotIn("sessionStorage", app_js)

    def test_proactive_suggestion_post_route_raw_http_contract_and_immutability(self):
        candidate_id = "mem-" + "a" * 24
        poison = "PRIVATE_SUGGESTION_BODY_MUST_NOT_ESCAPE"
        now = datetime.now(timezone.utc)
        state_key = "reflection:candidate:memory:" + candidate_id
        candidate = {
            "candidate_id": candidate_id, "candidate_type": "memory",
            "category": "semantic", "status": "awaiting_review",
            "confidence": 0.87, "created_at": (now - timedelta(minutes=2)).isoformat(),
            "expires_at": (now + timedelta(hours=1)).isoformat(),
            "title": poison, "content": poison, "evidence_event_ids": [poison],
            "event_payload": {"raw_observation": poison},
        }
        with SQLiteStore(self.db_path) as store:
            store.update_state(state_key, candidate, event_type="test.suggestion_seeded",
                               event_payload={"candidate_id": candidate_id, "private": poison})
            store.update_state("reflection:candidate:memory:mem-" + "b" * 24,
                {**candidate, "candidate_id": "mem-" + "b" * 24, "status": "approved"},
                event_type="test.suggestion_ineligible_seeded", event_payload={})
            initial_state = store.get_state(state_key)
            initial_sequence = store.latest_event_sequence()

        service = DashboardService(self.settings)
        service.action = Mock(side_effect=AssertionError("action path must not be called"))
        server = DashboardHTTPServer(("127.0.0.1", 0), service)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_port
        base_headers = [
            ("Host", f"127.0.0.1:{port}"),
            ("Origin", f"http://127.0.0.1:{port}"),
            ("X-Control-Token", server.control_token),
            ("Content-Type", "application/json"),
        ]

        def raw_request(method="POST", path="/api/candidates/suggestion", *,
                        headers=None, body=b""):
            fields = base_headers + [("Content-Length", str(len(body))), ("Connection", "close")]
            if headers is not None:
                fields = headers + [("Connection", "close")]
            request = (f"{method} {path} HTTP/1.1\r\n" +
                       "".join(f"{name}: {value}\r\n" for name, value in fields) +
                       "\r\n").encode("ascii") + body
            with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
                client.settimeout(7)
                client.sendall(request)
                chunks = []
                while True:
                    try:
                        chunk = client.recv(4096)
                    except ConnectionResetError:
                        break
                    if not chunk:
                        break
                    chunks.append(chunk)
            response = b"".join(chunks)
            head, payload = response.split(b"\r\n\r\n", 1)
            lines = head.decode("latin1").split("\r\n")
            status = int(lines[0].split()[1])
            response_headers = {}
            for line in lines[1:]:
                name, value = line.split(":", 1)
                response_headers[name.lower()] = value.strip()
            return status, response_headers, payload

        def request_body(value):
            return json.dumps(value, separators=(",", ":")).encode("utf-8")

        def assert_generic_not_found(result):
            self.assertEqual(404, result[0])
            self.assertEqual({"ok": False, "error": {"code": "not_found"}},
                             json.loads(result[2].decode("utf-8")))

        try:
            valid_body = request_body({"candidate_id": candidate_id})
            success = raw_request(body=valid_body)
            self.assertEqual(200, success[0])
            self.assertEqual("no-store", success[1]["cache-control"])
            self.assertEqual("application/json; charset=utf-8", success[1]["content-type"])
            self.assertLessEqual(len(success[2]), 1024)
            projected = json.loads(success[2].decode("utf-8"))
            self.assertEqual({"candidate_id", "candidate_type", "suggestion_code", "display_text",
                              "created_at", "confidence_bucket", "actionable"}, set(projected))
            self.assertEqual(candidate_id, projected["candidate_id"])
            self.assertEqual("memory", projected["candidate_type"])
            self.assertEqual("MEMORY_REVIEW", projected["suggestion_code"])
            self.assertEqual("有一条记忆建议供你复核。", projected["display_text"])
            self.assertEqual("medium", projected["confidence_bucket"])
            self.assertIs(projected["actionable"], False)
            self.assertNotIn(poison, success[2].decode("utf-8"))

            auth_cases = [
                [item for item in base_headers if item[0] != "Host"],
                [("Host", "attacker.example"), *base_headers[1:]],
                [*base_headers, ("Host", f"127.0.0.1:{port}")],
                [item for item in base_headers if item[0] != "Origin"],
                [*base_headers, ("Origin", f"http://127.0.0.1:{port}")],
                [*base_headers, ("X-Control-Token", "wrong")],
                [(name, "wrong" if name == "X-Control-Token" else value)
                 for name, value in base_headers],
            ]
            for headers in auth_cases:
                result = raw_request(headers=headers + [("Content-Length", str(len(valid_body)))],
                                     body=valid_body)
                self.assertEqual(403, result[0])
                self.assertEqual({"ok": False, "error": {"code": "control_request_rejected"}},
                                 json.loads(result[2].decode("utf-8")))

            route_cases = [
                ("GET", "/api/candidates/suggestion", valid_body),
                ("POST", "/api/candidates/suggestion?candidate_id=" + candidate_id, valid_body),
                ("POST", "/api/candidates/suggestion/", valid_body),
                ("PUT", "/api/candidates/suggestion", valid_body),
            ]
            for method, path, body in route_cases:
                assert_generic_not_found(raw_request(method, path, body=body))

            malformed_bodies = [
                b"{", request_body({"candidate_id": candidate_id, "extra": 1}),
                b'{"candidate_id":"' + candidate_id.encode() + b'","candidate_id":"' + candidate_id.encode() + b'"}',
                request_body({"candidate_id": 7}), request_body({"candidate_id": "bad"}),
            ]
            for body in malformed_bodies:
                assert_generic_not_found(raw_request(body=body))
            assert_generic_not_found(raw_request(body=request_body({"candidate_id": "mem-" + "c" * 24})))
            assert_generic_not_found(raw_request(body=request_body({"candidate_id": "mem-" + "b" * 24})))

            framing_cases = [
                [("Content-Length", "0")],
                [("Content-Length", str(len(valid_body)))] * 2,
                [("Content-Length", str(len(valid_body))), ("Content-Length", "1")],
                [("Content-Length", "0" + str(len(valid_body)))],
                [("Content-Length", str(len(valid_body)) + "," + str(len(valid_body)))],
                [("Content-Length", str(len(valid_body))), ("Transfer-Encoding", "chunked")],
                [("Transfer-Encoding", "chunked")],
            ]
            for framing in framing_cases:
                headers = base_headers + framing
                assert_generic_not_found(raw_request(headers=headers, body=valid_body))
            duplicate_type_headers = base_headers + [("Content-Type", "application/json"),
                ("Content-Length", str(len(valid_body)))]
            assert_generic_not_found(raw_request(headers=duplicate_type_headers, body=valid_body))
            assert_generic_not_found(raw_request(headers=base_headers, body=valid_body))
            wrong_type_headers = [(n, "text/plain" if n == "Content-Type" else v)
                                  for n, v in base_headers] + [("Content-Length", str(len(valid_body)))]
            assert_generic_not_found(raw_request(headers=wrong_type_headers, body=valid_body))
            parameterized_type_headers = [(n, "application/json; charset=utf-8" if n == "Content-Type" else v)
                                          for n, v in base_headers] + [("Content-Length", str(len(valid_body)))]
            assert_generic_not_found(raw_request(headers=parameterized_type_headers, body=valid_body))
            oversized_body = b" " * 1025
            assert_generic_not_found(raw_request(body=oversized_body))

            snapshot_http = raw_request("GET", "/api/snapshot")
            self.assertEqual(200, snapshot_http[0])
            before_snapshot = snapshot_http[2].decode("utf-8")
            self.assertNotIn(poison, before_snapshot)
            self.assertNotIn("raw_observation", before_snapshot)
            self.assertNotIn("evidence_event_ids", before_snapshot)
            with SQLiteStore(self.db_path) as store:
                self.assertEqual(initial_state, store.get_state(state_key))
                self.assertEqual(initial_sequence, store.latest_event_sequence())
            service.action.assert_not_called()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
            service.close()

    def test_proactive_suggestion_ui_uses_only_fixed_text_route_and_text_nodes(self):
        static = Path(__file__).resolve().parents[1] / "autonomous_ai" / "dashboard_static"
        app_js = (static / "app.js").read_text(encoding="utf-8")
        style_css = (static / "style.css").read_text(encoding="utf-8")
        self.assertIn("查看建议", app_js)
        self.assertIn("/api/candidates/suggestion", app_js)
        self.assertIn("只读建议 · 不可操作", app_js)
        self.assertIn("暂时无法查看建议。", app_js)
        self.assertIn("el('p', 'suggestion-text', result.display_text)", app_js)
        self.assertNotIn("innerHTML", app_js)
        self.assertNotIn("localStorage", app_js)
        self.assertNotIn("sessionStorage", app_js)
        self.assertIn("suggestion-display", style_css)

    def test_proactive_suggestion_goal_draft_is_closed_local_and_confirmation_gated(self):
        static = Path(__file__).resolve().parents[1] / "autonomous_ai" / "dashboard_static"
        app_js = (static / "app.js").read_text(encoding="utf-8")
        index_html = (static / "index.html").read_text(encoding="utf-8")
        map_start = app_js.index("const suggestionGoalDrafts")
        render_start = app_js.index("function renderCandidates")
        draft_source = app_js[map_start:render_start]
        self.assertIn("Object.freeze", draft_source)
        for code in ("GOAL_REVIEW", "MEMORY_REVIEW", "MEMORY_ORGANIZE",
                     "SUPERVISOR_FOLLOW_UP"):
            self.assertIn(code, draft_source)
        for fixed_title in ("复核一项目标建议", "复核一条记忆建议",
                            "整理一条记忆建议", "复核一项跟进建议"):
            self.assertIn(fixed_title, draft_source)
        self.assertIn("maxToolCalls: '0'", draft_source)
        self.assertIn("`suggestion-${candidateId}`", draft_source)
        self.assertIn("Object.hasOwn(suggestionGoalDrafts, suggestionCode)", draft_source)
        self.assertIn("/^goal-[0-9a-f]{24}$/", draft_source)
        self.assertIn("/^mem-[0-9a-f]{24}$/", draft_source)
        self.assertIn("createForm.elements.namedItem('title').value = draft.title", draft_source)
        self.assertIn("createForm.scrollIntoView", draft_source)
        self.assertIn("createForm.elements.namedItem('title').focus", draft_source)
        self.assertIn("仅填入草案，仍需预览并确认", draft_source)
        self.assertIn('id="suggestion-draft-note"', index_html)
        self.assertIn("仅填入草案，仍需预览并确认", index_html)
        self.assertNotIn("display_text", draft_source)
        self.assertNotIn("fetch(", draft_source)
        self.assertNotIn("/api/", draft_source)
        self.assertNotIn("localStorage", draft_source)

        render_source = app_js[render_start:app_js.index("function renderEvents")]
        self.assertIn("生成目标草案", render_source)
        self.assertIn("Object.hasOwn(suggestionGoalDrafts, result.suggestion_code)", render_source)
        self.assertIn("draft.candidateType !== result.candidate_type", render_source)
        self.assertIn("populateSuggestionGoalDraft(result.candidate_id, result.suggestion_code)",
                      render_source)
        self.assertNotIn("innerHTML", app_js)
        self.assertNotIn("localStorage", app_js)
        self.assertNotIn("sessionStorage", app_js)

    def test_conversation_module_wiring_success_stop_and_dashboard_close_order(self):
        from autonomous_ai.module_host import ModuleLifecycle
        from autonomous_ai.local_conversation import LocalConversationService

        class FakeAdapter:
            transport_model_selector = "private-selector"
            public_model_id = "local"
            def generate(self, *_args, **_kwargs):
                return "unused"

        self.seed_lifecycle(status="running")
        close_calls = []
        original_close = LocalConversationService.close
        service = DashboardService(self.settings, conversation_adapter=FakeAdapter())
        self.assertIsNotNone(service.module_host)
        self.assertTrue(service.snapshot()["modules"][0]["enabled"])
        conversation_service = service.local_conversation
        original_shutdown = service.module_host.shutdown

        def tracked_shutdown():
            close_calls.append("host")
            return original_shutdown()

        service.module_host.shutdown = tracked_shutdown

        def ordered_close(local_service):
            close_calls.append("service")
            return original_close(local_service)

        with patch.object(LocalConversationService, "close", ordered_close):
            self.assertFalse(conversation_service._shutdown.is_set())
            stopped = service.module_host.stop("conversation")
            self.assertEqual(ModuleLifecycle.STOPPED, stopped.module_state)
            self.assertFalse(conversation_service._shutdown.is_set())
            self.assertEqual([], close_calls)
            service.close()
            service.close()
        self.assertEqual(["host", "service"], close_calls)
        self.assertTrue(conversation_service._shutdown.is_set())

    def test_conversation_wiring_failures_disable_catalog_and_preserve_snapshot(self):
        from autonomous_ai.module_host import (CallbackKind, CleanupOutcome, HostErrorCode,
                                               HostLifecycle, HostTransitionResult, ModuleLifecycle)

        events = []
        class FakeService:
            def __init__(self): self.closed = 0
            def close(self):
                self.closed += 1
                events.append("service.close")

        class FakeHost:
            def __init__(self, *, stage):
                self.stage = stage
                self.shutdown_calls = 0
            def result(self, state, error=HostErrorCode.NONE, callback=CallbackKind.NONE):
                return HostTransitionResult("conversation", HostLifecycle.RUNNING, state, 1,
                                            callback, error, False, CleanupOutcome.NOT_REQUIRED)
            def construct(self, _module_id):
                if self.stage == "construct_raise": raise RuntimeError("SECRET_CONSTRUCT_BODY")
                if self.stage == "construct_fail":
                    return self.result(ModuleLifecycle.FAILED, HostErrorCode.FACTORY_ERROR)
                return self.result(ModuleLifecycle.CONSTRUCTED)
            def start(self, _module_id):
                if self.stage == "start_raise": raise RuntimeError("SECRET_START_BODY")
                if self.stage == "start_fail":
                    return self.result(ModuleLifecycle.FAILED, HostErrorCode.START_ERROR)
                return self.result(ModuleLifecycle.RUNNING, callback=CallbackKind.START)
            def health(self, _module_id):
                if self.stage == "health_raise": raise RuntimeError("SECRET_HEALTH_BODY")
                if self.stage == "health_fail":
                    return self.result(ModuleLifecycle.FAILED, HostErrorCode.HEALTH_UNAVAILABLE,
                                       CallbackKind.HEALTH)
                return self.result(ModuleLifecycle.RUNNING, callback=CallbackKind.HEALTH)
            def shutdown(self):
                self.shutdown_calls += 1
                events.append("host.shutdown")

        for stage in ("service_raise", "host_raise", "construct_raise", "construct_fail",
                      "start_raise", "start_fail", "health_raise", "health_fail"):
            with self.subTest(stage=stage):
                fake_service = FakeService()
                fake_host = FakeHost(stage=stage)
                service_factory = (Mock(side_effect=RuntimeError("SECRET_SERVICE_BODY"))
                                   if stage == "service_raise" else Mock(return_value=fake_service))
                host_factory = (Mock(side_effect=RuntimeError("SECRET_HOST_BODY"))
                                if stage == "host_raise" else Mock(return_value=fake_host))
                with patch("autonomous_ai.dashboard.LocalConversationService", service_factory), \
                     patch("autonomous_ai.dashboard.ModuleHost", host_factory):
                    dashboard = DashboardService(self.settings, conversation_adapter=object())
                self.assertIsNone(dashboard.local_conversation)
                self.assertIsNone(dashboard.module_host)
                self.assertFalse(dashboard.snapshot()["modules"][0]["enabled"])
                self.assertIn("lifecycle", dashboard.snapshot())
                self.assertIn("metrics", dashboard.snapshot())
                self.assertNotIn("SECRET_", json.dumps(dashboard.snapshot()))
                self.assertEqual(0 if stage == "service_raise" else 1,
                                 fake_service.closed)
                self.assertEqual(0 if stage in {"service_raise", "host_raise"} else 1,
                                 fake_host.shutdown_calls)
                events.clear()
                if stage == "health_fail":
                    dashboard.close()
                    dashboard.close()
                    self.assertEqual([], events)
                    self.assertEqual(1, fake_host.shutdown_calls)
                    self.assertEqual(1, fake_service.closed)

    def test_database_path_is_redacted_from_snapshot_page_and_startup_output(self):
        snapshot = DashboardService(self.settings).snapshot()
        snapshot_text = json.dumps(snapshot)
        self.assertIsNone(snapshot["project"]["database"])
        self.assertNotIn(str(self.db_path.resolve()), snapshot_text)
        app_js = Path(__file__).resolve().parents[1] / "autonomous_ai" / "dashboard_static" / "app.js"
        self.assertNotIn("data.project.database", app_js.read_text(encoding="utf-8"))

        class StoppedServer:
            server_port = 8765
            def __init__(self, *_args, **_kwargs): pass
            def serve_forever(self, **_kwargs): raise KeyboardInterrupt
            def server_close(self): pass

        output = io.StringIO()
        with patch("autonomous_ai.dashboard.DashboardHTTPServer", StoppedServer):
            with redirect_stdout(output):
                serve_dashboard(self.settings, port=8765)
        startup = output.getvalue()
        self.assertNotIn(str(self.db_path.resolve()), startup)
        self.assertIn('"database": null', startup)

    def test_constant_time_token_helper_uses_constant_time_primitive(self):
        self.assertTrue(_constant_time_token_matches("token-A", "token-A"))
        self.assertFalse(_constant_time_token_matches("token-B", "token-A"))
        self.assertFalse(_constant_time_token_matches("非ASCII", "token-A"))
        with patch("autonomous_ai.dashboard.hmac.compare_digest", return_value=True) as compare:
            self.assertTrue(_constant_time_token_matches("token-A", "token-A"))
            compare.assert_called_once_with("token-A", "token-A")

    def test_empty_database_has_stable_null_and_zero_baseline(self):
        snapshot = DashboardService(self.settings).snapshot()
        self.assertEqual(0, snapshot["storage"]["event_count"])
        self.assertIsNone(snapshot["storage"]["latest_event_at"])
        self.assertTrue(all(value == 0 for value in snapshot["memory"]["by_category"].values()))
        self.assertTrue(all(value == 0 for value in snapshot["skills"]["by_status"].values()))
        self.assertIsNone(snapshot["lifecycle"]["run"]["status"])
        self.assertFalse(snapshot["alerts"])

    def test_fault_expired_lease_and_pending_review_create_safe_alerts(self):
        with SQLiteStore(self.db_path) as store:
            for key, value in (
                ("autonomy:run", {"status": "faulted", "reason": "worker_exception", "workers": {"scheduler": {"outcome": "failed", "detail": "private traceback"}}}),
                ("autonomy:lease", {"owner": "owner-1", "run_id": "run-1", "heartbeat_at": "2020-01-01T00:00:00+00:00", "expires_at": time.time() - 10}),
                ("runtime:goal-1", {"last_action": {"status": "uncertain", "arguments": "private action value"}}),
            ):
                store.update_state(key, value, event_type="test.state", event_payload={"ok": True})
        snapshot = DashboardService(self.settings).snapshot()
        codes = {alert["code"] for alert in snapshot["alerts"]}
        self.assertIn("lifecycle_fault", codes)
        self.assertIn("worker_fault", codes)
        self.assertIn("pending_action_review", codes)
        self.assertFalse(snapshot["lifecycle"]["lease"]["active"])
        serialized = json.dumps(snapshot)
        self.assertNotIn("private traceback", serialized)
        self.assertNotIn("private action value", serialized)

    def test_snapshot_omits_candidate_payloads_and_raw_event_payloads(self):
        secret = "MODEL RESPONSE PRIVATE TEXT"
        with SQLiteStore(self.db_path) as store:
            store.append_event("safe.event", {"response": secret, "action_value": secret})
            GoalManager(store).create("safe-goal", secret, max_tool_calls=0)
            store.update_state("reflection:candidate:memory:x", {
                "candidate_id": "candidate-x", "candidate_type": "memory", "status": "awaiting_review",
                "created_at": "2026-01-01T00:00:00+00:00", "content": secret,
                "evidence_event_ids": []}, event_type="test.candidate", event_payload={})
        snapshot = DashboardService(self.settings).snapshot()
        encoded = json.dumps(snapshot)
        self.assertNotIn(secret, encoded)
        self.assertNotIn("response", encoded)
        self.assertNotIn("action_value", encoded)
        self.assertIsNone(snapshot["reflection_candidates"][0]["content"])

    def test_recent_events_and_candidate_lists_have_hard_limits(self):
        now = time.time() + 3600
        with SQLiteStore(self.db_path) as store:
            for index in range(120):
                store.append_event("bounded.event", {"index": index})
            for index in range(105):
                store.update_state(f"reflection:candidate:goal:r{index:03}", {
                    "candidate_id": f"r{index}", "status": "awaiting_review",
                    "created_at": f"2026-01-01T00:{index % 60:02}:00+00:00",
                    "expires_at": "2027-01-01T00:00:00+00:00", "content": "private"},
                    event_type="test.candidate", event_payload={})
                store.update_state(f"supervisor:candidate-goal:s{index:03}", {
                    "candidate_id": f"s{index}", "status": "awaiting_review",
                    "created_at": "2026-01-01T00:00:00+00:00", "expires_at": now,
                    "title": "private"}, event_type="test.candidate", event_payload={})
        snapshot = DashboardService(self.settings).snapshot()
        self.assertLessEqual(len(snapshot["events"]), 100)
        self.assertEqual(100, len(snapshot["reflection_candidates"]))
        self.assertEqual(100, len(snapshot["supervisor_candidates"]))

    def test_goal_list_is_capped_while_total_and_status_counts_remain_complete(self):
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            for index in range(201):
                goals.create(f"goal-{index:03}", "bounded goal", max_tool_calls=0)
        snapshot = DashboardService(self.settings).snapshot()
        self.assertEqual(201, snapshot["goal_total"])
        self.assertEqual(200, len(snapshot["goals"]))
        self.assertTrue(snapshot["goal_list_truncated"])
        self.assertEqual(201, snapshot["goal_status_counts"]["pending"])

    def test_goal_creation_uses_existing_persistent_manager(self):
        service = DashboardService(self.settings)
        request_id = str(uuid4())
        result = service.action(self.confirmed_goal_create(service, {
            "action": "goal_create", "request_id": request_id,
            "goal_id": "panel-goal", "title": "Panel goal",
            "kind": "system_maintenance", "priority": 55,
            "max_cycles": 2, "max_tool_calls": 0, "deadline_at": None,
        }))
        self.assertEqual("panel-goal", result["target_id"])
        self.assertEqual("accepted", result["status"])
        self.assertEqual(request_id, result["request_id"])
        self.assertTrue(result["event_id"])
        self.assertTrue(result["receipt_id"])
        with SQLiteStore(self.db_path) as store:
            goal = GoalManager(store).get("panel-goal")
        self.assertEqual(55, goal.priority)
        self.assertEqual(0, goal.max_tool_calls)

    def test_checked_goal_create_replay_conflict_and_strict_fields(self):
        service = DashboardService(self.settings)
        request_id = str(uuid4())
        body = self.confirmed_goal_create(service, {"action": "goal_create", "request_id": request_id,
                "goal_id": "replay-goal", "title": "Replay goal",
                "kind": "user_task", "priority": 80, "max_cycles": 5,
                "max_tool_calls": 0, "deadline_at": None})
        first = service.action(body)
        replay = service.action(body)
        self.assertEqual("accepted", first["status"])
        self.assertEqual("replayed", replay["status"])
        self.assertEqual(first["event_id"], replay["event_id"])
        self.assertEqual("accepted", replay["original_status"])
        with SQLiteStore(self.db_path) as store:
            before = store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        with self.assertRaises(DashboardActionError) as changed:
            service.action(self.confirmed_goal_create(service, {**body, "title": "Changed"}))
        self.assertEqual("idempotency_conflict", changed.exception.code)
        self.assertEqual(409, changed.exception.status)
        with self.assertRaises(DashboardActionError) as extra:
            service.action({**body, "extra": "not allowed", "request_id": str(uuid4()),
                            "goal_id": "extra-goal"})
        self.assertEqual("invalid_request", extra.exception.code)
        self.assertEqual(400, extra.exception.status)
        with self.assertRaises(DashboardActionError) as noncanonical:
            service.action({**body, "request_id": request_id.upper()})
        self.assertEqual("invalid_request", noncanonical.exception.code)
        with SQLiteStore(self.db_path) as store:
            after = store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        self.assertEqual(before, after)

    def test_goal_create_requires_summary_confirmation_and_rejects_stale_token_without_writes(self):
        service = DashboardService(self.settings)
        raw = {"action": "goal_create", "request_id": str(uuid4()),
               "goal_id": "confirm-goal", "title": "Shown title", "kind": "user_task",
               "priority": 72, "max_cycles": 4, "max_tool_calls": 2,
               "deadline_at": None}
        with SQLiteStore(self.db_path) as store:
            before = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                      store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        for attempt in (self.confirmed_goal_create(service, raw, confirmed=False),
                        {**self.confirmed_goal_create(service, raw), "priority": 73}):
            with self.assertRaises(DashboardActionError) as rejected:
                service.action(attempt)
            self.assertEqual("invalid_request", rejected.exception.code)
            self.assertEqual(400, rejected.exception.status)
        with SQLiteStore(self.db_path) as store:
            after_rejections = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                                store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        self.assertEqual(before, after_rejections)

        accepted = service.action(self.confirmed_goal_create(service, raw))
        self.assertEqual("accepted", accepted["status"])
        deadline_body = {"action": "goal_create", "request_id": str(uuid4()),
                         "goal_id": "confirmed-deadline", "title": "Deadline summary",
                         "kind": "user_task", "priority": 50, "max_cycles": 2,
                         "max_tool_calls": 1,
                         "deadline_at": (datetime.now(timezone.utc) + timedelta(minutes=10))
                         .isoformat(timespec="milliseconds").replace("+00:00", "Z")}
        deadline_result = service.action(self.confirmed_goal_create(service, deadline_body))
        self.assertEqual("accepted", deadline_result["status"])
        with SQLiteStore(self.db_path) as store:
            goal = GoalManager(store).get("confirm-goal")
            deadline_goal = GoalManager(store).get("confirmed-deadline")
        self.assertEqual("Shown title", goal.title)
        self.assertTrue(deadline_goal.deadline_at.endswith("+00:00"))

    def test_server_confirmation_token_ttl_binding_forgery_and_safe_replay(self):
        base_time = datetime(2026, 10, 30, 1, 0, tzinfo=timezone.utc)
        clock = [base_time]
        service = DashboardService(self.settings, clock=lambda: clock[0])
        raw = {"action": "goal_create", "request_id": str(uuid4()),
               "goal_id": "token-goal", "title": "Token-bound goal", "kind": "user_task",
               "priority": 75, "max_cycles": 5, "max_tool_calls": 2, "deadline_at": None}
        with SQLiteStore(self.db_path) as store:
            before_preview = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                              store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        preview = service.action({**raw, "action": "goal_create_preview"})
        with SQLiteStore(self.db_path) as store:
            after_preview = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                             store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        self.assertEqual(before_preview, after_preview)
        self.assertNotIn(service._goal_create_confirmation_secret.hex(), json.dumps(preview))
        issued = datetime.fromisoformat(preview["issued_at"])
        expires = datetime.fromisoformat(preview["expires_at"])
        self.assertEqual(timedelta(seconds=60), expires - issued)
        tokenized = {**raw, "confirmation_token": preview["confirmation_token"], "confirmed": True}

        clock[0] = expires - timedelta(microseconds=1)
        accepted = service.action(tokenized)
        replay = service.action(tokenized)
        self.assertEqual("accepted", accepted["status"])
        self.assertEqual("replayed", replay["status"])
        self.assertEqual(accepted["event_id"], replay["event_id"])

        second = {**raw, "request_id": str(uuid4()), "goal_id": "token-expiry-goal"}
        second_preview = service.action({**second, "action": "goal_create_preview"})
        second_tokenized = {**second, "confirmation_token": second_preview["confirmation_token"],
                            "confirmed": True}
        with SQLiteStore(self.db_path) as store:
            before_rejections = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                                 store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        invalid_attempts = (
            {**second_tokenized, "priority": second_tokenized["priority"] - 1},
            {**second_tokenized, "request_id": str(uuid4())},
            {**second_tokenized, "confirmation_token": "forged.token"},
        )
        for attempt in invalid_attempts:
            with self.assertRaises(DashboardActionError) as rejected:
                service.action(attempt)
            self.assertEqual("invalid_request", rejected.exception.code)
            self.assertEqual(400, rejected.exception.status)

        clock[0] = datetime.fromisoformat(second_preview["expires_at"]) + timedelta(microseconds=1)
        with self.assertRaises(DashboardActionError) as expired:
            service.action(second_tokenized)
        self.assertEqual("invalid_request", expired.exception.code)
        self.assertEqual(400, expired.exception.status)
        with SQLiteStore(self.db_path) as store:
            after_rejections = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                                store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        self.assertEqual(before_rejections, after_rejections)

    def test_receipt_lookup_is_fixed_namespace_redacted_and_reports_current_goal(self):
        service = DashboardService(self.settings)
        request_id = str(uuid4())
        created = service.action(self.confirmed_goal_create(service, {
            "action": "goal_create", "request_id": request_id,
            "goal_id": "receipt-goal", "title": "private title must stay hidden",
            "kind": "user_task", "priority": 60, "max_cycles": 3,
            "max_tool_calls": 0, "deadline_at": None}))
        paused = service.action({"action": "goal_pause", "request_id": str(uuid4()),
            "goal_id": "receipt-goal", "expected_version": created["state"]["version"],
            "expected_status": created["state"]["goal_status"]})

        looked_up = service.action({"action": "goal_receipt_lookup", "request_id": request_id})
        self.assertEqual({"found": True, "request_id": request_id, "action": "goal_create",
                          "target_id": "receipt-goal", "result": "accepted", "status": "accepted",
                          "event_id": request_id,
                          "current_goal": {"status": "paused", "version": paused["state"]["version"]}},
                         looked_up)
        encoded = json.dumps(looked_up)
        self.assertNotIn("private title", encoded)
        self.assertNotIn(str(self.db_path.resolve()), encoded)
        self.assertNotIn("payload", encoded)

        missing_id = str(uuid4())
        missing = service.action({"action": "goal_receipt_lookup", "request_id": missing_id})
        self.assertEqual({"found": False, "request_id": missing_id, "action": None,
                          "target_id": None, "result": None, "status": None,
                          "event_id": None, "current_goal": None}, missing)
        with self.assertRaises(DashboardActionError) as invalid_id:
            service.action({"action": "goal_receipt_lookup", "request_id": request_id.upper()})
        self.assertEqual("invalid_request", invalid_id.exception.code)
        with self.assertRaises(DashboardActionError) as arbitrary_key:
            service.action({"action": "goal_receipt_lookup", "request_id": request_id,
                           "state_key": "arbitrary:key"})
        self.assertEqual("invalid_request", arbitrary_key.exception.code)

    def test_checked_goal_bounds_and_transition_preconditions(self):
        service = DashboardService(self.settings)
        create = self.confirmed_goal_create(service, {"action": "goal_create", "request_id": str(uuid4()),
                  "goal_id": "checked-goal", "title": "Checked goal", "kind": "user_task",
                  "priority": 80, "max_cycles": 10, "max_tool_calls": 5, "deadline_at": None})
        service.action(create)
        with self.assertRaises(DashboardActionError) as over_budget:
            service.action({**create, "request_id": str(uuid4()), "goal_id": "too-many",
                            "max_cycles": 11})
        self.assertEqual("invalid_request", over_budget.exception.code)
        with self.assertRaises(DashboardActionError) as over_tools:
            service.action({**create, "request_id": str(uuid4()), "goal_id": "too-many-tools",
                            "max_tool_calls": 6})
        self.assertEqual("invalid_request", over_tools.exception.code)
        with self.assertRaises(DashboardActionError) as too_soon:
            service.action({**create, "request_id": str(uuid4()), "goal_id": "too-soon",
                            "deadline_at": (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()})
        self.assertEqual("invalid_request", too_soon.exception.code)

        with SQLiteStore(self.db_path) as store:
            goal = GoalManager(store).get("checked-goal")
        pause = {"action": "goal_pause", "request_id": str(uuid4()),
                 "goal_id": goal.goal_id, "expected_version": goal.version,
                 "expected_status": goal.status.value}
        paused = service.action(pause)
        self.assertEqual("accepted", paused["status"])
        self.assertEqual("paused", paused["state"]["goal_status"])
        stale = {**pause, "request_id": str(uuid4()), "expected_version": goal.version}
        with self.assertRaises(DashboardActionError) as stale_error:
            service.action(stale)
        self.assertEqual("state_conflict", stale_error.exception.code)
        self.assertEqual(409, stale_error.exception.status)
        with self.assertRaises(DashboardActionError) as missing:
            service.action({**pause, "request_id": str(uuid4()), "goal_id": "missing-goal"})
        self.assertEqual("not_found", missing.exception.code)
        self.assertEqual(404, missing.exception.status)

        with SQLiteStore(self.db_path) as store:
            cancelled_goal = GoalManager(store).get("checked-goal")
        cancel = {"action": "goal_cancel", "request_id": str(uuid4()),
                  "goal_id": cancelled_goal.goal_id,
                  "expected_version": cancelled_goal.version,
                  "expected_status": cancelled_goal.status.value,
                  "confirmation": f"CANCEL goal {cancelled_goal.goal_id}"}
        cancelled = service.action(cancel)
        self.assertEqual("accepted", cancelled["status"])
        with self.assertRaises(DashboardActionError) as wrong_typed:
            service.action({**cancel, "request_id": str(uuid4()), "confirmation": "cancel"})
        self.assertEqual("invalid_request", wrong_typed.exception.code)

    def test_checked_goal_wake_is_typed_and_due_only(self):
        service = DashboardService(self.settings)
        service.action(self.confirmed_goal_create(service, {"action": "goal_create", "request_id": str(uuid4()),
            "goal_id": "wake-goal", "title": "Wake goal", "kind": "user_task",
            "priority": 80, "max_cycles": 3, "max_tool_calls": 0, "deadline_at": None}))
        with SQLiteStore(self.db_path) as store:
            manager = GoalManager(store)
            manager.transition("wake-goal", GoalStatus.IN_PROGRESS, command_id="fixture-start")
            waiting = manager.wait_until("wake-goal", datetime.now(timezone.utc) - timedelta(seconds=1),
                                         command_id="fixture-wait")
        wake = {"action": "goal_wake", "request_id": str(uuid4()),
                "goal_id": waiting.goal_id, "expected_version": waiting.version,
                "expected_status": waiting.status.value,
                "confirmation": f"WAKE goal {waiting.goal_id}"}
        result = service.action(wake)
        self.assertEqual("accepted", result["status"])
        self.assertEqual("in_progress", result["state"]["goal_status"])

        service.action(self.confirmed_goal_create(service, {"action": "goal_create", "request_id": str(uuid4()),
            "goal_id": "future-wake", "title": "Future wake", "kind": "user_task",
            "priority": 80, "max_cycles": 3, "max_tool_calls": 0, "deadline_at": None}))
        with SQLiteStore(self.db_path) as store:
            manager = GoalManager(store)
            manager.transition("future-wake", GoalStatus.IN_PROGRESS, command_id="fixture-start-future")
            waiting_future = manager.wait_until("future-wake", datetime.now(timezone.utc) + timedelta(hours=1),
                                                command_id="fixture-wait-future")
        too_early = {"action": "goal_wake", "request_id": str(uuid4()),
                     "goal_id": waiting_future.goal_id, "expected_version": waiting_future.version,
                     "expected_status": "waiting",
                     "confirmation": f"WAKE goal {waiting_future.goal_id}"}
        with self.assertRaises(DashboardActionError) as not_due:
            service.action(too_early)
        self.assertEqual("invalid_transition", not_due.exception.code)
        self.assertEqual(409, not_due.exception.status)

    def test_checked_goal_resume_requires_typed_confirmation_and_preserves_progress(self):
        service = DashboardService(self.settings)
        service.action(self.confirmed_goal_create(service, {
            "action": "goal_create", "request_id": str(uuid4()),
            "goal_id": "resume-goal", "title": "Resume goal", "kind": "user_task",
            "priority": 80, "max_cycles": 3, "max_tool_calls": 1, "deadline_at": None}))
        with SQLiteStore(self.db_path) as store:
            manager = GoalManager(store)
            manager.transition("resume-goal", GoalStatus.IN_PROGRESS, command_id="fixture-start")
            manager.complete_step("resume-goal", "step-a", command_id="fixture-step")
            manager.consume_cycle("resume-goal", command_id="fixture-cycle")
            paused = manager.transition("resume-goal", GoalStatus.PAUSED, command_id="fixture-pause")

        request = {"action": "goal_resume", "request_id": str(uuid4()),
                   "goal_id": paused.goal_id, "expected_version": paused.version,
                   "expected_status": paused.status.value,
                   "confirmation": f"RESUME goal {paused.goal_id}"}
        with self.assertRaises(DashboardActionError) as missing_confirmation:
            service.action({key: value for key, value in request.items() if key != "confirmation"})
        self.assertEqual("invalid_request", missing_confirmation.exception.code)
        with self.assertRaises(DashboardActionError) as wrong_confirmation:
            service.action({**request, "request_id": str(uuid4()), "confirmation": "resume"})
        self.assertEqual("invalid_request", wrong_confirmation.exception.code)

        resumed = service.action(request)
        self.assertEqual(("accepted", "in_progress", 1),
                         (resumed["status"], resumed["state"]["goal_status"],
                          resumed["state"]["cycles_used"]))
        with SQLiteStore(self.db_path) as store:
            current = GoalManager(store).get("resume-goal")
        self.assertEqual(("step-a",), current.completed_steps)
        looked_up = service.action({"action": "goal_receipt_lookup",
                                    "request_id": request["request_id"]})
        self.assertEqual(("goal_resume", "in_progress"),
                         (looked_up["action"], looked_up["current_goal"]["status"]))

    def test_checked_supervisor_pause_resume_and_fixed_receipt_lookup(self):
        service = DashboardService(self.settings)
        run_id = "supervisor-dashboard-run"
        with SQLiteStore(self.db_path) as store:
            store.update_state(PersistentSupervisor.RUN_KEY,
                {"run_id": run_id, "status": "monitoring", "owner": "private-owner"},
                event_type="test.supervisor_run", event_payload={})
            store.update_state(PersistentSupervisor.LEASE_KEY,
                {"run_id": run_id, "owner": "private-owner",
                 "expires_at": datetime.now(timezone.utc).timestamp() + 60},
                event_type="test.supervisor_lease", event_payload={})
            store.update_state(PersistentSupervisor.CONTROL_KEY,
                {"run_id": run_id, "command": "run", "source": "fixture"},
                event_type="test.supervisor_control", event_payload={})

        pause_id = str(uuid4())
        pause = service.action({"action": "supervisor_pause", "request_id": pause_id,
            "expected_run_id": run_id, "expected_status": "monitoring"})
        self.assertEqual(("accepted", "pause_requested", "supervisor_pause"),
                         (pause["status"], pause["state"], pause["action"]))
        self.assertEqual("replayed", service.action({"action": "supervisor_pause",
            "request_id": pause_id, "expected_run_id": run_id,
            "expected_status": "monitoring"})["status"])
        lookup = service.action({"action": "supervisor_receipt_lookup",
                                 "request_id": pause_id})
        self.assertEqual((True, "supervisor_pause", "pause_requested"),
                         (lookup["found"], lookup["action"], lookup["state"]))
        self.assertNotIn("private-owner", json.dumps(lookup))

        with SQLiteStore(self.db_path) as store:
            current, version = store.get_state(PersistentSupervisor.RUN_KEY)
            store.update_state(PersistentSupervisor.RUN_KEY,
                {**current, "status": "paused"}, event_type="test.supervisor_paused",
                event_payload={}, expected_version=version)
        resumed = service.action({"action": "supervisor_resume",
            "request_id": str(uuid4()), "expected_run_id": run_id,
            "expected_status": "paused"})
        self.assertEqual(("accepted", "run_requested"),
                         (resumed["status"], resumed["state"]))

        with self.assertRaises(DashboardActionError) as invalid:
            service.action({"action": "supervisor_pause", "request_id": str(uuid4()),
                "expected_run_id": run_id, "expected_status": "monitoring",
                "confirmation": "unexpected"})
        self.assertEqual("invalid_request", invalid.exception.code)

    def test_lifecycle_checked_controls_stop_dominance_and_receipt_lookup(self):
        service = DashboardService(self.settings)
        run_id = self.seed_lifecycle()
        stale = {"action": "autonomy_pause", "request_id": str(uuid4()),
                 "expected_run_id": run_id, "expected_status": "paused"}
        with SQLiteStore(self.db_path) as store:
            before_stale = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                            store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        with self.assertRaises(DashboardActionError) as stale_error:
            service.action(stale)
        self.assertEqual("precondition_failed", stale_error.exception.code)
        with SQLiteStore(self.db_path) as store:
            after_stale = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                            store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        self.assertEqual(before_stale, after_stale)

        pause_id = str(uuid4())
        pause = {"action": "autonomy_pause", "request_id": pause_id,
                 "expected_run_id": run_id, "expected_status": "running"}
        paused_request = service.action(pause)
        self.assertEqual("accepted", paused_request["status"])
        self.assertEqual("autonomy_pause", paused_request["action"])
        self.assertEqual("pause_requested", paused_request["state"])
        self.assertEqual(pause_id, paused_request["receipt_id"])
        self.assertEqual("replayed", service.action(pause)["status"])

        stop_id = str(uuid4())
        stop = {"action": "autonomy_stop", "request_id": stop_id,
                "expected_run_id": run_id, "expected_status": "running",
                "confirmation": f"STOP {run_id}"}
        bad_stop = {**stop, "request_id": str(uuid4()), "confirmation": f"STOP {run_id}-other"}
        with SQLiteStore(self.db_path) as store:
            before_bad_stop = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                               store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        with self.assertRaises(DashboardActionError) as wrong_confirmation:
            service.action(bad_stop)
        self.assertEqual("invalid_request", wrong_confirmation.exception.code)
        with SQLiteStore(self.db_path) as store:
            after_bad_stop = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                              store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        self.assertEqual(before_bad_stop, after_bad_stop)

        stop_request = service.action(stop)
        self.assertEqual("accepted", stop_request["status"])
        self.assertEqual("stop_requested", stop_request["state"])
        for action in ("autonomy_pause", "autonomy_resume"):
            request = {"action": action, "request_id": str(uuid4()),
                       "expected_run_id": run_id, "expected_status": "running"}
            with SQLiteStore(self.db_path) as store:
                before = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                          store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
            with self.assertRaises(DashboardActionError) as conflict:
                service.action(request)
            self.assertEqual("invalid_transition", conflict.exception.code)
            self.assertEqual(409, conflict.exception.status)
            with SQLiteStore(self.db_path) as store:
                after = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                         store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
                self.assertEqual("stop", store.get_state("autonomy:control")[0]["command"])
            self.assertEqual(before, after)

        receipt = service.action({"action": "autonomy_receipt_lookup", "request_id": stop_id})
        self.assertTrue(receipt["found"])
        self.assertEqual("autonomy_stop", receipt["action"])
        self.assertEqual("stop_requested", receipt["state"])
        self.assertEqual("running", receipt["current_lifecycle"]["run"]["status"])
        self.assertEqual("stop", receipt["current_lifecycle"]["control"]["command"])
        self.assertTrue(receipt["current_lifecycle"]["lease"]["active"])
        encoded_receipt = json.dumps(receipt)
        self.assertNotIn("test-owner", encoded_receipt)
        self.assertNotIn(str(self.db_path.resolve()), encoded_receipt)
        self.assertNotIn("payload", encoded_receipt)
        unknown = service.action({"action": "autonomy_receipt_lookup", "request_id": str(uuid4())})
        self.assertFalse(unknown["found"])
        self.assertIsNone(unknown["action"])
        self.assertIn("current_lifecycle", unknown)
        with self.assertRaises(DashboardActionError) as bad_lookup:
            service.action({"action": "autonomy_receipt_lookup", "request_id": stop_id,
                            "state_key": "arbitrary:key"})
        self.assertEqual("invalid_request", bad_lookup.exception.code)

    def test_lifecycle_controls_require_active_matching_lease_and_strict_schema(self):
        service = DashboardService(self.settings)
        run_id = self.seed_lifecycle(lease_active=False)
        request = {"action": "autonomy_pause", "request_id": str(uuid4()),
                   "expected_run_id": run_id, "expected_status": "running"}
        with self.assertRaises(DashboardActionError) as no_lease:
            service.action(request)
        self.assertEqual("precondition_failed", no_lease.exception.code)
        self.assertEqual(409, no_lease.exception.status)
        with self.assertRaises(DashboardActionError) as extra:
            service.action({**request, "unexpected": True})
        self.assertEqual("invalid_request", extra.exception.code)
        with self.assertRaises(DashboardActionError) as bad_id:
            service.action({**request, "request_id": "A0000000-0000-4000-8000-000000000000"})
        self.assertEqual("invalid_request", bad_id.exception.code)
        with self.assertRaises(DashboardActionError) as denied_start:
            service.action({"action": "autonomy_start", "request_id": str(uuid4())})
        self.assertEqual("action_not_allowed", denied_start.exception.code)

    def test_http_control_requires_same_origin_and_random_token(self):
        server = DashboardHTTPServer(("127.0.0.1", 0), DashboardService(self.settings))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/", timeout=2) as response:
                html = response.read().decode("utf-8")
            self.assertNotIn(str(self.db_path.resolve()), html)
            self.assertIn("路径不显示", html)
            self.assertIn('id="create-preview"', html)
            self.assertIn('id="create-confirm-submit"', html)
            self.assertIn('id="receipt-lookup-form"', html)
            self.assertIn('id="lifecycle-controls"', html)
            self.assertIn('data-lifecycle-action="autonomy_stop"', html)
            self.assertNotIn('data-lifecycle-action="autonomy_start"', html)
            self.assertNotIn('data-action="autonomy_start"', html)
            self.assertNotIn('data-action="model_start"', html)
            app_url = Request(base + "/app.js")
            with urlopen(app_url, timeout=2) as response:
                app_script = response.read().decode("utf-8")
            self.assertNotIn("reflection_review", app_script)
            self.assertNotIn("supervisor_candidate_review", app_script)
            self.assertIn("confirmation_token", app_script)
            self.assertIn("goal_create_preview", app_script)
            self.assertIn("clearCreatePreview", app_script)
            self.assertIn("goal_receipt_lookup", app_script)
            self.assertIn("autonomy_pause", app_script)
            self.assertIn("autonomy_stop", app_script)
            self.assertIn("autonomy_receipt_lookup", app_script)
            self.assertIn("stop_requested", app_script)
            with urlopen(base + "/style.css", timeout=2) as response:
                self.assertIn("alert-list", response.read().decode("utf-8"))
            with urlopen(base + "/api/snapshot", timeout=2) as response:
                snapshot = json.loads(response.read().decode("utf-8"))
                self.assertEqual(1, snapshot["schema_version"])
                self.assertIsNone(snapshot["project"]["database"])
                self.assertNotIn(str(self.db_path.resolve()), json.dumps(snapshot))
            token = re.search(r'name="control-token" content="([^"]+)"', html).group(1)
            bad = Request(base + "/api/action",
                data=b'{"action":"autonomy_pause"}', method="POST",
                headers={"Content-Type": "application/json",
                         "Origin": "https://attacker.example",
                         "X-Control-Token": token})
            with self.assertRaises(HTTPError) as denied:
                urlopen(bad, timeout=2)
            self.assertEqual(403, denied.exception.code)
            denied.exception.close()

            with SQLiteStore(self.db_path) as store:
                before = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                          store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
            for action in ("autonomy_start",
                           "model_start", "reflection_review", "supervisor_candidate_review",
                           "scheduler_start", "supervisor_start", "tool_execute", "shell_execute",
                           "path_browse", "config_update", "b1_start", "b2_start"):
                denied_action = Request(base + "/api/action",
                    data=json.dumps({"action": action, "candidate_id": "missing",
                                     "decision": "approve"}).encode(), method="POST",
                    headers={"Content-Type": "application/json", "Origin": base,
                             "X-Control-Token": token})
                with self.assertRaises(HTTPError) as response:
                    urlopen(denied_action, timeout=2)
                self.assertEqual(403, response.exception.code)
                self.assertEqual("action_not_allowed",
                    json.loads(response.exception.read().decode())["error"])
                response.exception.close()
            with SQLiteStore(self.db_path) as store:
                after = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                         store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
            self.assertEqual(before, after)

            wrong_host = Request(base + "/api/action", data=b'{"action":"autonomy_pause"}', method="POST",
                headers={"Content-Type": "application/json", "Origin": base,
                         "Host": "attacker.example", "X-Control-Token": token})
            with self.assertRaises(HTTPError) as denied_host:
                urlopen(wrong_host, timeout=2)
            self.assertEqual(403, denied_host.exception.code)
            denied_host.exception.close()

            wrong_content_type = Request(base + "/api/action", data=b'{"action":"autonomy_pause"}',
                method="POST", headers={"Content-Type": "application/json; charset=utf-8",
                    "Origin": base, "X-Control-Token": token})
            with self.assertRaises(HTTPError) as denied_content_type:
                urlopen(wrong_content_type, timeout=2)
            self.assertEqual(403, denied_content_type.exception.code)
            denied_content_type.exception.close()

            oversized = Request(base + "/api/action", data=b" " * 16_385, method="POST",
                headers={"Content-Type": "application/json", "Origin": base,
                         "X-Control-Token": token})
            with self.assertRaises(HTTPError) as denied_size:
                urlopen(oversized, timeout=2)
            self.assertEqual(413, denied_size.exception.code)
            denied_size.exception.close()

            lifecycle_run_id = self.seed_lifecycle()
            pause_request_id = str(uuid4())
            pause_http = Request(base + "/api/action",
                data=json.dumps({"action": "autonomy_pause", "request_id": pause_request_id,
                    "expected_run_id": lifecycle_run_id, "expected_status": "running"}).encode(),
                method="POST", headers={"Content-Type": "application/json", "Origin": base,
                                         "X-Control-Token": token})
            with urlopen(pause_http, timeout=2) as response:
                self.assertEqual(202, response.status)
                pause_body = json.loads(response.read().decode("utf-8"))
            self.assertTrue(pause_body["ok"])
            self.assertEqual("pause_requested", pause_body["result"]["state"])

            stop_request_id = str(uuid4())
            stop_http = Request(base + "/api/action",
                data=json.dumps({"action": "autonomy_stop", "request_id": stop_request_id,
                    "expected_run_id": lifecycle_run_id, "expected_status": "running",
                    "confirmation": f"STOP {lifecycle_run_id}"}).encode(), method="POST",
                headers={"Content-Type": "application/json", "Origin": base,
                         "X-Control-Token": token})
            with urlopen(stop_http, timeout=2) as response:
                self.assertEqual(202, response.status)
                stop_body = json.loads(response.read().decode("utf-8"))
            self.assertEqual("stop_requested", stop_body["result"]["state"])

            life_receipt_http = Request(base + "/api/action",
                data=json.dumps({"action": "autonomy_receipt_lookup",
                                 "request_id": stop_request_id}).encode(), method="POST",
                headers={"Content-Type": "application/json", "Origin": base,
                         "X-Control-Token": token})
            with urlopen(life_receipt_http, timeout=2) as response:
                life_receipt_body = json.loads(response.read().decode("utf-8"))
            self.assertTrue(life_receipt_body["result"]["found"])
            self.assertEqual("autonomy_stop", life_receipt_body["result"]["action"])
            self.assertEqual("running", life_receipt_body["result"]["current_lifecycle"]["run"]["status"])
            self.assertEqual("stop", life_receipt_body["result"]["current_lifecycle"]["control"]["command"])

            http_request_id = str(uuid4())
            create_payload = {"request_id": http_request_id, "goal_id": "http-goal",
                "title": "HTTP goal", "kind": "user_task", "priority": 80,
                "max_cycles": 5, "max_tool_calls": 0, "deadline_at": None}
            preview_request = Request(base + "/api/action",
                data=json.dumps({"action": "goal_create_preview", **create_payload}).encode(), method="POST",
                headers={"Content-Type": "application/json",
                         "Origin": base, "X-Control-Token": token})
            with urlopen(preview_request, timeout=2) as response:
                preview_body = json.loads(response.read().decode("utf-8"))
            self.assertTrue(preview_body["ok"])
            confirmation = preview_body["result"]
            self.assertEqual(http_request_id, confirmation["request_id"])
            self.assertEqual(create_payload["title"], confirmation["summary"]["title"])
            self.assertEqual(60, int((datetime.fromisoformat(confirmation["expires_at"])
                                      - datetime.fromisoformat(confirmation["issued_at"])).total_seconds()))
            good = Request(base + "/api/action",
                data=json.dumps({"action": "goal_create", **create_payload,
                    "confirmation_token": confirmation["confirmation_token"],
                    "confirmed": True}).encode(), method="POST",
                headers={"Content-Type": "application/json", "Origin": base,
                         "X-Control-Token": token})
            with urlopen(good, timeout=2) as response:
                body = json.loads(response.read().decode("utf-8"))
            self.assertTrue(body["ok"])
            self.assertEqual("accepted", body["result"]["status"])
            self.assertEqual("goal_create", body["result"]["action"])
            self.assertTrue(body["result"]["receipt_id"])
            lookup = Request(base + "/api/action",
                data=json.dumps({"action": "goal_receipt_lookup",
                                 "request_id": http_request_id}).encode(), method="POST",
                headers={"Content-Type": "application/json", "Origin": base,
                         "X-Control-Token": token})
            with urlopen(lookup, timeout=2) as response:
                receipt_body = json.loads(response.read().decode("utf-8"))
            self.assertTrue(receipt_body["ok"])
            self.assertEqual(http_request_id, receipt_body["result"]["request_id"])
            self.assertEqual("http-goal", receipt_body["result"]["target_id"])
            self.assertEqual("accepted", receipt_body["result"]["result"])
            self.assertEqual("pending", receipt_body["result"]["current_goal"]["status"])
            invalid_lookup = Request(base + "/api/action",
                data=b'{"action":"goal_receipt_lookup","request_id":"A0000000-0000-4000-8000-000000000000"}',
                method="POST", headers={"Content-Type": "application/json", "Origin": base,
                                         "X-Control-Token": token})
            with self.assertRaises(HTTPError) as invalid_receipt_id:
                urlopen(invalid_lookup, timeout=2)
            self.assertEqual(400, invalid_receipt_id.exception.code)
            self.assertEqual("invalid_request",
                json.loads(invalid_receipt_id.exception.read().decode())["error"])
            invalid_receipt_id.exception.close()
            with SQLiteStore(self.db_path) as store:
                goal = GoalManager(store).get("http-goal")
                self.assertEqual("stop", store.get_state("autonomy:control")[0]["command"])
            self.assertEqual("pending", goal.status.value)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_local_conversation_routes_are_same_origin_ram_only_and_text_only(self):
        from autonomous_ai.local_conversation import LocalConversationService

        class FakeAdapter:
            transport_model_selector = "private-selector-must-not-escape"
            public_model_id = "safe-local"
            def generate(self, messages, **_kwargs):
                return "<img src=x onerror=alert(1)> **literal**"

        run_id = self.seed_lifecycle()
        with SQLiteStore(self.db_path) as store:
            store.update_state("autonomy:control", {"command": "run", "run_id": run_id},
                event_type="test.lifecycle.control", event_payload={})
            run, version = store.get_state("autonomy:run")
            store.update_state("autonomy:run", {**run, "owner": "test-owner"},
                event_type="test.lifecycle.owner", event_payload={}, expected_version=version)
        adapter = FakeAdapter()
        service = DashboardService(self.settings, conversation_adapter=adapter)
        server = DashboardHTTPServer(("127.0.0.1", 0), service)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        token = server.control_token
        session_id = service.local_conversation._session_id
        try:
            with urlopen(base + "/", timeout=2) as response:
                page = response.read().decode("utf-8")
            self.assertIn('id="local-conversation"', page)
            self.assertIn('id="conversation-input"', page)
            with urlopen(Request(base + "/api/conversation", headers={"X-Control-Token": token}), timeout=2) as response:
                self.assertEqual("no-store", response.headers["Cache-Control"])
                self.assertNotIn("Access-Control-Allow-Origin", response.headers)
                initial = json.loads(response.read().decode("utf-8"))
            session_id = initial["result"]["session_id"]

            bad_token = Request(base + "/api/conversation/status",
                                headers={"X-Control-Token": "wrong-token"})
            with self.assertRaises(HTTPError) as token_error:
                urlopen(bad_token, timeout=2)
            self.assertEqual(403, token_error.exception.code)
            self.assertNotIn("Access-Control-Allow-Origin", token_error.exception.headers)
            token_error.exception.close()
            wrong_host = Request(base + "/api/conversation/status",
                headers={"Host": "attacker.example", "X-Control-Token": token})
            with self.assertRaises(HTTPError) as host_error:
                urlopen(wrong_host, timeout=2)
            self.assertEqual(403, host_error.exception.code)
            host_error.exception.close()
            wrong_origin_get = Request(base + "/api/conversation",
                headers={"Origin": "https://attacker.example", "X-Control-Token": token})
            with self.assertRaises(HTTPError) as origin_error:
                urlopen(wrong_origin_get, timeout=2)
            self.assertEqual(403, origin_error.exception.code)
            self.assertEqual("invalid_origin", json.loads(origin_error.exception.read())["error"]["code"])
            origin_error.exception.close()
            options = Request(base + "/api/conversation", method="OPTIONS",
                              headers={"X-Control-Token": token})
            with self.assertRaises(HTTPError) as options_error:
                urlopen(options, timeout=2)
            self.assertEqual(405, options_error.exception.code)
            self.assertNotIn("Access-Control-Allow-Origin", options_error.exception.headers)
            options_error.exception.close()
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            connection.putrequest("POST", "/api/conversation/cancel", skip_host=True)
            connection.putheader("Host", f"127.0.0.1:{server.server_port}")
            connection.putheader("X-Control-Token", token)
            connection.putheader("Origin", base)
            connection.putheader("Origin", base)
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", "2")
            connection.endheaders(b"{}")
            duplicate_origin = connection.getresponse()
            self.assertEqual(403, duplicate_origin.status)
            self.assertEqual("invalid_origin", json.loads(duplicate_origin.read())["error"]["code"])
            self.assertNotIn("Access-Control-Allow-Origin", duplicate_origin.headers)
            connection.close()

            missing_origin = Request(base + "/api/conversation/turn",
                data=json.dumps({"session_id": session_id, "request_id": str(uuid4()), "text": "hello"}).encode(),
                method="POST", headers={"Content-Type": "application/json", "X-Control-Token": token})
            with self.assertRaises(HTTPError) as no_origin:
                urlopen(missing_origin, timeout=2)
            self.assertEqual(403, no_origin.exception.code)
            self.assertEqual("invalid_origin", json.loads(no_origin.exception.read())["error"]["code"])
            no_origin.exception.close()

            duplicate_json = Request(base + "/api/conversation/turn",
                data=("{\"session_id\":\"%s\",\"request_id\":\"%s\",\"text\":\"one\",\"text\":\"two\"}" %
                    (session_id, str(uuid4()))).encode(), method="POST",
                headers={"Content-Type": "application/json", "Origin": base,
                         "X-Control-Token": token})
            with self.assertRaises(HTTPError) as duplicate_error:
                urlopen(duplicate_json, timeout=2)
            self.assertEqual(400, duplicate_error.exception.code)
            self.assertEqual("invalid_request", json.loads(duplicate_error.exception.read())["error"]["code"])
            duplicate_error.exception.close()

            too_large = Request(base + "/api/conversation/turn", data=b"x" * 10_241,
                method="POST", headers={"Content-Type": "application/json", "Origin": base,
                                         "X-Control-Token": token})
            with self.assertRaises(HTTPError) as large_error:
                urlopen(too_large, timeout=2)
            self.assertEqual(413, large_error.exception.code)
            self.assertEqual("request_too_large", json.loads(large_error.exception.read())["error"]["code"])
            large_error.exception.close()

            text_value = "<script>user text</script> [link](javascript:alert(1))"
            request_id = str(uuid4())
            turn = Request(base + "/api/conversation/turn",
                data=json.dumps({"session_id": session_id, "request_id": request_id,
                                 "text": text_value}).encode(), method="POST",
                headers={"Content-Type": "application/json", "Origin": base,
                         "X-Control-Token": token})
            with urlopen(turn, timeout=3) as response:
                turn_body = json.loads(response.read().decode("utf-8"))
            self.assertTrue(turn_body["ok"])
            self.assertEqual("<img src=x onerror=alert(1)> **literal**",
                             turn_body["result"]["assistant_text"])
            transcript = Request(base + "/api/conversation", headers={"X-Control-Token": token})
            with urlopen(transcript, timeout=2) as response:
                content = response.read().decode("utf-8")
            self.assertIn(text_value, content)
            self.assertIn("<img src=x onerror=alert(1)>", content)
            self.assertNotIn("private-selector-must-not-escape", content)

            status_req = Request(base + "/api/conversation/status", headers={"X-Control-Token": token})
            with urlopen(status_req, timeout=2) as response:
                status = json.loads(response.read().decode("utf-8"))["result"]
            self.assertEqual("safe-local", status["model_id"])
            self.assertNotIn("session_id", status)
            self.assertNotIn("request_id", status)
            self.assertNotIn("assistant_text", status)
            with SQLiteStore(self.db_path) as store:
                stored = json.dumps({"states": store.list_states(),
                    "events": [event.payload for event in store.list_events()]})
            self.assertNotIn(text_value, stored)
            self.assertNotIn("private-selector-must-not-escape", stored)

            query = Request(base + "/api/conversation?secret=query-text",
                            headers={"X-Control-Token": token})
            captured_log = io.StringIO()
            with redirect_stderr(captured_log):
                with self.assertRaises(HTTPError) as query_error:
                    urlopen(query, timeout=2)
            self.assertEqual(404, query_error.exception.code)
            query_error.exception.close()
            self.assertNotIn("secret=query-text", captured_log.getvalue())
            self.assertNotIn(text_value, captured_log.getvalue())

            script = (Path(__file__).resolve().parents[1] / "autonomous_ai" / "dashboard_static" / "app.js").read_text()
            self.assertNotIn("innerHTML", script)
            self.assertNotIn("localStorage", script)
            self.assertIn("body.textContent = message.text", script)
        finally:
            server.shutdown()
            server.server_close()
            service.close()
            thread.join(timeout=2)

    def test_dashboard_handler_cap_and_slow_header_deadline(self):
        server = DashboardHTTPServer(("127.0.0.1", 0), DashboardService(self.settings))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        address = ("127.0.0.1", server.server_port)
        sockets = []
        try:
            for _ in range(16):
                client = socket.create_connection(address, timeout=2)
                client.settimeout(2)
                client.sendall(b"GET / HTTP/1.1\r\n")
                sockets.append(client)
            deadline = time.monotonic() + 1
            while server._handler_slots._value and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(0, server._handler_slots._value)
            seventeenth = socket.create_connection(address, timeout=2)
            seventeenth.settimeout(2)
            try:
                response = seventeenth.recv(256)
                self.assertTrue(not response or b"503 Service Unavailable" in response)
            finally:
                seventeenth.close()
        finally:
            for client in sockets:
                try: client.close()
                except OSError: pass
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        slow_server = DashboardHTTPServer(("127.0.0.1", 0), DashboardService(self.settings))
        slow_thread = threading.Thread(target=slow_server.serve_forever, daemon=True)
        slow_thread.start()
        slow = socket.create_connection(("127.0.0.1", slow_server.server_port), timeout=2)
        slow.settimeout(6)
        started = time.monotonic()
        slow.sendall(b"GET /api/conversation/status HTTP/1.1\r\n")
        try:
            response = slow.recv(256)
            self.assertEqual(b"", response)
            self.assertLess(time.monotonic() - started, 5.8)
        finally:
            slow.close()
            slow_server.shutdown()
            slow_server.server_close()
            slow_thread.join(timeout=2)

    def test_raw_request_line_and_header_limits_precede_header_parser(self):
        class CountingServer(DashboardHTTPServer):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.worker_starts = 0
            def process_request_thread(self, request, client_address):
                self.worker_starts += 1
                return super().process_request_thread(request, client_address)
        server = CountingServer(("127.0.0.1", 0), DashboardService(self.settings))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        address = ("127.0.0.1", server.server_port)
        payloads = (
            b"GET /api/conversation/" + b"x" * 2050 + b" HTTP/1.1\r\n\r\n",
            b"GET /api/conversation/status HTTP/1.1\r\nX-Large: " + b"s" * 2041 + b"\r\n\r\n",
            b"GET /api/conversation/status HTTP/1.1\r\n" +
                b"".join(f"X-{i}: x\r\n".encode() for i in range(33)) + b"\r\n",
            b"GET /api/conversation/status HTTP/1.1\r\n" +
                b"".join(f"X-{i}: ".encode() + b"v" * 1800 + b"\r\n" for i in range(5)) + b"\r\n",
        )
        try:
            for index, payload in enumerate(payloads, start=1):
                client = socket.create_connection(address, timeout=2)
                client.settimeout(2)
                try:
                    client.sendall(payload)
                    response = client.recv(4096)
                    self.assertNotIn(b"x" * 100, response)
                    self.assertNotIn(b"s" * 100, response)
                    self.assertNotIn(b"v" * 100, response)
                finally:
                    client.close()
                deadline = time.monotonic() + 2
                while server._handler_slots._value != 16 and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertEqual(16, server._handler_slots._value)
                self.assertEqual(index, server.worker_starts)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_slow_conversation_header_closes_but_slow_legacy_handler_completes(self):
        server = DashboardHTTPServer(("127.0.0.1", 0), DashboardService(self.settings))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = socket.create_connection(("127.0.0.1", server.server_port), timeout=2)
        client.settimeout(7)
        started = time.monotonic()
        received = bytearray()
        try:
            client.sendall(b"GET /api/conversation/status HTTP/1.1\r\nX-Control-Token: x\r\n")
            while True:
                data = client.recv(256)
                if not data: break
                received.extend(data)
            self.assertLess(time.monotonic() - started, 6)
            self.assertEqual(b"", bytes(received))
        finally:
            client.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

        class SlowBodyAdapter:
            transport_model_selector = "private"
            public_model_id = "local"
            def generate(self, *_args, **_kwargs): return "ok"
        body_service = DashboardService(self.settings, conversation_adapter=SlowBodyAdapter())
        body_server = DashboardHTTPServer(("127.0.0.1", 0), body_service)
        body_thread = threading.Thread(target=body_server.serve_forever, daemon=True)
        body_thread.start()
        body = socket.create_connection(("127.0.0.1", body_server.server_port), timeout=2)
        body.settimeout(7)
        body_start = time.monotonic()
        try:
            origin = f"http://127.0.0.1:{body_server.server_port}"
            headers = (f"POST /api/conversation/turn HTTP/1.1\r\nHost: 127.0.0.1:{body_server.server_port}\r\n"
                       f"X-Control-Token: {body_server.control_token}\r\nOrigin: {origin}\r\n"
                       "Content-Type: application/json\r\nContent-Length: 10\r\n\r\n").encode()
            body.sendall(headers + b"{}")
            result = bytearray()
            while True:
                data = body.recv(256)
                if not data: break
                result.extend(data)
            self.assertEqual(b"", bytes(result))
            self.assertLess(time.monotonic() - body_start, 6)
        finally:
            body.close()
            body_server.shutdown()
            body_server.server_close()
            body_thread.join(timeout=2)

        slow_server = DashboardHTTPServer(("127.0.0.1", 0), DashboardService(self.settings))
        slow_thread = threading.Thread(target=slow_server.serve_forever, daemon=True)
        slow_thread.start()
        def delayed_get(handler):
            time.sleep(5.2)
            handler.send_response(200)
            handler.send_header("Content-Length", "2")
            handler.end_headers()
            handler.wfile.write(b"ok")
        try:
            with patch.object(DashboardHandler, "do_GET", delayed_get):
                client = socket.create_connection(("127.0.0.1", slow_server.server_port), timeout=2)
                client.settimeout(7)
                client.sendall(b"GET /legacy-slow HTTP/1.1\r\nHost: localhost\r\n\r\n")
                response = bytearray()
                while True:
                    data = client.recv(1024)
                    if not data: break
                    response.extend(data)
                client.close()
            self.assertIn(b"200 OK", response)
            self.assertTrue(response.endswith(b"ok"))
        finally:
            slow_server.shutdown()
            slow_server.server_close()
            slow_thread.join(timeout=2)




    def test_clipboard_routes_are_opt_in_post_only_and_body_is_transient(self):
        from autonomous_ai.clipboard_coordinator import ClipboardPreview, ClipboardStatus
        calls = []
        def propose(value):
            calls.append(("propose", value.text))
            return ClipboardPreview(value.request_id, str(uuid4()), value.goal_id, value.operation,
                value.text, "a" * 64, len(value.text), len(value.text.encode()), expires_at="2030-01-01T00:00:00+00:00")
        def confirm(value):
            calls.append(("confirm", value.request_id))
            return ClipboardStatus(value.request_id, value.action_id, value.goal_id, value.operation,
                "verified", None, value.content_sha256, value.content_chars, value.content_utf8_bytes,
                1, "now", "later", encoding="CF_UNICODETEXT/UTF-16LE/CRLF", verification="matched")
        capability = {"propose": propose, "confirm": confirm,
                      "status": lambda **kwargs: None}
        server = DashboardHTTPServer(("127.0.0.1", 0),
            DashboardService(self.settings, clipboard_capability=capability))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/", timeout=2) as response:
                html = response.read().decode()
            token = re.search(r'name="control-token" content="([^"]+)"', html).group(1)
            self.assertIn('name="clipboard-available" content="true"', html)
            payload = {"request_id": str(uuid4()), "operation": "clipboard_set_text",
                       "goal_id": "goal-1", "text": "__SECRET_SENTINEL__"}
            request = Request(base + "/api/clipboard/proposal", data=json.dumps(payload).encode(), method="POST",
                headers={"Content-Type": "application/json", "Origin": base, "X-Control-Token": token})
            with urlopen(request, timeout=2) as response:
                proposal = json.loads(response.read())
                self.assertEqual("__SECRET_SENTINEL__", proposal["result"]["text"])
                self.assertEqual("no-store", response.headers.get("Cache-Control"))
            result = proposal["result"]
            confirmation = {key: result[key] for key in ("request_id", "action_id", "goal_id", "operation",
                "content_sha256", "content_chars", "content_utf8_bytes")}
            confirmation.update(confirmed=True, non_sensitive_attested=True)
            request = Request(base + "/api/clipboard/confirm", data=json.dumps(confirmation).encode(), method="POST",
                headers={"Content-Type": "application/json", "Origin": base, "X-Control-Token": token})
            with urlopen(request, timeout=2) as response:
                confirmed = json.loads(response.read())
                self.assertNotIn("text", confirmed["result"])
            self.assertEqual([("propose", "__SECRET_SENTINEL__"), ("confirm", payload["request_id"])], calls)
            with urlopen(base + "/api/snapshot", timeout=2) as response:
                self.assertNotIn("__SECRET_SENTINEL__", response.read().decode())
            with self.assertRaises(HTTPError) as get_denied:
                urlopen(base + "/api/clipboard/status", timeout=2)
            self.assertEqual(405, get_denied.exception.code)
            get_denied.exception.close()
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_clipboard_routes_default_unavailable(self):
        server = DashboardHTTPServer(("127.0.0.1", 0), DashboardService(self.settings))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/", timeout=2) as response:
                self.assertIn('name="clipboard-available" content="false"', response.read().decode())
            with urlopen(base + "/", timeout=2) as response:
                html = response.read().decode()
            token = re.search(r'name="control-token" content="([^"]+)"', html).group(1)
            request = Request(base + "/api/clipboard/status", data=b'{"request_id":"x"}', method="POST",
                headers={"Content-Type": "application/json", "Origin": base, "X-Control-Token": token})
            with self.assertRaises(HTTPError) as unavailable:
                urlopen(request, timeout=2)
            self.assertEqual(503, unavailable.exception.code)
            unavailable.exception.close()
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_clipboard_capability_setter_is_prestart_once_and_fail_closed(self):
        import socket
        capability = {"propose": lambda _: None, "confirm": lambda _: None,
                      "status": lambda **_: None}

        def make_handle():
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            return DashboardServerHandle(self.settings, port=port)

        handle = make_handle()
        try:
            self.assertIsNone(handle.service.clipboard_capability)
            handle.set_clipboard_capability(capability)
            self.assertIs(handle.service.clipboard_capability, capability)
            with self.assertRaises(RuntimeError):
                handle.set_clipboard_capability(capability)
        finally:
            handle.close()

        closed = make_handle()
        closed.close()
        with self.assertRaises(RuntimeError):
            closed.set_clipboard_capability(capability)

        started = make_handle()
        try:
            started.start()
            with urlopen(f"http://127.0.0.1:{started.port}/", timeout=2):
                pass
            with self.assertRaises(RuntimeError):
                started.set_clipboard_capability(capability)
        finally:
            started.shutdown()
            started.wait(2)
            started.close()

        invalid = make_handle()
        try:
            with self.assertRaises(RuntimeError):
                invalid.set_clipboard_capability({"propose": lambda _: None})
            self.assertIsNone(invalid.service.clipboard_capability)
        finally:
            invalid.close()

    def test_goal_continuity_http_returns_only_readonly_projection(self):
        from autonomous_ai.goals import GoalManager, GoalStatus
        goal_id = "continuity-dashboard-safe"
        with SQLiteStore(self.db_path) as store:
            goals = GoalManager(store)
            goals.create(goal_id, "PRIVATE_TITLE_SHOULD_NOT_ESCAPE")
            goals.transition(goal_id, GoalStatus.IN_PROGRESS, command_id="continuity-start")
            goals.complete_step(goal_id, "PRIVATE_STEP_SHOULD_NOT_ESCAPE", command_id="continuity-step")
            before = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                      store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
        server = DashboardHTTPServer(("127.0.0.1", 0), DashboardService(self.settings))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/", timeout=2) as response:
                html = response.read().decode()
            token = re.search(r'name="control-token" content="([^"]+)"', html).group(1)
            request = Request(base + "/api/goal-continuity", data=json.dumps({"goal_id": goal_id}).encode(),
                method="POST", headers={"Content-Type": "application/json", "Origin": base,
                                         "X-Control-Token": token})
            with urlopen(request, timeout=3) as response:
                body = response.read().decode()
                self.assertEqual("no-store", response.headers.get("Cache-Control"))
            result = json.loads(body)["result"]
            self.assertEqual({"projection_version", "goal_id", "status", "last_completed", "pending",
                "blocker", "next_required_action", "updated_at", "evidence", "unknown"}, set(result))
            self.assertEqual("goal_step_recorded", result["last_completed"])
            self.assertLessEqual(len(result["evidence"]), 12)
            self.assertNotIn("PRIVATE_TITLE_SHOULD_NOT_ESCAPE", body)
            self.assertNotIn("PRIVATE_STEP_SHOULD_NOT_ESCAPE", body)
            with SQLiteStore(self.db_path) as store:
                after = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                         store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0])
            self.assertEqual(before, after)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_goal_continuity_http_unknown_for_missing_or_conflicting_and_rejects_extra_keys(self):
        from autonomous_ai.goals import GoalManager
        with SQLiteStore(self.db_path) as store:
            GoalManager(store).create("continuity-dashboard-conflict", "private")
            state, version = store.get_state("goal:continuity-dashboard-conflict")
            store.update_state("goal:continuity-dashboard-conflict", {**state, "goal_id": "conflicting-goal"},
                event_type="goal.test_conflict", event_payload={"goal_id": "continuity-dashboard-conflict",
                    "private": "PRIVATE_EVENT_PAYLOAD"}, expected_version=version)
        server = DashboardHTTPServer(("127.0.0.1", 0), DashboardService(self.settings))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/", timeout=2) as response:
                html = response.read().decode()
            token = re.search(r'name="control-token" content="([^"]+)"', html).group(1)
            for goal_id in ("continuity-does-not-exist", "continuity-dashboard-conflict"):
                request = Request(base + "/api/goal-continuity", data=json.dumps({"goal_id": goal_id}).encode(),
                    method="POST", headers={"Content-Type": "application/json", "Origin": base,
                                             "X-Control-Token": token})
                with urlopen(request, timeout=3) as response:
                    body = response.read().decode()
                result = json.loads(body)["result"]
                self.assertEqual("unknown", result["status"])
                self.assertEqual("unknown", result["next_required_action"])
                self.assertNotIn("PRIVATE_EVENT_PAYLOAD", body)
            extra = Request(base + "/api/goal-continuity",
                data=b'{"goal_id":"continuity-does-not-exist","extra":true}', method="POST",
                headers={"Content-Type": "application/json", "Origin": base, "X-Control-Token": token})
            with self.assertRaises(HTTPError) as rejected:
                urlopen(extra, timeout=3)
            self.assertEqual(400, rejected.exception.code)
            self.assertEqual("invalid_request", json.loads(rejected.exception.read())["error"]["code"])
            rejected.exception.close()
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_memory_inspection_and_prepare_are_explicit_private_and_readonly(self):
        import hashlib
        from autonomous_ai.memory import MemoryCategory, MemoryStore
        with SQLiteStore(self.db_path) as store:
            source = store.append_event("test.memory_source", {"source": "safe"}, event_id=str(uuid4()))
            memory = MemoryStore(store).add(MemoryCategory.SEMANTIC, "M26_PRIVATE_ORIGINAL_BODY",
                source_event_id=source.event_id, confidence=0.75, claim_key="private.claim")
            inspected = MemoryStore(store).inspect_get(memory.memory_id)
            before = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                      store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0],
                      store._connection.execute("SELECT COUNT(*) FROM memory_history").fetchone()[0])
        server = DashboardHTTPServer(("127.0.0.1", 0), DashboardService(self.settings))
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        def post(path, payload):
            request = Request(base + path, data=json.dumps(payload).encode(), method="POST",
                headers={"Content-Type": "application/json", "Origin": base, "X-Control-Token": token})
            with urlopen(request, timeout=3) as response:
                return json.loads(response.read())
        try:
            with urlopen(base + "/", timeout=2) as response:
                html = response.read().decode()
            token = re.search(r'name="control-token" content="([^\"]+)"', html).group(1)
            listing = post("/api/memory/list", {})["result"]
            self.assertEqual(1, len(listing))
            self.assertNotIn("content", listing[0])
            self.assertNotIn("M26_PRIVATE_ORIGINAL_BODY", json.dumps(listing))
            detail = post("/api/memory/inspect", {"memory_id": memory.memory_id})["result"]
            self.assertEqual("M26_PRIVATE_ORIGINAL_BODY", detail["content"])
            self.assertEqual(hashlib.sha256(detail["content"].encode()).hexdigest(), detail["content_sha256"])
            prepare = {"request_id": str(uuid4()), "memory_id": memory.memory_id, "operation": "correct",
                "expected_version": inspected.version, "expected_updated_at": inspected.updated_at,
                "original_content_sha256": detail["content_sha256"], "new_content": "M26_PRIVATE_CORRECTED_BODY"}
            response = post("/api/memory/prepare", prepare)["result"]
            self.assertIn("confirmation_token", response)
            self.assertNotIn("M26_PRIVATE_ORIGINAL_BODY", json.dumps(response))
            self.assertNotIn("M26_PRIVATE_CORRECTED_BODY", json.dumps(response))
            with SQLiteStore(self.db_path) as store:
                after = (store._connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                         store._connection.execute("SELECT COUNT(*) FROM state").fetchone()[0],
                         store._connection.execute("SELECT COUNT(*) FROM memory_history").fetchone()[0])
            self.assertEqual(before, after)
            with urlopen(base + "/api/snapshot", timeout=3) as response:
                snapshot = response.read().decode()
            self.assertNotIn("M26_PRIVATE_ORIGINAL_BODY", snapshot)
            self.assertNotIn("M26_PRIVATE_CORRECTED_BODY", snapshot)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_memory_checked_commit_replay_stale_forgery_and_archive(self):
        import hashlib
        from autonomous_ai.memory import MemoryCategory, MemoryStore
        with SQLiteStore(self.db_path) as store:
            source = store.append_event("test.memory_source", {"source": "safe"}, event_id=str(uuid4()))
            memory = MemoryStore(store).add(MemoryCategory.EPISODIC, "original correction target",
                source_event_id=source.event_id)
            inspected = MemoryStore(store).inspect_get(memory.memory_id)
        server = DashboardHTTPServer(("127.0.0.1", 0), DashboardService(self.settings))
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        def post(path, payload):
            request = Request(base + path, data=json.dumps(payload).encode(), method="POST",
                headers={"Content-Type": "application/json", "Origin": base, "X-Control-Token": token})
            try:
                with urlopen(request, timeout=3) as response:
                    return response.status, json.loads(response.read())
            except HTTPError as error:
                result = (error.code, json.loads(error.read()))
                error.close()
                return result
        try:
            with urlopen(base + "/", timeout=2) as response:
                html = response.read().decode()
            token = re.search(r'name="control-token" content="([^\"]+)"', html).group(1)
            original_hash = hashlib.sha256(inspected.content.encode()).hexdigest()
            prepare = {"request_id": str(uuid4()), "memory_id": memory.memory_id, "operation": "correct",
                "expected_version": inspected.version, "expected_updated_at": inspected.updated_at,
                "original_content_sha256": original_hash, "new_content": "corrected once"}
            prepared = post("/api/memory/prepare", prepare)[1]["result"]
            commit = {**prepare, "human_confirmed": True, "confirmation_token": prepared["confirmation_token"]}
            first_status, first = post("/api/memory/commit", commit)
            replay_status, replay = post("/api/memory/commit", commit)
            self.assertEqual(200, first_status); self.assertEqual("corrected", first["result"]["status"])
            self.assertEqual(200, replay_status); self.assertEqual("replayed", replay["result"]["status"])

            with SQLiteStore(self.db_path) as store:
                stale_inspect = MemoryStore(store).inspect_get(memory.memory_id)
            stale_prepare = {"request_id": str(uuid4()), "memory_id": memory.memory_id, "operation": "correct",
                "expected_version": stale_inspect.version, "expected_updated_at": stale_inspect.updated_at,
                "original_content_sha256": hashlib.sha256(stale_inspect.content.encode()).hexdigest(),
                "new_content": "prepared but becomes stale"}
            stale_token = post("/api/memory/prepare", stale_prepare)[1]["result"]["confirmation_token"]
            with SQLiteStore(self.db_path) as store:
                MemoryStore(store).correct_checked(request_id=str(uuid4()),
                    memory_id=memory.memory_id, expected_version=stale_inspect.version,
                    expected_updated_at=stale_inspect.updated_at,
                    original_content_sha256=stale_prepare["original_content_sha256"],
                    new_content="concurrent corrected version", human_confirmed=True)
            stale_status, stale = post("/api/memory/commit", {**stale_prepare, "human_confirmed": True,
                "confirmation_token": stale_token})
            self.assertEqual(409, stale_status); self.assertEqual("memory_stale", stale["error"]["code"])

            with SQLiteStore(self.db_path) as store:
                current = MemoryStore(store).inspect_get(memory.memory_id)
            archive_prepare = {"request_id": str(uuid4()), "memory_id": memory.memory_id, "operation": "archive",
                "expected_version": current.version, "expected_updated_at": current.updated_at,
                "original_content_sha256": hashlib.sha256(current.content.encode()).hexdigest(), "new_content": None}
            archive_token = post("/api/memory/prepare", archive_prepare)[1]["result"]["confirmation_token"]
            with SQLiteStore(self.db_path) as store:
                archive_events_before = store._connection.execute(
                    "SELECT COUNT(*) FROM events WHERE event_type='memory.user_archived'").fetchone()[0]
            forged_status, forged = post("/api/memory/commit", {**archive_prepare, "human_confirmed": True,
                "confirmation_token": archive_token[:-1] + ("A" if archive_token[-1] != "A" else "B")})
            self.assertEqual(400, forged_status); self.assertEqual("memory_invalid_request", forged["error"]["code"])
            with SQLiteStore(self.db_path) as store:
                self.assertEqual(archive_events_before, store._connection.execute(
                    "SELECT COUNT(*) FROM events WHERE event_type='memory.user_archived'").fetchone()[0])
            archived_status, archived = post("/api/memory/commit", {**archive_prepare,
                "human_confirmed": True, "confirmation_token": archive_token})
            self.assertEqual(200, archived_status); self.assertEqual("archived", archived["result"]["status"])
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)

if __name__ == "__main__":
    unittest.main()
