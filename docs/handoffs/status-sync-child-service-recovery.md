# Handoff: Status synchronization for M13d child-service recovery evidence

- Date: 2026-10-29
- Owner/module: 01 — Architecture and standards, coordinating 02/04/05/06/08
- Status: delivered, pending controller review

## Goal and scope

Synchronize project status, M13 acceptance evidence, and the M13d roadmap wording to the implementation and independent integration-review handoffs. Documentation-only task; no code, tests, interfaces, or acceptance behavior were changed.

## Modified files

- `docs/project/M13_LIFECYCLE_ACCEPTANCE.md`
- `docs/project/STATUS.md`
- `docs/project/PROJECT_PLAN.md`
- `docs/handoffs/status-sync-child-service-recovery.md`

## Evidence incorporated

- `docs/handoffs/m13d-child-service-recovery-implementation.md`
- `docs/handoffs/m13d-child-service-recovery-integration-review.md`

The integration review records the latest regression baseline as **132/132 tests passed** and **P8 8/8**, with `model_cost_usd = null`/unmeasured. It also records the verification sequence: one initial failure in the existing supervisor heartbeat-count test during the first direct combination; then 5/5 isolated reruns, 33/33 in the related combination, and full-suite success. The available evidence is consistent with timing jitter and does not prove a regression; the initial failure remains disclosed.

## Evidence boundary

The recovered process used real `PersistentAutonomyService`, `PersistentSupervisor`, `PersistentGoalScheduler`, and `LocalModelGuardian` classes in two independent Python processes, with synthetic no-external-I/O observation/interpreter/goal-runner/health-probe collaborators and a disabled launcher. The first host was force-terminated after parent and child lease/checkpoint evidence was durable. The test waited for actual parent lease expiry without timestamp edits while supervisor and scheduler child leases remained unexpired. The second host demonstrated parent-aware takeover; the supervisor abandoned pending observation work and processed a new synthetic observation; the scheduler retained its no-tool checkpoint; the health worker recorded a fake probe; explicit stop released applicable leases.

This does not validate real desktop, model, network, tool, launcher or other external effects, or recovery of those effects; full `autonomy-run` CLI or Windows login startup; long-duration soak/resource limits; power failure; uncommitted transactions; or database corruption. M13d remains open.

## Interface changes

None. Only evidence descriptions and project status wording were synchronized.

## Verification performed

- Read both named evidence handoffs and the prior M13 lifecycle record, project status, and M13d roadmap row.
- `git diff --check` — passed, exit code 0. Git emitted line-ending conversion notices for pre-existing tracked modifications; no whitespace errors were reported.
- No tests run; test results above are quoted from the independent reviewed handoff as requested.
- Final path review: only `docs/project/M13_LIFECYCLE_ACCEPTANCE.md`, `docs/project/STATUS.md`, `docs/project/PROJECT_PLAN.md`, and this new handoff were changed by this task. Code, tests, interfaces, and all other documents were left untouched.

## Known issues and limitations

One initial heartbeat-count assertion failed in a related combination, then passed five isolated reruns, in the 33-test related combination, and in the 132-test full suite. No test or production code was changed for that failure. It is consistent with timing jitter in current evidence, not a proven regression.

The successful recovery proves only the declared real service-class host scenario with synthetic no-I/O dependencies. It does not close M13d or support broader deployment claims.

## Cross-module impact

No implementation or contract impact. The synchronized evidence spans 02 runtime/persistence, 05 synthetic observation boundary, 06 scheduler, 04 model-health, and 08 independent integration review.

## Decisions requiring approval

Controller review of the wording and evidence boundary. No new implementation scope is proposed.

## Recommended next step

Review and accept the evidence synchronization. Keep real external dependency and side-effect recovery, deployment, and long-duration acceptance as separate bounded M13d tasks.
