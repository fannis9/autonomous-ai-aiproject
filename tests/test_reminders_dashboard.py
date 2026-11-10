"""Focused reminder Web boundary checks; no model, service deployment or real inbox."""

import json
import os
import socket
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from autonomous_ai.config import Settings
from autonomous_ai.dashboard import DashboardActionError, DashboardHTTPServer, DashboardService
from autonomous_ai.reminders import ReminderError, ReminderRepository
from autonomous_ai.store import SQLiteStore


class ReminderDashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "test.sqlite3"
        self.now = datetime.now(timezone.utc)
        with patch.dict(os.environ, {"AUTONOMOUS_AI_DB": str(self.db)}, clear=True):
            self.settings = Settings.from_env()
        self.service = DashboardService(self.settings, clock=lambda: self.now)

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def fields(self, due=True):
        return {"request_id": str(uuid4()), "reminder_id": str(uuid4()),
                "title": "PRIVATE_REMINDER_TITLE <script>literal</script>",
                "due_at": (self.now + timedelta(minutes=5)).isoformat() if due else None}

    def confirmed(self, fields):
        preview = self.service.reminder_request("preview", fields)
        return {**fields, "confirmed": True, "confirmation_token": preview["confirmation_token"]}

    def test_preview_signing_exact_retry_and_todo_cas_receipts(self):
        fields = self.fields()
        fields["due_at"] = (self.now + timedelta(minutes=5)).astimezone(timezone(timedelta(hours=8))).isoformat()
        preview = self.service.reminder_request("preview", fields)
        self.assertFalse(self.db.exists(), "preview cannot create even a database")
        self.assertEqual(0, len(self.service.snapshot()["reminders"]))
        self.assertEqual(timezone.utc.utcoffset(self.now), datetime.fromisoformat(preview["summary"]["due_at"]).utcoffset())
        self.assertIsNotNone(datetime.fromisoformat(preview["due_local"]).utcoffset())
        payload = {**fields, "confirmed": True, "confirmation_token": preview["confirmation_token"]}
        for changed in ({"title": "changed"}, {"reminder_id": str(uuid4())},
                        {"request_id": str(uuid4())}, {"confirmed": False},
                        {"confirmation_token": preview["confirmation_token"] + "a"}):
            with self.assertRaises((DashboardActionError, ReminderError)):
                self.service.reminder_request("create", {**payload, **changed})
        result = self.service.reminder_request("create", payload)
        self.assertEqual("scheduled", result["reminder"]["status"])
        self.now += timedelta(minutes=10)
        reopened = DashboardService(self.settings, clock=lambda: self.now)
        # Original success survives expired preview/due time, even after a server restart.
        self.assertEqual(result, reopened.reminder_request("create", payload))
        with self.assertRaises(ReminderError) as conflict:
            reopened.reminder_request("create", {**payload, "title": "changed"})
        self.assertEqual("reminder_request_conflict", conflict.exception.code)
        late = self.fields()
        expired = self.confirmed(late)
        self.now += timedelta(seconds=61)
        with self.assertRaises(DashboardActionError):
            self.service.reminder_request("create", expired)
        todo_fields = self.fields(due=False)
        todo = self.service.reminder_request("create", self.confirmed(todo_fields))["reminder"]
        ack = {"request_id": str(uuid4()), "reminder_id": todo["reminder_id"],
               "expected_version": todo["version"], "expected_status": todo["status"]}
        receipt = self.service.reminder_request("acknowledge", ack)
        self.assertEqual("acknowledged", receipt["reminder"]["status"])
        self.assertEqual(receipt, reopened.reminder_request("acknowledge", ack))
        with self.assertRaises(ReminderError):
            self.service.reminder_request("cancel", {**ack, "request_id": str(uuid4())})
        with SQLiteStore(self.db) as store:
            events = store._connection.execute("SELECT payload_json FROM events").fetchall()
            self.assertNotIn("PRIVATE_REMINDER_TITLE", "".join(row[0] for row in events))
        reopened.close()

    def test_reminder_routes_auth_framing_private_snapshot_and_no_poll_firing(self):
        server = DashboardHTTPServer(("127.0.0.1", 0), self.service)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        port = server.server_port
        headers = [("Host", f"127.0.0.1:{port}"), ("Origin", f"http://127.0.0.1:{port}"),
                   ("X-Control-Token", server.control_token), ("Content-Type", "application/json")]
        def request(path, value=None, *, raw=None, fields=None, method="POST"):
            raw = json.dumps(value).encode() if raw is None else raw
            fields = headers + [("Content-Length", str(len(raw)))] if fields is None else fields
            wire = (f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in fields)
                    + "Connection: close\r\n\r\n").encode() + raw
            with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
                client.settimeout(7); client.sendall(wire); chunks = []
                while True:
                    try: chunk = client.recv(8192)
                    except ConnectionResetError: break
                    if not chunk: break
                    chunks.append(chunk)
            head, body = b"".join(chunks).split(b"\r\n\r\n", 1)
            return int(head.split()[1]), head, body
        try:
            form = self.fields()
            raw = json.dumps(form).encode()
            for key in ("Host", "Origin", "X-Control-Token"):
                for altered in ([(k, v) for k, v in headers if k != key],
                                headers + [(key, dict(headers)[key])],
                                [(k, "wrong" if k == key else v) for k, v in headers]):
                    self.assertEqual(403, request("/api/reminders/preview", raw=raw,
                        fields=altered + [("Content-Length", str(len(raw)))])[0])
            for extra in ([("Content-Length", str(len(raw)))], [("Transfer-Encoding", "chunked")],
                          [("Content-Type", "application/json")]):
                self.assertEqual(400, request("/api/reminders/preview", raw=raw,
                    fields=headers + [("Content-Length", str(len(raw)))] + extra)[0])
            for bad in (raw[:-1] + b',"title":"duplicate"}', b'[]', b'{"due_at":NaN}'):
                self.assertEqual(400, request("/api/reminders/preview", raw=bad)[0])
            self.assertEqual(413, request("/api/reminders/preview", raw=b'x' * 8193)[0])
            self.assertEqual(405, request("/api/reminders/create", {}, method="GET")[0])
            self.assertEqual(404, request("/api/reminders/create?x=1", {})[0])
            self.assertEqual(400, request("/api/reminders/preview", {**form, "due_at": "2030-01-01T00:00:00"})[0])
            self.assertEqual(400, request("/api/reminders/preview", {**form, "extra": True})[0])
            status, head, body = request("/api/reminders/preview", form)
            self.assertEqual(200, status); self.assertIn(b"Cache-Control: no-store", head)
            preview = json.loads(body)["result"]
            self.assertEqual([], self.service.snapshot()["reminders"])
            confirmed = {**form, "confirmed": True, "confirmation_token": preview["confirmation_token"]}
            self.assertEqual(400, request("/api/reminders/create", {**confirmed, "title": "changed"})[0])
            self.assertEqual(200, request("/api/reminders/create", confirmed)[0])
            for invalid_auth in (headers + [("X-Control-Token", server.control_token)],
                                 [(k, "http://untrusted.invalid" if k == "Origin" else v) for k, v in headers],
                                 [(k, "wrong" if k == "X-Control-Token" else v) for k, v in headers]):
                status, _, public = request("/api/snapshot", None, method="GET", fields=invalid_auth)
                self.assertEqual(200, status, "old public status clients retain their existing route")
                self.assertNotIn(b"PRIVATE_REMINDER_TITLE", public)
                self.assertNotIn("reminders", json.loads(public))
            with patch.object(ReminderRepository, "fire_due", side_effect=AssertionError("snapshot cannot fire")):
                self.now += timedelta(hours=1)
                for _ in range(2):
                    status, _, public = request("/api/snapshot", None, method="GET", fields=[("Host", f"127.0.0.1:{port}")])
                    self.assertEqual(200, status)
                    self.assertNotIn("reminders", json.loads(public))
                    self.assertNotIn(b"PRIVATE_REMINDER_TITLE", public)
                    status, _, private = request("/api/snapshot", None, method="GET")
                    self.assertEqual(200, status)
                    self.assertEqual("scheduled", json.loads(private)["reminders"][0]["status"])
            current = json.loads(private)["reminders"][0]
            binding = {"request_id": str(uuid4()), "reminder_id": current["reminder_id"],
                       "expected_version": current["version"], "expected_status": current["status"]}
            self.assertEqual(409, request("/api/reminders/cancel", {**binding, "expected_version": 99})[0])
            status, _, receipt = request("/api/reminders/cancel", binding)
            self.assertEqual(200, status)
            self.assertEqual("cancelled", json.loads(receipt)["result"]["reminder"]["status"])
            self.assertEqual(json.loads(receipt), json.loads(request("/api/reminders/cancel", binding)[2]))
            self.assertEqual(409, request("/api/reminders/acknowledge", binding)[0])
            self.assertEqual(200, request("/api/reminders/create", confirmed)[0])
            self.assertEqual("cancelled", self.service.snapshot()["reminders"][0]["status"])
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_worker_metadata_is_bounded_and_never_exposes_titles(self):
        self.assertEqual("unavailable", self.service.snapshot()["reminder_worker"]["state"])
        with SQLiteStore(self.db) as store:
            store.update_state("reminders:worker", {"state": "running", "parent_run_id": str(uuid4()),
                "last_checked_at": self.now.isoformat(), "fired_count": 2, "last_fired_count": 1,
                "title": "PRIVATE_WORKER_TITLE", "error": "PRIVATE_WORKER_ERROR"},
                event_type="test.worker", event_payload={})
        worker = self.service.snapshot()["reminder_worker"]
        self.assertEqual("unavailable", worker["state"], "historical row cannot prove a live worker")
        self.assertEqual(2, worker["fired_count"])
        self.assertNotIn("PRIVATE_WORKER", json.dumps(worker))
        self.assertEqual({"state", "parent_run_id", "last_checked_at", "fired_count", "last_fired_count"}, set(worker))
        parent = str(uuid4())
        with SQLiteStore(self.db) as store:
            for key, value in {
                "autonomy:run": {"run_id": parent, "owner": "fixture-owner", "status": "running"},
                "autonomy:lease": {"run_id": parent, "owner": "fixture-owner", "expires_at": self.now.timestamp() + 600},
                "autonomy:control": {"command": "run"},
                "reminders:worker": {"schema_version": 1, "parent_run_id": parent, "state": "running",
                    "last_checked_at": self.now.isoformat(), "fired_count": 2, "last_fired_count": 1},
            }.items():
                store.update_state(key, value, event_type="test.worker", event_payload={})
        self.assertEqual("running", self.service.snapshot()["reminder_worker"]["state"])
        self.now += timedelta(seconds=11)
        self.assertEqual("unavailable", self.service.snapshot()["reminder_worker"]["state"])


if __name__ == "__main__":
    unittest.main()
