# Dashboard Lifecycle Controls Handoff

## Goal and status

Phase 2c connects only the lifecycle `pause`, `resume`, and `stop` dashboard actions to the ACCEPTed `request_autonomy_control_checked` seam. `autonomy_start`, scheduler/supervisor/model start, direct execution, and other dangerous actions remain server-denied. Goal controls, server-signed create confirmation, and goal receipt lookup remain available.

## Files touched

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `tests/test_dashboard.py`
- `docs/handoffs/dashboard-lifecycle-controls.md`
- `docs/handoffs/dashboard-goal-controls.md` (supersession note)

No lifecycle/autonomy/store/goals domain production file or project interface document was changed. Pre-existing worktree edits were preserved.

## Request interface

All lifecycle controls use the existing protected `POST /api/action` route. The dashboard requires exact JSON fields and a lowercase canonical UUID:

- Pause/resume: `{action, request_id, expected_run_id, expected_status}`
- Stop: the same fields plus `confirmation`, which must equal `STOP <expected_run_id>` exactly.

The adapter validates the expected run ID/status and passes the seam's actual preconditions to `request_autonomy_control_checked(store, action, request_id, expected_run_id, expected_status)`. The domain seam rechecks run/status and matching lease freshness in the commit transaction. The dashboard does not call legacy `request_autonomy_control` or any unchecked write path.

Accepted asynchronous controls return HTTP 202. No-op and replay return HTTP 200. Stable errors map invalid request to 400, stale run/lease to 409 `precondition_failed`, impossible transitions to 409 `invalid_transition`, and changed request reuse to 409 `idempotency_conflict`. Unexpected errors return generic `internal_error`; response bodies do not include exception text, paths, or stacks.

## UI and stop semantics

The UI presents read-only expected run ID/status and lease values from the latest snapshot. Pause is enabled only for a running lifecycle with a matching active lease; resume only for a paused lifecycle with that lease; stop only for a running/paused lifecycle with that lease. If the run or lease prerequisite is absent/mismatched, controls are disabled with a reason. The server remains authoritative if state changes after the snapshot.

Stop requires exact typed text `STOP <run_id>`. An accepted response is shown as “停止已请求 / receipt 已持久化”; it never claims workers have stopped. The dashboard keeps polling snapshots while a stop is pending and marks completion only after a matching snapshot records `stopped`, confirms the lease owner was released, or shows every worker terminal. A pending stop is displayed explicitly. Pause/resume remain available when their run/lease preconditions hold so an attempted conflict receives the domain's `invalid_transition`; the UI explains that stop dominates and was not replaced.

## Lifecycle receipt lookup

`autonomy_receipt_lookup` is a read-only POST action with exact body `{action, request_id}` and the same Host/Origin/token/content-type/body-size boundary. It validates the canonical UUID and reads only `autonomy:dashboard-control-receipt:<request_id>`. It accepts no state key or path. The safe response includes the receipt action/target/status/state/event/receipt IDs and current lifecycle run/status, control command/request, and lease active/released/run/expiry summary. Missing receipts use explicit null fields. No owner value, event payload, database path, or exception detail is returned.

The lifecycle receipt lookup form and recent-operation shortcut support reconciliation after a lost response. Lifecycle request IDs and receipt IDs remain visible in the operation list. Goal receipt lookup remains namespace-separated.

## Denied controls and cross-module effects

Only `autonomy_pause`, `autonomy_resume`, and `autonomy_stop` were removed from `DENIED_ACTIONS`; `autonomy_start` and all other dangerous actions still receive server-side 403 `action_not_allowed`. Rejected lifecycle requests do not create events, state changes, or receipts. Stop dominance and durable replay remain owned by the checked domain seam. This dashboard layer only adds schema validation, typed stop confirmation, stable HTTP mapping, safe receipt projection, and UI reconciliation.

## Verification

- `python -m unittest tests.test_dashboard` — 18 tests passed, including checked pause/stop, typed stop rejection, pending-stop pause/resume conflicts without writes, stale/missing lease preconditions, lifecycle receipt lookup, protected HTTP 202 controls, and Phase 2b goal confirmation/receipt regressions.
- `node --check autonomous_ai/dashboard_static/app.js` — passed.
- `git diff --check` — passed; Git printed only existing LF-to-CRLF working-copy notices.
- A targeted whitespace scan of the dashboard/test/handoff files found no trailing whitespace.

## Known limits and next step

The dashboard does not start or restart a lifecycle. Lifecycle stop remains asynchronous and relies on subsequent durable snapshots for completion evidence. Request results are retained in page memory; after reload, use the visible/pasted canonical request ID to query the durable receipt. Treat this three-action slice as ready for integration review; any additional lifecycle or component controls need a separate accepted seam and task.
