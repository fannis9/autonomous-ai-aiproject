# Handoff: M13d Windows logon B1 pre-run safety review

- Date: 2026-10-29
- Owner/module: 08 — Safety, testing and integration
- Status: **reject rerun pending bounded controller calls**

## Goal and scope

Read-only review of the final B1 scripts/controller/tests and the prior successful-but-invalid-XML evidence UUID `b1b30000-0000-4000-8000-000000000008`. Ran only the requested non-system checks. No orchestrator was run; no Scheduled Task was registered, started, modified, or removed. No implementation, test, status, or existing handoff was changed.

## Files reviewed and interface changes

Reviewed `scripts/m13d_windows_logon_acceptance.ps1`, `scripts/m13d_windows_logon_controller.py`, `tests/test_m13d_windows_logon_acceptance.py`, `autonomous_ai/synthetic_acceptance.py`, the B1 plan, B1a review, implementation handoff, and evidence under `work/m13d-logon-acceptance/b1b30000-0000-4000-8000-000000000008/`.

The controller takes only `status|stop|snapshot` and a canonical lowercase UUID, resolves the database through `acceptance_root(UUID)`, opens that fixed UUID-scoped SQLite database, and invokes `autonomy_status` or `request_autonomy_control`. It does not read `AUTONOMOUS_AI_DB` or accept a database path. This is consistent with the reviewed B1b boundary; no interface changes were made by this review.

## Findings

The final PowerShell script fixes the Python executable, project root, task identity and name, action/arguments, UUID-scoped evidence and synthetic roots, and allows only a lowercase canonical UUID parameter. It translates the expected Cypress account to SID, checks the interactive identity, and accepts only the expected account/SID during task readback. It registers an interactive, limited-privilege, user-scoped `AtLogOn` task with `IgnoreNew`, battery protections, no wake/network requirement, and an execution limit. It disables the task immediately after registration, proves ownership and reads back normalized task settings before enabling it for the manual start. No logout/login is invoked by the script.

Readiness checks process identity, executable, command line, working directory, host metadata, health and lifecycle state, one dispatch/interpretation/runner, and zero forbidden counters. The script makes a second manual start and checks the same process/run remains active. It requests durable stop through the UUID-only controller, verifies stopped states, worker return and released leases, waits for normal process exit, independently snapshots final state, unregisters only an owned task, attempts a post-removal start, and compares task inventory, event count, counters, and marker hashes. Failure cleanup attempts durable stop, disables/unregisters only a task created by this run after ownership checks, and uses process termination only as a recorded final fallback.

### Blocking issue: readiness and stop are not fully bounded

`Wait-Ready` and the stop loops use outer `DateTime.UtcNow` deadlines, but each iteration synchronously invokes the controller with `& $Python -m scripts.m13d_windows_logon_controller ...`. That child process has no explicit execution timeout, process polling, kill/reap bound, or output-size bound. If one snapshot/status/stop call blocks, the enclosing 40/30/20-second deadline is never checked and the `finally` cleanup is not reached. Therefore the script does not provide a hard bound on readiness/stop or guarantee cleanup on a stuck controller call. The deadline clock is also wall-clock UTC, so a system-clock adjustment can extend or shorten the nominal wait.

Because the B1 run changes Scheduled Task state and starts a long-lived process, this prevents approval to rerun. Before a new UUID run, 02 should bound each controller subprocess call, capture bounded output, terminate and reap a timed-out helper, and ensure timeout control still allows the script's failure-cleanup path to run. Use a monotonic elapsed-time source for deadlines. 08 should review that change before the controller runs B1 again.

### XML fix and evidence UUID 008

The current script serializes the exported XML's `.OuterXml` string using `[Text.Encoding]::Unicode`, matching its XML declaration `encoding="UTF-16"`. The `XmlDocument` is created from `Export-ScheduledTask`; this write only saves an evidence copy to `exported-task.xml`. It is not passed back to Task Scheduler and does not modify the registered task definition.

For UUID `...0008`, `exported-task.xml` begins with UTF-8 bytes (`3c3f786d`) while its declaration says UTF-16. An independent byte-level XML parse failed with `encoding specified in XML declaration is incorrect`. The run's other records report successful lifecycle, normal durable stop, released leases, task removal, expected negative post-removal start, zero forbidden counters, and unchanged task inventory. Accordingly, UUID 008 may be retained as **lifecycle auxiliary evidence only**; it is not a complete final evidence package and its XML must not be repaired in place. A fresh UUID is needed after the timeout issue is fixed and reviewed.

## Verification performed

Using bundled Python 3.12.14 on Windows, without invoking the orchestrator:

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_m13d_windows_logon_acceptance -v` — **passed**, 3 tests; 0.005 seconds unittest time / 0.183 seconds wall time.
2. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_cli_literal_recovery.AutonomyCliLiteralRecoveryTests.test_deployment_phase_waits_for_durable_stop_and_rejects_uuid_reuse -v` — **passed**, 1 test; 0.947 seconds unittest time / 1.124 seconds wall time.
3. PowerShell parser: `[System.Management.Automation.Language.Parser]::ParseFile(...)` on `scripts/m13d_windows_logon_acceptance.ps1` — **passed**, zero parse errors.
4. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m scripts.m13d_windows_logon_controller --help` — **passed**; only `status|stop|snapshot` actions and required UUID argument are exposed.
5. `git diff --check` — exit code 0; Git emitted line-ending conversion notices for pre-existing modified tracked files. The new handoff was separately checked for trailing whitespace and final newline.

## Decision and next step

**Reject rerun for now.** The XML serialization fix is correct as an evidence-only write and does not change the task definition. The existing UUID 008 lifecycle record is auxiliary only because its exported XML is invalid. Do not reuse 008 or run the orchestrator until the controller subprocess calls have hard timeouts and bounded cleanup and 08 has reviewed that adjustment. After approval, the project controller should run the orchestrator once with a fresh UUID; 08 should then independently review the new evidence package, including parsing its exported XML and confirming task/process absence.

No full suite, P8, Scheduled Task operation, B2/logon test, or production/deployment claim was part of this review. M13d remains open.

## Final timeout-fix review — 2026-10-30

The earlier rejection above is superseded by this final review. The production runner now invokes only the fixed controller module with validated `status|stop|snapshot` action and UUID arguments. Each call has a fixed action timeout (status/snapshot 3 seconds, stop 5 seconds), redirected stdin, per-stream 256 KiB output rejection, and 8 KiB stdout/stderr tails in `controller-call-records.jsonl`. It polls the child, kills only that child on timeout or output overflow, waits up to 2 seconds to reap it, and rejects nonzero exit, invalid/non-object JSON, or excess output. The call record captures timeout, elapsed time, process ID, exit status, termination reason, reap result, bounded tails, and error.

Readiness, durable stop, and cleanup wait loops use `Diagnostics.Stopwatch` elapsed time. Readiness caps at 40 seconds and durable stop at 30 seconds; each controller call is shortened to the remaining loop budget with a 100 ms reserve. If cleanup's bounded stop call fails, its exception is caught and later task cleanup and the existing narrowly-owned process fallback still execute. This closes the synchronous unbounded controller-call issue that blocked the previous review.

The test-only hang fixture extracts the production runner functions and uses a harmless helper module; it does not dot-source the orchestrator body or call ScheduledTasks APIs. It verifies a 700 ms hanging call is killed/reaped, a subsequent status call succeeds, and malformed JSON and oversized output are rejected. No scheduled task or orchestrator was run during this review.

### Verification

1. `python -m unittest tests.test_m13d_windows_logon_acceptance -v` using the bundled Python — **passed**, 4 tests.
2. Focused deployment lifecycle test `tests.test_autonomy_cli_literal_recovery.AutonomyCliLiteralRecoveryTests.test_deployment_phase_waits_for_durable_stop_and_rejects_uuid_reuse` — **passed**, 1 test.
3. The dedicated hang fixture test — **passed**, 1 test; timeout kill/reap and continuation confirmed.
4. PowerShell parser on `scripts/m13d_windows_logon_acceptance.ps1` and `tests/fixtures/m13d_controller_runner_timeout_test.ps1` — **passed**, zero parse errors each.
5. Controller `--help` — **passed**; only the fixed three actions and required UUID are exposed.
6. `git diff --check` — **exit code 0**. Git emitted line-ending conversion notices for pre-existing tracked modifications; no whitespace errors were reported.

### Final decision

**Approve one fresh B1 rerun with a new UUID.** The prior UUID `b1b30000-0000-4000-8000-000000000008` remains lifecycle auxiliary evidence only because its exported XML bytes do not match the declared UTF-16 encoding. Do not reuse or repair that evidence in place. This approval covers only one manual-trigger B1 acceptance run using the reviewed fixed script; it does not approve B2/logon testing or establish production readiness. After the rerun, independently review the fresh evidence, including exported XML parsing and confirmation of task/process absence. M13d remains open.
