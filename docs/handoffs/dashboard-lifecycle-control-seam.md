# Dashboard lifecycle control seam handoff

## Delivered

- Added `request_autonomy_control_checked` in `autonomous_ai/autonomy.py` for dashboard pause, resume and stop requests.
- Requires a lowercase canonical UUID, expected run ID and expected status. It re-reads run, lease and control snapshots and checks them again in the commit transaction.
- Requires an active matching lifecycle lease, except an already-stopped lifecycle can produce a stop no-op receipt. Pause is valid from running and resume from paused; if the run snapshot already shows the requested state but a matching opposite control is pending, the new request supersedes that control atomically.
- Accepted requests atomically write control state, a correlated `source=dashboard` event and durable per-request receipt. No-op requests atomically write the event and receipt without changing control state.
- Identical retry returns the persisted original receipt with `status=replayed`; changed payload under the same request ID raises a domain idempotency conflict. No in-memory cache is used.
- New pause/resume requests cannot supersede a matching pending `stop`; they return `AutonomyControlInvalidTransition` without writes. Exact replay is resolved first and remains available.
- New writes validate the matching lease's owner, run ID and expiry against UTC time inside the same `BEGIN IMMEDIATE` transaction as the state/event/receipt changes. An expired lease aborts the transaction without writes.
- Stop reports `stop_requested`; the existing lifecycle service remains responsible for worker shutdown and final stopped/faulted status. Existing CLI `request_autonomy_control` is unchanged.
- Added `SQLiteStore.update_states_with_idempotent_event` as the minimal transaction primitive, focused tests, and updated the lifecycle rows in `docs/project/INTERFACES.md`.

## Files

- `autonomous_ai/autonomy.py`
- `autonomous_ai/store.py`
- `tests/test_autonomy.py`
- `tests/test_store.py`
- `docs/project/INTERFACES.md`
- `docs/handoffs/dashboard-lifecycle-control-seam.md`

## Verification

Verified with the bundled Python runtime:

```powershell
& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy tests.test_store -v
& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy.AutonomyTests.test_pause_resume_and_stop_are_reflected_in_durable_events -v
git diff --check
```

Results: see the latest task verification. The focused suite includes transaction-time lease-expiry rejection and pending-stop dominance checks, in addition to replay, no-op, and CLI compatibility coverage.

The dashboard HTTP routes and UI are outside this seam and remain separate work. Dashboard-specific typed confirmation and HTTP error mapping are not implemented here.
