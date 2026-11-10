"""Dashboard integration for snooze/reject/quiet suggestion governance."""

import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from autonomous_ai.config import Settings
from autonomous_ai.dashboard import DashboardActionError, DashboardService
from autonomous_ai.reflection import PersistentReflectionEngine
from autonomous_ai.store import SQLiteStore


class SuggestionGovernanceDashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "suggestions.sqlite3"
        self.now = datetime(2026, 11, 4, 10, 0, tzinfo=timezone.utc)
        self.candidate_id = "goal-" + "a" * 24
        self.candidate = {"candidate_id": self.candidate_id,
            "candidate_type": "goal", "kind": "exploration",
            "status": "awaiting_review", "confidence": 0.95,
            "created_at": (self.now - timedelta(minutes=5)).isoformat(),
            "expires_at": (self.now + timedelta(hours=3)).isoformat(),
            "title": "PRIVATE_SUGGESTION_TITLE",
            "content": "PRIVATE_SUGGESTION_BODY", "evidence_event_ids": []}
        with SQLiteStore(self.database) as store:
            store.update_state(PersistentReflectionEngine.GOAL_PREFIX + self.candidate_id,
                self.candidate, event_type="test.suggestion", event_payload={})
        with patch.dict(os.environ, {"AUTONOMOUS_AI_DB": str(self.database)}, clear=True):
            self.settings = Settings.from_env()
        self.service = DashboardService(self.settings, clock=lambda: self.now)

    def tearDown(self):
        self.temp.cleanup()

    def test_snapshot_presents_one_safe_item_and_snooze_expires_without_burst(self):
        initial = self.service.snapshot()["suggestion_queue"]
        self.assertEqual((1, 1, 1),
            (initial["presented_count"], initial["queued_count"], initial["max_presented"]))
        self.assertEqual(self.candidate_id, initial["items"][0]["candidate_id"])
        encoded = json.dumps(initial, ensure_ascii=False)
        self.assertNotIn("PRIVATE_SUGGESTION", encoded)
        version = initial["items"][0]["candidate_version"]
        request_id = str(uuid4())
        result = self.service.action({"action": "suggestion_snooze",
            "request_id": request_id, "candidate_id": self.candidate_id,
            "expected_candidate_version": version, "duration_seconds": 3600})
        self.assertEqual(("accepted", "snoozed"), (result["status"], result["state"]))
        during = self.service.snapshot()["suggestion_queue"]
        self.assertEqual((0, 1), (during["presented_count"], during["snoozed_count"]))
        self.now += timedelta(seconds=3601)
        after = self.service.snapshot()["suggestion_queue"]
        self.assertEqual((1, 1, 0),
            (after["presented_count"], after["queued_count"], after["hidden_backlog_count"]))
        lookup = self.service.action({"action": "suggestion_receipt_lookup",
                                      "request_id": request_id})
        self.assertEqual((True, "suggestion_snooze"), (lookup["found"], lookup["action"]))

    def test_quiet_and_reject_are_checked_and_do_not_mutate_candidate(self):
        before = self.service.snapshot()["suggestion_queue"]
        quiet_id = str(uuid4())
        quiet = self.service.action({"action": "suggestion_quiet",
            "request_id": quiet_id, "expected_version": before["settings_version"],
            "duration_seconds": 28800})
        self.assertEqual(("quiet", 1), (quiet["state"], quiet["new_version"]))
        hidden = self.service.snapshot()["suggestion_queue"]
        self.assertEqual((True, 0, 1),
            (hidden["quiet_active"], hidden["presented_count"], hidden["hidden_backlog_count"]))
        cleared = self.service.action({"action": "suggestion_quiet_clear",
            "request_id": str(uuid4()), "expected_version": hidden["settings_version"]})
        self.assertEqual("active", cleared["state"])
        visible = self.service.snapshot()["suggestion_queue"]
        item = visible["items"][0]
        rejected = self.service.action({"action": "suggestion_reject",
            "request_id": str(uuid4()), "candidate_id": self.candidate_id,
            "expected_candidate_version": item["candidate_version"]})
        self.assertEqual("rejected", rejected["state"])
        final = self.service.snapshot()["suggestion_queue"]
        self.assertEqual((0, 1), (final["presented_count"], final["rejected_count"]))
        with SQLiteStore(self.database) as store:
            candidate = store.get_state(PersistentReflectionEngine.GOAL_PREFIX + self.candidate_id)[0]
        self.assertEqual("awaiting_review", candidate["status"])
        self.assertEqual("PRIVATE_SUGGESTION_BODY", candidate["content"])

    def test_strict_fields_and_stale_versions_fail_without_overwriting(self):
        queue = self.service.snapshot()["suggestion_queue"]
        item = queue["items"][0]
        with self.assertRaises(DashboardActionError) as extra:
            self.service.action({"action": "suggestion_reject", "request_id": str(uuid4()),
                "candidate_id": self.candidate_id,
                "expected_candidate_version": item["candidate_version"], "extra": True})
        self.assertEqual("invalid_request", extra.exception.code)
        with self.assertRaises(DashboardActionError) as stale:
            self.service.action({"action": "suggestion_snooze", "request_id": str(uuid4()),
                "candidate_id": self.candidate_id,
                "expected_candidate_version": item["candidate_version"] + 1,
                "duration_seconds": 3600})
        self.assertEqual("precondition_failed", stale.exception.code)

    def test_feedback_is_explicit_measured_and_does_not_change_candidate(self):
        item = self.service.snapshot()["suggestion_queue"]["items"][0]
        request_id = str(uuid4())
        feedback = self.service.action({"action": "suggestion_feedback",
            "request_id": request_id, "candidate_id": self.candidate_id,
            "expected_candidate_version": item["candidate_version"],
            "rating": "useful"})
        self.assertEqual(("useful", None),
                         (feedback["rating"], feedback["previous_rating"]))
        queue = self.service.snapshot()["suggestion_queue"]
        self.assertEqual("useful", queue["items"][0]["feedback"])
        self.assertEqual((1, 1),
                         (queue["feedback_summary"]["useful_count"],
                          queue["feedback_summary"]["rated_count"]))
        receipt = self.service.action({"action": "suggestion_receipt_lookup",
                                       "request_id": request_id})
        self.assertEqual((True, "suggestion_feedback", "useful"),
                         (receipt["found"], receipt["action"], receipt["rating"]))
        with SQLiteStore(self.database) as store:
            candidate = store.get_state(
                PersistentReflectionEngine.GOAL_PREFIX + self.candidate_id)[0]
        self.assertEqual("awaiting_review", candidate["status"])
        self.assertEqual("PRIVATE_SUGGESTION_BODY", candidate["content"])

        with self.assertRaises(DashboardActionError) as invalid:
            self.service.action({"action": "suggestion_feedback",
                "request_id": str(uuid4()), "candidate_id": self.candidate_id,
                "expected_candidate_version": item["candidate_version"],
                "rating": "maybe"})
        self.assertEqual("invalid_request", invalid.exception.code)


if __name__ == "__main__":
    unittest.main()

