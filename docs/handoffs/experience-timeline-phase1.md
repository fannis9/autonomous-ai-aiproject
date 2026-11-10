# Handoff: Experience Timeline Phase 1 Deterministic Projector

- Date: 2026-10-30 (Asia/Shanghai)
- Owner/module: 10 — Experience, self, and relationship continuity
- Status: delivered; deterministic pure projection implemented and focused tests pass

## Goal and scope

Implemented the approved read-only Phase 1 projection from `(sequence, Event)` records to one minimal timeline view per eligible event. The projector uses the frozen 14-event allowlist, exposes only fixed version/ID/sequence/source ID/type/UTC journal timestamp/domain/transition fields, and does not inspect payload or correlation data. It has explicit 10,000 input and 5,000 output defaults, bounded reason-only skip counters, stable IDs, UTC sort with sequence tie-break, and fail-closed behavior for invalid, duplicate, or over-limit inputs.

No database access, persistence, model calls, memory/goal/self/relationship writes, permissions, or existing interfaces/schema were added or changed. No MaiBot source was used as an implementation source.

## Modified files

- `autonomous_ai/experience.py` (new)
- `tests/test_experience.py` (new)
- `docs/handoffs/experience-timeline-phase1.md` (new)

## Interface changes

None to existing interfaces or storage. The new module exports a pure function and immutable result records; no package export or caller wiring was added.

## Verification performed

- 08 review initially rejected the timestamp boundary because hostile `tzinfo` methods could raise during validation. `_utc_timestamp` now catches exceptions across validation, UTC conversion, and ISO formatting; the item is omitted with only the fixed `invalid_timestamp` reason. No exception text is returned.
- `python -m unittest tests.test_experience -v` — **PASS**, 12 tests, 0.012 seconds, including a `utcoffset()` `ValueError` regression with secret non-disclosure assertions.
- `git diff --check --no-index NUL autonomous_ai/experience.py` — completed with no whitespace errors.
- `git diff --check --no-index NUL tests/test_experience.py` — completed with no whitespace errors.
- `git diff --check` — completed with no whitespace errors in tracked changes; Git emitted line-ending notices only.
- `git diff --check --no-index NUL docs/handoffs/experience-timeline-phase1.md` — completed with no whitespace errors.
- Reviewed the complete contents of the three authorized files and confirmed task-created paths are limited to those files.

Tests cover repeated byte-equivalent output, order independence, timestamp tie-break, all allowlist mappings, secret exclusion from result/repr/statistics, hostile `tzinfo` exception handling, unknown and malformed records, duplicates, time normalization, hard input/output bounds, limit argument validation, input immutability, and lack of store/model dependencies.

## Known issues and limitations

- The event allowlist and labels are intentionally fixed and minimal; there is no caller or UI integration.
- `journaled_at` is the event store timestamp (`Event.occurred_at`), normalized to UTC; it is not claimed to be source observation time.
- If input exceeds the configured cap, the projection returns no rows and only `input_limit_exceeded`; it does not partially project a prefix.
- Duplicate sequence/source identifiers invalidate every colliding row to avoid order-dependent selection.
- Focused tests only; the full suite was not requested and was not run.

## Cross-module impact

No current code impact. Future integration may involve 02 (event cursor/persistence), 03 (memory provenance/retrieval), 08 (privacy/integration evidence), and 01 (contract governance), and requires separate approval if it changes durable schema or interfaces.

## Decisions requiring approval

None for this approved task. Any persistence, event producer changes, projection wiring, UI exposure, or allowlist expansion remains a separate approval decision.

## Recommended next step

Have modules 00/01/02/03/08 review this pure output contract and focused evidence. If accepted, assign a separate integration proposal for an on-demand bounded timeline reader over `SQLiteStore.list_events_with_sequence`, preserving this projector as a pure function and adding no model or action path.
