# Dashboard Goal Control Seam

Date: 2026-10-30
Status: implemented in the goals module; dashboard integration remains separate.

## Scope and outcome

Added checked dashboard control methods to `GoalManager` for create, pause, cancel, and due-only wake. Existing `GoalManager` and CLI methods keep their previous signatures and behavior. No dashboard, candidate-review, action-execution, or auto-scheduling behavior was added.

## Behavior

- All methods require a lowercase canonical UUID request ID. Request payloads are canonicalized and fingerprinted; the store helper enforces global event-ID idempotency.
- `create_checked` strictly validates the goal ID and domain field types. New goals persist with their receipt in the same transaction as the `goal.created` event. Repeating an identical goal ID/content under a new request returns a durable `no_op`; changed content under an existing ID conflicts.
- `pause_checked`, `cancel_checked`, and `wake_checked` require exact expected version and status. They re-read a snapshot and `SQLiteStore.update_states_with_idempotent_event` rechecks it inside the commit transaction.
- Identical request replay returns the original receipt after later goal state changes. Reusing a request ID with a different action/payload conflicts. Receipts are durable state records; no process-local cache is involved.
- Already-paused pause and already-cancelled cancel are receipt-only `no_op` events; the goal version stays unchanged. Actual transitions update the goal and receipt atomically.
- Wake accepts only `WAITING` goals with a present `wake_at` no later than the current UTC time. The checked API has no force parameter and uses the `goal.woken` event.
- Results include `accepted`, `no_op`, or `replayed`, original result status for replays, goal status/version/budgets, and safe event/receipt IDs. Goal title is not copied into the receipt; create preserves its single existing title-bearing domain event.

## Files changed

- `autonomous_ai/goals.py`
- `tests/test_goals.py`
- `docs/project/INTERFACES.md` (goal control contract only)
- `docs/handoffs/dashboard-goal-control-seam.md`

`autonomous_ai/store.py` was not changed. Its new public multi-state idempotent-event helper is reused; no private transaction API is accessed.

## Verification

Interpreter: bundled Python 3.12.14.

- `python -m unittest tests.test_goals tests.test_store -v` — **PASS**, 22 tests.
- `git diff --check` — **PASS**, exit code 0. Git emits existing LF-to-CRLF working-copy notices for dirty files.

Focused goal tests cover accepted create, create no-op, durable replay after later state change, request-ID payload conflict, goal-ID content conflict, strict request ID/goal ID validation, pause/cancel state preconditions and no-ops, stale version rejection, early wake rejection without a receipt/event, due wake, and the `goal.woken` event. Existing goal tests pass alongside the store helper tests.

## Known issues and boundaries

- Dashboard routes/UI have not been wired to these methods and may still use legacy direct manager methods; keep the goal mutation endpoints disabled until that integration calls this seam and maps its domain errors.
- Dashboard-specific upper bounds, typed confirmation, HTTP error/status mapping, request schema strictness, and UI feedback remain dashboard/08 acceptance responsibilities. This domain seam deliberately does not impose all proposed dashboard ceilings.
- No concurrency stress test was added here; atomic snapshot validation, global request event ID, and receipt persistence are delegated to the public store helper, whose focused test passes.

## Interfaces, impact, and next step

- **Interface changes:** added `GoalManager.create_checked`, `pause_checked`, `cancel_checked`, and `wake_checked`, plus `GoalControl*` domain exceptions. Legacy methods are unchanged. The interface contract is recorded in `INTERFACES.md`.
- **Cross-module impact:** owner 08/dashboard may consume these methods after updating its route adapter. No dashboard file was changed.
- **Approval needed:** none for this implementation task; existing dashboard confirmation and route-availability gates remain in force.
- **Recommended next step:** owner 08 wires each permitted goal route to these checked methods and tests HTTP validation, confirmations, conflict mapping, and receipt display.
