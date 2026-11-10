# Handoff: Independent PersistentAutonomyService process top-level lease recovery with no-I/O fake workers

- Date: 2026-10-29
- Owner/module: 02 — Runtime and persistence
- Status: delivered; required focused tests passed

## Goal and scope

Verify with real OS processes that when an independent process running `PersistentAutonomyService` with no-I/O fake workers is forcibly terminated while holding its top-level lease, a second process can take over only after the actual short lease expiry, run fake workers, stop through an explicit stop event, and release the lease durably. This is not evidence of complete `autonomy-run` recovery or recovery of real child services. The test uses a temporary database and the public `SQLiteStore` / `PersistentAutonomyService` APIs. It does not start real desktop, model, supervisor, scheduler, or health services.

## Modified files

- `tests/test_autonomy_process_recovery.py` (new): first process ready/running confirmation, forced termination, actual expiry wait under monotonic timeout, second-process takeover and stop, final persisted state/event assertions, and `finally` cleanup.
- `docs/project/M13_LIFECYCLE_ACCEPTANCE.md` (append only): records this evidence with explicit limits.
- `docs/handoffs/autonomy-process-lease-recovery.md` (new): this handoff.

Existing unrelated work was preserved. No runtime implementation or public interface was changed.

## Interface changes

None. Existing lifecycle/store APIs only.

## Verification performed

Interpreter: `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe` (Python 3.12.14).

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_process_recovery -v` — **1 test passed**, 0 failures/errors, 1.318s.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy tests.test_autonomy_process_recovery -v` — **7 tests passed**, 0 failures/errors, 1.851s.
- First process was forcibly stopped with `Popen.terminate()` on Windows and its observed exit code was **1**. It was confirmed to have a persisted top-level owner/run ID and `running` status before termination.
- Lease settings: TTL **0.8 seconds**, heartbeat **0.1 seconds**, lifecycle poll **0.01 seconds**. The parent waited for stored UTC expiry to pass without altering it, with a **5-second monotonic upper bound**. Startup readiness also has a 10-second bound; process exits and cleanup use 10-second bounds.
- `git diff --check` — passed, exit code 0. Git emitted only line-ending conversion warnings for pre-existing tracked files.

## Evidence scope and known limitations

The first process remained alive with service/store open until forced termination. Only after the unchanged persisted lease expiry passed did the parent launch process two. The second run had a different run/owner ID, acquired the top-level lease, was stopped by a timer-backed explicit `threading.Event`, persisted stopped status, released owner to `None`, and emitted the corresponding acquisition/release events. The test checks exactly two lifecycle acquisitions and one release, with the release attributed to the second run; it does not rely on changing database timestamps.

This proves only the controlled top-level lease takeover path on this Windows host using no-I/O fake workers. It does not prove real supervisor/scheduler/model-health child-lease behavior, recovery of desktop/model side effects or incomplete tool actions, power-loss or database-corruption behavior, Windows logon/service startup, or long-duration stability.

## Cross-module impact

No implementation change. Evidence is limited to the lifecycle/store boundary; it does not claim integrated child-service recovery.

## Decisions requiring approval

None. No contract or schema change was needed.

## Recommended next step

Have module 08 review the process harness and its claim boundaries. Keep child-lease recovery, side-effect recovery, logon startup, and long-duration acceptance as separately scoped tasks.
