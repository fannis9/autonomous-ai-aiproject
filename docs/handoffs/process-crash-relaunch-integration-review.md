# Handoff: Process crash/relaunch integration review

- Date: 2026-10-29
- Owner/module: 08 — Safety, testing and integration
- Status: delivered

## Goal and scope

Independently review module 02's controlled subprocess termination/relaunch acceptance and rerun the full regression and P8 evaluator. Scope was limited to `tests/test_process_recovery.py`, `docs/project/M13_LIFECYCLE_ACCEPTANCE.md`, and `docs/handoffs/process-crash-relaunch-acceptance.md`; no implementation, tests, or other documentation were edited. No desktop action, background service, or external model was started.

## Modified files

Only `docs/handoffs/process-crash-relaunch-integration-review.md` was created for this review. All other initial worktree changes were preserved.

## Interface changes

None.

## Verification performed

Using the specified Python 3.12.14 interpreter:

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest discover -s tests -v` — **passed**, exit code 0; **130 tests ran, 130 passed, 0 failures, 0 errors**.
2. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m autonomous_ai evaluate --report <unique JSON path in system temp>` — **passed**, exit code 0; **8/8**. Task success 1.0; P95 0.0578484 seconds; recovery accuracy 1.0; memory recall 1.0; precision 0.5; source accuracy 1.0; duplicate actions 0; all seven gates true. Model cost is `null` (unmeasured). Report: `C:\Users\Cypress\AppData\Local\Temp\aiproject-crash-review-p8-357efe3de32041cf90bea74f88f0d63b.json`.
3. `git diff --check` — exit code 0; no whitespace errors. Git emitted line-ending conversion notices for pre-existing modified tracked files; these are warnings, not failures.
4. Compared final status with initial `git status --short`: only this authorized handoff is newly created for this task.

## Review findings and gate conclusion

**Gate: approved for the narrowly stated committed-SQLite subprocess recovery claim.**

`tests/test_process_recovery.py` uses the official `SQLiteStore` API for seed event, versioned state, identifiable runtime checkpoint, recovery reads, and continuation writes. The first `sys.executable` child remains alive with its store connection open after signaling readiness. The parent uses a monotonic-deadline ready loop (20 ms polling, 10-second bound), explicitly calls `Popen.terminate()`, waits with a 10-second timeout, escalates to `kill()` if needed, and asserts a nonzero exit before starting the recovery child. The second independent child reopens the same database, verifies committed event IDs/order, state/version and checkpoint, then appends and validates additional committed records. The parent makes a final independent reopen check. `finally` closes the writer's stdin, kills and waits for a still-live writer, and closes stderr. The recovery child has an explicit 10-second subprocess timeout. This is not based on a fixed-duration sleep as the synchronization criterion.

The M13 record labels the run as controlled SQLite process crash/relaunch and explicitly says it proves only committed event/state/checkpoint recovery after terminating the writer subprocess and reopening in a second Python process on this Windows machine. The companion acceptance handoff makes the same limitation explicit. References to “process crash” are therefore bounded by the concrete scope: **a controlled Windows subprocess termination and reopen of already committed SQLite records**. Neither document claims full autonomy process recovery or power-loss recovery.

No failure or test warning appeared in the current full-suite output. The only warning observed was Git's line-ending conversion notices during `git diff --check` for pre-existing modified files; the command succeeded cleanly.

## Known issues and uncovered risks

- The test validates committed records only. It does not assert rollback/recovery of an in-flight uncommitted transaction, power loss, filesystem/database corruption, or arbitrary kill points during writes.
- The test terminates a small writer subprocess, not the complete autonomy service/main process; it does not test supervisor/scheduler restart orchestration, leases across an actual lifecycle crash, or external side-effect recovery.
- This is one controlled run on the current Windows/SQLite/Python environment. It does not establish behavior across Windows versions, storage devices, antivirus interference, or other hosts.
- P8 is deterministic and does not measure model cost (`null`) or long-duration stability.

## Cross-module impact

None. The test uses the existing SQLiteStore contract and introduces no API, schema, permission, or module-boundary changes.

## Decisions requiring approval

None.

## Recommended next step

Accept this evidence only for committed SQLite state/event/checkpoint recovery after controlled Windows subprocess termination and second-process reopen. If broader autonomy recovery is required, assign it separately with explicit component boundaries, side-effect rules, and a failure-injection plan.
