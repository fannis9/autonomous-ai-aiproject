"""Deterministic, privacy-minimized timeline views over durable event records.

This module is intentionally a pure projection: it has no database, model, or
runtime dependencies and never interprets event payloads.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from itertools import islice
from typing import Iterable, Literal


PROJECTION_VERSION = 1
MAX_INPUT_EVENTS = 10_000
MAX_OUTPUT_EVENTS = 5_000

SkipReason = Literal[
    "invalid_record",
    "invalid_sequence",
    "duplicate_sequence",
    "duplicate_source_id",
    "unknown_event_type",
    "invalid_event_id",
    "invalid_timestamp",
    "output_limit_exceeded",
    "input_limit_exceeded",
]

_TRANSITIONS = {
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
_MISSING = object()


@dataclass(frozen=True)
class ExperienceView:
    """One allowlisted source event represented without its payload."""

    projection_version: int
    schema_version: int
    derived_id: str
    sequence: int
    source_event_id: str
    event_type: str
    journaled_at: str
    domain: Literal["runtime", "goal"]
    transition: str


@dataclass(frozen=True)
class ProjectionStats:
    """Bounded counters keyed only by a closed set of non-sensitive reasons."""

    input_count: int
    output_count: int
    skipped: tuple[tuple[SkipReason, int], ...]


@dataclass(frozen=True)
class ProjectionResult:
    """Stable, immutable projection result."""

    episodes: tuple[ExperienceView, ...]
    stats: ProjectionStats


def _utc_timestamp(value: object) -> str | None:
    try:
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            return None
        normalized = value.astimezone(timezone.utc)
        return normalized.isoformat(timespec="microseconds").replace("+00:00", "Z")
    except Exception:
        return None


def _event_field(event: object, name: str) -> object:
    try:
        return getattr(event, name)
    except Exception:
        return _MISSING


def _derived_id(sequence: int, source_event_id: str, event_type: str) -> str:
    identity = f"experience-v{PROJECTION_VERSION}\0{sequence}\0{source_event_id}\0{event_type}"
    return "exp-" + sha256(identity.encode("utf-8")).hexdigest()


def project_experience_timeline(
    records: Iterable[tuple[object, object]],
    *,
    max_input: int = MAX_INPUT_EVENTS,
    max_output: int = MAX_OUTPUT_EVENTS,
) -> ProjectionResult:
    """Project approved `(sequence, Event)` records into deterministic views.

    Invalid, duplicate, malformed, or unapproved records are omitted. If an
    input/output bound is exceeded, the whole projection fails closed with no
    episode rows. Payload and correlation fields are never accessed.
    """
    if (isinstance(max_input, bool) or not isinstance(max_input, int) or max_input < 1
            or max_input > MAX_INPUT_EVENTS
            or isinstance(max_output, bool) or not isinstance(max_output, int)
            or max_output < 1 or max_output > MAX_OUTPUT_EVENTS):
        raise ValueError("projection limits must be positive integers within hard bounds")

    reasons: dict[SkipReason, int] = {}

    def skip(reason: SkipReason, count: int = 1) -> None:
        reasons[reason] = min(max_input, reasons.get(reason, 0) + count)

    try:
        iterator = iter(records)
        materialized = list(islice(iterator, max_input + 1))
    except Exception:
        return ProjectionResult((), ProjectionStats(0, 0, (("invalid_record", 1),)))
    if len(materialized) > max_input:
        return ProjectionResult((), ProjectionStats(0, 0, (("input_limit_exceeded", 1),)))

    sequences: dict[int, int] = {}
    source_ids: dict[str, int] = {}
    parsed: list[tuple[int, object, str, str, str, str, str]] = []
    for item in materialized:
        if not isinstance(item, tuple) or len(item) != 2:
            skip("invalid_record")
            continue
        sequence, event = item
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence <= 0:
            skip("invalid_sequence")
            continue
        sequences[sequence] = sequences.get(sequence, 0) + 1
        event_id = _event_field(event, "event_id")
        event_type = _event_field(event, "event_type")
        occurred_at = _event_field(event, "occurred_at")
        if event_id is _MISSING or event_type is _MISSING or occurred_at is _MISSING:
            skip("invalid_record")
            continue
        if (not isinstance(event_id, str) or not event_id or len(event_id) > 256
                or not all(char.isascii() and (char.isalnum() or char in "._:-") for char in event_id)):
            skip("invalid_event_id")
            continue
        source_ids[event_id] = source_ids.get(event_id, 0) + 1
        if not isinstance(event_type, str) or event_type not in _TRANSITIONS:
            skip("unknown_event_type")
            continue
        journaled_at = _utc_timestamp(occurred_at)
        if journaled_at is None:
            skip("invalid_timestamp")
            continue
        domain, transition = _TRANSITIONS[event_type]
        parsed.append((sequence, event, event_id, event_type, journaled_at, domain, transition))

    duplicate_sequences = {key for key, count in sequences.items() if count > 1}
    duplicate_source_ids = {key for key, count in source_ids.items() if count > 1}
    if duplicate_sequences:
        skip("duplicate_sequence", sum(sequences[key] for key in duplicate_sequences))
    if duplicate_source_ids:
        skip("duplicate_source_id", sum(source_ids[key] for key in duplicate_source_ids))

    eligible = [row for row in parsed
                if row[0] not in duplicate_sequences and row[2] not in duplicate_source_ids]
    eligible.sort(key=lambda row: (row[4], row[0]))
    if len(eligible) > max_output:
        skip("output_limit_exceeded")
        return ProjectionResult((), ProjectionStats(len(materialized), 0, tuple(sorted(reasons.items()))))

    output = tuple(
        ExperienceView(
            projection_version=PROJECTION_VERSION,
            schema_version=1,
            derived_id=_derived_id(sequence, event_id, event_type),
            sequence=sequence,
            source_event_id=event_id,
            event_type=event_type,
            journaled_at=journaled_at,
            domain=domain,  # type: ignore[arg-type]
            transition=transition,
        )
        for sequence, _event, event_id, event_type, journaled_at, domain, transition in eligible
    )
    return ProjectionResult(output, ProjectionStats(len(materialized), len(output), tuple(sorted(reasons.items()))))
