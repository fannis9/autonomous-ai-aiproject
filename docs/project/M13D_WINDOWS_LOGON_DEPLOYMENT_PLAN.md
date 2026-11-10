# M13d Track B: Windows Logon Deployment Acceptance Plan

**Status:** proposed; no task has been registered and no Windows state has been changed. Track B is split into B1 (manual-trigger deployment validation) and B2 (actual logon-trigger validation). B2 requires a separate, explicit user approval before any logout/relogin action.

## Purpose and evidence boundary

Track A was accepted by 08 as bounded synthetic literal-entrypoint recovery evidence. Its fixed selectors start `python -m autonomous_ai autonomy-run` with in-package no-I/O collaborators; its lowercase canonical UUID scopes data below the effective temporary directory. `AUTONOMOUS_AI_*` values cannot select or redirect the synthetic fixture, while `TEMP`, `TMP`, or `TMPDIR` may influence Python's effective temp base. See [Track A implementation handoff](../handoffs/m13d-literal-cli-recovery-implementation.md), [final independent review](../handoffs/m13d-literal-cli-recovery-integration-review.md), and [Track A/B plan](M13D_LITERAL_CLI_AND_LOGIN_PLAN.md).

The supplied host facts for planning are: interactive user `DESKTOP-KPNC6JO\Cypress`; PowerShell 7.6.5; Python 3.12.14 at `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe`; ScheduledTasks cmdlets are available; no deployment script currently exists. These are planning inputs, not independently checked by this documentation task.

**B1 can register an `AtLogOn` trigger and then call `Start-ScheduledTask` to exercise the registered action under its configured identity and working directory, without logging out.** This can validate registration, task configuration, action execution, single-instance behavior, durable stop, process exit, lease release, and rollback. It does not prove that Windows fires the trigger at an actual interactive logon. Only B2 can make that claim.

Both tracks must use the fixed synthetic no-I/O CLI mode or a separately reviewed no-external-side-effect host. They must never construct the production desktop/model/network/tool path. Do not use a live project database.

## Isolation and fixed task contract

Before B1 implementation, 02 proposes and 08 reviews a fixed, auditable deployment helper. The task action must invoke only the recorded Python executable with the literal `-m autonomous_ai autonomy-run` command and the two fixed synthetic selectors, using one generated lowercase canonical UUID per acceptance. It must not accept arbitrary executable, module, factory, database, script, or command-string inputs. The working directory is the resolved project root. If policy requires a wrapper, it must be a checked-in fixed script with a narrow UUID parameter and reviewed contents; no generated shell command, dynamic import, or user-supplied command fragment is permitted.

Register the task for the current interactive user only, with `LogonType=Interactive`, `RunLevel=Limited` (least privilege), no password stored, no highest-privilege setting, no network-available requirement, and no wake-to-run behavior. Use an `AtLogOn` trigger scoped to the current user. Set an explicit single-instance policy such as `IgnoreNew`; prove the observed behavior as well as the registered setting. Configure battery start/stop policy to disallow starting on batteries and stop on battery transition where supported. If these constraints cannot be represented or verified by the installed ScheduledTasks API/policy, fail closed.

Generate a task name and acceptance UUID that are unique and recognizable as test-owned. Before registration, check for a name collision: if the same name exists without a matching test-owned manifest, abort and preserve it. Store the non-secret manifest, exported task definition, task info, bounded process output, markers, and SQLite database only under a unique `work/m13d-logon-acceptance/<UUID>/` directory or the UUID-scoped synthetic acceptance directory under the system temporary test area. Resolve every output path and verify containment before writing. Never touch the normal application database, user Startup folder, registry Run keys, or unrelated scheduled tasks.

Persist a pre-change snapshot proving whether the unique task name already existed (expected absent), then a post-registration snapshot of principal, trigger, action, executable/arguments, working directory, concurrency policy, battery/wake/network options, task state, and task metadata. Snapshots must contain no passwords, credentials, prompts, raw observations, or secrets. Capture the post-removal state too. If a task name exists unexpectedly, stop without overwriting it.

## B1 — register, manually trigger, stop, and roll back

**B1 does not log off, reboot, or simulate a logon.** It registers the task with the real `AtLogOn` trigger but manually starts it via `Start-ScheduledTask` so the registered task action runs while the current user remains signed in.

### B1.0 — preflight and registration

1. Require an elevated-action-free interactive user context matching `DESKTOP-KPNC6JO\Cypress` (or the explicitly selected current-user identity for a later approved host run). Record Windows build, PowerShell version, Python version/path, project root, effective temp base, and ScheduledTasks cmdlet availability.
2. Generate a lowercase canonical UUID and derive the unique task name and evidence directory. Confirm paths resolve under the selected project `work/` or system-temp test root. Confirm the target name is absent and no real database path is referenced.
3. Create the task action/principal/trigger/settings from fixed values, register without storing credentials, and read the task back independently. Compare actual properties to the required contract before allowing a start.
4. If registration fails, or any read-back value differs, capture bounded error and task evidence, unregister only a task created by this run, verify absence, and stop. Do not fall back to Startup folder, registry, service installation, another task identity, stored password, highest privilege, or a different scheduler.

### B1.1 — manual task start and lifecycle proof

1. Capture process inventory and relevant durable state before start. Call `Start-ScheduledTask` on the unique task. Poll bounded task state, process identity, command line, executable, current directory, synthetic acceptance markers, and SQLite state independently; a task state of `Running` alone is not readiness.
2. Confirm the process runs as the current interactive user at `RunLevel=Limited`, in the project root, with the exact fixed module action and synthetic selectors. Confirm no desktop/UIA, model transport, HTTP/network, runtime tool, cloud, or launcher collaborator/effect is created. If any real-capable external path appears, stop immediately and terminate only the test-owned process.
3. Require one lifecycle owner/run and the expected synthetic supervisor/scheduler child records. Attempt a second `Start-ScheduledTask` while the first host is active. `IgnoreNew` must leave exactly one task process and preserve the same durable lease owner/run; no duplicate host or dispatch is allowed.
4. Request stop through the existing durable lifecycle control path using an isolated controller connected only to this UUID-scoped synthetic database. Do not redirect it through `AUTONOMOUS_AI_DB`; identify/open the same synthetic database using the approved fixture contract. Require bounded worker return and process exit, stopped parent/child state, and released applicable leases. Independently reopen the database and verify final state and ordered events.

### B1.2 — idempotent removal and negative trigger attempt

1. Disable the unique task, stop it if still active, unregister it, and verify by exact task name that it no longer exists. The helper must be idempotent: repeating cleanup when absent is a successful no-op. It may remove only the exact task instance carrying this run's UUID manifest.
2. After removal, make one bounded `Start-ScheduledTask` attempt against that exact name and capture the expected not-found/non-success result; independently confirm no task exists and no new process, database event, or marker appeared.
3. Save post-removal evidence and preserve the UUID-scoped database/markers/logs for review. Cleanup may delete only a successful, fully reviewed UUID-scoped artifact directory under the approved root; on any failure, retain evidence. Verify the unrelated task inventory is unchanged from the preflight snapshot.

### B1 acceptance gate

08 accepts B1 only if all are true: identity and `Limited` principal match; no password/highest privilege is configured; trigger is correctly registered as user-scoped `AtLogOn`; action/executable/arguments/working directory exactly match the fixed synthetic contract; no network/wake/battery-unsafe option is enabled; `IgnoreNew` prevents a second task instance; manual trigger produces exactly one no-I/O synthetic host; durable stop exits cleanly and releases leases; pre/post registration and removal evidence is complete; removal and repeated cleanup are idempotent; post-removal start fails because the task is absent; no external effects occurred; and no unrelated task or user state changed.

A B1 pass is **manual action validation of a task configured with an AtLogOn trigger**. It does not prove that Windows launches the action at logon, and must not be described as login-startup acceptance.

## B2 — actual `AtLogOn` trigger validation (separate approval gate)

B2 verifies the scheduler trigger itself. Logging out and back in interrupts the active user session and may close unsaved applications. Therefore B2 is not authorized by this plan and must not be attempted during B1 or this documentation task. Before B2, ask the user for explicit, task-specific approval to log off and back in (or approve a clearly described alternative test account/session), including the proposed time/window, expected interruption, recovery contact/steps, and whether the test may change only the UUID-scoped task. Silence, elapsed time, or B1 approval is not B2 approval.

After separate approval, B2 must use a dedicated UUID task and no-I/O synthetic host, capture the same pre-registration and read-back configuration evidence, then have the user perform the actual sign-out/sign-in. It must verify a new process started from the `AtLogOn` trigger under the expected interactive user and least privilege, the unique synthetic database reports the expected run, no second instance exists, and durable stop/release/removal work. Capture bounded task/process/database evidence and post-removal absence. If the login event does not launch the task, stop and preserve evidence; do not broaden trigger scope or change security settings without a new approval.

B2 can establish only the selected Windows host, account, task configuration, and tested logon path. It does not establish reliable startup across accounts/builds, production deployment, multi-day stability, real external effects, power-loss recovery, or M13d completion.

## Authorization and file boundaries for future work

This document authorizes no implementation, task registration, process launch, logout, or machine configuration change. A later B1 implementation task should name owner 02 and may authorize only its fixed deployment helper and focused test/harness files, the per-run UUID-scoped evidence directory, and a task-specific implementation handoff. Owner 08 should separately review the helper, exact registered definition, observed execution, lifecycle state, cleanup, and evidence. Any additional file or interface needs controller approval first. Existing `INTERFACES.md` is not changed by this plan; if the deployment helper adds a durable/public CLI or control interface, propose and approve that interface before editing it.

Suggested future B1 file boundary (subject to a separately approved task):

- 02 implementation: `scripts/register_m13d_synthetic_logon_task.ps1`, `scripts/remove_m13d_synthetic_logon_task.ps1`, and a fixed acceptance controller/test harness under `tests/` or a reviewed `scripts/` path; a new task-specific handoff.
- 08 acceptance: read-only review of those exact files and captured evidence; only separately authorized test/evaluator commands.
- Runtime artifacts: only `work/m13d-logon-acceptance/<UUID>/` and/or the fixed synthetic fixture's UUID directory under effective system temp. No checked-in database, credentials, raw observations, or normal user data.

If ScheduledTasks policy/API privileges block registration, task read-back, start, stop, or removal, fail closed. Retain sanitized errors, snapshots, and exact failing phase; clean up only a task proven to have been created by this run, then verify it is absent. Leave all other system state untouched and report B1 blocked. Do not bypass policy with Startup folder files, registry Run keys, a service, a different account, stored credentials, highest privilege, or another scheduler.

## Rollback conditions and non-claims

Abort and roll back the UUID-owned task on any unexpected name collision, identity or privilege mismatch, action/path mismatch, unsupported safety setting, real collaborator/effect construction, unexpected second instance, duplicate dispatch, unbounded or failed stop, unreleased lease, failed removal, or unrelated task inventory change. Stop additional phases after any failure; preserve bounded evidence and require review before retry.

This is a proposed acceptance procedure, not proof that ScheduledTasks registration or deployment works on this machine. B1 will not prove actual logon triggering. B2 is awaiting separate explicit user approval and must not interrupt the current session during B1. Neither track validates real desktop/model/network/tool behavior or external-effect recovery, general deployment reliability, production readiness, or completion of M13d.
