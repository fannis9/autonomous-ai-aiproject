# Handoff: atomic autonomy fresh-start control state

- Date: 2026-11-02
- Owner/module: 02 — Runtime and persistence
- Status: implemented and focused tests passed; no full-suite run requested

## Goal and scope

Ensure a fresh `PersistentAutonomyService.run()` durably establishes `autonomy:control.command = run` together with the initial `autonomy:run` snapshot before workers start, so a consumer requiring control + run + lease sees a consistent active lifecycle. Preserve pre-existing pause/stop commands and fail closed if the initialization transaction cannot commit. This repairs startup state; it does not relax `LocalConversationService` authorization checks.

## Changed files

- `autonomous_ai/autonomy.py` — added atomic initial control/run state initialization guarded by current control/run snapshots and a fresh matching lease; release this run's lease if the transaction fails. Moved child control propagation and worker startup into the cleanup-protected region and made partial thread startup cleanup skip threads that never started.
- `tests/test_autonomy.py` — added tests for fresh control visibility before worker execution, preservation of existing pause/stop at startup, and transaction failure leaving no control/run row, no worker start, and no owned lease.
- `docs/handoffs/autonomy-fresh-start-control.md` — this implementation record.

## Runtime and persistence behavior

The initialization uses the existing `SQLiteStore.update_states_with_idempotent_event()` transaction to write the initial run snapshot and, only if the control row is absent, create a `run` control request. The same transaction checks the observed control/run versions and confirms the newly acquired, unexpired top-level lease belongs to this run. Thus a concurrent control change causes a state conflict instead of being overwritten. Existing pause/stop values are preserved; child control fan-out remains on the existing path. Transaction failure releases only the lease owned by this run and starts no workers.

The initial run snapshot is visible before worker startup; worker entries initially say `starting`, then are updated after successful starts. If a worker start or later setup fails, started workers are signaled/joined and the final lifecycle state is faulted when persistence remains available. No database schema or public API changed. Durable event/state behavior is additive: a fresh start emits `autonomy.run_starting` and atomically updates existing state keys.

## Verification

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy -v` — **passed**, 14 tests, 1.206s.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m py_compile autonomous_ai/autonomy.py tests/test_autonomy.py` — **passed**, exit code 0.
- `git diff --check` — **passed**, no whitespace errors; Git printed line-ending conversion warnings for pre-existing tracked files.
- Full test suite was not run, as requested.

## Known limits and cross-module impact

- The initial control/run transaction relies on the current `SQLiteStore` multi-state event transaction and fresh-lease validation. Existing schema (v3), key names, lease format, and `LocalConversationService` checks remain unchanged.
- A later failure in worker startup is recorded through the existing run-state/fault cleanup path; SQLite failure during cleanup can still prevent durable final status, as with other lifecycle persistence failures.
- Existing explicit pause/stop is not changed to `run` on startup. A pending stop therefore causes workers to start and promptly receive stop through the existing lifecycle loop; pause remains paused until an explicit run command.
- No Dashboard, CLI argument, service constructor, or conversation authorization interface changed.

## Decisions and next step

No interface/schema approval is needed for the additive use of the existing store transaction. Run the documented focused suite in the target Python environment; broader regression remains a separate controller decision. Review the actual CLI/Dashboard startup observation against the same three predicates (control, run, unexpired lease) without weakening conversation checks.

## Saveable summary

Fresh autonomy startup now atomically initializes missing `autonomy:control=run` with the initial run snapshot under the matching fresh lease, before worker start. Existing pause/stop is preserved; failed initialization releases the owned lease and starts no worker. Focused autonomy tests passed 14/14; no full suite was run.
