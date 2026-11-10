# Handoff: M13d real-service-class synthetic soak plan

- Date: 2026-10-29
- Owner/module: 01 — Architecture and standards, coordinating 02/04/05/06/08
- Status: delivered, pending controller approval

## Goal and scope

Define an executable plan for a 2–5 minute calibration preflight followed by an exact 3600-second synthetic no-external-I/O soak using real lifecycle, supervisor, scheduler, and model-health service classes. Documentation only. No soak, tests, implementation, or source changes were run.

## Modified files

- `docs/project/M13D_SERVICE_SOAK_PLAN.md`
- `docs/handoffs/m13d-service-soak-plan.md`

## Interface changes

None proposed. The plan uses existing service constructors and injection points, each worker's own `SQLiteStore`, existing lifecycle control functions, standard-library timing/tracemalloc/SQLite methods, and Windows process working-set measurement through `ctypes`/PSAPI. If a required metric cannot be safely observed using existing interfaces and standard library, the plan says to stop and request a separately approved measurement seam rather than inventing an API.

## Verification performed

- Read `AGENTS.md`, `STATUS.md`, `PROJECT_PLAN.md`, `M13_LIFECYCLE_ACCEPTANCE.md`, `scripts/soak_autonomy_control.py`, the four service implementations, and `tests/test_autonomy_child_service_recovery.py`.
- `git diff --check` — passed, exit code 0. Git emitted line-ending conversion notices for pre-existing modified files; no whitespace errors were reported.
- No tests or long-running tasks were run, as requested.
- Final path review: only the two authorized documents were edited; they were already present as uncommitted drafts from the paused work. No other path was modified.

## Known issues and limitations

- Resource thresholds are proposed guardrails. The plan requires target-machine calibration with raw samples and 02/08/controller approval of a frozen `work/m13d-service-soak-thresholds.json` (and SHA-256) before the formal hour run.
- Cross-process resource telemetry is explicitly split: parent WinAPI sampling uses `ctypes` for process times/working set and Toolhelp thread count; child `tracemalloc`, Python thread names, and fake counters are written to a bounded JSONL stream whose freshness is checked by the parent.
- Pause/run uses the existing `request_autonomy_control(..., "pause")` and `request_autonomy_control(..., "run")`; no guardian lease or general guardian run-state is assumed.
- This plan does not assert that a 60-second generic-worker soak proves real service stability; it requires an uninterrupted 3600-second real-service-class run.
- Passing the proposed soak alone does not close M13d or establish live desktop/model/network/tool/launcher behavior, external-side-effect recovery, deployment, or broad resource compatibility.

## Cross-module impact

No implementation or interface impact. A future separately authorized implementation/acceptance task would involve modules 02, 04, 05, 06, and 08, with 01 reviewing contract boundaries.

## Decisions requiring approval

Controller/08 approval of the proposed measurement thresholds, stop limits, and future harness paths before implementation or calibration.

## Recommended next step

Review the plan and approve or revise its threshold sheet and artifact paths. Then assign a separate bounded task to build and test the harness; do not run the formal soak until calibration is reviewed and frozen.
