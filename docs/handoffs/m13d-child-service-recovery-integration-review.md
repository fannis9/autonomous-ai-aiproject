# Handoff: M13d child-service recovery integration review

- Date: 2026-10-29
- Owner/module: 08 — Safety, testing and integration
- Status: delivered; independent review and regression verification passed

## Goal and scope

Record the read-only independent review of `tests/test_autonomy_child_service_recovery.py`, its evidence boundary in the M13d recovery plan and implementation handoff, and the requested layered test results. No implementation, tests, or existing documentation were changed. The repository already had substantial staged/unstaged and untracked work; that original dirty state was preserved and not cleaned up or reorganized.

## Reviewed services and fake boundary

The scenario runs the real `PersistentAutonomyService`, `PersistentSupervisor`, `PersistentGoalScheduler`, and `LocalModelGuardian` classes in two independent Python subprocesses against an isolated temporary SQLite database.

All collaborators are synthetic/no-I/O: fixed synthetic `ObservationSnapshot` source, deterministic fake interpreter, zero-tool fake scheduler runner and safe sentinel goal, healthy fake probe, and a launcher that is configured disabled. Review of the fixture found no real desktop/UIA, model inference, network, tool execution, launcher/script, or cloud call. The first process is forcibly terminated while parent and child lease/checkpoint state is durable. The parent waits for the actual top-level lease expiry without changing persisted timestamps; supervisor and scheduler child leases are checked to remain unexpired before process two starts. Assertions cover parent-aware child-lease takeover, abandonment of the old pending observation and processing/checkpoint continuation, second-process explicit stop, and clean durable release. Health guardian status/probe state is verified; no guardian lease takeover is claimed.

Readiness and state waits are bounded, as are child process exits and cleanup. `finally` kills and reaps any surviving children, closes pipes, and allows temporary-directory cleanup only after child exit. The test uses short configured heartbeat/lease intervals deliberately and passed in the current environment.

## Verification performed

Interpreter: `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe` (Python 3.12.14, Windows 11).

Exact commands and actual results:

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_child_service_recovery -v` — **1/1 passed** (1.702 s).
2. Five separate invocations of `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_supervisor.SupervisorTests.test_paused_monitor_renews_lease_until_external_stop -v` — attempts 1–5 each **1/1 passed** (0.460, 0.463, 0.471, 0.472, 0.468 s respectively).
3. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy tests.test_supervisor tests.test_scheduler tests.test_model_health -v` — **33/33 passed** (3.111 s).
4. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest discover -s tests -v` — **132/132 passed**, 0 failures/errors; unittest reported 11.650 s and measured command elapsed time was 11.876 s.
5. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m autonomous_ai evaluate --report C:\Users\Cypress\AppData\Local\Temp\aiproject-m13d-child-p8-671112209ea745c089451191983c71b0.json` — **P8 8/8 passed**, exit code 0. All seven gates true; success rate 1.0; P95 0.0542207 seconds; recovery 1.0; memory recall 1.0; precision 0.5; source accuracy 1.0; duplicate actions 0. Model cost is null/unmeasured.

## Prior heartbeat failure and interpretation

The implementation handoff records one prior failure in the combined regression run: `test_paused_monitor_renews_lease_until_external_stop` expected at least two heartbeat events and observed one. In this independent review, the same test passed in all five separate reruns, passed again in the 33-test related combination, and passed in the 132-test full suite. The original single failure could not be reproduced; current evidence is consistent with timing-sensitive jitter and does **not** establish a stable regression. The test/code was not changed during this review.

## Gate conclusion and strict non-claims

The focused recovery and regression gates pass for the controlled lifecycle scenario with real service classes and fake collaborators. This does not establish:

- recovery of real desktop/UIA, model inference, network, tool, launcher, cloud, or any external side effect;
- recovery of incomplete or uncertain real actions;
- Windows logon startup or service installation;
- hour-scale or multi-day stability;
- power-loss behavior, uncommitted transaction recovery, or database corruption recovery;
- broad host, filesystem, or production-environment compatibility.

The result is limited to deterministic injected no-I/O collaborators on the tested Windows/Python/SQLite environment. The P8 evaluator is synthetic and does not measure model cost.

## Modified files

Only `docs/handoffs/m13d-child-service-recovery-integration-review.md` was created for this task. No pre-existing dirty worktree path was edited, staged, reset, removed, or reorganized.

## Interface changes

None.

## Cross-module impact

No code or contract changes. Reviewed evidence spans lifecycle/persistence, supervisor, scheduler, model-health service, and the safety boundary for external I/O.

## Decisions requiring approval

None. The prior single heartbeat failure remains documented in the implementation handoff; no assertion or production behavior was changed.

## Recommended next step

Use the 132-test and 8/8 P8 run as the current observed regression baseline. If stronger operational claims are needed, assign separate acceptance tasks for real service dependencies, external side-effect recovery, Windows startup, and sustained stability.
