"""CLI assembly exercises the composite observer and registered note tool."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from autonomous_ai.__main__ import main
from autonomous_ai.config import Settings
from autonomous_ai.contracts import ModelResponse
from autonomous_ai.goals import GoalManager, GoalStatus
from autonomous_ai.store import SQLiteStore


class NoteCLIAssemblyTests(unittest.TestCase):
    def test_agent_run_note_uses_fixed_database_sibling_without_uia(self):
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "nested" / "cli.sqlite3"
            settings = replace(Settings.from_env(), database_path=db_path,
                               model_url="http://fixture.invalid", model_name="fixture")
            class Model:
                calls = 0
                def generate(self, request):
                    self.calls += 1
                    return ModelResponse(request.request_id, json.dumps({
                        "summary": "Create note", "done": False, "wait_seconds": None,
                        "action": {"tool": "workspace_create_note", "arguments": {
                            "filename": "cli.md", "content": "CLI note body"}}}), "fixture", "test")
            model = Model()
            with redirect_stdout(io.StringIO()), patch("autonomous_ai.__main__.Settings.from_env", return_value=settings), \
                    patch("autonomous_ai.__main__._local_model", return_value=model), \
                    patch("autonomous_ai.__main__.WindowsRuntimeObserver.observe", side_effect=AssertionError("UIA forbidden")), \
                    patch("builtins.input", return_value="y"):
                self.assertEqual(0, main(["goal-create", "--goal-id", "cli-note", "--title", "Create note",
                                          "--kind", "note", "--max-cycles", "1", "--max-tool-calls", "1"]))
                self.assertEqual(0, main(["agent-run", "--goal-id", "cli-note"]))
            self.assertEqual("CLI note body", (db_path.parent / "notes" / "cli.md").read_text())
            self.assertEqual(1, model.calls)
            with SQLiteStore(db_path) as store:
                self.assertEqual(GoalStatus.COMPLETED, GoalManager(store).get("cli-note").status)


if __name__ == "__main__":
    unittest.main()
