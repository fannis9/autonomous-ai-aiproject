# M13d Literal CLI Recovery and Windows Logon Deployment Plan

**Status:** Track A approved, implemented, and accepted as bounded synthetic evidence; Track B remains proposed and has not started. This document separates (A) literal Python module-entrypoint recovery and (B) Windows logon startup/stop/deployment validation.

## Scope and evidence

The current baseline is documented in [STATUS.md](STATUS.md), [PROJECT_PLAN.md](PROJECT_PLAN.md), and [M13_LIFECYCLE_ACCEPTANCE.md](M13_LIFECYCLE_ACCEPTANCE.md). The final reviewed full regression record is 147/147 tests in 136.193 seconds; P8 passed 8/8 with all gates true, P95 0.065009 seconds, and model cost `null`/unmeasured. This status sync did not rerun them.

Earlier CLI recovery evidence used `python -m tests.fixtures.autonomy_cli_recovery_host`; that evidence remains limited to the injected `main()` dispatch. Track A is now separately implemented and accepted: the literal child command is `python -m autonomous_ai autonomy-run` with paired fixed selectors `--synthetic-acceptance-id <lowercase-canonical-UUID>` and `--synthetic-acceptance-phase first|second`. Selector validation passed 1/1 in 0.275 seconds; 08's final review accepted the bounded two-process scenario. See [Track A implementation handoff](../handoffs/m13d-literal-cli-recovery-implementation.md) and [final independent review](../handoffs/m13d-literal-cli-recovery-integration-review.md).

The synthetic selector branch executes before production settings and collaborator construction, uses fixed in-package no-I/O collaborators and a hard-coded settings object, and allows only the fixed zero-tool sentinel. No arbitrary module, class, factory, database path, or import string is accepted. Both selectors omitted retains normal production `autonomy-run` behavior and its model configuration requirement. The accepted path contract requires lowercase canonical UUIDs; `AUTONOMOUS_AI_*` values cannot enable or redirect it. Python/OS `TEMP`, `TMP`, or `TMPDIR` may affect the effective `tempfile.gettempdir()` base; the controller accepted this disclosed test-infrastructure boundary, not as a production data-path guarantee.

Windows logon startup, stop, uninstall/rollback, and deployment identity/path/privilege checks are also unverified. They are a separate acceptance track and must not be inferred from foreground CLI recovery.

## A. Literal `python -m autonomous_ai autonomy-run` recovery — accepted

### Phase A0 — fixed synthetic CLI seam (completed and reviewed)

The controller approved a fixed built-in synthetic mode with no dynamic imports or real I/O collaborators. The resulting selector interface and its safety constraints are recorded in [INTERFACES.md](INTERFACES.md) and were independently reviewed by 08.

The fixed mode uses in-package synthetic collaborators and a UUID-scoped directory beneath the effective temp base. It accepts no arbitrary collaborators or storage path and leaves production defaults unchanged when selectors are absent. The accepted temp-base platform boundary is disclosed above.

### Phase A1 — two-process module-entrypoint acceptance (passed)

Two independent Windows subprocesses used `python -m autonomous_ai autonomy-run` with the fixed synthetic selectors, a shared lowercase canonical UUID and isolated temporary SQLite state. The implementation handoff records the acceptance predicates and result: first-process pending-state termination, actual parent lease expiry while child leases remained live, parent-aware takeover with new run IDs, stale pending observation recovery, no duplicate sentinel dispatch, zero synthetic-forbidden-effect counters, durable stop, returned workers, lease release, and independent final database review. The environment deliberately included conflicting `AUTONOMOUS_AI_*` values and verified that they did not enable or redirect the synthetic path.

Selector validation passed 1/1 in 0.275 seconds. The final full suite passed 147/147 in 136.193 seconds. P8 passed 8/8 with all gates true, P95 0.065009 seconds, and model cost `null`/unmeasured. See final review for exact commands and results; this plan update does not rerun them.

### Phase A2 — independent review and claim boundary (accepted)

08 accepted the evidence only for the tested synthetic module-entrypoint assembly and recovery scenario on the recorded Windows/Python/SQLite environment. It does not establish real dependency or side-effect recovery, production deployment, or M13d completion.

## B. Windows logon startup, stop, and deployment validation

**Status: proposed; not started.** Run B as a separate task against a separately approved deployment design. First document the chosen Windows mechanism (for example, a scheduled task), exact executable and arguments, database/config locations, user identity, logon conditions, privileges, working directory, and operator-visible status/stop route. Do not install or modify a real user's startup configuration as part of the CLI test.

The acceptance should use a dedicated test account or otherwise explicitly isolated test profile and database. Verify registration, logon-triggered process startup, single-instance behavior, durable pause/stop behavior, process exit, clean lease release, removal/rollback, and that relogin after removal does not restart the process. Capture task/service metadata and durable application state without secrets or raw observations. Require bounded waits and cleanup on every failure path. Any deployment run that would enable real desktop actions, model/network calls, or tools requires its own reviewed side-effect bounds and operator approval.

Passing B supports only the selected Windows version, account, startup mechanism, configuration, and tested deployment path. It does not prove multi-day stability, power-loss or SQLite corruption recovery, arbitrary Windows compatibility, production readiness, or full M13d completion.

## Cross-module impact and interface proposal

Track A's approved selector interface is recorded in `INTERFACES.md`; it is fixed to the synthetic acceptance fixture and does not expose arbitrary dependency loading. The existing programmatic `AutonomyRunTestDependencies` bundle remains distinct. Track B may affect packaging, configuration, operational controls, and lifecycle; its interface and deployment changes require a separate proposal and owner approval before implementation.

## Authorized files and verification for this planning task

This status-sync task updates this plan together with `STATUS.md`, `PROJECT_PLAN.md`, `M13_LIFECYCLE_ACCEPTANCE.md`, `MODULES.md`, and its paired handoff under `docs/handoffs/`. No source, test, or `INTERFACES.md` is changed. No tests or evaluator are run. Documentation verification is `git diff --check`, full review of all six authorized files, and confirmation that the changed paths stay within this scope.

## Explicit non-claims

Track A is implemented and accepted only as bounded synthetic literal-entrypoint recovery evidence. It does not validate real desktop/model/network/tool/launcher behavior or recovery of real external side effects. Track B Windows login startup/stop/rollback/deployment has not started or passed. The plan does not claim production readiness or M13d completion; M13d remains open.
