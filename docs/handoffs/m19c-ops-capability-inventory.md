# Handoff: M19c Operations Capability Inventory

- Date: 2026-11-02
- Owner/module: 12 — 常驻部署与运维
- Status: delivered (read-only inventory)

## Goal and scope

Inventory the current repository's operational entry points and evidence for Windows logon hosting, lifecycle, model health, Dashboard, recovery, soak, backup, upgrades and rollback. This is a source/document review only. It does not establish general deployment or production readiness.

## Modified files

- `docs/handoffs/m19c-ops-capability-inventory.md` — this inventory only.

## Existing entry points and evidence

| Area | Existing entry point / evidence | Current claim and owner |
|---|---|---|
| CLI lifecycle | `autonomous_ai/__main__.py` defines `autonomy-run`, `autonomy-status`, `autonomy-pause`, `autonomy-resume`, and `autonomy-stop`; `autonomous_ai/autonomy.py` owns the durable parent lifecycle and worker joins. | Module 02 owns runtime/persistence. M13d literal CLI recovery was accepted for a fixed synthetic no-I/O fixture. It does not show production dependencies or external side-effect recovery. See `docs/project/M13D_LITERAL_CLI_AND_LOGIN_PLAN.md` and `docs/handoffs/m13d-literal-cli-recovery-integration-review.md`. |
| Child services | `autonomous_ai/supervisor.py`, `scheduler.py`, and `model_health.py` provide long-lived workers; lifecycle assembly is in `__main__.py`. | Modules 02/04/06. Narrow forced-parent-recovery and real service-class takeover evidence exists with synthetic collaborators (`docs/project/M13_LIFECYCLE_ACCEPTANCE.md`, `docs/handoffs/m13d-child-service-recovery-integration-review.md`). It does not validate real model, desktop, tool or network effects. |
| Model health/restart | `HTTPModelHealthProbe` checks the configured local `/health`; `LocalModelGuardian` persists status and optionally calls an operator-selected fixed `.ps1` launcher under explicit failure/cooldown/daily bounds. `Settings` defaults autorestart off and requires a script if enabled. | Module 04 with 02. Synthetic health-worker evidence is in the soak review. Real restart behavior, script provenance/contents, model process identity, and restart recovery are not established by that evidence. See `autonomous_ai/model_health.py`, `autonomous_ai/config.py`, and `docs/project/M13D_SERVICE_SOAK_PLAN.md`. |
| Dashboard | CLI `dashboard --port` calls `serve_dashboard`; implementation binds `127.0.0.1`, with a default CLI port of 8765 and request checks for host/origin/token. Dashboard has bounded observations and checked goal/lifecycle controls. | Module 08 with 02. Dashboard phase reviews establish selected control behavior, not a separately supervised always-on Dashboard deployment. Loopback binding is visible in implementation; no deployment-level firewall/listener audit is recorded here. See `autonomous_ai/dashboard.py`, `autonomous_ai/__main__.py`, and `docs/project/DASHBOARD_CONTROL_PLAN.md`. |
| Windows logon | `scripts/m13d_windows_logon_acceptance.ps1` and its UUID-only controller implement a fixed synthetic task acceptance path. | Owner 02 implementation, 08 review. UUID `b1b30000-0000-4000-8000-000000000009` was accepted for a task configured with user-scoped `AtLogOn`, interactive token, `RunLevel=Limited`, `IgnoreNew`, manual start, clean stop/removal and evidence checks. It proves manual `Start-ScheduledTask`, not an actual logon trigger. The saved plan's “proposed/no task” header is stale relative to the later accepted evidence; B2 remains unrun and requires separate explicit approval before logout/login. See `docs/handoffs/m13d-windows-logon-b1-integration-review.md`. |
| Soak and recovery | `scripts/soak_autonomy_services.py` and `scripts/soak_autonomy_control.py`; recovery plans and acceptance handoffs. | Module 02, with 08 review. A synthetic service-class hour soak passed 3606.797/3606.750 seconds with disclosed 359 parent samples (nominal 361 not reached), maximum gap 10.218 seconds against the frozen 30-second threshold, zero forbidden effects, healthy fake probe and clean lease release. This is bounded evidence, not production or multi-day stability. See `docs/handoffs/m13d-service-soak-formal-integration-review.md`. |
| Persistence backup | `SQLiteStore.backup_to(destination)` uses SQLite's backup facility; `tests/test_store.py` covers a backup/restore fixture. | Module 02. This is a code/test capability for a local SQLite fixture, not an operational backup schedule, retention policy, off-host/encrypted backup, restore runbook, or disaster-recovery acceptance. |
| Upgrade/release/rollback | Schema migrations are implemented in `SQLiteStore`; a candidate skill version has its own review/evaluation/rollback workflow. | Module 02 for DB schema, Module 07 for skill evolution. No application-package upgrade/rollback procedure, compatibility matrix, signed release artifact, deployment version pin, or validated rollback of application plus database is identified in the reviewed sources. Skill rollback is not application rollback. |
| Diagnostics | Lifecycle/service status, bounded Dashboard snapshots, durable events/state and acceptance scripts can support diagnosis. | Modules 02/04/08. Dashboard/privacy contracts constrain disclosed data; diagnostic retention, operator bundle format, redaction review and support procedure are not a unified operational capability yet. |

## Operational controls and gaps

| Control | Existing state | Remaining risk / acceptance need |
|---|---|---|
| Least privilege | Accepted B1 used the current interactive user, an `InteractiveToken`, and `RunLevel=Limited`; no stored password or highest privilege was reported. | This covers that one synthetic task run/account. Production identity, filesystem ACLs for config/database/logs, model process identity and least-privilege access to UI automation are not packaged or broadly verified. Owner 02 proposes; 01/08 review; controller approves deployment scope. |
| Loopback | Dashboard binds explicitly to `127.0.0.1`; handlers check the expected Host/Origin and control token. | Verify actual listeners/firewall and all deployed services on the target host before calling a deployment loopback-only. Dashboard is a local control surface, not an authenticated remote operator interface. Owner 08 with 02/04; controller approves any network exposure. |
| Single instance | Durable lifecycle/child leases reject/take over according to ownership and expiry; B1 task policy `IgnoreNew` was observed to preserve one process/run during a second manual start. | These are distinct layers. Need a documented process/task/Dashboard/model-server collision policy, including stale lease behavior and concurrent operator commands. Owner 02; shared contract changes require controller approval. |
| Stop | Durable autonomy stop path, worker join/lease release, and B1 clean task stop/removal have bounded synthetic evidence. Dashboard offers checked lifecycle pause/resume/stop. | Define operator action when database is unavailable, a worker hangs, Windows terminates the user session, or graceful stop exceeds deadline; forced termination can leave external side effects uncertain. Module 02 proposes runbook; 08 reviews. |
| Recovery | Committed SQLite subprocess recovery, parent/child lease takeover, CLI synthetic recovery, and hour-soak clean release have narrow accepted evidence. | Power interruption, corruption, uncommitted transaction loss, real external effects, real model/UIA/tool recovery, and multi-day recovery remain unverified. Owner 02 plus affected 04/05/06 and 08; each new live drill needs explicit bounded authorization. |
| Backup/restore | Local backup API and fixture-level restore test exist. | No backup cadence, consistency/retention/space policy, encryption/key handling, off-host copy, restore-point selection, or end-to-end restore acceptance is established. Owner 02 proposes; 01/08 review data/security boundary; controller authorizes operational run. |
| Upgrade/rollback | SQLite schema migration code exists; bounded skill rollback exists. | No application release baseline or tested package/config/database rollback. A DB migration may make binary downgrade unsafe; require compatibility and backup/restore plan before any deployment upgrade. Owners 02/01/08; controller approves release. |

## Interface changes

None. No contract, CLI, schema or system setting was changed.

## Verification performed

- Read `AGENTS.md`, the relevant M13d plans, module registry, interface notes, implementation files and associated handoffs.
- Inspected `git status --short` before editing and preserved all existing staged, unstaged and untracked work.
- No tests, evaluator, service, task scheduler operation or system change was run.
- `git diff --check` and full review of this handoff are performed after writing; authorized path check is limited to this file.

## Known issues and limitations

- Repository status documents are inconsistent in places: the Windows deployment plan still says no task has been registered, while the later B1 integration review accepts UUID `...0009`. For current evidence, the dated independent review is authoritative for that run; the plan's header should be reconciled by the controller in a separately scoped documentation task.
- This inventory did not execute or independently reproduce any prior acceptance evidence. Claims above are summaries of their saved reviews.
- No broad production deployment or operational readiness claim follows from the synthetic evidence.

## Cross-module impact

Read-only coordination map: 02 lifecycle/persistence/deployment assembly; 04 model health and restart; 08 Dashboard, safety and integration review; 01 shared deployment/security contracts; 05/06 for desktop/action side effects; 00 project approval and sequencing. No module interface is changed.

## Decisions requiring approval

- Any actual Windows startup/task/service registration, task changes, logout/login, non-loopback listener, firewall/system configuration, or production service launch requires explicit task-specific approval from the controller and user under the repository's deployment plan.
- Any new operational CLI/API, shared lifecycle/lease contract, database retention/backup semantics, or deployment identity/path convention requires a proposal and controller approval before implementation.
- Actual B2 logon-trigger validation requires separate explicit user approval for the interruption window and recovery plan.

## Recommended next step

Assign one documentation-only task to Module 02 with Module 04 and 08 review: reconcile the stale M13d Windows-plan status against the accepted B1 UUID `...0009`, and publish a concise deployment acceptance record that keeps B1 manual-trigger claims distinct from B2 actual-logon validation. Limit the task to named documentation files; no new system action or interface change.
