# Handoff: literal `autonomy-run` CLI recovery acceptance

- Date: 2026-10-29
- Owner/module: 02 runtime/persistence
- Status: implemented and focused acceptance passed; M13d remains open

## Goal and scope

Added an explicit, fixed synthetic acceptance mode to the literal `python -m autonomous_ai autonomy-run` command, then exercised a two-process crash/recovery scenario. No Windows logon startup, scheduled task, service installation, or other Track B work was performed.

## Files changed

- `autonomous_ai/__main__.py`
- `autonomous_ai/synthetic_acceptance.py` (new)
- `tests/test_autonomy_cli_literal_recovery.py` (new)
- `docs/project/INTERFACES.md`
- `docs/handoffs/m13d-literal-cli-recovery-implementation.md` (new)

Existing programmatic injection and process recovery tests were not modified.

## CLI contract and safety boundary

`autonomy-run` accepts the paired selectors `--synthetic-acceptance-id <UUID>` and `--synthetic-acceptance-phase first|second`. The ID must be strict lowercase, hyphenated UUID text. The fixed database and marker locations are derived beneath the current process's effective `tempfile.gettempdir()/autonomous-ai-synthetic-acceptance/<UUID>/` base; the CLI accepts no database path, module, class, factory, or import-path input. A resolved-path check keeps the UUID directory beneath the fixed temporary acceptance directory. Python/OS `TEMP`, `TMP`, or `TMPDIR` semantics may affect the effective temp base; the controller accepts this as a test-infrastructure boundary, not a production data-path guarantee. `AUTONOMOUS_AI_*` values do not select or redirect the synthetic database or collaborators.

The selector branch runs before `Settings.from_env()` and before production `autonomy-run` collaborators are constructed. It uses an in-package source/interpreter, a healthy in-memory probe, a disabled launcher, and a hard-coded `Settings` instance. Cloud, model transport, HTTP probe, reflection, UIA, desktop tools, and production goal runtime are not created or called. The scheduler can dispatch only a one-cycle, zero-tool sentinel; it fails closed when another pending, in-progress, or waiting goal exists. Phase `second` requires the first parent lease to have expired naturally while the first supervisor and scheduler leases and pending checkpoint remain live.

Both selectors omitted means the existing production command path, including its model-configuration requirement. A lone selector, non-canonical UUID, unsupported phase, or selector on another command is rejected. `AUTONOMOUS_AI_*` values cannot enable this mode or change its settings/database; the existing programmatic `AutonomyRunTestDependencies` interface remains available. OS temp-directory variables retain the accepted `tempfile.gettempdir()` boundary described above.

## Recovery scenario

The test invokes two separate processes using the literal command shape below, with a newly generated canonical UUID shared between them:

```text
C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m autonomous_ai autonomy-run --synthetic-acceptance-id <generated-UUID> --synthetic-acceptance-phase first
C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe -m autonomous_ai autonomy-run --synthetic-acceptance-id <same-generated-UUID> --synthetic-acceptance-phase second
```

The first process waits after its synthetic interpreter is entered and the supervisor pending checkpoint is durable. The test independently verifies parent/supervisor/scheduler ownership, one completed zero-tool sentinel dispatch, and healthy fake-probe state, then terminates the process and requires a nonzero exit. It does not change stored timestamps. It waits for the captured real parent expiry with a monotonic 75-second bound and asserts at least 55 seconds elapsed after termination; at second-host startup the default 120-second supervisor and 600-second scheduler leases are still live.

The second literal module process takes over with new parent and child run IDs, abandons the old pending observation, processes a new observation identity, and does not dispatch the completed sentinel again. The harness validates that no non-sentinel pending, in-progress, or waiting goal exists before the lifecycle starts, and the scheduled runner repeats that guard before constructing the scheduler. The external controller requests durable stop; the CLI returns cleanly, worker results are returned, applicable leases are released, child and parent states are stopped, and a separate SQLite reopen verifies ordered events and final state. Raw synthetic observation text is absent from durable state/events. Launcher, cloud, model, network, tool, and desktop counters remain zero. The child environment deliberately includes conflicting `AUTONOMOUS_AI_*` model, database, cloud, reflection, auto-goal, persistence, and autorestart settings to verify they do not affect the synthetic branch. OS temp-directory variables may determine `tempfile.gettempdir()` as documented above.

All phases have bounded waits. On failure, the temporary database, markers, process output summary, counters, and failure report are retained. On success, only the UUID-scoped acceptance directory is removed.

## Verification performed

Interpreter: bundled Python 3.12.14 on Windows.

- Initial implementation verification: the selector validation test passed **1/1** in **0.090 seconds** and the literal module passed **4/4** in **61.204 seconds**; these results preceded the lowercase UUID follow-up below.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_cli_literal_recovery tests.test_autonomy_cli_injection tests.test_autonomy_cli_process_recovery tests.test_autonomy tests.test_supervisor tests.test_scheduler tests.test_model_health -v` — **41/41 passed** in **125.788 seconds**.
- `git diff --check` — passed. Git emitted LF-to-CRLF working-copy notices for unrelated pre-existing files.

During implementation, early attempts exposed a settings-override guard ordering issue and a first-open SQLite schema race with the external readiness poller. The fixed harness now initializes the temporary database before publishing its ready marker, and the synthetic dispatch validates its private override correctly. The tests also check that phase `second` cannot start without first-phase durable state and that non-sentinel runnable goals are rejected. No unresolved test failures remain.

No full 143+ test suite or P8 evaluation was run; 08 will perform independent full regression. The existing service soak and its `work` data were not modified.

### Accepted temp-base and lowercase UUID follow-up

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_cli_literal_recovery.AutonomyCliLiteralRecoveryTests.test_selector_validation_and_environment_cannot_enable_or_redirect_mode -v` — **1/1 passed** in **0.094 seconds**. Includes CLI rejection of uppercase UUID text.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_cli_literal_recovery -v` — **4/4 passed** in **61.187 seconds**.
- `git diff --check` — passed after the authorized-path review. Git emitted LF-to-CRLF working-copy notices for unrelated pre-existing files.

## Cross-module impact

This adds a test-only CLI option and a fixed harness that assembles the existing autonomy lifecycle, supervisor, scheduler, model guardian, goal manager, and SQLite store. Production behavior without both selectors and the earlier programmatic dependency seam are retained. The isolated interface contract is recorded in `INTERFACES.md`.

## Known limits and non-claims

- This is Windows/Python/SQLite synthetic literal-entrypoint evidence only. It does not validate real desktop observation/action, model inference, HTTP/network/cloud, tools, approvals, scripts/launchers, or production side-effect recovery.
- It does not establish Windows logon startup, deployment behavior, long-duration stability, power-failure recovery, database-corruption recovery, arbitrary Windows compatibility, or production readiness.
- It does not close M13d. Track B remains a separate task.

## Decisions and next step

The controller accepted the effective `tempfile.gettempdir()` boundary and authorized the one-line lowercase UUID check in `__main__.py`. The focused test now exercises uppercase rejection at the CLI boundary. 08 should independently review the authorized path diff and run the full regression before syncing project status documents. Do not begin Track B as part of this task.
