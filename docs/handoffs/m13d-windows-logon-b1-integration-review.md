# Handoff: M13d Windows logon B1 integration review

- Date: 2026-10-30
- Owner/module: 08 — Safety, testing and integration
- Status: **accept fresh B1 manual-trigger evidence**

## Goal and scope

Independently review the complete saved B1 evidence package for acceptance UUID `b1b30000-0000-4000-8000-000000000009`, then run full unittest discovery, P8, and `git diff --check` only after the evidence gate passes. No orchestrator was run by this reviewer. No Scheduled Task was registered, started, modified, disabled, or removed by this reviewer. The live exact-task lookup was read-only. No implementation, test, or status document was changed.

## Evidence reviewed

Evidence directory: `work/m13d-logon-acceptance/b1b30000-0000-4000-8000-000000000009/`.

Synthetic database and markers: `%TEMP%/autonomous-ai-synthetic-acceptance/b1b30000-0000-4000-8000-000000000009/`.

The run record reports `passed` / `complete`, task `M13d-Synthetic-B1-b1b30000-0000-4000-8000-000000000009`, host PID `20748`, and parent run `08e0556c-752d-4527-b55d-d0d8475d3f19`. The manifest fixes the expected Python executable, literal module action and UUID selectors, and project working directory. Host environment records `DESKTOP-KPNC6JO\Cypress`, matching expected identity, Windows PowerShell 7.6.5, Python 3.12.14, and project root `E:\codexworkspace\aiproject`.

The XML evidence begins with the UTF-16 little-endian BOM (`FF FE`) and decodes as UTF-16. Loading the saved file with an XML parser succeeds. Its definition has the expected description and task URI, Cypress SID `S-1-5-21-2925321225-1783465994-2087326228-1001`, `InteractiveToken`, a user-scoped `LogonTrigger` for `DESKTOP-KPNC6JO\Cypress`, fixed executable, exact `-m autonomous_ai autonomy-run` deployment selectors, and project working directory. Settings include `IgnoreNew`, a two-hour execution limit, battery start/stop protections, and `Enabled=false` in the saved readback/export (the task was disabled while its definition was read back). No wake or network option is enabled. All six saved readback assertions (`Action`, `Principal`, `Trigger`, `TriggerType`, `Settings`, `Description`) are true.

The task inventories contain 189 entries before registration, 190 after registration, and 189 after removal. The added post-registration entry is exactly the UUID task and is `Disabled` during safe readback. The pre-run exact name was absent; post-removal inventory omits it. The saved unrelated-inventory comparison reports `changed=false`; independently comparing the pre and post-removal unrelated entries also found no difference. A read-only exact-name `Get-ScheduledTask` lookup after the run returned no task.

`process-inventory.json` records one host process owned by Cypress, PID `20748`, the fixed Python executable, exact module/UUID command line, and project working directory. `host-metadata.json` records the matching UUID, deployment phase, PID, executable, cwd, and argv. Every `process-and-host-checks.json` field is true. The second manual start retained that PID and the same parent run ID; its record shows one process and one scheduler dispatch. Readiness shows the one sentinel goal completed with zero tool calls, one interpretation, one runner, and zero launcher/cloud/model/network/tool/desktop counters. The synthetic deployment marker reports main exit code 0 and the same no-external-effect counter values.

The controller log contains seven calls; all terminated `completed`, exited 0, were reaped, and have no errors. There are no timeout, output-limit, or forced helper-cleanup records. The durable stop request used the UUID controller. The final controller snapshot shows parent, scheduler, and supervisor stopped; all three workers returned; parent, scheduler, and supervisor leases released; and exactly one scheduler dispatch. `task-info.json` records `LastTaskResult=0`. `cleanup.json` records `task_removed=true` and `forced_termination=false`.

### Independent SQLite and rollback checks

I reopened `autonomy.sqlite3` using SQLite URI `mode=ro`. It contains 75 events with contiguous sequence numbers 1–75 and exactly one `scheduler.goal_dispatched` event. The count and stopped-state/lease records agree with the saved final controller state. I scanned text-valued columns in all database tables; the fixed raw synthetic observation `SYNTHETIC PRIVATE OBSERVATION MUST NEVER PERSIST` is absent.

After unregister, the saved exact-name negative start failed with Windows' expected not-found message, its process inventory is empty, and its event count remains 75. That equals the final stopped controller's event count. The post-negative marker inventory is saved with four UUID marker files and hashes; the orchestrator's pass result means its in-run before/after marker-hash and counter equality assertions succeeded. Repeated unregister is explicitly attempted with errors suppressed for the already-absent task, and cleanup records successful task removal. A read-only `Get-Process -Id 20748` lookup confirmed the host PID is absent. A separate live `Get-CimInstance Win32_Process` query was denied by the current account, so the UUID-wide absence check relies on the saved post-negative process inventory (empty) and the no-process result recorded by the run controller, rather than a second live command-line scan.

The B1 evidence therefore proves that the task was configured with an `AtLogOn` trigger and that its action was exercised by a manual `Start-ScheduledTask`. It does **not** prove that Windows launched the action in response to an actual logon. B2 was not run and remains a separate approval gate.

## Verification performed

After the evidence gate passed:

1. Default `python -m unittest discover -v` from repository root discovered zero tests; no tests ran in that invocation. Correct project discovery was then run with the tests directory explicitly selected.
2. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest discover -s tests -v` — **passed**, 158 tests in 139.737 seconds.
3. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m autonomous_ai evaluate --report work/m13d-windows-logon-b1-p8-latest.json` — **passed**, P8 8/8; all seven gates true. Task success 1.0; P95 latency 0.0578249 seconds; recall 1.0; precision 0.5; source accuracy 1.0; recovery accuracy 1.0; duplicate actions 0. Model cost is null/unmeasured. Report: `work/m13d-windows-logon-b1-p8-latest.json`.
4. `git diff --check` — **exit code 0**. Git printed LF-to-CRLF conversion notices for pre-existing modified tracked files, without whitespace errors.

## Files and interface impact

Created only this authorized review handoff: `docs/handoffs/m13d-windows-logon-b1-integration-review.md`. P8 created the requested runtime report under `work/`. No implementation or interface changes were made. Pre-existing staged, unstaged, and untracked work was preserved. No status document was modified.

## Decision and next step

**Accept UUID `...0009` as a complete B1 manual-trigger evidence package.** The saved XML is parseable and its bytes match its UTF-16 declaration; lifecycle, process, controller, database, cleanup, negative-start, and task-inventory checks pass. Keep the claim bounded to manual execution of a task configured with `AtLogOn`. Do not characterize this as actual logon-trigger validation or general deployment readiness. B2 requires its separate explicit approval, and M13d remains open. The project controller can synchronize status separately.

