# Handoff: SQLite subprocess crash/relaunch recovery acceptance

- Date: 2026-10-29
- Owner/module: 02 — Runtime and persistence
- Status: delivered; targeted process recovery and regression tests passed

## Goal and scope

Add a controlled OS subprocess crash/relaunch acceptance test showing that committed SQLite events, versioned state, and a runtime checkpoint remain recoverable after a writer process is forcibly terminated while its database connection is open. A second independent process must reopen the same database, validate prior records, continue writing, and prove sequence/state continuity. No production implementation or public interface changes were made. No desktop, model, background service, or network endpoint was started.

## Modified files

- `tests/test_process_recovery.py` (new): tempfile-isolated database; writer and recovery subprocesses launched with `sys.executable`; ready-file synchronization with a bounded timeout; parent calls `Popen.terminate()`, waits, and confirms nonzero exit; recovery verifies ordered unique events, state/version, checkpoint, and successful continuation; parent independently confirms final state and event history; `finally` kills and waits for any surviving writer.
- `docs/project/M13_LIFECYCLE_ACCEPTANCE.md` (append only): records exact process exit/reopen evidence and its strict limits.
- `docs/handoffs/process-crash-relaunch-acceptance.md` (new): this handoff.

All other pre-existing modified/untracked files were retained. No implementation file, shared interface document, or unrelated file was changed.

## Interface changes

None. The test uses the existing `SQLiteStore` API only.

## Verification performed

Interpreter: `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe` (Python 3.12.14).

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_process_recovery -v` — **1 test passed**, 0 failures/errors, 0.297s.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_store tests.test_runtime tests.test_autonomy tests.test_process_recovery -v` — **36 tests passed**, 0 failures/errors, 2.397s.
- `git diff --check` — passed, exit code 0 after all edits. Git printed line-ending conversion warnings for pre-existing tracked files; no whitespace errors were reported.

The first test run passed with a `ResourceWarning` for the parent's unused stdin pipe. The test cleanup was updated to close that pipe; the required rerun and regression run both passed without that warning.

## Evidence scope and known limitations

The first subprocess committed exactly three records (seed event, state event/snapshot, identifiable prepared-action checkpoint), emitted ready, and stayed alive with the store connection open. The parent forcibly terminated it via `Popen.terminate()` and confirmed a nonzero exit code. The second subprocess independently reopened the same database, confirmed the three original event IDs in sequence, exact state/version and checkpoint, appended a continuation event and state update, and confirmed a five-event unique ordered history with a greater sequence cursor and incremented state version. The parent then reopened the database once more and verified the final records.

This does not establish recovery of an uncommitted transaction, power interruption, file corruption, complete autonomy process recovery, Windows logon/service startup, or hour-scale stability. It is one deterministic controlled run on this Windows environment and does not prove all host/SQLite failure modes.

## Cross-module impact

No runtime or persistence implementation change. The acceptance test covers only the `SQLiteStore` durable storage boundary and documents evidence in the M13 lifecycle record. It does not validate scheduler, supervisor, model, or complete service restart integration.

## Decisions requiring approval

None. No interface or schema change was needed.

## Recommended next step

Have module 08 independently review the crash/relaunch harness and its claim boundaries. Treat broader autonomy recovery, power-loss/corruption handling, Windows logon integration, and long-duration stability as distinct acceptance tasks if required.
