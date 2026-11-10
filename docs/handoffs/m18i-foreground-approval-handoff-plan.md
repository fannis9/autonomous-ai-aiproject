# Handoff: M18I foreground handoff after approval

- Date: 2026-11-02
- Owner/module: 05 — Computer control; requires 02 runtime/approval and 09 Dashboard integration review
- Status: read-only proposal

## Goal and scope

Propose a bounded wait for the already approved foreground target to return, preserving strict fingerprint verification and one-shot execution. No code, tests, fixture, or desktop state was changed; no action was replayed.

## Evidence and current boundary

- `WindowsUIAAdapter.set_value` starts the helper once and currently applies its timeout to the entire subprocess. Cancellation is polled while waiting; timeout/cancel produce an uncertain outcome. There is no foreground-reacquisition phase.
- `windows_uia_action.ps1` reads the current foreground window and rejects a fingerprint mismatch before locating the exact enabled, non-password Edit selector and setting/verifying its value. It never focuses or activates a window.
- `ActionApprovalService` validates lifecycle/scheduler leases when proposing, deciding, claiming, and beginning execution. `AgentRuntime._continue_approved_action` performs the exact-once path, marks execution started before the tool call, and treats any execution exception as uncertain. Claimed/executing actions are not replayed.
- The reported cause is **unconfirmed**. The observed timing is consistent with Dashboard interaction changing foreground, but the generic adapter error does not identify whether the cause was fingerprint mismatch, selector/provider failure, read-only/disabled control, subprocess failure, or timeout.

## Minimum foreground-wait design

Add an optional, narrowly scoped foreground reacquisition phase to the approved `desktop_set_value` execution path. Keep it inside the same one-shot claimed action and do not issue a second tool call.

1. Bind the wait to the existing approved request: action ID, arguments digest, fingerprint, automation ID/name, and current approval/lifecycle/scheduler owner binding. The wait receives the original `cancel_check` from runtime; it cannot accept a new target or request.
2. Use one monotonic overall deadline (for example, 20 seconds, with a short bounded poll interval such as 250 ms). Each poll may only perform bounded foreground observation and compare the returned fingerprint to the approved fingerprint. Do not search, enumerate, activate, restore, or focus arbitrary windows. The target must independently become foreground.
3. Before each poll and immediately before allowing the existing action helper to start, check cancellation, goal still `IN_PROGRESS`, deadline/runtime budget, and live lifecycle/scheduler lease binding. Any stop, pause, cancellation, lease loss, or deadline expiry ends the wait without starting a UIA write. Lease renewal/validation must use the existing runtime callback/context; desktop must not invent owner authority.
4. Once the exact fingerprint is observed, invoke the existing helper once. Keep its independent foreground fingerprint recheck immediately before selector lookup/write, unique enabled non-password Edit requirement, and read-back verification. A foreground switch between poll and helper therefore fails closed.
5. If wait expires or is cancelled before the helper starts, distinguish this as `not_started`/approval still unexecuted only if the caller can prove execution never began; do not mark a UIA desktop action `uncertain`. The approval claim may be invalidated under its existing single-use semantics or closed as `unexecutable`; require a fresh approval/proposal after the target is unavailable. If the helper has started, any timeout, cancellation, or failure is `uncertain`, never retried.

This preserves the invariant that the approval concerns one observed window and selector. The adapter must not try to make that window foreground itself.

## Minimal fixed error taxonomy proposal

Have the PowerShell helper return a versioned, bounded machine-readable result on both success and controlled refusal, with fixed `error_code` values only. Python should validate a closed schema and persist/return only the enum, phase and `execution_started` boolean; never propagate stderr, exception text, title, selector, value, or raw UIA details.

Candidate closed codes: `foreground_mismatch`, `target_not_found_or_ambiguous`, `target_disabled`, `value_pattern_unavailable`, `target_read_only`, `readback_mismatch`, `helper_timeout`, `helper_cancelled`, `helper_start_failed`, `helper_protocol_invalid`, `helper_failed_unknown`. Map unclassified PowerShell exceptions to `helper_failed_unknown`. Separate pre-helper wait outcomes as `foreground_wait_timeout`, `foreground_wait_cancelled`, `lifecycle_stopped`, and `lease_lost`. Do not add provider exception messages to dashboard/status.

Preserve the existing critical boundary: once the durable approval state says `execution_started`, every helper error is conservative `uncertain` unless a verified success result was received and committed. Error codes diagnose; they never authorize retry. Only outcomes proven before helper start can safely avoid uncertainty.

## Files and interface impact

This is **not** a computer-control-only change. A later implementation requires a written proposal and approval for at least:

- `autonomous_ai/desktop.py`: optional bounded wait policy and closed safe error classification.
- `autonomous_ai/windows_uia_action.ps1`: structured, fixed-code protocol while preserving strict fingerprint check and single helper invocation.
- `autonomous_ai/action_approval.py`: only if a claimed approval needs a distinct terminal pre-execution cancellation state; never release an already executing action for replay.
- `autonomous_ai/runtime.py`: pass/check live cancellation and lease context during the wait; preserve stop/pause priority and uncertain recovery.
- `autonomous_ai/dashboard.py`: if presenting the sanitized error code or wait status to the operator. It must not expose raw output.
- Focused tests in `tests/test_desktop.py`, `tests/test_action_approval.py`, `tests/test_runtime.py`, and `tests/test_dashboard.py` as applicable; update `docs/project/INTERFACES.md` for the helper result/error protocol.

## Acceptance conditions

- Wrong foreground remains untouched and no focus/activation API is called; helper still rejects a changed fingerprint immediately before write.
- Correct target already foreground: one helper invocation, one SetValue, successful independent read-back.
- Target foreground becomes correct within deadline: wait polls only foreground fingerprint, then exactly one helper invocation.
- Wrong target remains foreground: bounded timeout, zero helper invocations, zero UIA writes, and no uncertain execution record if non-start is durably proven.
- Cancellation, pause/stop, goal state change, deadline, or lease loss during wait ends promptly within polling bound and causes no helper invocation.
- Foreground changes after successful poll but before helper check: helper refuses; action becomes uncertain/non-replayable according to whether helper started. No automatic second attempt.
- Helper-started failure at every stage (selector ambiguity, disabled/read-only, readback mismatch, timeout, malformed result, crash) never re-executes after process restart or repeated approval/claim calls.
- Structured result accepts only known version/codes; unknown/malformed output maps to `helper_protocol_invalid`/`helper_failed_unknown`, with no raw output persisted or surfaced.
- Existing lifecycle/scheduler owner, action ID, argument digest, goal version, exact selector, and window fingerprint remain bound throughout; tests prove one `execution_started` transition and at most one helper start.

## Known issues and limitations

- Current incident root cause is not established because helper failure classification was not retained. Do not infer that Dashboard focus change caused it.
- A foreground wait cannot guarantee the user will leave the target foreground long enough; the final helper recheck is still necessary and may conservatively fail.
- The fixture PID survival alone does not establish its window is visible, responsive, or the approved fingerprint. This proposal does not inspect or operate the live fixture.

## Cross-module impact

02/09 interface change is required. `desktop.py` needs a cancellation/lease-aware wait/result contract; runtime must supply live stop/lease checks; approval state may need a terminal pre-execution status; Dashboard may optionally show only the sanitized code. Any such interface/schema change requires approval before implementation.

## Decisions requiring approval

1. Approve a fixed maximum foreground wait (recommended 20 seconds) and polling interval.
2. Choose the exact terminal status for an approval that expires before helper start (`unexecutable` versus explicit `foreground_unavailable`) and require fresh proposal/approval.
3. Approve the closed helper error enum and whether only runtime status or Dashboard also displays it.

## Recommended next step

Have 02/09 review the proposed caller/lease and approval-state transitions, then authorize a single cross-module implementation task plus focused deterministic tests. Only after that passes should an operator schedule a new, separately confirmed WPF fixture action; the existing uncertain action remains non-replayable.
