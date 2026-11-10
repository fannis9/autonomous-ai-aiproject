from __future__ import annotations

import json
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from autonomous_ai.__main__ import _parser, main
from autonomous_ai.cognitive_mode import (CognitiveOnlyCancelled,
                                          DurableGoalMetadataObserver)
from autonomous_ai.contracts import ModelResponse
from autonomous_ai.goals import Goal, GoalKind, GoalStatus
from autonomous_ai.store import SQLiteStore
from autonomous_ai.goals import GoalManager


class CognitiveOnlyModeTests(unittest.TestCase):
    def setUp(self):
        self.goal = Goal("cognitive-goal", "PRIVATE TITLE", GoalStatus.IN_PROGRESS,
            ("PRIVATE COMPLETED STEP",), 3, GoalKind.EXPLORATION, 60,
            5, 0, 2, 0, datetime.now(timezone.utc).isoformat(), None, None)

    def test_metadata_observer_has_no_desktop_or_private_goal_text(self):
        source, observation = DurableGoalMetadataObserver().observe(
            self.goal, cancel_check=lambda: False)
        self.assertEqual("durable_goal_metadata", source)
        self.assertIn("no desktop observation or tool access", observation)
        document = json.loads(observation.split("\n", 1)[1])
        self.assertEqual((False, 0, 1, 3),
                         (document["desktop_observation"],
                          document["available_tools"],
                          document["completed_step_count"],
                          document["cycles"]["remaining"]))
        self.assertNotIn("PRIVATE TITLE", observation)
        self.assertNotIn("PRIVATE COMPLETED STEP", observation)

    def test_metadata_observer_honors_cancellation_before_read(self):
        with self.assertRaises(CognitiveOnlyCancelled):
            DurableGoalMetadataObserver().observe(
                self.goal, cancel_check=lambda: True)

    def test_cli_exposes_explicit_cognitive_only_mode(self):
        args = _parser().parse_args(["scheduler-run", "--cognitive-only",
                                     "--max-dispatches", "2",
                                     "--exit-when-idle"])
        self.assertTrue(args.cognitive_only)
        self.assertEqual(2, args.max_dispatches)
        self.assertTrue(args.exit_when_idle)

    def test_real_cli_path_uses_local_model_without_desktop_tools_or_reflection(self):
        class FakeLocalModel:
            requests = []

            def generate(self, request):
                self.requests.append(request)
                return ModelResponse(request.request_id,
                    '{"summary":"metadata reviewed","done":true,"wait_seconds":null,"action":null}',
                    "fixture", "local")

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "cognitive.sqlite3"
            with SQLiteStore(database) as store:
                GoalManager(store).create("cognitive-live", "PRIVATE LOCAL GOAL",
                    kind=GoalKind.EXPLORATION, priority=70,
                    max_cycles=3, max_tool_calls=0)
            environment = {"AUTONOMOUS_AI_DB": str(database),
                           "AUTONOMOUS_AI_MODEL_URL": "http://127.0.0.1:9999",
                           "AUTONOMOUS_AI_MODEL_NAME": "fixture-local",
                           "AUTONOMOUS_AI_REFLECTION_ENABLED": "true"}
            fake = FakeLocalModel()
            output = io.StringIO()
            with patch.dict(os.environ, environment, clear=True), \
                    patch("autonomous_ai.__main__._local_model", return_value=fake), \
                    patch("autonomous_ai.__main__.WindowsRuntimeObserver",
                          side_effect=AssertionError("desktop observer constructed")), \
                    patch("autonomous_ai.__main__.WindowsSetValueTool",
                          side_effect=AssertionError("desktop tool constructed")), \
                    patch("autonomous_ai.__main__.WorkspaceCreateNoteTool",
                          side_effect=AssertionError("note tool constructed")), \
                    patch("autonomous_ai.__main__.PersistentReflectionEngine",
                          side_effect=AssertionError("reflection constructed")), \
                    redirect_stdout(output):
                code = main(["scheduler-run", "--cognitive-only",
                             "--max-dispatches", "1", "--exit-when-idle"])
            self.assertEqual(0, code)
            self.assertEqual(1, len(fake.requests))
            prompt = fake.requests[0].user_prompt
            self.assertIn("PRIVATE LOCAL GOAL", prompt)
            self.assertIn("durable_goal_metadata", prompt)
            self.assertIn("Available tools (only these may be selected):\n[]", prompt)
            self.assertIn('"desktop_observation":false', prompt)
            self.assertEqual(2, len(fake.requests[0].json_schema["oneOf"]))
            self.assertTrue(all(branch["properties"]["action"] == {"type": "null"}
                                for branch in fake.requests[0].json_schema["oneOf"]))
            self.assertIn('"dispatch_scope": "zero_tool_only"', output.getvalue())
            self.assertIn('"actions": "disabled"', output.getvalue())
            with SQLiteStore(database) as store:
                self.assertEqual(GoalStatus.COMPLETED,
                                 GoalManager(store).get("cognitive-live").status)
                run = store.get_state("scheduler:run")[0]
                self.assertEqual("zero_tool_only", run["dispatch_scope"])
                self.assertFalse(any(key.startswith("reflection:")
                                     for key, _value, _version in store.list_states()))


if __name__ == "__main__":
    unittest.main()
