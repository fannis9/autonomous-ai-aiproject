from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from autonomous_ai.config import Settings
from autonomous_ai.dashboard import DashboardService
from autonomous_ai.goals import GoalKind, GoalManager
from autonomous_ai.store import SQLiteStore


class GoalAdvancementDashboardTests(unittest.TestCase):
    def test_snapshot_reports_stale_lifecycle_as_offline_without_goal_title(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "advancement.sqlite3"
            with SQLiteStore(database) as store:
                GoalManager(store).create("private-goal", "PRIVATE GOAL TITLE",
                    kind=GoalKind.USER_TASK, priority=90,
                    max_cycles=4, max_tool_calls=1)
            with patch.dict(os.environ, {"AUTONOMOUS_AI_DB": str(database)}, clear=True):
                settings = Settings.from_env()
            now = datetime(2026, 11, 4, 12, 0, tzinfo=timezone.utc)
            view = DashboardService(settings, clock=lambda: now).snapshot()["goal_advancement"]
            self.assertEqual(("offline", "lifecycle_lease_inactive", 1),
                             (view["state"], view["reason"], view["runnable_count"]))
            self.assertEqual("private-goal", view["focus_goal"]["goal_id"])
            self.assertEqual(4, view["focus_goal"]["cycles"]["remaining"])
            self.assertNotIn("PRIVATE GOAL TITLE", repr(view))


if __name__ == "__main__":
    unittest.main()
