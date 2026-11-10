# M18I Independent Integration Review

Date: 2026-11-02
Verdict: **ACCEPT WITH CONDITIONS** — M18I implementation integration only; no live WPF action or overall M18 completion is accepted by this review.

## Scope and evidence

Read-only review of `docs/project/M18I_FOREGROUND_HANDOFF_APPROVAL.md`, the M18I 02/05/09 handoffs, current approval/runtime/desktop/Dashboard code, and focused test cases. The controller reports 115 focused desktop/approval/runtime/scheduler/store/Dashboard and JavaScript behavior checks passed. This reviewer did not rerun them, as requested. No service, desktop, or approval action was started.

The approved boundary is precise: a claimed approved action may wait at most 20 seconds for its already approved fingerprint to become foreground; waiting may not activate a window, invoke the action helper, or spend tool-call budget. A safe wait checkpoint is permitted. A pre-execution failure invalidates the claim and requires a fresh proposal/approval; any failure after `begin_execution` is uncertain and unreplayed.

## Findings

- **Wait ordering and zero external effect:** `AgentRuntime._continue_approved_action` first records the durable one-time claim, then writes the safe `waiting_for_target` status/checkpoint and calls the public `wait_for_target` seam before `consume_tool_call`, the `prepared` action checkpoint, and `begin_execution` ([runtime.py](/E:/codexworkspace/aiproject/autonomous_ai/runtime.py:365)). These approval/runtime status writes are permitted; there is no helper/desktop write and no tool-budget consumption while waiting. Timeout, cancellation, lost binding, or missing wait method closes the claim as unexecutable. The tests `test_foreground_timeout_invalidates_before_budget_or_execution`, `test_missing_public_wait_method_fails_closed_without_adapter_fallback`, `test_lease_loss_during_foreground_wait_is_unexecutable`, and `test_cancellation_during_foreground_wait_is_unexecutable` assert zero tool calls and unchanged tool budget.
- **Read-only foreground wait and final target check:** `WindowsUIAAdapter.wait_for_target` validates the original arguments, caps the monotonic wait at 20 seconds, samples only the current foreground fingerprint, and checks cancellation before/after a matching sample ([desktop.py](/E:/codexworkspace/aiproject/autonomous_ai/desktop.py:220)). It does not enumerate or activate windows or start the write helper. A foreground switch after a matching sample remains protected by the helper's own immediate fingerprint/selector validation before `SetValue`.
- **Live control and leases:** the wait callback checks the goal state, stop/cancel callback, runtime/deadline, and `ActionApprovalService.binding_is_active`; that method verifies the proposal status/binding plus current lifecycle/scheduler controls and unexpired owners. The final `begin_execution` performs a durable checked transition immediately before the helper path. Pause/stop or lease loss before execution fails closed. After execution may have begun, failures become uncertain rather than retryable.
- **One-shot execution and replay:** the in-memory tool/arguments are digest-checked at claim; the approved continuation bypasses observe/plan. `begin_execution` moves `claimed` to `executing`; verified completion consumes the proposal, while exception or verification/commit ambiguity becomes uncertain. Tests cover exact continuation without re-observation/replanning, lost arguments, lost claim, and post-begin failure. Denial is terminal and makes no tool call; identical decisions replay only a receipt.
- **Inline confirmation and safe status:** the M18I Dashboard handoff keeps the existing page-inline typed confirmation and single-submit guard. `recent_action_outcomes` is a bounded, fixed-field projection validated against the matching proposal/binding; it contains IDs, hashes, approved fingerprint, fixed statuses/error codes and safe timestamps, not arguments, selectors, observations, or helper text ([dashboard.py](/E:/codexworkspace/aiproject/autonomous_ai/dashboard.py:253)). Unit and CJS behavior tests cover the outcome projection, text-only rendering, confirmation mismatch/cancel, exact binding and duplicate submit.
- **Helper error protocol:** the PowerShell helper returns a versioned fixed-code envelope; Python validates its schema and allowlist, maps unknown values to `helper_failed_unknown`, and does not propagate stderr/exception text. Tests cover known and malicious error codes, malformed/extra response fields, and no raw output leakage.
- **Prior selector-persistence concern:** the current checkout now stores `automation_id_sha256`, not the raw Automation ID, in prepared state/events. `test_prepared_verified_and_uncertain_states_do_not_store_user_value` uses sentinels for Automation ID, accessible name and action value and asserts none are persisted. This closes the earlier M18E review finding in the current tree.

## Conditions and boundary

1. Keep the acceptance scoped to implementation and focused integration evidence. The controller approval explicitly says it is not completion evidence; the M18I handoffs report no real UIA/helper execution.
2. A later live WPF check must use a fresh proposal and explicit page-inline confirmation against an isolated fixture. Do not replay the earlier uncertain action. If the target does not return within the bound, control/lease changes, the helper reports an error, or read-back is uncertain, stop and retain the fixed status/code; never retry automatically.
3. Before declaring the real foreground handoff operational, record only non-content evidence: fixture/action IDs, safe projection hashes, waiting and final statuses, zero helper calls on timeout/cancel/lease-loss cases, exactly one helper call and independent read-back on the positive case, final lease/stop state, and privacy scan result. Do not retain window title, observation, prompt/response, selector/name/value, stderr, or credentials.

## Handoff

- Goal/scope: independent integration review of M18I foreground waiting and safe action outcome projection.
- Modified files: only `docs/handoffs/m18i-integration-review.md`.
- Interface changes: none.
- Verification performed: read-only code/test/handoff inspection; no tests or services run. `git diff --check` and final scope review are required for this new document.
- Known limits: no live WPF/helper behavior was exercised here; the controller-reported 115 checks were not independently reproduced.
- Cross-module impact: 02 runtime/approval, 05 desktop/helper, and 09 Dashboard only.
- Decisions needing approval: none for this review. A later live action still requires the separately approved fresh explicit confirmation.
- Recommended next step: retain the focused integration evidence, then schedule a fresh isolated WPF fixture run under the existing approval gate; stop on any uncertain outcome.
