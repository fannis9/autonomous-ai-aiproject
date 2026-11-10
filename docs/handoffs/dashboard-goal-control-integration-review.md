# Handoff: dashboard goal-control seam integration review

- Date: 2026-10-30
- Owner/module: 08 — Safety, testing and integration
- Status: **ACCEPT — bounded GoalManager domain seam; dashboard integration remains separate**

## Goal and scope

Independently reviewed the new `GoalManager.create_checked`, `pause_checked`, `cancel_checked`, and `wake_checked` methods, their shared SQLite event/receipt transaction, tests, and documented interface. Ran `tests.test_goals` plus `tests.test_store`. No production implementation or test was changed. Dashboard routes were not wired or exercised as part of this domain-seam review.

## Reviewed files

- `AGENTS.md`
- `docs/handoffs/dashboard-goal-control-seam.md`
- `docs/project/INTERFACES.md` — goal create/pause/cancel/wake rows
- `autonomous_ai/goals.py`
- `autonomous_ai/store.py`
- `tests/test_goals.py`
- `tests/test_store.py`

## Findings

### Checked goal request and durable idempotency

All four checked methods require a lowercase canonical UUID request ID; malformed, uppercase, or noncanonical values fail closed. Goal IDs for checked calls are constrained to 1–128 ASCII letters, digits, dot, underscore, or hyphen. `create_checked` validates title/kind, rejects booleans for numeric values, validates priority and budget types/ranges, and normalizes timezone-aware deadlines to UTC. The domain seam does not impose the proposed dashboard-specific upper ceilings for cycles/tools or the future deadline window; `INTERFACES.md` assigns those checks to the dashboard adapter.

Each request fingerprints a canonical payload and uses the request UUID as the durable event ID and correlation ID. The durable receipt is written under a request-specific state key. Existing receipt replay happens before checking current goal state/version, so an exact retry returns the original result even if the goal has since changed. Reusing the UUID with different action/content conflicts. A different request UUID attempting an existing goal ID with different immutable create content raises the goal-ID conflict. The receipt does not store the goal title; the accepted `goal.created` domain event carries the title as the existing title-bearing event.

Create of a new goal atomically stores the goal state, event, and receipt. An identical create under a new request UUID produces a durable no-op event and receipt while preserving the existing goal version. Pause/cancel transitions atomically store updated goal state, domain event, and receipt. Already-paused pause and already-cancelled cancel are durable receipt/event no-ops and leave the goal version unchanged. Stale or missing version/status preconditions fail before a write; the exact goal state value and version are checked again inside the store transaction before updates are committed.

The public `SQLiteStore.update_states_with_idempotent_event()` uses `BEGIN IMMEDIATE`; it compares every expected row's version/value, appends the event, writes each requested state row (including receipt), and commits them together. Exceptions roll the transaction back. Replay validates the persisted idempotency payload, correlation ID, and receipt-to-event linkage and does not append another event. `test_multi_state_event_transaction_replays_durable_receipt` exercises multi-row write and no-duplicate replay. The test suite does not inject a mid-write SQL failure or stress concurrent callers; those remain limits of the evidence, not observed failures.

### Due-only wake

`wake_checked` has no `force` parameter. It requires current status `WAITING`, a present stored `wake_at`, and a due time; it emits `goal.woken` and clears `wake_at` through the normal transition. The test verifies a future wake fails without adding an event, then a due wake succeeds, and a non-waiting goal cannot be woken. Existing `GoalManager.wait_until()` only accepts timezone-aware input and persists UTC, which is the stored form checked wake parses.

### Compatibility, privacy, and integration boundary

Legacy `GoalManager.create`, `transition`, `wake`, and CLI-facing uses retain their signatures and behavior; the checked methods are additive. Existing goal tests pass in the same focused run. The checked seam does not perform external actions or scheduling. Goal text appears in the single accepted `goal.created` domain event and the goal's normal durable state, while receipt/audit metadata contains IDs, status, budgets, versions, request UUID and event references rather than title/body.

The existing dashboard HTTP route is not connected to these checked methods and can still use legacy direct methods. This review therefore accepts only the goal-domain seam, not dashboard control. Before any goal route is enabled, its adapter must call the matching checked method, enforce the documented dashboard-specific limits and typed confirmations, map domain precondition/idempotency errors to stable HTTP responses, and return safe receipt feedback. Legacy force-wake must remain unavailable through dashboard routes.

## Verification performed

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_goals tests.test_store -v` — **passed**, 22 tests.
2. Existing goal tests and focused checked tests were included in that run. Coverage includes canonical UUID and goal-ID validation, create acceptance/no-op/replay/conflict, replay after later state change, pause/cancel preconditions/no-ops/replay, due-only wake rejection and acceptance, `goal.woken`, and the shared event/receipt transaction.
3. `git diff --check` — **exit code 0**. Git reported existing LF-to-CRLF conversion notices for pre-existing dirty tracked files; no whitespace errors were reported.

## Files and interface impact

Created only `docs/handoffs/dashboard-goal-control-integration-review.md`. No interface or implementation was changed. The checked GoalManager methods and their documented contract are accepted as a bounded domain seam; no claim is made that the dashboard already uses them.

## Decision and next step

**ACCEPT the checked goal-domain seam.** No blocking defect was found in canonical request validation, durable idempotency, commit-time goal version/status checks, atomic event/state/receipt writes, no-op behavior, or due-only wake. Keep dashboard goal routes disabled until separately reviewed integration uses these checked methods and applies the stricter UI/API contract. Dashboard integration, typed confirmation, HTTP error mapping, and feedback remain unaccepted and separate.
