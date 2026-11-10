# Handoff: M13d child-service recovery acceptance

- Date: 2026-10-29
- Owner/module: 02 — Runtime and persistence, collaborating with 04/05/06/08
- Status: partial; focused recovery acceptance passed, related regression combination had one failure

## Goal and scope

Implement and run the approved cross-process recovery acceptance with the real `PersistentAutonomyService`, `PersistentSupervisor`, `PersistentGoalScheduler`, and `LocalModelGuardian` classes. Injected collaborators are synthetic/no-I/O: fixed observation source, deterministic fake interpreter, zero-tool fake goal runner, healthy fake probe, and launcher configured disabled. No real desktop, model, network, script, tool, launcher, or external service was used.

## Modified files

- `tests/test_autonomy_child_service_recovery.py` (new): isolated cross-process recovery scenario and durable assertions. Each subservice's SQLiteStore, manager/service instance, and store-dependent fake collaborator are created, used, and closed inside that service's worker thread. The top-level orchestration store remains on the child process main thread.
- `docs/handoffs/m13d-child-service-recovery-implementation.md` (new): this handoff.

No production implementation, public interface, existing test, M13 record, roadmap, or status document was modified. Pre-existing working-tree changes were preserved.

## Interface changes

None.

## Verification performed

Interpreter: `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe` (Python 3.12.14).

- Initial focused attempt exposed `sqlite3.ProgrammingError` in all three service workers. The controller diagnosed the fixture's SQLiteStore connections as created on the main thread and used by worker threads. The approved minimal fix moved each service's store and dependent objects into that service's own worker thread; production code was not changed.
- Final `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_child_service_recovery -v` — **1 test passed**, 0 failures/errors, exit code 0 (1.773s).
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy tests.test_supervisor tests.test_scheduler tests.test_model_health -v` — **33 tests ran; 32 passed, 1 failed**, exit code 1 (3.144s). Failure: `tests.test_supervisor.SupervisorTests.test_paused_monitor_renews_lease_until_external_stop` expected at least 2 `supervisor.heartbeat` events but observed 1. The test and production code were not changed. This combination was run after the worker-thread correction and before the final extra assertions in the new test; the final focused test was rerun after those assertion-only additions.
- `git diff --check` — passed, exit code 0 after the final handoff edit; Git printed only existing line-ending conversion warnings for pre-existing tracked files. Full suite and P8 were not run.

## Focused recovery evidence

The first child runs the four real service classes with top-level lease **0.8 seconds**, heartbeat **0.1 seconds**, poll **0.01 seconds**, supervisor lease **3.5 seconds**, and scheduler lease **4.0 seconds**. Its ready marker is written only after all three worker threads have constructed their real service instances; the parent separately polls durable state until top-level owner/run, child leases and parent IDs, supervisor pending checkpoint, scheduler running/idle state and sentinel checkpoint, and healthy model-health state are present. The parent captures parent and child expiry values before `Popen.terminate()`. After first-process termination it waits for actual top-level expiry without timestamp edits, bounded by a **10-second monotonic deadline**, and confirms the supervisor and scheduler child leases remain unexpired before launching process two.

The second child receives distinct parent/child IDs and re-enters all real service classes. Supervisor recovery abandons the old pending observation, samples the second synthetic observation, records a distinct pending event, processes it, clears pending state, and persists no raw synthetic observation text. Scheduler retains the first no-tool sentinel dispatch checkpoint, enters the second lifecycle run, and emits no second dispatch or tool call. The health fake probe emits evidence from both processes; final state is healthy with a recent check, restart disabled, restart count zero, and no launcher invocation event. All second-run workers return after the explicit test stop event. Parent, supervisor, and scheduler lease owners clear; release events belong to the second run. A final independent SQLite reopen confirms unique ordered event sequence and final durable state.

## Known issues and evidence limits

The focused real-child-service recovery acceptance passes after fixing SQLite thread affinity in the test fixture. The directly related regression combination has one timing-sensitive heartbeat-count failure as described above; it is left unchanged for controller/08 review. The recovery test does not exercise live UIA, model inference, external effects, real tool-action recovery, uncommitted transaction/power-loss/corruption behavior, Windows login startup, or long-duration stability. No model-health lease is claimed because that service has no lease.

## Cross-module impact

No implementation change. The focused test exercises service composition and parent-aware lease takeover across runtime/persistence (02), supervisor (05), scheduler (06), and model health (04) using only injected deterministic collaborators. The combination failure is in the existing supervisor test module and did not involve the new focused test.

## Decisions requiring approval

No contract or implementation change is proposed. The single failed existing regression should be reviewed by module 08/controller before treating the related regression gate as clean.

## Recommended next step

Have module 08 review the heartbeat-count failure and the child-process test's evidence claims. If the regression failure is understood and addressed in a separately approved task, rerun only the explicitly assigned focused checks; keep full-suite and P8 independent as planned.
