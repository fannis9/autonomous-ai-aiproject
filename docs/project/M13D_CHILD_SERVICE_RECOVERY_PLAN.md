# M13d: Recovery of Real Lifecycle Child Services After Forced Parent Termination

**Status:** proposed acceptance plan; not executed or approved for implementation yet.  
**Owners:** 02 Runtime and persistence, 05 Computer control, 06 Goals and autonomous behavior, 04 Models and cognition, 08 Safety/testing/integration; 01 reviews boundary and contract implications.

## Goal and acceptance claim

Run the existing `PersistentAutonomyService` with the existing `PersistentSupervisor`, `PersistentGoalScheduler`, and `LocalModelGuardian` service classes in one independent Python process. Force-terminate that process after the parent and child lease/checkpoint evidence is durable. After actual lease expiry, start a second independent process using the same database and existing service classes. Verify parent-aware takeover, service re-entry, clean explicit stop, and release of all leases owned by the scenario.

If passed, the claim is limited to lifecycle recovery using deterministic, injected no-external-I/O collaborators on the tested Windows/Python/SQLite environment. It is not a test of live observation, inference, goal action, model restart, or external effects.

## Required components and forbidden effects

Use the real classes:

- `PersistentAutonomyService` from `autonomous_ai.autonomy`.
- `PersistentSupervisor` from `autonomous_ai.supervisor`.
- `PersistentGoalScheduler` from `autonomous_ai.scheduler`.
- `LocalModelGuardian` from `autonomous_ai.model_health`.

Inject deterministic collaborators only:

- A synthetic `ObservationSource` returning fixed, non-sensitive `ObservationSnapshot` data.
- A fake deterministic interpreter that does not invoke `Model.generate`, returns a benign no-goal analysis, and can pause after supervisor pending state is committed so the parent can be terminated at that checkpoint boundary.
- A fake, no-I/O scheduler goal runner. It must not call `AgentRuntime`, any tool, or create a desktop/model side effect. Use no runnable goal unless a scheduler checkpoint must be exercised; if one is needed, use an isolated read-only, zero-tool test fixture and explicitly document that its fake runner is not real task execution.
- A fake health probe returning a fixed healthy result and a fake launcher that records invocations in-process but is configured disabled. Assert the launcher is never called.

Prohibited: real desktop/UIA access, real or local/cloud model calls, network access, PowerShell or other script execution, launching/restarting a model server, tool execution, external services, credentials, or user data. Do not create a real action approval path.

## Process and lease protocol

1. Create a unique temporary directory and SQLite database per test. Initialize/close it before launching children. Use `sys.executable` and the repository root as child working directory.
2. First child constructs the real supervisor, scheduler, and health guardian with the injected collaborators, then constructs the real `PersistentAutonomyService` with worker callables that invoke those objects' existing `run(stop_event=...)` methods. Set short but valid test timing values. Pass the top-level service's `run_id` as each real supervisor/scheduler `parent_run_id`, using the same closure assembly pattern as the existing `autonomy-run` wiring. The health guardian has durable status, not a child lease.
3. Use a bounded ready protocol: child writes a small ready record only after all three worker services have started; parent independently polls SQLite until top-level lease/run, supervisor lease/run/checkpoint, scheduler lease/run/checkpoint, and model-health state satisfy the specified assertions. The ready record is a wakeup hint, not proof by itself. Include distinct owner/run IDs and the supervisor/scheduler `parent_run_id == autonomy run_id` in durable checks.
4. Once the supervisor has committed a `thinking`/pending observation checkpoint and the scheduler/health evidence is durable, parent sends no control request. Force-terminate the first child using `Popen.terminate()`, wait with a bounded timeout, and require a nonzero exit. Do not alter any stored timestamp or lease.
5. Read captured parent and child lease expiry values before termination. Wait until the actual top-level lease expiry has passed, using UTC wall time for expiry comparison and a monotonic deadline for the overall timeout. Do not shorten or rewrite persisted expiries. The child leases may remain unexpired; the new, live parent owner is what permits takeover of leases whose `parent_run_id` belongs to the now-inactive old parent.
6. Launch a second child against the same database, again assembling the same four real service classes with deterministic injected collaborators and the new top-level `run_id` parent linkage. Assert the new parent owner/run differ from the first. Assert the supervisor and scheduler acquire new child leases with new owners/runs and the new parent run ID even if their old child lease expiries have not elapsed.
7. Verify each service class ran in the second process: supervisor re-samples current synthetic observation and resolves/abandons the old pending event according to its existing recovery behavior; scheduler reaches its running/idle loop and preserves/updates its durable checkpoint as specified by the isolated fixture; health guardian executes at least one fake probe and persists a current healthy state. Do not infer service execution from parent worker-thread labels alone.
8. Request stop through the existing lifecycle control path or a bounded test stop event. Require all worker threads to return, the top-level lifecycle state to become stopped, top-level owner to clear, and supervisor/scheduler child owners to clear. Health guardian has no lease; verify its last state is healthy and no restart occurred. Final independent `SQLiteStore` reopen checks event sequence and these persisted states.

## Durable assertions

- **Top-level lifecycle:** two distinct `autonomy.lease_acquired` owner/run pairs; first parent process exited forcibly; second run has stopped state; exactly the second run owns `autonomy.lease_released`; final top-level lease owner is null.
- **Supervisor:** first lease/checkpoint record names first lifecycle run. Its durable checkpoint has a non-null `pending_event_id` at forced termination. Second supervisor lease names the second lifecycle run and a new child run/owner. Existing pending recovery is observable as `supervisor.pending_abandoned` or the exact current recovery event/state behavior proven by implementation; the second synthetic observation is sampled, stored as a new pending ID and processed without replaying the old ID. Raw observation text is never persisted. If deterministic interpreter is deliberately blocked before processing, release it only in the second child; no model call occurs.
- **Scheduler:** first lease/run identify first lifecycle parent. Assert the run reached its durable running/idle state before termination. If using a safe no-tool sentinel to exercise the current scheduler checkpoint writer, assert its `scheduler:checkpoint` is present with the expected test goal/result and zero tool calls; on recovery assert the same durable checkpoint remains readable and no second tool/action or real goal runner side effect occurs. If this cannot be achieved through current `GoalManager`/scheduler APIs without fabricating internal state or adding an interface, stop and report the missing seam instead of inventing one.
- **Health guardian:** `model-health:local` transitions to healthy with a recent `checked_at`, fixed probe status/error code, restart disabled, and zero restart count. The fake probe is observed in each process; the fake launcher count remains zero. The health worker has no lease, so do not claim a guardian lease takeover.
- **Side effects:** zero real model requests, network requests, desktop reads/writes, tool executions, process/script launches, cloud calls, and launcher invocations. Synthetic source, interpreter, fake runner, fake probe and local SQLite writes are the only effects.

## Timeouts and cleanup

Use separate explicit bounds for first-process ready, durable-state ready, lease-expiry wait, second-process ready/completion, and child shutdown (suggested 10–15 seconds for startup/completion and a deadline that exceeds the configured short lease for expiry). Poll with short intervals; never use an unbounded wait or arbitrary sleep as readiness proof. In `finally`, terminate then kill any surviving child, wait for exit, close pipes, stop/join any in-process helpers, close all SQLite handles, and clean the temporary directory only after child processes have exited. A cleanup failure fails the test and must not be hidden by a later successful assertion.

Retain actionable failure diagnostics: child exit code, bounded stdout/stderr, state keys (not sensitive payloads), relevant event type/IDs, and observed owner/run/parent IDs. Do not dump observations, prompts, model output, credentials, or arbitrary database payloads.

## Future test and verification gate

Only after controller approval, the expected test-only file is `tests/test_autonomy_child_service_recovery.py`. Do not modify implementation, `M13_LIFECYCLE_ACCEPTANCE.md`, or roadmap as part of the test task unless separately authorized.

Exact focused command using the bundled interpreter:

```powershell
& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_child_service_recovery -v
```

If the focused test passes, run the full suite and P8 deterministic gate:

```powershell
& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest discover -s tests -v
& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m autonomous_ai evaluate --report <unique JSON path in system temp>
git diff --check
```

Require the full suite to pass and P8 to remain 8/8 with all existing gates true. Record measured test count, P8 metrics, temporary report location, and exact runtime version in a separate handoff; do not silently change the current status baseline.

## Stop/block rules

Stop the acceptance run immediately if any real UIA, model, network, script/launcher, tool, or cloud call is attempted; if worker provenance shows a class other than the required real service plus permitted fake collaborator; if ready/lease/parent IDs/checkpoints do not match; if actual expiry is not reached before timeout; if second-process takeover fails; if a lease cannot be released; or if child cleanup fails. Preserve the temporary database and bounded logs for diagnosis when safe. Do not weaken assertions, mutate timestamps, skip the failed component, or continue to the full regression/P8 gate after the focused acceptance has failed. Report the failure as blocked pending a controller-approved fix or revised test seam.

## Explicit non-claims

This plan does not validate desktop or model side-effect recovery, real tool actions, Windows login startup, long-duration stability, external services, live cloud routing, or power-loss/database-corruption recovery. It also does not claim complete operational or unattended readiness.
