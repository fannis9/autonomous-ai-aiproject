"""M20 integration: HTTP consent, one real note, and independent-process retrieval."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen
from uuid import uuid4

from autonomous_ai.action_approval import ActionApprovalService, ApprovalBinding
from autonomous_ai.config import Settings
from autonomous_ai.dashboard import DashboardHTTPServer, DashboardService
from autonomous_ai.goals import GoalKind, GoalManager, GoalStatus
from autonomous_ai.notes import NoteTaskObserver, WorkspaceCreateNoteTool
from autonomous_ai.runtime import AgentRuntime, RuntimeAction, RuntimeDecision
from autonomous_ai.store import SQLiteStore


class NoteIntegrationTests(unittest.TestCase):
    def test_http_approval_real_note_restart_read_and_no_replay(self):
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "integration.sqlite3"
            root = db_path.parent / "notes"
            with patch.dict(os.environ, {"AUTONOMOUS_AI_DB": str(db_path)}, clear=True):
                settings = Settings.from_env()
            with SQLiteStore(db_path) as store:
                expires = datetime.now(timezone.utc).timestamp() + 300
                for key, value in (
                    ("autonomy:run", {"run_id": "life", "status": "running"}),
                    ("autonomy:lease", {"run_id": "life", "owner": "owner", "expires_at": expires}),
                    ("autonomy:control", {"command": "run"}),
                    ("scheduler:run", {"run_id": "schedule", "status": "dispatching"}),
                    ("scheduler:lease", {"run_id": "schedule", "owner_id": "scheduler-owner",
                                         "parent_run_id": "life", "expires_at": expires}),
                    ("scheduler:control", {"command": "run"}),
                ):
                    store.update_state(key, value, event_type="test.seed", event_payload={})
                goals = GoalManager(store)
                goals.create("integration-note", "Create a note", kind=GoalKind.NOTE,
                             max_cycles=2, max_tool_calls=1)
                tool = WorkspaceCreateNoteTool(store, root)
                class NoDesktop:
                    def observe(self, *_args, **_kwargs):
                        raise AssertionError("NOTE must not read desktop")
                class Planner:
                    calls = 0
                    def plan(self, *_args):
                        self.calls += 1
                        if self.calls != 1:
                            raise AssertionError("verified NOTE must not ask model again")
                        return RuntimeDecision("Create requested note", False,
                            RuntimeAction("workspace_create_note", {"filename": "integration.md",
                                "content": "Independent reopen proof\nsecond line"}))
                planner = Planner()
                approvals = ActionApprovalService(store, goals, lambda: {
                    "run_id": "schedule", "owner_id": "scheduler-owner", "parent_run_id": "life"})
                runtime = AgentRuntime(store, goals, NoteTaskObserver(store, root, NoDesktop()),
                    planner, (tool,), action_approval_service=approvals)
                proposed = runtime.run("integration-note")
                self.assertEqual("awaiting_confirmation", proposed.termination_reason)
                self.assertFalse(root.exists())
                binding = ApprovalBinding(**approvals.get_proposal(proposed.action_id)["binding"])
                server = DashboardHTTPServer(("127.0.0.1", 0), DashboardService(settings))
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                base = f"http://127.0.0.1:{server.server_port}"
                headers = {"Origin": base, "X-Control-Token": server.control_token,
                           "Content-Type": "application/json"}
                try:
                    decision = {"decision": "approve", "request_id": str(uuid4()),
                        "action_id": binding.action_id, "goal_id": binding.goal_id,
                        "goal_version": binding.goal_version, "goal_status": binding.goal_status,
                        "tool": binding.tool, "arguments_sha256": binding.arguments_sha256,
                        "confirmation": f"APPROVE action {binding.action_id}"}
                    request = Request(base + "/api/actions/decision",
                                      data=json.dumps(decision).encode(), headers=headers, method="POST")
                    with urlopen(request, timeout=3) as response:
                        receipt = json.load(response)
                    self.assertTrue(receipt["ok"])
                    self.assertEqual("accepted", receipt["result"]["status"])
                    self.assertFalse(root.exists())
                    result = runtime.run(binding.goal_id)
                    self.assertEqual(GoalStatus.COMPLETED.value, result.status)
                    self.assertEqual("verified", approvals.get_proposal(binding.action_id)["status"])
                    self.assertEqual("verified", store.get_state("runtime:integration-note")[0]["last_action"]["status"])
                    read_request = Request(base + "/api/notes/read",
                        data=json.dumps({"note_id": binding.action_id}).encode(),
                        headers=headers, method="POST")
                    with urlopen(read_request, timeout=3) as response:
                        read_back = json.load(response)
                    self.assertIn("Independent reopen proof", json.dumps(read_back))
                    self.assertEqual(GoalStatus.COMPLETED.value, runtime.run(binding.goal_id).status)
                    self.assertEqual(1, planner.calls)
                    self.assertEqual(1, goals.get(binding.goal_id).tool_calls_used)
                    self.assertIsNone(approvals.claim(binding.action_id, {tool.name: tool}))
                finally:
                    server.shutdown()
                    server.server_close()
                    worker.join(timeout=3)
            code = (
                "import json,sys; from autonomous_ai.store import SQLiteStore; "
                "from autonomous_ai.notes import NotesRepository; "
                "from autonomous_ai.goals import GoalManager; "
                "s=SQLiteStore(sys.argv[1]); r=NotesRepository(s,sys.argv[2]); "
                "print(json.dumps({'note':r.read_note(sys.argv[3]), 'catalog':r.list_notes(), "
                "'status':GoalManager(s).get('integration-note').status.value})); s.close()"
            )
            reopened = subprocess.run([sys.executable, "-c", code, str(db_path), str(root), binding.action_id],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=15, check=True)
            evidence = json.loads(reopened.stdout)
            self.assertEqual("completed", evidence["status"])
            self.assertEqual("Independent reopen proof\nsecond line", evidence["note"]["content"])
            self.assertTrue(evidence["note"]["verified"])
            self.assertEqual(binding.action_id, evidence["catalog"][0]["note_id"])
            self.assertEqual(["integration.md"], [p.name for p in root.iterdir()])


if __name__ == "__main__":
    unittest.main()
