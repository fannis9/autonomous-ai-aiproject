# Handoff: M13d Windows logon deployment acceptance plan

- Date: 2026-10-29
- Owner/module: 01 — architecture and standards
- Status: planning only; B1/B2 implementation and system changes are not authorized

## Goal and scope

Define an executable, gated Windows ScheduledTasks acceptance plan for Track B, split into B1 manual-trigger registration/lifecycle/rollback and B2 actual `AtLogOn` trigger verification. B2 requires separate explicit user approval because sign-out/sign-in interrupts the current session. No task was registered, no process was launched, and no system state was changed.

## Modified files

- `docs/project/M13D_WINDOWS_LOGON_DEPLOYMENT_PLAN.md`
- `docs/handoffs/m13d-windows-logon-deployment-plan.md`

## Interface changes

None. The plan uses the already accepted fixed synthetic CLI selectors and proposes no new production interface. A future helper/action contract that changes public CLI or durable control semantics needs a separately approved interface proposal.

## Plan summary

- B1 registers a current-user, interactive, `Limited`-privilege task with an `AtLogOn` trigger, then uses `Start-ScheduledTask` to validate the registered action without logging off. It covers config read-back, identity/working directory, single-instance policy, synthetic no-I/O host, durable stop, clean exit/lease release, idempotent disable/unregister, and a bounded post-removal start attempt confirming absence.
- The task action is fixed to the literal module command and generated lowercase UUID selectors. It has no arbitrary command, import, executable, or database inputs. Data and evidence are confined to a unique `work/` or approved system-temp UUID path; normal application databases are excluded.
- Credentials are not stored; highest privilege, wake-to-run, network requirements, unsafe battery behavior, Startup folder, registry, and policy-bypass fallbacks are disallowed. Registration, execution, rollback, and unrelated task inventory are captured before/after.
- B2 is separately gated on explicit user approval and verifies real logon-trigger behavior. This turn does not log out, reboot, or simulate logon.

## Known issues and non-claims

This is a plan, not evidence that ScheduledTasks works on the host. `Start-ScheduledTask` against an `AtLogOn`-configured task validates manual execution of its registered action, not trigger firing. Track A's synthetic mode is no-I/O only within its recorded Windows/Python/SQLite fixture and accepted tempfile-base boundary. Neither track proves real external dependencies/effects, production readiness, broad deployment compatibility, or M13d completion. If policy/privileges block the task, fail closed, preserve sanitized evidence, clean only the UUID-owned task, and do not bypass via Startup folder or registry.

## Cross-module impact

02 would implement the fixed task helper and lifecycle harness only under a future separately authorized file list. 08 would independently review the safety settings, exact task definition, observed state, and rollback evidence. Controller approval is required before implementation or any system configuration change.

## Verification

Per instruction, only `git diff --check` was run; the complete contents of both authorized documents were reviewed. No tests, evaluator, task registration, process launch, or Windows configuration command was run.

## Recommended next step

Have the controller authorize a bounded B1 implementation/review task with an explicit file list. Keep B2 pending separate explicit user approval for the session interruption.
