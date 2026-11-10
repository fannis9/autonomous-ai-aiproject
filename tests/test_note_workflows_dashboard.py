"""Disposable workflow Web fixtures: no model invocation or approved production write."""
import json
import base64
import hashlib
import os
import socket
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from autonomous_ai.config import Settings
from autonomous_ai.dashboard import DashboardActionError, DashboardHTTPServer, DashboardService
from autonomous_ai.document_conversion import DocumentConversionResult, MARKITDOWN_VERSION
from autonomous_ai.goals import GoalKind, GoalManager
from autonomous_ai.notes import WorkspaceCreateNoteTool
from autonomous_ai.note_workflows import NoteWorkflowRepository, WorkflowError
from autonomous_ai.store import SQLiteStore


class NoteWorkflowDashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "test.sqlite3"
        self.root = self.db.parent / "notes"
        self.now = datetime.now(timezone.utc)
        with patch.dict(os.environ, {"AUTONOMOUS_AI_DB": str(self.db)}, clear=True):
            self.settings = replace(Settings.from_env(), model_url="http://127.0.0.1:1234/v1", model_name="local-fixture")
        self.service = DashboardService(self.settings, clock=lambda: self.now)
        self.source_id = str(uuid4())
        with SQLiteStore(self.db) as store:
            WorkspaceCreateNoteTool(store, self.root).execute({"filename": "source.md", "content": "SOURCE_PRIVATE_BODY\n原始内容"}, action_id=self.source_id)
        self.wid = str(uuid4())
        self.selected = self.service.workflow_request("select", {"workflow_id": self.wid,
            "source_note_id": self.source_id, "request_id": str(uuid4())})["workflow"]

    def tearDown(self):
        self.service.close(); self.temp.cleanup()

    def source_authorization(self):
        preview = self.service.workflow_request("source-preview", {"workflow_id": self.wid,
            "expected_version": self.selected["version"], "request_id": str(uuid4())})
        summary = preview["summary"]
        return preview, {key: summary[key] for key in ("workflow_id", "expected_version", "source_sha256", "local_model")} | {
            "request_id": preview["request_id"], "confirmed": True, "confirmation_token": preview["confirmation_token"]}

    def candidate_fixture(self):
        _, authorization = self.source_authorization()
        self.service.workflow_request("authorize", authorization)
        parent = str(uuid4())
        scheduler, owner = str(uuid4()), str(uuid4())
        with SQLiteStore(self.db) as store:
            for key, value in {
                "autonomy:run": {"run_id": parent, "owner": "fixture", "status": "running"},
                "autonomy:control": {"command": "run"},
                "autonomy:lease": {"run_id": parent, "owner": "fixture", "expires_at": self.now.timestamp() + 600},
                "scheduler:run": {"run_id": scheduler, "status": "dispatching"},
                "scheduler:control": {"command": "run"},
                "scheduler:lease": {"run_id": scheduler, "owner_id": owner, "parent_run_id": parent,
                                    "expires_at": self.now.timestamp() + 600},
            }.items(): store.update_state(key, value, event_type="test.fixture", event_payload={})
            repo = NoteWorkflowRepository(store, self.root, clock=lambda: self.now)
            claim = repo.claim_generation(self.wid, expected_version=repo.get(self.wid)["version"],
                parent_run_id=parent, owner_id=owner)["workflow"]
            return repo.publish_candidate_checked(self.wid, claim_id=claim["generation_claim_id"],
                content="CANDIDATE_PRIVATE_BODY\n<script>literal summary</script>", local_model="local-fixture", filename="summary.md")["workflow"]

    def candidate_preview(self, workflow):
        return self.service.workflow_request("candidate/read", {"workflow_id": self.wid,
            "candidate_revision": workflow["candidate_revision"], "request_id": str(uuid4())})

    @staticmethod
    def save_fields(preview):
        return {key: preview["summary"][key] for key in (
            "workflow_id", "expected_version", "candidate_revision", "candidate_sha256")} | {
            "request_id": preview["request_id"], "confirmed": True, "confirmation_token": preview["confirmation_token"]}

    def test_source_signed_authorization_exact_replay_and_context_privacy(self):
        preview, authorization = self.source_authorization()
        self.assertEqual("source.md", preview["filename"])
        self.assertEqual("local-fixture", preview["summary"]["local_model"])
        self.assertNotIn("SOURCE_PRIVATE_BODY", json.dumps(preview))
        self.assertFalse((self.db.parent / "note_workflow_drafts").exists())
        self.assertEqual(self.selected["version"], self.service.snapshot()["note_workflows"][0]["version"])
        for altered in ({"source_sha256": "a" * 64}, {"local_model": "remote-model"},
                        {"request_id": str(uuid4())}, {"confirmed": False}, {"confirmation_token": "bad"}):
            with self.assertRaises((DashboardActionError, WorkflowError)):
                self.service.workflow_request("authorize", {**authorization, **altered})
        result = self.service.workflow_request("authorize", authorization)
        self.assertEqual("source_authorized", result["workflow"]["state"])
        with SQLiteStore(self.db) as store:
            goal = GoalManager(store).get(f"note-workflow:{self.wid}")
        self.assertEqual(GoalKind.NOTE_WORKFLOW, goal.kind)
        self.now += timedelta(seconds=61)
        reopened = DashboardService(self.settings, clock=lambda: self.now)
        self.assertEqual(result, reopened.workflow_request("authorize", authorization))
        with self.assertRaises(WorkflowError) as conflict:
            reopened.workflow_request("authorize", {**authorization, "source_sha256": "b" * 64})
        self.assertEqual("workflow_request_conflict", conflict.exception.code)
        self.assertNotIn("SOURCE_PRIVATE_BODY", json.dumps(reopened.snapshot()))
        reopened.close()

    def test_candidate_explicit_read_edit_preview_binding_and_save_queue_only(self):
        candidate = self.candidate_fixture()
        self.assertNotIn("CANDIDATE_PRIVATE_BODY", json.dumps(self.service.snapshot()))
        preview = self.candidate_preview(candidate)
        self.assertTrue(preview["verified"])
        self.assertIn("CANDIDATE_PRIVATE_BODY", preview["content"])
        save = self.save_fields(preview)
        for altered in ({"candidate_sha256": "a" * 64}, {"candidate_revision": 99}, {"confirmed": False}):
            with self.assertRaises((DashboardActionError, WorkflowError)):
                self.service.workflow_request("save-proposal", {**save, **altered})
        queued = self.service.workflow_request("save-proposal", save)
        self.assertTrue(queued["workflow"]["save_requested"])
        self.assertIsNone(queued["workflow"]["action_id"], "only scheduler may propose an action")
        self.assertFalse((self.root / "summary.md").exists(), "Web save request must never execute a note tool")
        self.now += timedelta(seconds=61)
        reopened = DashboardService(self.settings, clock=lambda: self.now)
        self.assertEqual(queued, reopened.workflow_request("save-proposal", save))
        edited = reopened.workflow_request("candidate/edit", {"workflow_id": self.wid,
            "request_id": str(uuid4()), "expected_version": queued["workflow"]["version"],
            "filename": "edited.md", "content": "EDITED_PRIVATE_BODY"})["workflow"]
        self.assertGreater(edited["candidate_revision"], candidate["candidate_revision"])
        self.assertFalse(edited["save_requested"])
        self.assertIsNone(edited["action_id"])
        with self.assertRaises((DashboardActionError, WorkflowError)):
            reopened.workflow_request("save-proposal", {**save, "request_id": str(uuid4())})
        self.assertNotIn("EDITED_PRIVATE_BODY", json.dumps(reopened.snapshot()))
        with SQLiteStore(self.db) as store:
            events = store._connection.execute("SELECT payload_json FROM events").fetchall()
            self.assertNotIn("PRIVATE_BODY", "".join(row[0] for row in events))
            repo = NoteWorkflowRepository(store, self.root)
            (repo.drafts.root / f"{self.wid}-r{edited['candidate_revision']}.txt").write_text("TAMPERED_PRIVATE_BODY")
        with self.assertRaises(WorkflowError) as tampered:
            reopened.workflow_request("candidate/read", {"workflow_id": self.wid,
                "candidate_revision": edited["candidate_revision"], "request_id": str(uuid4())})
        self.assertEqual("workflow_candidate_changed", tampered.exception.code)
        reopened.close()

    def test_uploaded_source_is_private_previewed_and_authorized_as_exact_descriptor(self):
        raw = b"\xef\xbb\xbf# Local snapshot\n" + "M23_PRIVATE_UPLOAD_".encode() + "内容".encode()
        workflow_id, request_id = str(uuid4()), str(uuid4())
        uploaded = self.service.workflow_request("source/import", {"workflow_id": workflow_id,
            "request_id": request_id, "filename": "Chosen.MD", "content_base64": base64.b64encode(raw).decode("ascii")})
        staged = uploaded["workflow"]
        self.assertEqual("uploaded_file", staged["source_kind"])
        self.assertEqual("source_selected", staged["state"])
        self.assertIsNone(staged["source_authorized_at"])
        self.assertIsNone(staged["source_note_id"])
        self.assertNotIn("M23_PRIVATE_UPLOAD", json.dumps(self.service.snapshot()))

        preview = self.service.workflow_request("source-preview", {"workflow_id": workflow_id,
            "expected_version": staged["version"], "request_id": str(uuid4())})
        self.assertEqual("Chosen.MD", preview["filename"])
        self.assertTrue(preview["source_bom"])
        self.assertIn("# Local snapshot", preview["content"])
        self.assertNotIn("\ufeff", preview["content"])
        self.assertIn("保留在本机私有目录", preview["retention_notice"])
        self.assertEqual(hashlib.sha256(raw).hexdigest(), preview["summary"]["source_sha256"])
        self.assertEqual(len(raw), preview["summary"]["source_utf8_bytes"])
        self.assertEqual("uploaded_file", preview["summary"]["source_kind"])

        descriptor = {key: preview["summary"][key] for key in ("source_kind", "source_id", "source_revision",
            "source_filename", "source_utf8_bytes", "source_bom")}
        authorization = {"workflow_id": workflow_id, "expected_version": preview["summary"]["expected_version"],
            "source_sha256": preview["summary"]["source_sha256"], "local_model": preview["summary"]["local_model"],
            **descriptor, "request_id": preview["request_id"], "confirmed": True,
            "confirmation_token": preview["confirmation_token"]}
        for altered in ({"source_id": str(uuid4())}, {"source_revision": 2}, {"source_bom": False},
                        {"source_filename": "other.md"}, {"path": "C:\\secret.md"}):
            with self.assertRaises((DashboardActionError, WorkflowError)):
                self.service.workflow_request("authorize", {**authorization, **altered})
        authorized = self.service.workflow_request("authorize", authorization)
        self.assertEqual("source_authorized", authorized["workflow"]["state"])
        self.assertEqual("workflow_source_invalid", self._workflow_error(
            lambda: self.service.workflow_request("source/import", {
                "workflow_id": str(uuid4()), "request_id": str(uuid4()),
                "filename": "not-product-enabled.epub",
                "content_base64": base64.b64encode(b"epub").decode("ascii")})))
        self.assertNotIn("M23_PRIVATE_UPLOAD", json.dumps(self.service.snapshot()))
        with SQLiteStore(self.db) as store:
            repo = NoteWorkflowRepository(store, self.root)
            source = repo.read_authorized_source(workflow_id)
            self.assertEqual(preview["content"], source["content"])
            self.assertEqual(preview["summary"]["source_sha256"], source["source_sha256"])

    def test_converted_document_import_previews_and_authorizes_exact_conversion(self):
        raw = b"FAKE-XLSX-BINARY"
        markdown = "## Tasks\n\n| Task | Status |\n| --- | --- |\n| Reuse parser | Ready |"

        class FakeConverter:
            def __init__(_self, *_args, max_input_bytes, **_kwargs):
                _self.max_input_bytes = max_input_bytes

            def convert(_self, path):
                payload = Path(path).read_bytes()
                encoded = markdown.encode("utf-8")
                return DocumentConversionResult("xlsx", "markitdown", MARKITDOWN_VERSION,
                    hashlib.sha256(payload).hexdigest(), len(payload),
                    hashlib.sha256(encoded).hexdigest(), len(encoded), len(markdown), markdown)

        self.service.close()
        self.settings = replace(self.settings, document_converter_python=Path(__file__))
        self.service = DashboardService(self.settings, clock=lambda: self.now)
        workflow_id = str(uuid4())
        with patch("autonomous_ai.dashboard.MarkItDownConverter", FakeConverter):
            imported = self.service.workflow_request("source/import", {
                "workflow_id": workflow_id, "request_id": str(uuid4()),
                "filename": "tasks.xlsx",
                "content_base64": base64.b64encode(raw).decode("ascii")})
        staged = imported["workflow"]
        self.assertEqual("converted_document", staged["source_kind"])
        self.assertNotIn(markdown, json.dumps(self.service.snapshot()))
        self.assertNotIn(raw.decode("ascii"), json.dumps(self.service.snapshot()))

        preview = self.service.workflow_request("source-preview", {
            "workflow_id": workflow_id, "expected_version": staged["version"],
            "request_id": str(uuid4())})
        self.assertEqual(markdown, preview["content"])
        self.assertEqual(("xlsx", "markitdown", MARKITDOWN_VERSION, len(raw)),
            (preview["source_format"], preview["source_converter"],
             preview["source_converter_version"], preview["source_original_bytes"]))
        self.assertEqual(hashlib.sha256(raw).hexdigest(), preview["source_original_sha256"])
        fields = ("source_kind", "source_id", "source_revision", "source_filename",
            "source_utf8_bytes", "source_bom", "source_original_sha256",
            "source_original_bytes", "source_format", "source_converter",
            "source_converter_version")
        authorization = {key: preview["summary"][key] for key in fields} | {
            "workflow_id": workflow_id,
            "expected_version": preview["summary"]["expected_version"],
            "source_sha256": preview["summary"]["source_sha256"],
            "local_model": preview["summary"]["local_model"],
            "request_id": preview["request_id"], "confirmed": True,
            "confirmation_token": preview["confirmation_token"]}
        with self.assertRaises(WorkflowError):
            self.service.workflow_request("authorize", {
                **authorization, "source_original_sha256": "0" * 64})
        authorized = self.service.workflow_request("authorize", authorization)
        self.assertEqual("source_authorized", authorized["workflow"]["state"])

    def test_upload_rejects_noncanonical_base64_extra_fields_and_replays_exactly(self):
        raw = b"simple uploaded source"
        workflow_id, request_id = str(uuid4()), str(uuid4())
        payload = {"workflow_id": workflow_id, "request_id": request_id, "filename": "selected.txt",
            "content_base64": base64.b64encode(raw).decode("ascii")}
        first = self.service.workflow_request("source/import", payload)
        self.assertEqual(first, self.service.workflow_request("source/import", payload))
        self.assertEqual("workflow_invalid_request", self._dashboard_error(
            lambda: self.service.workflow_request("source/import", {**payload, "content_base64": "eB=="})))
        self.assertEqual("workflow_request_conflict", self._workflow_error(
            lambda: self.service.workflow_request("source/import", {**payload,
                "content_base64": base64.b64encode(b"different source").decode("ascii")})))
        self.assertEqual("workflow_invalid_request", self._dashboard_error(
            lambda: self.service.workflow_request("source/import", {**payload, "path": "C:\\secret.txt"})))

    @staticmethod
    def _workflow_error(callback):
        try:
            callback()
        except WorkflowError as exc:
            return exc.code
        raise AssertionError("expected WorkflowError")

    @staticmethod
    def _dashboard_error(callback):
        try:
            callback()
        except DashboardActionError as exc:
            return exc.code
        raise AssertionError("expected DashboardActionError")

    def test_upload_http_route_is_bounded_authenticated_and_no_store(self):
        server = DashboardHTTPServer(("127.0.0.1", 0), self.service)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        port = server.server_port
        headers = [("Host", f"127.0.0.1:{port}"), ("Origin", f"http://127.0.0.1:{port}"),
            ("X-Control-Token", server.control_token), ("Content-Type", "application/json")]
        raw = b"# HTTP private source\nHTTP_UPLOAD_PRIVATE_BODY"
        payload = {"workflow_id": str(uuid4()), "request_id": str(uuid4()), "filename": "http.md",
            "content_base64": base64.b64encode(raw).decode("ascii")}
        body = json.dumps(payload).encode()
        def request(value=body, *, wire_headers=None, path="/api/note-workflows/source/import", method="POST"):
            wire_headers = headers + [("Content-Length", str(len(value)))] if wire_headers is None else wire_headers
            wire = (f"{method} {path} HTTP/1.1\r\n" + "".join(f"{key}: {item}\r\n" for key, item in wire_headers)
                + "Connection: close\r\n\r\n").encode() + value
            with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
                client.settimeout(7); client.sendall(wire); chunks = []
                while True:
                    try: chunk = client.recv(8192)
                    except ConnectionResetError: break
                    if not chunk: break
                    chunks.append(chunk)
            head, response_body = b"".join(chunks).split(b"\r\n\r\n", 1)
            return int(head.split()[1]), head, response_body
        try:
            status, head, response = request()
            self.assertEqual(200, status); self.assertIn(b"Cache-Control: no-store", head)
            self.assertNotIn(b"HTTP_UPLOAD_PRIVATE_BODY", response)
            imported = json.loads(response)["result"]["workflow"]
            preview_body = json.dumps({"workflow_id": imported["workflow_id"],
                "expected_version": imported["version"], "request_id": str(uuid4())}).encode()
            status, preview_head, preview_response = request(value=preview_body,
                path="/api/note-workflows/source-preview")
            self.assertEqual(200, status); self.assertIn(b"Cache-Control: no-store", preview_head)
            self.assertIn(b"HTTP_UPLOAD_PRIVATE_BODY", preview_response)
            self.assertIn(b"source_bom", preview_response)
            extra = json.dumps({**payload, "workflow_id": str(uuid4()), "path": "C:\\private\\x.md"}).encode()
            self.assertEqual(400, request(value=extra)[0])
            invalid_base64 = json.dumps({**payload, "workflow_id": str(uuid4()), "content_base64": "eB=="}).encode()
            self.assertEqual(400, request(value=invalid_base64)[0])
            invalid_text = json.dumps({**payload, "workflow_id": str(uuid4()),
                "content_base64": base64.b64encode(b"\0").decode("ascii")}).encode()
            self.assertEqual(400, request(value=invalid_text)[0])
            for key in ("Host", "Origin", "X-Control-Token"):
                altered = [(name, value) for name, value in headers if name != key] + [("Content-Length", str(len(body)))]
                self.assertEqual(403, request(wire_headers=altered)[0])
            duplicated = headers + [("Content-Length", str(len(body))), ("Content-Length", str(len(body)))]
            self.assertEqual(400, request(wire_headers=duplicated)[0])
            for key in ("Origin", "X-Control-Token"):
                duplicated_auth = headers + [(key, dict(headers)[key]), ("Content-Length", str(len(body)))]
                self.assertEqual(403, request(wire_headers=duplicated_auth)[0])
            transfer = headers + [("Content-Length", str(len(body))), ("Transfer-Encoding", "chunked")]
            self.assertEqual(400, request(wire_headers=transfer)[0])
            oversized = json.dumps({**payload, "content_base64": "A" * 100_000}).encode()
            self.assertEqual(413, request(value=oversized)[0])
            self.assertEqual(405, request(method="GET")[0])
            status, _, public = request(path="/api/snapshot", method="GET", wire_headers=[("Host", f"127.0.0.1:{port}")])
            self.assertEqual(200, status); self.assertNotIn(b"HTTP_UPLOAD_PRIVATE_BODY", public)
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_routes_strict_auth_framing_metadata_only_snapshot_and_workflow_goal_binding(self):
        candidate = self.candidate_fixture()
        server = DashboardHTTPServer(("127.0.0.1", 0), self.service)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        port = server.server_port
        headers = [("Host", f"127.0.0.1:{port}"), ("Origin", f"http://127.0.0.1:{port}"),
            ("X-Control-Token", server.control_token), ("Content-Type", "application/json")]
        fields = {"workflow_id": self.wid, "candidate_revision": candidate["candidate_revision"], "request_id": str(uuid4())}
        body = json.dumps(fields).encode()
        def request(value=body, *, path="/api/note-workflows/candidate/read", wire_headers=None, method="POST"):
            wire_headers = headers + [("Content-Length", str(len(value)))] if wire_headers is None else wire_headers
            wire = (f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in wire_headers)
                + "Connection: close\r\n\r\n").encode() + value
            with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
                client.settimeout(7); client.sendall(wire); chunks = []
                while True:
                    try: chunk = client.recv(8192)
                    except ConnectionResetError: break
                    if not chunk: break
                    chunks.append(chunk)
            head, payload = b"".join(chunks).split(b"\r\n\r\n", 1)
            return int(head.split()[1]), head, payload
        try:
            status, head, payload = request()
            self.assertEqual(200, status); self.assertIn(b"Cache-Control: no-store", head)
            self.assertIn(b"CANDIDATE_PRIVATE_BODY", payload)
            for key in ("Host", "Origin", "X-Control-Token"):
                for altered in ([(k, v) for k, v in headers if k != key], headers + [(key, dict(headers)[key])]):
                    status, _, payload = request(wire_headers=altered + [("Content-Length", str(len(body)))])
                    self.assertEqual(403, status); self.assertNotIn(b"PRIVATE_BODY", payload)
            for extra in ([("Content-Length", str(len(body)))], [("Transfer-Encoding", "chunked")], [("Content-Type", "application/json")]):
                self.assertEqual(400, request(wire_headers=headers + [("Content-Length", str(len(body)))] + extra)[0])
            for invalid in (body[:-1] + b',"workflow_id":"duplicate"}', b'{"candidate_revision":NaN}', b'[]',
                            json.dumps({**fields, "path": "secret.txt"}).encode()):
                self.assertEqual(400, request(invalid)[0])
            self.assertEqual(413, request(b'x' * 8193)[0])
            self.assertEqual(405, request(method="GET")[0])
            self.assertEqual(404, request(path="/api/note-workflows/candidate/read?x=1")[0])
            status, _, public = request(path="/api/snapshot", method="GET", wire_headers=[("Host", f"127.0.0.1:{port}")])
            self.assertEqual(200, status); self.assertNotIn("note_workflows", json.loads(public))
            status, _, private = request(path="/api/snapshot", method="GET")
            self.assertEqual(200, status); self.assertEqual(self.wid, json.loads(private)["note_workflows"][0]["workflow_id"])
            self.assertNotIn(b"PRIVATE_BODY", private)
            unknown = request(json.dumps({**fields, "workflow_id": str(uuid4())}).encode())
            self.assertEqual(404, unknown[0]); self.assertNotIn(str(self.db.parent).encode(), unknown[2])
            self.assertTrue(DashboardService._action_goal_id_valid(f"note-workflow:{self.wid}"))
            self.assertFalse(DashboardService._action_goal_id_valid("other:namespace"))
            self.assertFalse(DashboardService._action_goal_id_valid(f"note-workflow:{self.wid}:extra"))
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)


if __name__ == "__main__": unittest.main()
