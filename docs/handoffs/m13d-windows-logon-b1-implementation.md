# M13d Windows logon B1 implementation and execution handoff

## Scope and ownership

This handoff records the fixed B1 controller/orchestrator implementation, the unsuccessful sandbox preflight attempts, and the later successful B1 execution performed by the project controller in the Cypress interactive session. I resumed module ownership for code/evidence review only. I did not run the orchestrator or create, start, modify, or remove any Scheduled Task. No B2 action occurred.

## Implementation files

- `scripts/m13d_windows_logon_controller.py` accepts only `status|stop|snapshot` and a lowercase canonical UUID. It derives the database using `acceptance_root(UUID)` and uses the existing autonomy APIs; it has no database path or `AUTONOMOUS_AI_DB` route.
- `scripts/m13d_windows_logon_acceptance.ps1` fixes the Python executable, project root, task prefix/action, Cypress identity, task settings and evidence root. Its only caller parameter is `AcceptanceId`. It registers a user-scoped `AtLogOn` task disabled, checks read-back, then enables it for manual starts. It verifies `IgnoreNew`, uses the UUID controller for durable stop, removes the owned task, and checks the post-removal negative start.
- `autonomous_ai/synthetic_acceptance.py` writes fixed deployment host metadata (UUID, phase, PID, executable, cwd, argv).
- `tests/test_m13d_windows_logon_acceptance.py` contains safe UUID and static contract checks only; it does not register tasks. `tests/test_autonomy_cli_literal_recovery.py` validates deployment metadata.
- `docs/project/INTERFACES.md` describes the UUID-only helper boundary. No production CLI or database interface was added.

## B1 run reported by the project controller

The project controller supplied the successful run details and completed it from the Cypress interactive terminal. I inspected the saved evidence but did not query or change Task Scheduler during this review.

- Acceptance ID: `b1b30000-0000-4000-8000-000000000008`
- Task: `M13d-Synthetic-B1-b1b30000-0000-4000-8000-000000000008`
- Result/run: `passed`, phase `complete`; PID `29104`; parent run `27c1442c-b0b8-4c88-aa92-47a950a1d233`.
- Evidence: `work/m13d-logon-acceptance/b1b30000-0000-4000-8000-000000000008/` and `%TEMP%/autonomous-ai-synthetic-acceptance/b1b30000-0000-4000-8000-000000000008/`.

### Evidence review

The manifest and recorded process command line match the fixed Python executable, `-m autonomous_ai autonomy-run`, UUID selectors and project working directory. Host metadata matches the same UUID/phase, PID, executable, cwd and argv. Process inventory records the Cypress owner. All `process-and-host-checks.json` fields are true. The read-back JSON reports true for action, Cypress principal, trigger type/scope, settings and description; exported task definition shows `InteractiveToken`, Cypress SID, user-scoped `LogonTrigger`, the exact action/arguments/working directory, `IgnoreNew`, two-hour execution limit, battery protections, and no wake/network requirement. The task was disabled during read-back, then enabled for the manual launch.

The readiness snapshot shows the lifecycle running with the fixed sentinel completed, zero tool calls, one dispatch, and healthy local health state. The second manual start retained PID `29104` and the same parent run ID, with one process and one dispatch. Counters show one interpretation and runner call; launcher, cloud, model, network, tool and desktop counters are zero.

The controller's durable stop was followed by normal process exit, `LastTaskResult=0`, `forced_termination=false`, and released parent/supervisor/scheduler leases. The independent SQLite reopen found 69 ordered events, one scheduler dispatch event, stopped parent and child services, returned workers, no owners on applicable leases, and no raw synthetic observation text. After unregister, the exact-name start failed with the expected not-found result; process inventory was empty, event count remained 69, and marker hashes/counters were unchanged. Post-removal inventory omitted the task; inventory comparison reports `changed=false`. The project controller separately reports a read-only confirmation of exact task absence and zero UUID Python processes.

### Evidence defect requiring another B1 run

The saved `exported-task.xml` is **not independently parseable**: its XML declaration says `encoding="UTF-16"`, but the file bytes were written as UTF-8. The independent parser rejected it. Although `readback.json` and the run's checks report a successful read-back, the exported definition is a required evidence artifact and cannot be treated as valid XML. I corrected the authorized script to write this XML using UTF-16, matching its declaration, and added a static test for that serialization choice. The existing run's XML file has not been rewritten. **A fresh B1 run with a new UUID is required to produce a valid exported XML artifact before 08 can accept the full evidence package.** No system rerun was performed here.

The actual task run reached `passed` and was removed; the XML issue is an evidence completeness defect, not evidence that the task lifecycle failed. The B1 evidence still only concerns manual start of a task configured with `AtLogOn`; it does not demonstrate logon triggering.

## Earlier attempts and sandbox record

- `b1b20000-0000-4000-8000-000000000001`: initial draft stopped at task inventory with access denied; no registration/start was reached.
- `b1b20000-0000-4000-8000-000000000002`: stopped at identity preflight because the agent ran as `DESKTOP-KPNC6JO\CodexSandboxOffline`, not Cypress. Exact task/process inspection was also denied to that identity. No task or UUID host was launched.
- B1 run attempts `b1b30000-0000-4000-8000-000000000001` through `...0007` all record `result=blocked`; each cleanup record says task removed and no forced termination. Their summarized causes, in order, were missing normalized `WakeToRun`, read-back mismatch, missing normalized `RunLevel`, controller call before database initialization, missing snapshot goals, readiness timeout, and PowerShell `$Host` variable collision. None is marked passed. The first two sandbox evidence directories are retained separately and are not presented as B1 run successes.

## Verification after the XML fix

No Scheduled Task operation or orchestrator run was part of these checks.

1. Bundled Python `-m unittest tests.test_m13d_windows_logon_acceptance` — **3 passed**.
2. Bundled Python `-m unittest tests.test_autonomy_cli_literal_recovery.AutonomyCliLiteralRecoveryTests.test_deployment_phase_waits_for_durable_stop_and_rejects_uuid_reuse` — **1 passed**.
3. PowerShell 7.6.5 parser check of `scripts/m13d_windows_logon_acceptance.ps1` — **passed**.
4. Bundled Python `-m scripts.m13d_windows_logon_controller --help` — **passed**, fixed choices displayed.
5. `git diff --check` over the authorized files — **passed**.

## Cross-module impact and next step

The controller reuses the existing synthetic root and autonomy status/control APIs. The host metadata is non-secret and fixed. Preserve the sandbox/failed-attempt history and the successful Cypress run as distinct records. With the XML serializer fix in place, the next step is a fresh, authorized B1 run using a new UUID; then 08 should independently parse the new XML, review the full new evidence package and confirm exact task/process absence. Do not run B2 without its separate approval.

## Prerun review follow-up: bounded controller subprocesses

08's `m13d-windows-logon-b1-prerun-review.md` rejected another run because synchronous controller calls could block past the outer readiness/stop deadlines. The orchestrator now launches the fixed Python executable with `Start-Process`, a fixed module/action/UUID argument array, a fixed empty stdin file, and UUID-evidence stdout/stderr temp files. Status/snapshot calls are capped at **3 seconds** and stop at **5 seconds**; loop calls use a per-call timeout smaller than the monotonic remaining overall budget (40 seconds for readiness, 30 seconds for stop, with 100ms reserved). On timeout or output overflow, only the controller `Process` object is killed and `WaitForExit(2000)` bounds reaping. Each invocation appends action, timeout, elapsed time, PID, exit code, termination/reap result, and at most 8KiB tails for stdout/stderr to `controller-call-records.jsonl`; live output files are capped at 256KiB and removed after capture. Nonzero exit, oversized output, invalid JSON, and non-object JSON all fail closed. The finally-path stop uses the same 5-second action cap plus bounded reap and catches failure so task and UUID-host cleanup proceeds.

A test-only PowerShell fixture extracts the production runner functions and substitutes a fixed test module, without dot-sourcing or entering the orchestrator body. The fixture verifies timeout kill/reap, successful continued invocation, malformed-JSON rejection, and oversized-output rejection. It uses a temporary generated evidence UUID directory and removes only that test-owned directory. Default tests do not call ScheduledTasks. XML is still saved as UTF-16 to match its declaration; UUID 008 was not modified.

Verification for this timeout change, without running the orchestrator or touching Scheduled Tasks:

1. Bundled Python `-m unittest tests.test_m13d_windows_logon_acceptance -v` — **4 passed**, including the real child-process hang/kill/reap fixture.
2. Bundled Python `-m unittest tests.test_autonomy_cli_literal_recovery.AutonomyCliLiteralRecoveryTests.test_deployment_phase_waits_for_durable_stop_and_rejects_uuid_reuse` — the first standalone invocation faulted at startup with the previously observed transient `model_guardian_faulted: PermissionError`; the immediate second standalone invocation **passed 1 test**. Its failure report remains in the generated temp UUID folder.
3. PowerShell parser check of production and test fixture scripts — **passed**.
4. Bundled Python `-m scripts.m13d_windows_logon_controller --help` — **passed**.
5. `git diff --check` over authorized files — **passed**.

The successful Cypress B1 lifecycle report remains auxiliary evidence because its XML artifact is invalid. The next step is 08's read-only review of these timeout changes; only after that review should the project controller run B1 with a fresh UUID. Do not run the orchestrator here or perform B2.
