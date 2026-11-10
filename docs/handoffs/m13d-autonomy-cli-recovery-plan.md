# Handoff: M13d `autonomy-run` CLI host recovery plan

- Date: 2026-10-29
- Owner/module: 01 — Architecture and standards, coordinating 02/04/05/06/08
- Status: delivered, pending controller review

## Goal and scope

Draft a cross-process acceptance plan for forced termination and recovery of the full `autonomy-run` CLI host assembly, distinguishing it from the existing service-class-level synthetic recovery. Documentation only. No code, tests, CLI, desktop, model, network, or service was started.

## Modified files

- `docs/project/M13D_AUTONOMY_CLI_RECOVERY_PLAN.md`
- `docs/handoffs/m13d-autonomy-cli-recovery-plan.md`

## Interface changes

None. Inspection found no safe existing CLI injection seam. The current `autonomy-run` branch directly constructs `ForegroundUIASource`, model objects, `WindowsRuntimeObserver`/runtime tool wiring, and `HTTPModelHealthProbe`; Settings environment values configure URLs/policies but cannot inject synthetic Python collaborators. The plan records a separate minimal proposal for an explicit test-only dependency bundle and blocks acceptance until that proposal is approved and implemented. It forbids dynamic environment-selected imports and dummy URLs.

## Verification performed

- Read `AGENTS.md`, `autonomous_ai/__main__.py` autonomy-run wiring, `config.py`, the existing child-service recovery test and plan, and the independent child-service integration review.
- `git diff --check` — pending final check during this documentation task.
- No tests or processes were run, as requested.
- Final path review — pending final check during this documentation task.

## Known issues and limitations

- Literal `python -m autonomous_ai autonomy-run` with safe fake dependencies is blocked until an approved injection seam exists. Calling the same `main` dispatch programmatically from a child bootstrap would validate its branch/assembly but would not prove the literal module entrypoint; the controller must decide whether that distinction is acceptable or approve a safe literal-entry mechanism.
- Current environment configuration alone cannot safely inject fakes; a dummy endpoint risks real HTTP calls.
- Even after acceptance, synthetic recovery evidence would not establish real external side-effect recovery or M13d completion.

## Cross-module impact

No implementation impact. A future seam proposal would cross CLI assembly/runtime-persistence (02), model/health dependencies (04), observation boundary (05), scheduler/goal runner (06), and safety/integration review (08), with 01 coordinating contracts and approval.

## Decisions requiring approval

Controller decision on the minimal CLI test-injection seam and whether programmatic invocation of the exact CLI `main` branch from a child process is acceptable, or a safe mechanism for literal `python -m` execution is required.

## Recommended next step

Review the blocker and injection proposal. If approved, assign a separate interface/design task before any implementation or recovery test; until then, do not claim complete CLI host recovery.
