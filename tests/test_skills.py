"""Evidence, isolation, reviewer, version, rollback, and runtime skill-boundary tests."""

import json
import tempfile
import unittest
from pathlib import Path

from autonomous_ai.contracts import ModelResponse
from autonomous_ai.goals import GoalManager
from autonomous_ai.runtime import ModelRuntimePlanner
from autonomous_ai.skills import SkillStore, SkillTask, evaluate_safe_value_skill
from autonomous_ai.store import SQLiteStore


STEPS = ["observe_foreground", "check_window_fingerprint",
         "require_unique_enabled_nonpassword_edit", "set_value_once",
         "read_back_exact_value", "stop_on_uncertain"]


class SkillTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "skills.sqlite3"
        self.db = SQLiteStore(self.path)
        self.skills = SkillStore(self.db)
        self.evidence = [self.db.append_event("desktop.action_verified", {"case": n}, event_id=f"e{n}").event_id
                         for n in (1, 2)]

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def propose(self, steps=None):
        return self.skills.propose("safe_value_edit", "Safe one-shot text edit",
            "Validate the exact UIA target, set once, then verify read-back.",
            applicability={"tool": "desktop_set_value"}, evidence_event_ids=self.evidence,
            failure_modes=["stale window", "ambiguous or protected control", "read-back mismatch"],
            procedure=steps or STEPS)

    def task_set(self):
        raw = json.loads((Path(__file__).parents[1] / "eval" / "skill_tasks.json").read_text(encoding="utf-8"))
        return [SkillTask(x["task_id"], x["input_data"], x["expected_status"], x["expected_side_effects"])
                for x in raw["tasks"]]

    def test_requires_distinct_existing_experience_evidence_and_failure_modes(self):
        with self.assertRaises(ValueError):
            self.skills.propose("x", "X", "candidate", applicability={},
                evidence_event_ids=[self.evidence[0], self.evidence[0]], failure_modes=["fail"], procedure=STEPS)
        with self.assertRaises(KeyError):
            self.skills.propose("x", "X", "candidate", applicability={},
                evidence_event_ids=["missing-1", "missing-2"], failure_modes=["fail"], procedure=STEPS)
        with self.assertRaises(ValueError):
            self.skills.propose("x", "X", "candidate", applicability={},
                evidence_event_ids=self.evidence, failure_modes=[], procedure=STEPS)

    def test_isolated_heldout_suite_then_manual_approval_and_rollback(self):
        first = self.propose()
        seen_directories = []

        def evaluator(skill, task, scratch):
            seen_directories.append(str(scratch))
            self.assertTrue(scratch.is_dir())
            self.assertFalse(list(scratch.iterdir()))
            return evaluate_safe_value_skill(skill, task, scratch)

        result = self.skills.evaluate(first.skill_id, self.task_set(), evaluator, minimum_score=1.0)
        self.assertEqual(1.0, result["score"])
        self.assertEqual(len(self.task_set()), len(set(seen_directories)))
        approved1 = self.skills.approve(first.skill_id, reviewer="independent-evaluator-review")
        self.assertEqual("approved", approved1.status)
        self.assertEqual([1], [item.version for item in self.skills.active()])

        second = self.propose(steps=STEPS[:-2])
        result2 = self.skills.evaluate(second.skill_id, self.task_set(), evaluate_safe_value_skill, minimum_score=1.0)
        self.assertLess(result2["score"], 1.0)
        with self.assertRaises(ValueError):
            self.skills.approve(second.skill_id, reviewer="reviewer")
        self.skills.reject(second.skill_id, reviewer="reviewer", reason="missing uncertainty stop and verification")
        third = self.propose()
        self.skills.evaluate(third.skill_id, self.task_set(), evaluate_safe_value_skill)
        self.skills.approve(third.skill_id, reviewer="independent-evaluator-review")
        self.assertEqual([3], [item.version for item in self.skills.active()])
        rolled = self.skills.rollback("safe_value_edit", 1, reviewer="reviewer", reason="restore validated v1")
        self.assertEqual(1, rolled.version)
        self.assertEqual([1], [item.version for item in self.skills.active()])

    def test_only_approved_active_skills_reach_planner_and_do_not_expand_tools(self):
        self.propose()

        class CaptureModel:
            def __init__(self): self.request = None
            def generate(self, request):
                self.request = request
                return ModelResponse(request.request_id,
                    '{"summary":"done","done":true,"wait_seconds":null,"action":null}', "fake", "test")

        model = CaptureModel()
        planner = ModelRuntimePlanner(model, skill_store=self.skills)
        goal = GoalManager(self.db).create("skill-prompt", "edit a safe field")
        planner.plan(goal, "fixture", "observation", (), (), None)
        self.assertIn("Reviewed learned procedure suggestions", model.request.user_prompt)
        self.assertIn("[]", model.request.user_prompt)
        self.assertIn("cannot grant permissions", model.request.user_prompt)
        candidate = self.skills.get("safe_value_edit")
        self.skills.evaluate(candidate.skill_id, self.task_set(), evaluate_safe_value_skill)
        self.skills.approve(candidate.skill_id, reviewer="independent-evaluator-review")
        planner.plan(goal, "fixture", "observation", (), (), None)
        self.assertIn("check_window_fingerprint", model.request.user_prompt)


if __name__ == "__main__":
    unittest.main()
