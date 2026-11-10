"""Production reminder assembly owns a separate SQLite connection."""

import io
import json
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from autonomous_ai import __main__ as cli
from autonomous_ai.config import Settings
from autonomous_ai.store import SQLiteStore


class ReminderCLIAssemblyTests(unittest.TestCase):
    def test_production_assembly_supplies_independent_reminder_worker_and_component(self):
        with tempfile.TemporaryDirectory() as temp:
            database = Path(temp) / "assembly.sqlite3"
            settings = replace(Settings.from_env(), database_path=database,
                model_url="http://fixture.invalid", model_name="fixture",
                model_autorestart_enabled=False, reflection_enabled=False)
            connections = []
            captured = {}
            class TrackingStore(SQLiteStore):
                def __init__(self, path):
                    super().__init__(path)
                    connections.append(self)
            class Reminder:
                def __init__(self, store, parent_run_id, poll_interval):
                    captured.update(store=store, parent_run_id=parent_run_id, poll_interval=poll_interval)
                def run(self, stop_event):
                    captured["stopped"] = stop_event.is_set()
                    return {"state": "stopped"}
            class Lifecycle:
                run_id = "assembly-parent"
                def __init__(self, store, supervisor_worker, scheduler_worker, **kwargs):
                    captured["main_store"] = store
                    captured["worker"] = kwargs["reminder_worker"]
                def run(self):
                    stop = threading.Event()
                    stop.set()
                    return {"status": "stopped", "reminders": captured["worker"](stop)}
            output = io.StringIO()
            with redirect_stdout(output), patch.object(cli.Settings, "from_env", return_value=settings), \
                    patch.object(cli, "SQLiteStore", TrackingStore), \
                    patch.object(cli, "PersistentAutonomyService", Lifecycle), \
                    patch("autonomous_ai.reminders.ReminderWorker", Reminder), \
                    patch.object(cli, "_local_model", side_effect=AssertionError("no model calls")):
                self.assertEqual(0, cli.main(["autonomy-run"]))
            self.assertEqual(2, len(connections))
            self.assertIsNot(captured["main_store"], captured["store"])
            self.assertEqual("assembly-parent", captured["parent_run_id"])
            self.assertEqual(1.0, captured["poll_interval"])
            self.assertTrue(captured["stopped"])
            decoder = json.JSONDecoder()
            first, _ = decoder.raw_decode(output.getvalue().lstrip())
            self.assertIn("reminder_inbox_worker", first["components"])
            with SQLiteStore(database) as store:
                self.assertFalse(any(key.startswith("reminder:") for key, *_ in store.list_states()))


if __name__ == "__main__":
    unittest.main()
