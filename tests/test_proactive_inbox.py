from __future__ import annotations

import math
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from autonomous_ai.proactive_inbox import (
    ProactiveInbox, SuggestionControlIdempotencyConflict,
    SuggestionControlPreconditionFailed, SuggestionNotFound)
from autonomous_ai.reflection import PersistentReflectionEngine
from autonomous_ai.store import SQLiteStore


class ProactiveInboxTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "inbox.sqlite3"
        self.now = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)
        self.store = SQLiteStore(self.db_path)
        self.inbox = ProactiveInbox(self.store, clock=lambda: self.now)

    def tearDown(self) -> None:
        self.store.close()
        self.temp.cleanup()

    @staticmethod
    def _id(prefix: str = "") -> str:
        return prefix + "a" * 24

    def _candidate(self, source: str, candidate_id: str, *,
                   stored_candidate_id: str | None = None, **changes):
        created_at = (self.now - timedelta(minutes=3)).isoformat()
        expires_at = (self.now + timedelta(hours=1)).isoformat()
        base = {
            "candidate_id": stored_candidate_id or candidate_id,
            "status": "awaiting_review",
            "confidence": 0.95,
            "created_at": created_at,
            "expires_at": expires_at,
            # These fields are deliberate poison and must never be projected.
            "title": "PRIVATE OBSERVATION TITLE",
            "content": "PRIVATE OBSERVATION CONTENT",
            "evidence_event_ids": ["private-event-id"],
            "event_payload": {"raw_observation": "PRIVATE EVENT BODY"},
            "path": "C:\\private\\file.txt",
        }
        if source == "goal":
            key = PersistentReflectionEngine.GOAL_PREFIX + candidate_id
            base.update({"candidate_type": "goal", "kind": "exploration"})
            event_type = "test.inbox_goal_seeded"
        elif source == "memory":
            key = PersistentReflectionEngine.MEMORY_PREFIX + candidate_id
            base.update({"candidate_type": "memory", "category": "semantic"})
            event_type = "test.inbox_memory_seeded"
        elif source == "supervisor":
            key = "supervisor:candidate-goal:" + candidate_id
            base.update({"kind": "exploration",
                         "expires_at": (self.now + timedelta(hours=1)).timestamp()})
            event_type = "test.inbox_supervisor_seeded"
        else:
            raise AssertionError(source)
        base.update(changes)
        self.store.update_state(key, base, event_type=event_type,
                                event_payload={"candidate_id": candidate_id})
        return key

    def _get(self, candidate_id: str) -> dict:
        return self.inbox.get_suggestion(candidate_id)

    def _assert_not_found(self, candidate_id: str) -> None:
        with self.assertRaises(SuggestionNotFound) as error:
            self._get(candidate_id)
        self.assertEqual("not_found", str(error.exception))

    def test_all_four_fixed_mappings_return_exact_projection_fields(self) -> None:
        cases = [
            ("goal", self._id("goal-"), "exploration", "kind",
             "goal", "GOAL_REVIEW", "有一项目标建议供你复核。"),
            ("memory", self._id("mem-"), "semantic", "category",
             "memory", "MEMORY_REVIEW", "有一条记忆建议供你复核。"),
            ("memory", "mem-" + "b" * 24, "prospective", "category",
             "memory", "MEMORY_ORGANIZE", "有一条记忆建议值得整理。"),
            ("supervisor", self._id(), "exploration", "kind",
             "supervisor", "SUPERVISOR_FOLLOW_UP", "有一项跟进建议供你复核。"),
        ]
        expected_fields = {
            "candidate_id", "candidate_type", "suggestion_code", "display_text",
            "created_at", "confidence_bucket", "actionable",
        }
        for source, candidate_id, value, field, candidate_type, code, display in cases:
            with self.subTest(source=source, value=value):
                self._candidate(source, candidate_id, **{field: value})
                result = self._get(candidate_id)
                self.assertEqual(expected_fields, set(result))
                self.assertEqual(candidate_id, result["candidate_id"])
                self.assertEqual(candidate_type, result["candidate_type"])
                self.assertEqual(code, result["suggestion_code"])
                self.assertEqual(display, result["display_text"])
                self.assertEqual("high", result["confidence_bucket"])
                self.assertIs(result["actionable"], False)
                serialized = repr(result)
                for secret in ("PRIVATE OBSERVATION", "private-event-id",
                               "PRIVATE EVENT BODY", "private\\file.txt"):
                    self.assertNotIn(secret, serialized)

    def test_supported_additional_kind_and_category_mappings(self) -> None:
        goal_id = self._id("goal-")
        self._candidate("goal", goal_id, kind="system_maintenance")
        self.assertEqual("GOAL_REVIEW", self._get(goal_id)["suggestion_code"])
        memory_id = self._id("mem-")
        self._candidate("memory", memory_id, category="self_state")
        self.assertEqual("MEMORY_REVIEW", self._get(memory_id)["suggestion_code"])

    def test_id_is_validated_before_lookup_and_wrong_source_never_falls_back(self) -> None:
        get_state = self.store.get_state
        with patch.object(self.store, "get_state", wraps=get_state) as lookup:
            self._assert_not_found("goal-" + "A" * 24)
            lookup.assert_not_called()

        goal_id = self._id("goal-")
        self._candidate("memory", goal_id, candidate_type="goal", kind="exploration")
        self._assert_not_found(goal_id)

        supervisor_id = self._id()
        self._candidate("supervisor", supervisor_id,
                        stored_candidate_id="goal-" + "c" * 24)
        self._assert_not_found(supervisor_id)

    def test_ineligible_statuses_and_expiry_boundary_share_generic_not_found(self) -> None:
        statuses = ("approved", "rejected", "completed", "auto_budget_exhausted", "unknown")
        for index, status in enumerate(statuses):
            candidate_id = "goal-" + format(index, "024x")
            self._candidate("goal", candidate_id, status=status)
            with self.subTest(status=status):
                self._assert_not_found(candidate_id)

        expired_id = self._id("mem-")
        self._candidate("memory", expired_id, expires_at=self.now.isoformat())
        self._assert_not_found(expired_id)

        valid_until_boundary_id = "mem-" + "d" * 24
        self._candidate("memory", valid_until_boundary_id,
                        expires_at=(self.now + timedelta(seconds=1)).isoformat())
        self.assertEqual("MEMORY_REVIEW",
                         self._get(valid_until_boundary_id)["suggestion_code"])

    def test_unsupported_or_malformed_metadata_fails_closed(self) -> None:
        malformed = [
            ("goal", self._id("goal-"), {"candidate_type": "memory"}),
            ("goal", "goal-" + "b" * 24, {"kind": "commitment"}),
            ("memory", self._id("mem-"), {"category": "procedural"}),
            ("supervisor", "c" * 24, {"kind": "system_maintenance"}),
            ("supervisor", "d" * 24, {"candidate_type": "goal"}),
            ("goal", "goal-" + "e" * 24, {"confidence": True}),
            ("goal", "goal-" + "f" * 24, {"confidence": math.nan}),
            ("goal", "goal-" + "1" * 24, {"confidence": math.inf}),
            ("goal", "goal-" + "2" * 24, {"confidence": 1.1}),
            ("goal", "goal-" + "3" * 24, {"created_at": "not-a-date"}),
            ("goal", "goal-" + "4" * 24, {"created_at": "2026-11-02T12:00:00"}),
            ("goal", "goal-" + "5" * 24, {"created_at": "2026-11-02T12:00:00+08:00"}),
            ("goal", "goal-" + "6" * 24, {"created_at": "时间"}),
            ("goal", "goal-" + "7" * 24, {"expires_at": "bad-expiry"}),
            ("supervisor", "8" * 24, {"expires_at": True}),
            ("supervisor", "9" * 24, {"expires_at": math.inf}),
        ]
        for source, candidate_id, changes in malformed:
            with self.subTest(source=source, changes=changes):
                self._candidate(source, candidate_id, **changes)
                self._assert_not_found(candidate_id)

    def test_confidence_buckets_cover_contract_boundaries(self) -> None:
        for confidence, expected in ((0, "low"), (0.7999, "low"),
                                     (0.8, "medium"), (0.8999, "medium"),
                                     (0.9, "high"), (1, "high")):
            candidate_id = "goal-" + format(int(confidence * 10000), "024x")
            self._candidate("goal", candidate_id, confidence=confidence)
            with self.subTest(confidence=confidence):
                self.assertEqual(expected, self._get(candidate_id)["confidence_bucket"])

    def test_read_does_not_change_any_state_or_append_events(self) -> None:
        candidate_id = self._id("goal-")
        self._candidate("goal", candidate_id)
        state_before = self.store.list_states()
        events_before = self.store.list_events(after_sequence=0, limit=1000)

        self._get(candidate_id)

        self.assertEqual(state_before, self.store.list_states())
        self.assertEqual(events_before,
                         self.store.list_events(after_sequence=0, limit=1000))

    def test_missing_and_malformed_ids_have_the_same_error(self) -> None:
        errors = []
        for candidate_id in ("bad", "mem-" + "a" * 24, "f" * 24):
            with self.assertRaises(SuggestionNotFound) as error:
                self._get(candidate_id)
            errors.append((type(error.exception), str(error.exception)))
        self.assertEqual([(SuggestionNotFound, "not_found")] * 3, errors)

    def test_queue_presents_at_most_one_and_quiet_expiry_never_bursts_backlog(self) -> None:
        ids = ["goal-" + format(index, "024x") for index in range(3)]
        for candidate_id in ids:
            self._candidate("goal", candidate_id,
                expires_at=(self.now + timedelta(hours=2)).isoformat())
        initial = self.inbox.queue_view(ids)
        self.assertEqual((1, 3, 2, 1),
            (initial["presented_count"], initial["queued_count"],
             initial["hidden_backlog_count"], initial["max_presented"]))

        quiet = self.inbox.set_quiet_checked(request_id=str(uuid4()),
            expected_version=0, duration_seconds=3600)
        during = self.inbox.queue_view(ids)
        self.assertEqual((True, 0, 3),
                         (during["quiet_active"], during["presented_count"],
                          during["hidden_backlog_count"]))
        self.now += timedelta(seconds=3601)
        after = self.inbox.queue_view(ids)
        self.assertEqual((False, 1, 2, quiet["new_version"]),
                         (after["quiet_active"], after["presented_count"],
                          after["hidden_backlog_count"], after["settings_version"]))

    def test_snooze_reject_version_binding_replay_and_privacy(self) -> None:
        snoozed_id = self._id("goal-")
        rejected_id = "mem-" + "b" * 24
        snoozed_key = self._candidate("goal", snoozed_id,
            expires_at=(self.now + timedelta(hours=2)).isoformat())
        rejected_key = self._candidate("memory", rejected_id)
        snoozed_version = self.store.get_state(snoozed_key)[1]
        rejected_version = self.store.get_state(rejected_key)[1]
        snooze_request = str(uuid4())
        snooze = self.inbox.decide_checked(action="snooze", request_id=snooze_request,
            candidate_id=snoozed_id, expected_candidate_version=snoozed_version,
            duration_seconds=3600)
        replay = self.inbox.decide_checked(action="snooze", request_id=snooze_request,
            candidate_id=snoozed_id, expected_candidate_version=snoozed_version,
            duration_seconds=3600)
        self.assertEqual(("accepted", "replayed", "snoozed"),
            (snooze["receipt_status"], replay["receipt_status"], snooze["state"]))
        reject = self.inbox.decide_checked(action="reject", request_id=str(uuid4()),
            candidate_id=rejected_id, expected_candidate_version=rejected_version)
        self.assertEqual("rejected", reject["state"])
        queue = self.inbox.queue_view([snoozed_id, rejected_id])
        self.assertEqual((0, 1, 1),
                         (queue["presented_count"], queue["snoozed_count"],
                          queue["rejected_count"]))
        self._assert_not_found(snoozed_id)
        self._assert_not_found(rejected_id)
        with self.assertRaises(SuggestionControlIdempotencyConflict):
            self.inbox.decide_checked(action="reject", request_id=snooze_request,
                candidate_id=snoozed_id, expected_candidate_version=snoozed_version)
        with self.assertRaises(SuggestionControlPreconditionFailed):
            self.inbox.decide_checked(action="reject", request_id=str(uuid4()),
                candidate_id=snoozed_id, expected_candidate_version=snoozed_version + 1)
        persisted = json.dumps([event.payload for event in self.store.list_events()], ensure_ascii=False)
        self.assertNotIn("PRIVATE OBSERVATION", persisted)
        self.assertNotIn("PRIVATE EVENT BODY", persisted)
        self.now += timedelta(seconds=3601)
        self.assertEqual(snoozed_id, self._get(snoozed_id)["candidate_id"])

    def test_quiet_clear_is_version_checked_and_receipted(self) -> None:
        request_id = str(uuid4())
        first = self.inbox.set_quiet_checked(request_id=request_id,
            expected_version=0, duration_seconds=28800)
        replay = self.inbox.set_quiet_checked(request_id=request_id,
            expected_version=0, duration_seconds=28800)
        self.assertEqual(("accepted", "replayed", 1),
            (first["receipt_status"], replay["receipt_status"], first["new_version"]))
        cleared = self.inbox.set_quiet_checked(request_id=str(uuid4()),
            expected_version=1, duration_seconds=None)
        self.assertEqual(("active", 2), (cleared["state"], cleared["new_version"]))
        self.assertIsNone(self.inbox.settings()["quiet_until"])
        self.assertTrue(self.inbox.lookup_receipt(request_id)["found"])
        with self.assertRaises(SuggestionControlPreconditionFailed):
            self.inbox.set_quiet_checked(request_id=str(uuid4()),
                expected_version=1, duration_seconds=3600)

    def test_explicit_feedback_is_version_bound_revisable_and_privacy_safe(self) -> None:
        candidate_id = self._id("goal-")
        candidate_key = self._candidate("goal", candidate_id)
        candidate_version = self.store.get_state(candidate_key)[1]
        first_id = str(uuid4())
        first = self.inbox.feedback_checked(request_id=first_id,
            candidate_id=candidate_id, expected_candidate_version=candidate_version,
            rating="useful")
        self.assertEqual(("useful", None, "accepted"),
            (first["rating"], first["previous_rating"], first["receipt_status"]))
        queue = self.inbox.queue_view([candidate_id])
        self.assertEqual("useful", queue["items"][0]["feedback"])
        self.assertEqual({"useful_count": 1, "not_useful_count": 0, "rated_count": 1},
                         queue["feedback_summary"])

        second = self.inbox.feedback_checked(request_id=str(uuid4()),
            candidate_id=candidate_id, expected_candidate_version=candidate_version,
            rating="not_useful")
        self.assertEqual(("not_useful", "useful"),
                         (second["rating"], second["previous_rating"]))
        revised = self.inbox.queue_view([candidate_id])
        self.assertEqual({"useful_count": 0, "not_useful_count": 1, "rated_count": 1},
                         revised["feedback_summary"])
        replay = self.inbox.feedback_checked(request_id=first_id,
            candidate_id=candidate_id, expected_candidate_version=candidate_version,
            rating="useful")
        self.assertEqual(("replayed", "useful"),
                         (replay["receipt_status"], replay["rating"]))
        self.assertEqual("not_useful",
                         self.inbox.queue_view([candidate_id])["items"][0]["feedback"])
        events = json.dumps([event.payload for event in self.store.list_events()],
                            ensure_ascii=False)
        self.assertNotIn("PRIVATE OBSERVATION", events)
        self.assertNotIn("PRIVATE EVENT BODY", events)

        with self.assertRaises(SuggestionControlPreconditionFailed):
            self.inbox.feedback_checked(request_id=str(uuid4()),
                candidate_id=candidate_id,
                expected_candidate_version=candidate_version + 1,
                rating="useful")
        with self.assertRaises(SuggestionControlIdempotencyConflict):
            self.inbox.feedback_checked(request_id=first_id,
                candidate_id=candidate_id,
                expected_candidate_version=candidate_version,
                rating="not_useful")


if __name__ == "__main__":
    unittest.main()
