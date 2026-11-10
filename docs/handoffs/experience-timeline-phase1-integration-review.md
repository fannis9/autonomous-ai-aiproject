# Handoff: Experience Timeline Phase 1 integration review

- Date: 2026-10-30 (Asia/Shanghai)
- Owner/module: 08 — Safety, testing and integration
- Status: **ACCEPT — timezone validation now fails closed; initial REJECT resolved on re-review**

## Goal and scope

Independently reviewed the Phase 1 experience projector, its focused tests, and the implementation handoff against the approved privacy and determinism boundary. Scope was read-only review plus focused tests/probes. No production code or tests were changed; the existing dirty worktree was preserved.

## Reviewed files

- `AGENTS.md`
- `autonomous_ai/experience.py`
- `tests/test_experience.py`
- `docs/handoffs/experience-timeline-phase1.md`
- `autonomous_ai/contracts.py` and `autonomous_ai/store.py` for the Event and `list_events_with_sequence()` source shape
- `docs/project/EXPERIENCE_SELF_RELATIONSHIP_PLAN.md` and `docs/project/INTERFACES.md` for journal-time semantics

## Findings

### Blocking issue — invalid timezone can raise out of the projector

`_utc_timestamp()` checks `value.tzinfo` and calls `value.utcoffset()` before entering its `try` block. A malformed timezone implementation can raise there rather than returning `None`. I reproduced this with an `Event` whose `occurred_at` was timezone-aware but whose `tzinfo.utcoffset()` raises `ValueError`: `project_experience_timeline()` propagated `ValueError("broken tz")` instead of omitting the row and returning only a fixed `invalid_timestamp` skip reason.

This violates the required fail-closed behavior for invalid times and permits one malformed record to abort an otherwise bounded projection. Rejection is warranted even though the present SQLite decoder normally constructs standard-library timezone objects: the projector contract and tests explicitly include malformed record/time handling, and the public function currently accepts caller-provided record iterables. The exception's free text is not placed in `ProjectionStats`, but it does escape to the caller.

No repair was made in this review. Recommended fix is to guard all timezone inspection and normalization (`tzinfo`, `utcoffset`, and `astimezone`) and translate any invalid datetime/timezone failure into `None`, followed by a regression test asserting the row is omitted and `invalid_timestamp` is the only reason.

### Controls verified

- Input collection is capped with `islice(max_input + 1)`; over-limit input returns no rows. Configuration rejects booleans, non-integers, zero/negative values, and values above hard ceilings. Output is independently capped and over-limit output fails closed.
- The projector reads only `event_id`, `event_type`, and `occurred_at`; a focused property probe confirmed `payload` and `correlation_id` are never accessed. Output dataclasses contain only the approved version, derived/source IDs, sequence, fixed event type, UTC `journaled_at`, fixed domain, and fixed transition. Skip reasons are from a closed set and do not echo input.
- Exactly the 14 expected autonomy/goal event types are mapped. Unknown event types, invalid identifiers, non-positive/bool sequences, duplicate sequences/source IDs, naive timestamps, and over-limit input/output are omitted or fail closed under ordinary built-in datetime conditions.
- Derived IDs are deterministic; output sorts by normalized UTC timestamp and sequence. Repeated and reordered inputs produce byte-equivalent serialization, and duplicate collisions omit every conflicting row.
- The module imports only standard-library helpers (plus no project storage/model/network module), contains no persistence or model call path, and has no production caller wired in this repository. Existing inputs are not mutated in the tested case. No MaiBot import or copied code was found in the reviewed implementation.
- `Event.occurred_at` is the SQLite-stored event timestamp. The output name is `journaled_at`, and the project plan/interface explicitly forbids interpreting it as source observation time.

## Verification actually run

- `python -m unittest tests.test_experience -v` — the shell could not resolve `python` (`python` is not recognized in this Windows environment). Retried with the configured bundled interpreter:
  `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_experience -v` — **11 tests passed**.
- Focused read-only property probe — passed: only event ID/type/time fields were accessed; payload and correlation properties were untouched.
- Focused malformed-timezone probe — **failed the acceptance criterion**: `ValueError` escaped instead of a fixed-reason omission.
- `git diff --check` — completed without whitespace errors; Git emitted LF-to-CRLF notices for pre-existing modified tracked files.
- No full suite or P8 evaluation was run because the focused gate found a blocker.

## Modified files and interface/cross-module impact

Only `docs/handoffs/experience-timeline-phase1-integration-review.md` was created. No code, tests, storage schema, interface, or caller wiring changed. The projector remains non-persisted and has no impact on memory, goals, self/relationship state, budgets, permissions, or model execution.

## Decision and recommended next step

**Reject Phase 1 integration acceptance pending the invalid-time fail-closed fix.** Module 10 should make timezone validation exception-safe and add the focused malformed-`tzinfo` regression test. Then rerun `tests.test_experience -v` and request this short independent review again. Do not wire the projection into storage readers or UI until this gate passes.

## Re-review follow-up — 2026-10-30

The initial REJECT finding above is retained as the audit trail. Reinspection of the actual implementation shows `_utc_timestamp()` now encloses datetime type/tzinfo inspection, `utcoffset()`, UTC conversion, and serialization in an exception boundary and returns `None` on failure. The projection then omits that row and increments only the fixed `invalid_timestamp` counter. No exception text is propagated or added to result data.

The new regression test `test_malicious_tzinfo_fails_closed_without_exposing_exception_or_payload` uses a `tzinfo.utcoffset()` that raises `ValueError`, and verifies no episodes, exactly `invalid_timestamp`, and absence of the exception text and payload secret from result rendering. An independent probe repeated this with distinct exception, payload, and correlation secrets and passed.

The repair only broadens the existing timestamp exception guard. Imports remain standard-library-only; the 14-event map, immutable output dataclasses and their fields, limits, skip-reason set, pure/no-store/no-model boundary, and permission surface are unchanged. No storage, network, model, memory, goal, or other production caller was introduced.

### Re-review verification

- `python -m unittest tests.test_experience -v` — the command name `python` is unavailable in this Windows shell. Equivalent configured interpreter command `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_experience -v` — **12 tests passed**.
- Independent malformed-timezone probe — passed: invalid row omitted; skip stats contained only `invalid_timestamp`; exception text, payload secret, and correlation ID were absent.
- `git diff --check` — passed; only pre-existing LF-to-CRLF working-copy notices were emitted.

**Final disposition: ACCEPT the pure Phase 1 projection for the reviewed contract.** This accepts the projector and focused evidence only; it does not approve persistence, caller/UI wiring, event allowlist expansion, or any change to memory, goals, self/relationship state, budgets, permissions, or model behavior. Only this integration review document was updated in the re-review.


