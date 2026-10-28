"""P8 replay suite contract and regression gate tests."""

import json
import tempfile
import unittest
from pathlib import Path

from autonomous_ai.evaluation import TASKS_PATH, run_evaluation


class EvaluationTests(unittest.TestCase):
    def test_manifest_has_unique_replay_tasks_for_required_scenarios(self):
        manifest = json.loads(TASKS_PATH.read_text(encoding="utf-8"))
        task_ids = [task["id"] for task in manifest["tasks"]]
        self.assertEqual(len(task_ids), len(set(task_ids)))
        self.assertEqual({"restart_restore", "idempotency_no_duplicate", "timeout_is_bounded",
                          "cancel_stops_before_plan", "permission_denial_no_action", "model_adapter_switch",
                          "backup_restore", "memory_retrieval_provenance"}, set(task_ids))

    def test_replay_suite_passes_gates_and_writes_machine_readable_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "report.json"
            report = run_evaluation(report_path=destination)
            saved = json.loads(destination.read_text(encoding="utf-8"))
        self.assertTrue(report["passed"], report["results"])
        self.assertEqual(report, saved)
        self.assertEqual(8, report["summary"]["tasks"])
        self.assertEqual(8, report["summary"]["passed"])
        self.assertEqual(0, report["summary"]["duplicate_actions"])
        self.assertEqual(1.0, report["summary"]["memory_recall_at_k"])
        self.assertGreaterEqual(report["summary"]["memory_precision_at_k"], 0.5)
        self.assertIsNone(report["summary"]["model_cost_usd"])


if __name__ == "__main__":
    unittest.main()
