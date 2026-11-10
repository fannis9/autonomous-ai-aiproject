# Handoff: Autonomy process lease integration review

- Date: 2026-10-29
- Owner/module: 08 — Safety, testing and integration
- Status: delivered

## Goal and scope

Independently review the top-level `PersistentAutonomyService` lease takeover acceptance, inspect its M13 and handoff claim boundaries, and rerun the full regression and P8 evaluation. No test, implementation, or other documentation was modified. No real desktop action, external model, or background service was started.

## Modified files

Only `docs/handoffs/autonomy-process-lease-integration-review.md` was created for this task. All pre-existing work was preserved.

## Interface changes

None. The test exercises existing `SQLiteStore` and `PersistentAutonomyService` APIs.

## Verification performed

Using the requested Python 3.12.14 interpreter:

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest discover -s tests -v` — **passed**, exit code 0; **131 tests ran, 131 passed, 0 failures, 0 errors**.
2. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m autonomous_ai evaluate --report <unique JSON path in system temp>` — **passed**, exit code 0; **8/8** tasks. Task success 1.0; P95 0.0622517 seconds; recovery accuracy 1.0; memory recall 1.0; precision 0.5; source accuracy 1.0; duplicate actions 0; all seven gates true. `model_cost_usd` is null (unmeasured). Report: `C:\Users\Cypress\AppData\Local\Temp\aiproject-autonomy-lease-p8-dd4cdb037cc0405583bc991876595fb0.json`.
3. `git diff --check` — exit code 0; no whitespace errors. Git emitted line-ending conversion notices for pre-existing modified tracked files.
4. Compared the final status with the initial status; this handoff is the only task-created path. Existing work remains unchanged.

## Review findings and gate conclusion

**Gate: approved for controlled top-level lease expiry, takeover, and release with no-I/O workers.**

The test creates a temporary database through `SQLiteStore`; two separate `sys.executable` processes instantiate the public `PersistentAutonomyService`. Before termination, the parent observes durable owner/run IDs, `running` state, and the stored expiry. The first process is then force-terminated with `Popen.terminate()` and awaited with a timeout; the test requires a nonzero exit. It waits until the captured persisted UTC expiry passes, using a monotonic five-second upper bound. It does not write or adjust lease timestamps. Only after expiry does it start the second process. The second service takes over with a distinct owner/run ID, its workers signal readiness, a timer sets an explicit stop event, and service shutdown must release the lease and persist `stopped`. Event assertions require two acquisitions and one release attributed to the second run; a final parent-side database reopen confirms the lease owner is null and lifecycle events are present.

Readiness uses bounded polling with 20 ms sleeps and a 10-second deadline; durable running state has its own bounded wait. Process exits and cleanup have 10-second bounds. The second child's stdout/stderr are drained with `communicate`; the first child's stderr is closed, and `finally` kills and waits for any surviving child. The 10 ms lifecycle poll/100 ms heartbeat and 800 ms lease are deliberate short test settings, not synchronization via an arbitrary fixed sleep. The test passed in the full suite.

M13 and `docs/handoffs/autonomy-process-lease-recovery.md` bound the evidence to top-level lease expiry/takeover/release with fake no-I/O workers and explicitly exclude real child services, desktop/model effects, logon startup and long-duration behavior. One wording caution: the M13 subsection heading says “main-process lease takeover,” while the fixture is a small independent Python host process running `PersistentAutonomyService`, not the complete `autonomy-run` application with its real supervisor/scheduler/guardian workers. The subsection body and companion handoff state the narrower scope, so the evidence is acceptable when cited with that qualification; the heading alone should not be used to claim full application-process recovery.

The test waits past the exact pre-termination stored expiry and does not modify it. It does not explicitly reread and assert that the persisted expiry value is byte-for-byte unchanged immediately before launching process two; the parent has no database write between capturing the expiry and starting process two. This is a minor assertion-strength limitation, not evidence of timestamp manipulation.

## Known issues and uncovered risks

- Fake workers only: this does not exercise actual supervisor, scheduler, model-health child leases or worker initialization/failure behavior.
- No desktop/model side effect or incomplete tool action is recovered; it does not establish idempotency for external effects.
- It does not cover power loss, database corruption, logon/service installation, alternate platforms, or long-duration stability.
- P8 is deterministic; model cost is unmeasured (`null`).
- Git line-ending notices are warnings on pre-existing files; `git diff --check` succeeded without whitespace errors.

## Cross-module impact

None. No persistence contract, interface, permission boundary, or implementation changed.

## Decisions requiring approval

None. Keep the M13 “main-process” heading qualified by the narrower descriptive paragraph when presenting this result.

## Recommended next step

Accept this gate as evidence for controlled top-level lifecycle lease takeover after expiry with fake workers only. If the project needs full `autonomy-run` process recovery evidence, assign a separate test with real service wiring and explicit no-side-effect fixtures, and continue to report desktop/model side-effect recovery separately.
