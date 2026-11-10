# Handoff: dashboard lifecycle control seam integration review

- Date: 2026-10-30
- Owner/module: 08 — Safety, testing and integration
- Status: **ACCEPT — checked lifecycle seam only; dashboard integration remains separate**

## Goal and scope

Independently reviewed the checked lifecycle-control seam and multi-state SQLite transaction primitive against the handoff, current interface contract, and tests. Ran the requested autonomy/store tests, a focused existing CLI lifecycle regression, and `git diff --check`. No implementation or test was edited. Only this authorized handoff was created.

## Files reviewed

- `AGENTS.md`
- `docs/handoffs/dashboard-lifecycle-control-seam.md`
- `docs/project/INTERFACES.md` — dashboard lifecycle pause/resume and stop rows
- `autonomous_ai/store.py`
- `autonomous_ai/autonomy.py`
- `tests/test_store.py`
- `tests/test_autonomy.py`

## Findings

### Blocking: identical request replay is rejected before durable replay

`request_autonomy_control_checked()` validates the UUID, reads run/lease/control/receipt snapshots, builds an idempotency payload containing request ID, action, expected run ID and expected status, and delegates persistence to `update_states_with_idempotent_event()`. However, before reaching that helper it raises `AutonomyControlIdempotencyConflict` whenever the receipt state already exists (`autonomy.py:328`). A successful first request necessarily creates that receipt, so the exact same request cannot replay. The focused test `test_dashboard_control_is_durable_idempotent_and_conflict_checked` fails at its identical retry (`tests/test_autonomy.py:189`) with “request_id receipt exists without its durable event”. The changed-payload conflict path is also preempted by this same condition instead of being distinguished from the identical retry.

The store helper itself has an appropriate durable replay branch: it looks up the deterministic event ID, compares the stored idempotency payload and correlation ID, verifies that the receipt state points to that event, and returns the original event and receipt without writing another event. The lifecycle caller currently prevents that branch from serving its primary purpose. This is a release blocker for idempotency and safe retries.

### Blocking: desired-state no-op can leave an opposing control pending

At `autonomy.py:342`, `is_no_op` is true when the persisted run status already equals the requested status, even if the current control row contains an opposing pending command. For example, a `pause` call with run status `paused` and control command `run` returns `no_op` and leaves `run` in control state; a lifecycle poll can then resume the system contrary to the new pause request. I reproduced this using a temporary SQLite database: result was `no_op`, receipt state `paused`, and `control_after` remained `run`. The symmetric case is `resume` while status is still `running` but a `pause` command is pending. The no-op decision must account for current control intent so a new request can supersede an opposing pending command when its expected state is current.

### Store test failure: expected snapshot omitted for a written key

`SQLiteStore.update_states_with_idempotent_event()` runs `BEGIN IMMEDIATE`, checks expected versions and exact encoded values under the write transaction, inserts the event, upserts all declared state rows, and commits; exceptions roll back. It requires every state update key to appear in `expected_states` (`store.py:228`), which is necessary to avoid overwriting an unchecked concurrent state. The current test `test_multi_state_event_transaction_replays_durable_receipt` updates `control` and `receipt` but supplies expected snapshots only for `run` and `receipt` (`tests/test_store.py:86–99`). It therefore errors before exercising the transaction/replay assertions. The focused suite is red and the store primitive's intended test does not currently verify its contract. Add the absent control snapshot (e.g. `(None, 0)`) to the test in a separately authorized fix, then retain checks for replay, event count and state.

### Behaviors that review correctly

- `request_id` must be a lowercase canonical UUID. The helper requires non-empty expected run ID and an allowlisted expected status, then compares both to the current persisted run.
- It snapshots the run, lease and control values/versions, requires an unexpired active lease tied to the expected run (except stop on an already-stopped run), and the store helper rechecks all supplied snapshots and versions under the same immediate transaction as the event and state writes.
- Invalid transitions are rejected: pause from states other than running, resume from states other than paused, and stop from states other than running/paused unless it is already a no-op. Stale state raises the precondition error path.
- New accepted requests atomically store the control state (when not a no-op), a correlated `source=dashboard` domain event, and a durable receipt. No-op requests also append an audit event and receipt without changing control state. Audit and receipt fields are limited to action, UUIDs, expected/current state labels, result, source and target; no prompt, observation, credential, action value or filesystem path is included.
- Stop returns `stop_requested` and leaves the run status/lease to the lifecycle owner. The checked seam does not claim that workers are already stopped; asynchronous completion must be established from a later snapshot.
- Existing CLI `request_autonomy_control()` was not replaced or changed. `test_pause_resume_and_stop_are_reflected_in_durable_events` passed, supporting compatibility of the existing CLI control path.
- The current dashboard HTTP route has not been connected to this checked seam; `INTERFACES.md` explicitly leaves route integration to the separate Phase 2 work. This seam review does not accept or imply that dashboard routes already use checked preconditions or receipts.

## Verification performed

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy tests.test_store -v` — **failed**, 21 tests run, 2 errors:
   - `test_dashboard_control_is_durable_idempotent_and_conflict_checked`: identical retry rejected before durable replay.
   - `test_multi_state_event_transaction_replays_durable_receipt`: test call omitted an expected snapshot for the `control` state it updates.
   - Remaining 19 tests passed.
2. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy.AutonomyTests.test_pause_resume_and_stop_are_reflected_in_durable_events -v` — **passed**, 1 test.
3. Temporary-database behavior probe for paused run plus pending `run` control and a new `pause` request — **confirmed blocker**: returned `no_op` and retained `run` control.
4. `git diff --check` — **exit code 0**. Git emitted existing LF-to-CRLF conversion notices for dirty tracked files; no whitespace errors were reported.

## Files and interface impact

Created only `docs/handoffs/dashboard-lifecycle-control-integration-review.md`. No interface or implementation was changed. The underlying transaction API and checked lifecycle helper retain their proposed/approved semantics as documented; current failing tests and runtime behaviors do not satisfy the intended replay/no-op contract.

## Decision and next step

**Reject this seam for dashboard integration until the blockers are resolved.** Fix identical-retry handling so the existing durable receipt/event branch can replay while changed payloads still conflict; make no-op detection respect opposing pending control commands; repair the store test fixture to provide expected snapshots for every updated key and demonstrate replay/atomicity. Then rerun `tests.test_autonomy tests.test_store` and the focused CLI pause/resume/stop regression. Dashboard route wiring should remain a separate authorized implementation/acceptance task.


## Previous follow-up review — superseded by final re-review (2026-10-30)

The earlier replay and opposing pause/resume blockers are resolved in the current code:

- `request_autonomy_control_checked()` now asks `get_idempotent_event_receipt()` before target precondition evaluation. An exact retry returns the stored receipt as `replayed` even after run status has advanced; changed action/payload conflicts. The current tests cover both cases.
- A pending `pause` can be superseded by `resume`, and pending `run` can be superseded by `pause` while the run snapshot still reports the opposite transitional state. The current tests cover both directions.
- `test_multi_state_event_transaction_replays_durable_receipt` now supplies a version-0 expected snapshot for the absent `control` row, so the SQLite test exercises the transactional event/control/receipt write and replay.

### Remaining blocker: lease expiry is checked before, but not inside, the commit transaction

The checked helper calculates `lease_is_active` from the lease snapshot and current UTC time before calling `update_states_with_idempotent_event()`. The store then rechecks the lease row's exact JSON and version inside `BEGIN IMMEDIATE`; it does not re-evaluate the time-dependent predicate `expires_at > now` in the transaction. An unchanged lease row can therefore expire while the request waits before acquiring the transaction and still pass the value/version compare.

I confirmed this with a temporary SQLite database and a wrapper that delayed entry into the store commit call until after the seeded lease expiry. `request_autonomy_control_checked(..., "pause", ...)` still returned `accepted` and wrote `pause` control after the lease's `expires_at` had passed. This violates the required active-lease precondition at commit time. The current tests exercise an active matching lease and state CAS, but do not cover expiry between precheck and commit. **Keep A rejected for integration until the active-lease predicate is evaluated atomically with the state/event/receipt commit (or an equivalent safe lease-validity bound is established and tested).**

### Pending stop supersession: integration contract needs an explicit decision

A separate temporary-database probe showed that while run status is still `running` and `control.command` is `stop`, a new `pause` request is accepted and replaces the pending stop with `pause`. The implementation's `opposing_pending` set includes `stop`, in addition to the tested pause/run pair. The requested pause/resume supersession behavior is covered, but the interface does not explicitly decide whether a low-risk pause/resume may cancel a previously confirmed stop request. Resolve and test that policy before enabling dashboard routes; the current dashboard adapter still uses legacy `request_autonomy_control()` and has not been wired to this seam.

### Follow-up verification

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy tests.test_store -v` — **passed**, 21 tests.
2. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy.AutonomyTests.test_pause_resume_and_stop_are_reflected_in_durable_events -v` — **passed**, 1 test; legacy CLI lifecycle path remains compatible.
3. Temporary-DB probes — pause/resume supersession of the opposite pause/run command is covered by the suite; expired lease accepted after a pre-commit delay was **reproduced**; pause replacing pending stop was **reproduced**.
4. `git diff --check` — **exit code 0**; existing LF-to-CRLF working-copy notices only.

**Disposition at that review: A REJECT pending commit-time lease-expiry enforcement and an explicit policy/test for pending-stop supersession.** The formerly identified identical-replay and store-test-fixture failures are no longer present. Dashboard route wiring and typed stop confirmation remain separate work.


## Final blocker re-review — 2026-10-30

The two prior A blockers are resolved in the current implementation and tests:

- **Lease freshness at commit:** `request_autonomy_control_checked()` passes `fresh_lease=(lease_key, expected_run_id)` into `SQLiteStore.update_states_with_idempotent_event()`. Inside the same `BEGIN IMMEDIATE` transaction, after version/value checks and before inserting the event or updating state, the store reloads the lease row and requires an owner, matching run ID, and `expires_at > self._utc_now().timestamp()`. The new fixed-clock test starts with an active lease, patches transaction time to 61 seconds after expiry, and asserts rejection with event count, run/lease versions, control state, and receipt rows unchanged.
- **Pending stop precedence:** the checked lifecycle method returns `AutonomyControlInvalidTransition` for a new pause or resume while the same run has a pending stop. This check is after durable replay lookup, so an exact retry of the original accepted request still returns `replayed`; it does not treat a retry as a new command. Existing opposite pause/run supersession remains covered by the lifecycle tests.

A temporary-database probe independently seeded a running lifecycle with a pending stop, attempted new pause and resume requests, and confirmed both were rejected, event count and run/lease/control rows remained unchanged, and neither request created a receipt.

### Final verification and disposition

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy tests.test_store -v` — **passed**, 23 tests, including the fixed-clock lease boundary, pending-stop precedence/replay-first, opposite pause/resume override, and multi-state transaction replay tests.
- Temporary-database rejection probe — **passed**: pending-stop pause/resume rejected with no state, event, or receipt writes.
- `git diff --check` — **exit code 0**; only existing LF-to-CRLF notices for dirty tracked files.

**Final A disposition: ACCEPT the checked lifecycle domain seam for the reviewed contracts.** This is bounded to the domain helper and SQLite transaction semantics; the dashboard HTTP route remains unwired and is not accepted here. Dashboard-specific typed stop confirmation, HTTP error mapping, request schema validation, and user-visible receipt handling remain separate integration gates. No production code or status document was changed; only this 08 review handoff was updated.

