# Handoff: M19E Local Assistant Launcher

- Date: 2026-11-02
- Owner/module: 12 — 常驻部署与运维
- Status: delivered; static and CheckOnly verification only

## Goal and scope

Provide an explicit repository-local PowerShell entry point and runbook for the installed loopback llama-server and Dashboard, with optional autonomy guarded by durable state. Preserve all running processes and system configuration. No real startup-mode invocation was made.

## Modified files

- `scripts/start_local_assistant.ps1`
- `tests/test_local_launcher_static.ps1`
- `docs/project/LOCAL_ASSISTANT_RUNBOOK.md`
- `docs/handoffs/m19e-local-launcher.md`

No other file was modified by this task. Pre-existing staged, unstaged and untracked work was preserved.

## Implemented behavior

- Fixed default model/model-file paths from the approved task, Python from `Get-Command python`, project root derived from the script, loopback-only model host, and configurable ports/readiness timeout.
- `-CheckOnly` checks path validity, listener owner/role, model `/health`, and Dashboard root readiness; it launches nothing and writes no files.
- Existing model/Dashboard processes are reused only when a unique listener owner, expected process role/command and bounded readiness check match. Unknown, conflicting, ambiguous or non-ready listeners fail closed. A model health timeout never triggers a second launch attempt.
- New model/Dashboard processes use hidden `Start-Process`, fixed argument arrays, a fixed project working directory, and bounded readiness waits. No process is killed on failure.
- `-StartAutonomy` is opt-in. A matching existing `autonomy-run` process is reused without a control command. With no process, the script reads the configured database and fails closed for paused/stopped/faulted control state or an inconsistent running state. It never issues `autonomy-resume` or writes lifecycle state.
- Output is limited to check mode, state, port, PID, loopback address and action summaries; no key, prompt, observation or response body is emitted.

## Interface changes

No Python API, public project CLI, database schema, or system configuration changed. The new PowerShell script accepts explicit executable/model/project paths, loopback host, ports, ready timeout, `-StartAutonomy`, and `-CheckOnly`.

## Verification performed

1. PowerShell parser AST check for `scripts/start_local_assistant.ps1` — passed.
2. `./tests/test_local_launcher_static.ps1` — passed (`Local launcher AST and static contract checks: OK`).
3. `./scripts/start_local_assistant.ps1 -CheckOnly` — exited 0. Observed llama-server PID 4136 at `127.0.0.1:8080` and Dashboard PID 18700 at `127.0.0.1:8765`, both reported `reusable`; no process was started. Autonomy was not requested or inspected.
4. `git diff --check -- scripts/start_local_assistant.ps1 tests/test_local_launcher_static.ps1 docs/project/LOCAL_ASSISTANT_RUNBOOK.md docs/handoffs/m19e-local-launcher.md` — passed.
5. Final changed-path review — only the four authorized new files above.

No full suite, real launch mode, autonomy status/control operation, system task/service registration, firewall operation, installation, or process termination was performed.

## Known issues and limitations

- Process-role matching relies on Windows listener ownership and CIM process metadata. If the current account/provider cannot read a listener owner or command line, the launcher reports an unverified/conflicting listener and stops rather than guessing.
- Dashboard serves its root at the configured port, while the conversation model transport uses the existing fixed loopback port 8080. Selecting a non-default Dashboard port does not change the model endpoint.
- The PowerShell launcher uses the machine's current environment for Python configuration/database selection. Review those values before `-StartAutonomy`; environment secrets are not printed.
- Focused checks are static/mocked-by-inspection gates plus current CheckOnly evidence, not a real launch or production readiness acceptance.
- The approved task says not to disturb the existing paused autonomy process. This implementation does not inspect that process unless `-StartAutonomy` is explicitly requested.

## Cross-module impact

The launcher calls existing Python CLI commands without editing them. Optional autonomy lifecycle semantics remain owned by Module 02; local model behavior by Module 04; Dashboard behavior by Module 08. No shared interface was changed.

## Decisions requiring approval

- The current approved M19E scope authorizes creating the startup entry point but explicitly excludes running startup mode in this delivery. A real model/Dashboard start or `-StartAutonomy` use should follow a separate explicit operator authorization and state review.
- Any Windows logon task/service registration, non-loopback bind, firewall/system setting change, install, or process termination remains outside this launcher and requires separate task-specific controller/user approval.

## Recommended next step

Have Module 08 review the launcher and focused checks read-only. After that, the controller can assign a separate, explicit supervised launch acceptance for model/Dashboard only, preserving the currently paused autonomy run. Do not include `-StartAutonomy` unless a separate task authorizes it.
