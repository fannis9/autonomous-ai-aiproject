# Handoff: M13d real child-service recovery acceptance plan

- Date: 2026-10-29
- Owner/module: 01 — Architecture and standards, coordinating 02/04/05/06/08
- Status: approved by controller / 总控已批准

## Goal and scope

Draft one executable cross-module acceptance plan for recovery of real supervisor, scheduler, and model-health service classes after forced termination of the unified lifecycle host. This task is documentation only; no test or implementation was written or run.

## Modified files

- `docs/project/M13D_CHILD_SERVICE_RECOVERY_PLAN.md`
- `docs/handoffs/m13d-child-service-recovery-plan.md`

## Interface changes

None proposed. The plan relies on existing constructors and injection points: `PersistentAutonomyService` worker callables; `PersistentSupervisor` source/interpreter and `parent_run_id`; `PersistentGoalScheduler` goal runner and `parent_run_id`; `LocalModelGuardian` probe/launcher. It follows existing `autonomy-run` assembly where the service run ID is supplied as child parent ID. If a test cannot assert the scheduler checkpoint without fabricating state or adding an API, the plan requires stopping and submitting a separate proposal.

## Verification performed

- Read `AGENTS.md`, `INTERFACES.md`, `MODULES.md`, `STATUS.md`, `CONTINUOUS_COGNITION_DESIGN.md`, `M13_LIFECYCLE_ACCEPTANCE.md`, the four service implementations, and related autonomy/supervisor/scheduler/model-health and prior process-recovery tests.
- `git diff --check` — passed, exit code 0. Git emitted line-ending conversion notices for pre-existing tracked modifications; no whitespace errors were reported.
- No tests run because this task only produces a plan and the user explicitly prohibited running tests.
- Final path review against the initial `git status --short`: only the two authorized new documentation paths were added by this task; pre-existing working-tree changes remain untouched.

## Known issues and limitations

- The existing autonomous process recovery test exercises `PersistentAutonomyService` with generic no-I/O workers only. It does not provide evidence for real child-service behavior.
- The future acceptance must prove the scheduler checkpoint with a non-side-effecting fixture. The plan explicitly treats a missing safe existing seam as a blocker, not permission to add an interface implicitly.
- Even if passed, evidence remains limited to deterministic collaborators on the tested host; all non-claims are enumerated in the plan.

## Cross-module impact

No code or contract impact. A future accepted test would involve 02 persistence/lifecycle, 05 synthetic observation boundary, 06 scheduler/goal behavior, 04 model-health injection boundary, and 08 independent safety/regression review.

## Decisions requiring approval

Controller approval of the proposed acceptance scope and the future test-only file `tests/test_autonomy_child_service_recovery.py`.

## Recommended next step

Review the plan. If approved, assign a separate test-only acceptance task; stop for a proposal if any required assertion needs a new or unsupported interface.

## Approval record

- 2026-10-29 — Controller approved the acceptance scope and proposed future test file.
