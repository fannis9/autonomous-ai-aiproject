# Goals and Autonomous Behavior Baseline

Date: 2026-10-29

Scope: Third phase, first acceptance task; audit and deterministic tests only.

## Goal and scope

Establish a baseline for goal state, bounded scheduling, supervisor candidate admission, stop checks, and the limits of the evidence. No feature or public interface changes were requested or made.

## Findings

- `GoalManager` persists four kinds (`user_task`, `commitment`, `system_maintenance`, `exploration`), lifecycle status, priority, cycle and tool budgets/usage, wake time, deadline, and completed steps. Priorities are constrained to 0–100 with kind defaults. Invalid state transitions are rejected.
- Goal transitions include waiting, wake, pause, cancellation, confirmation gating, terminal completion/failure, and budget exhaustion. Deadlines are stored on the goal; `AgentRuntime` checks them during execution and terminates expired work as budget exhausted. Scheduler selection itself does not pre-filter deadlines, so an expired eligible goal can be dispatched before runtime enforces its deadline.
- `PersistentGoalScheduler` uses a renewable SQLite lease and selects pending, in-progress, or due waiting goals in priority order. It dispatches one bounded runtime call then selects again, so newly eligible higher-priority work can pre-empt lower-priority work between cycles. It does not implicitly resume paused, failed, or awaiting-confirmation goals. Pause/stop control reaches the dispatch cancel callback.
- Supervisor candidates are filtered for significance, sensitivity, confidence, and credential-like content, deduplicated by observation/title, expire after seven days, and remain `awaiting_review`. Approval creates an exploration goal (priority 20, three cycles, one tool call); rejection does not create a goal. Any action still passes through runtime's separate per-action confirmation and verification path.
- Reflection's automatic goal path (inspected in `reflection.py`, but its tests were not part of this task's requested test commands) sets zero tool calls and two cycles, requires confidence >= 0.9, suppresses existing active goal titles, and enforces a daily admission limit. Lower-confidence goals require manual review. This code inspection is not a passing deterministic test result for the reflection path.
- Runtime passes external stop checks around observation/planning/confirmation/action boundaries and treats callback failures as stop requests. A synchronous model request cannot be interrupted in-flight; stop is observed after it returns, bounded by the configured request timeout.

## Gate conclusion

**Yes, conditionally:** while the lifecycle/scheduler is running, the current implementation can advance existing goals and explicitly approved goals within persisted cycle/tool budgets, runtime deadline and stop checks, and action confirmation. The narrow automatic reflection route can admit only zero-tool, two-cycle internal goals under its confidence, deduplication, and daily-limit checks.

This is an implementation-level conclusion supported by deterministic tests below, not evidence that the system freely forms goals or can run indefinitely. Supervisor goal suggestions require review; reflection is bounded and evidence-linked. These tests do not establish free-form goal formation, long-duration stability, unattended deployment, or the safety of every real desktop environment.

## Verification

Python: `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe` (Python 3.12.14).

- `python -m unittest tests.test_goals` — **PASS**, 6 tests.
- `python -m unittest tests.test_scheduler` — **PASS**, 8 tests.
- `python -m unittest tests.test_supervisor` — **PASS**, 15 tests.
- `git diff --check` — **PASS**, exit code 0. Git emitted only existing LF-to-CRLF working-copy notices for tracked files.

The executed tests cover goal creation/transitions, persistence/recovery, budget/deadline persistence, scheduler priority/reselection, lease exclusion, restart, waiting eligibility, no implicit resumption, stop callback propagation, and supervisor candidate review and stop behavior. Test names and fixtures limit what each pass proves.

## Handoff

- **Modified files:** `docs/handoffs/goals-autonomy-baseline.md` only.
- **Interface changes:** none.
- **Known issues / evidence limits:** reflection auto-admission behavior was code-reviewed but `tests.test_reflection` was not requested or run. The requested suite does not prove hour-scale operation, Windows logon startup, or real unattended desktop behavior. Synchronous model calls may delay stop until return.
- **Cross-module impact:** none; runtime deadline/permission behavior was reviewed as a dependency, without changes.
- **Decisions needing approval:** none for this audit task. Any future changes to runtime boundaries or cross-module interfaces require controller review.
- **Recommended next step:** have the controller review this baseline, then assign one bounded follow-up, such as dedicated reflection auto-admission acceptance or the open long-duration lifecycle soak.
