"""Deterministic, privacy-minimized experience projection tests."""

import json
import unittest
from dataclasses import asdict
from datetime import datetime, timedelta, timezone, tzinfo

from autonomous_ai.contracts import Event
from autonomous_ai.experience import (
    MAX_INPUT_EVENTS,
    MAX_OUTPUT_EVENTS,
    PROJECTION_VERSION,
    project_experience_timeline,
)


EVENT_TYPES = {
    "autonomy.run_running": ("runtime", "running"),
    "autonomy.run_paused": ("runtime", "paused"),
    "autonomy.run_stopped": ("runtime", "stopped"),
    "autonomy.run_faulted": ("runtime", "faulted"),
    "goal.created": ("goal", "created"),
    "goal.in_progress": ("goal", "in_progress"),
    "goal.paused": ("goal", "paused"),
    "goal.cancelled": ("goal", "cancelled"),
    "goal.completed": ("goal", "completed"),
    "goal.failed": ("goal", "failed"),
    "goal.waiting": ("goal", "waiting"),
    "goal.woken": ("goal", "woken"),
    "goal.budget_exhausted": ("goal", "budget_exhausted"),
    "goal.awaiting_confirmation": ("goal", "awaiting_confirmation"),
}


def event(event_id="event-1", event_type="goal.created", *, at=None, payload=None):
    return Event(event_id, event_type, at or datetime(2026, 10, 30, tzinfo=timezone.utc),
                 payload or {}, "correlation-secret")


def json_bytes(value):
    return json.dumps(asdict(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


class ExperienceProjectionTests(unittest.TestCase):
    def test_repeated_projection_is_byte_equivalent(self):
        records = [(2, event("b", at=datetime(2026, 10, 30, 1, tzinfo=timezone.utc))),
                   (1, event("a", at=datetime(2026, 10, 30, tzinfo=timezone.utc)))]
        first, second = project_experience_timeline(records), project_experience_timeline(records)
        self.assertEqual(json_bytes(first), json_bytes(second))

    def test_input_order_does_not_change_output(self):
        records = [(3, event("c", at=datetime(2026, 10, 30, 2, tzinfo=timezone.utc))),
                   (1, event("a")), (2, event("b", at=datetime(2026, 10, 30, 1, tzinfo=timezone.utc)))]
        self.assertEqual(json_bytes(project_experience_timeline(records)),
                         json_bytes(project_experience_timeline(list(reversed(records)))))

    def test_same_timestamp_uses_sequence_tie_break(self):
        at = datetime(2026, 10, 30, tzinfo=timezone.utc)
        result = project_experience_timeline([(9, event("nine", at=at)), (2, event("two", at=at))])
        self.assertEqual([2, 9], [row.sequence for row in result.episodes])

    def test_secret_payload_never_appears_in_rows_stats_or_repr(self):
        secret = "password=very-secret-value"
        result = project_experience_timeline([(1, event(payload={"reason": secret, "owner": secret}))])
        rendered = repr(result) + json.dumps(asdict(result), ensure_ascii=False)
        self.assertNotIn(secret, rendered)
        self.assertNotIn("correlation-secret", rendered)
        self.assertNotIn("owner", rendered)

    def test_all_allowlisted_types_map_to_fixed_labels(self):
        records = [(i + 1, event(f"e{i}", kind)) for i, kind in enumerate(EVENT_TYPES)]
        result = project_experience_timeline(records)
        self.assertEqual(len(EVENT_TYPES), len(result.episodes))
        actual = {row.event_type: (row.domain, row.transition) for row in result.episodes}
        self.assertEqual(EVENT_TYPES, actual)
        self.assertTrue(all(row.projection_version == PROJECTION_VERSION and row.schema_version == 1
                            for row in result.episodes))

    def test_unknown_and_malformed_records_are_skipped_with_fixed_reasons(self):
        records = [
            (1, event("unknown", "goal.arbitrary")),
            (2, event("naive", at=datetime(2026, 10, 30))),
            (0, event("zero")),
            (True, event("bool-sequence")),
            (3, object()),
        ]
        result = project_experience_timeline(records)
        self.assertEqual((), result.episodes)
        self.assertEqual({"invalid_record", "invalid_sequence", "invalid_timestamp", "unknown_event_type"},
                         {reason for reason, _count in result.stats.skipped})
        self.assertTrue(all(isinstance(reason, str) and isinstance(count, int)
                            for reason, count in result.stats.skipped))

    def test_duplicate_sequence_and_source_ids_omit_all_conflicting_rows(self):
        records = [(1, event("same-seq-a")), (1, event("same-seq-b")),
                   (3, event("same-id")), (4, event("same-id"))]
        result = project_experience_timeline(records)
        self.assertEqual((), result.episodes)
        self.assertEqual({"duplicate_sequence", "duplicate_source_id"},
                         {reason for reason, _count in result.stats.skipped})

    def test_timestamp_normalization_and_derived_ids_are_stable(self):
        instant = datetime(2026, 10, 30, 3, tzinfo=timezone(timedelta(hours=3)))
        row = project_experience_timeline([(1, event(at=instant))]).episodes[0]
        self.assertEqual("2026-10-30T00:00:00.000000Z", row.journaled_at)
        self.assertTrue(row.derived_id.startswith("exp-"))
        self.assertEqual(68, len(row.derived_id))

    def test_malicious_tzinfo_fails_closed_without_exposing_exception_or_payload(self):
        error_text = "tzinfo-private-error"

        class BrokenTimezone(tzinfo):
            def utcoffset(self, dt):
                raise ValueError(error_text)

        secret = "payload-private-secret"
        broken_event = event("broken-time", at=datetime(2026, 10, 30, tzinfo=BrokenTimezone()),
                             payload={"reason": secret})
        result = project_experience_timeline([(1, broken_event)])
        self.assertEqual((), result.episodes)
        self.assertEqual((("invalid_timestamp", 1),), result.stats.skipped)
        rendered = repr(result) + json.dumps(asdict(result), ensure_ascii=False)
        self.assertNotIn(error_text, rendered)
        self.assertNotIn(secret, rendered)

    def test_limits_fail_closed_and_configured_output_limit_is_enforced(self):
        over_input = project_experience_timeline(
            ((i + 1, event(f"e{i}")) for i in range(MAX_INPUT_EVENTS + 1)))
        self.assertEqual((), over_input.episodes)
        self.assertEqual((("input_limit_exceeded", 1),), over_input.stats.skipped)
        over_output = project_experience_timeline([(1, event("a")), (2, event("b"))], max_output=1)
        self.assertEqual((), over_output.episodes)
        self.assertEqual((("output_limit_exceeded", 1),), over_output.stats.skipped)
        with self.assertRaises(ValueError):
            project_experience_timeline([], max_input=True)
        with self.assertRaises(ValueError):
            project_experience_timeline([], max_input=MAX_INPUT_EVENTS + 1)
        with self.assertRaises(ValueError):
            project_experience_timeline([], max_output=0)
        with self.assertRaises(ValueError):
            project_experience_timeline([], max_output=MAX_OUTPUT_EVENTS + 1)
        self.assertGreater(MAX_INPUT_EVENTS, MAX_OUTPUT_EVENTS)

    def test_inputs_are_not_modified_and_projector_needs_no_store_or_model(self):
        payload = {"reason": "keep me untouched"}
        record = (1, event(payload=payload))
        records = [record]
        before = repr(records)
        result = project_experience_timeline(records)
        self.assertEqual(before, repr(records))
        self.assertEqual({"reason": "keep me untouched"}, payload)
        self.assertEqual(1, len(result.episodes))

    def test_invalid_event_id_is_omitted(self):
        for event_id in ("", "looks like free text", "秘密"):
            result = project_experience_timeline([(1, event(event_id))])
            self.assertEqual((), result.episodes)
            self.assertEqual((("invalid_event_id", 1),), result.stats.skipped)


if __name__ == "__main__":
    unittest.main()
