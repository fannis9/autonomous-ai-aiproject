# Handoff: M13d soak and injected CLI recovery status synchronization

- Date: 2026-10-29
- Owner/module: 01 — Architecture and standards, coordinating 02/08
- Status: delivered, pending controller review

## Goal and scope

Synchronize the project status, module registry, roadmap wording, and lifecycle acceptance record to the independently reviewed formal synthetic service soak and injected `autonomy-run` CLI-branch recovery evidence. Documentation only; no implementation or test files were changed or run.

## Modified files

- `docs/project/STATUS.md`
- `docs/project/PROJECT_PLAN.md`
- `docs/project/M13_LIFECYCLE_ACCEPTANCE.md`
- `docs/project/MODULES.md`
- `docs/handoffs/status-sync-m13d-soak-cli-recovery.md`

## Evidence incorporated

- `docs/handoffs/m13d-service-soak-formal-integration-review.md` and `m13d-service-soak-implementation.md`.
- `docs/handoffs/m13d-autonomy-cli-recovery-integration-review.md` and `m13d-autonomy-cli-recovery-implementation.md`.

### Formal synthetic soak

- Parent/child monotonic duration: **3606.797/3606.750 seconds**; shutdown **3.563 seconds**.
- Drift/resource, pause/run, zero forbidden effects, stable-observation deduplication, clean worker/lease release, and independent SQLite integrity check passed.
- The report has **359** parent samples, not the nominal 361. Coverage was 3603.187 seconds; maximum gap was 10.218 seconds against a frozen 30-second threshold. Module 08 judged the sample-count deviation non-blocking. The documents explicitly do not claim 361 samples were achieved.

### Injected CLI-branch recovery

- Two independent processes invoked the production `main(["autonomy-run", ...])` dispatch through the fixed test bootstrap with injected no-I/O dependencies.
- The first process was terminated after durable state; the second waited for actual 60-second parent lease expiry while 120-second supervisor and 600-second scheduler leases remained live, then took over.
- Pending observation was recovered; total sentinel dispatch remained one; prohibited effects were zero; explicit stop and applicable lease release passed.
- The focused test passed 1/1 in 60.917 seconds, the related suite passed 37/37, and the independent review confirms the complete 143-test run included it. This is not a literal `python -m autonomous_ai autonomy-run` entrypoint test.

### Regression and P8 baseline

The independently reviewed full regression passed **143/143**, and P8 passed **8/8** with all gates true. Model cost remains `null`/unmeasured. These are reported from the supplied review handoff; no tests were rerun for this documentation task.

## Interface changes

None. No new API, persistence contract, or permission boundary is asserted.

## Verification performed

- Read the four implementation/integration handoffs and relevant existing STATUS/MODULES/PROJECT_PLAN/M13 acceptance content.
- `git diff --check` — passed, exit code 0. Git emitted line-ending conversion notices for pre-existing tracked changes; no whitespace errors were reported.
- No tests were run.
- Final path review: only `docs/project/STATUS.md`, `PROJECT_PLAN.md`, `M13_LIFECYCLE_ACCEPTANCE.md`, `MODULES.md`, and this new handoff were changed. Code, tests, interfaces, and other documents were left untouched.

## Known issues and limitations

M13d remains open. The evidence does not validate real desktop/model/network/tool/launcher behavior or side-effect recovery, literal module CLI entrypoint, Windows login startup, actual deployment, multi-day/production/GPU behavior, power failure, uncommitted transaction recovery, database corruption, or broad compatibility.

The soak's 359/361 nominal sample count remains an explicit non-blocking deviation; 361 samples are not claimed. The CLI evidence is programmatic injected `main` dispatch via a test bootstrap, not literal `python -m` execution.

## Cross-module impact

No runtime impact. The status and module evidence now reflects the narrow reviewed work of modules 02 and 08, with the 143/143 and P8 8/8 regression baseline.

## Decisions requiring approval

Controller review of this status synchronization. No product completion or deployment decision is proposed.

## Recommended next step

Review and accept this evidence sync. Keep real dependency/side-effect recovery, literal CLI entrypoint, login startup, deployment, and sustained production/GPU stability as separate bounded acceptance tasks.
