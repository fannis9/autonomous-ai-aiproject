# M18I runtime foreground wait implementation handoff

Date: 2026-11-02

## Goal and scope

Integrate the approved bounded foreground reacquisition wait into the approved `desktop_set_value` continuation. Runtime waits after the one-time claim and before tool-budget reservation and `begin_execution`. It does not activate or manipulate windows, change targets, replay an action, or bypass the inline confirmation.

## Modified files

- `autonomous_ai/runtime.py`: bounded 20-second wait, safe waiting checkpoint, runtime/cancellation/deadline and approval-binding callback, and pre-execution invalidation.
- `autonomous_ai/action_approval.py`: public fail-closed `binding_is_active(action_id)` for runtime cancellation checks.
- `tests/test_action_approval.py`: focused success, timeout, cancellation, and lease-loss coverage.
- `docs/project/INTERFACES.md`: runtime/approval/desktop contract.
- This handoff.

## Interface and persistence changes

The runtime calls only the approved tool's public `wait_for_target(arguments, *, timeout_seconds, cancel_check)` method with a 20-second maximum and passes no target other than the original in-memory approved arguments. A missing method fails closed with `foreground_wait_unavailable`; runtime does not reach through the tool to its adapter. The public wrapper is now present in the shared `desktop.py` checkout and delegates to the read-only adapter poll. The wait callback checks goal still in progress, runtime/deadline/cancel signals, plus the durable approval binding and lifecycle/scheduler live leases. The action checkpoint exposes only action ID, fixed tool name, argument hash, cycle, UTC wait start/deadline, and a fixed error code. During execution, the only persisted desktop failure details are codes in the closed `DESKTOP_FAILURE_CODES` set; unrecognized/malicious values map to `helper_failed_unknown`, and exception/stderr text is excluded. No schema migration or dashboard change is included. `binding_is_active` returns only a boolean and does not expose lease data or grant desktop lease authority.

If the target is unavailable, cancellation occurs, or the binding becomes inactive before execution begins, the claimed action becomes `unexecutable`, is returned to approval waiting, and requires a fresh proposal/confirmation. The tool-call budget remains unchanged. Once execution begins, existing uncertain/non-replay behavior remains in force.

## Verification

Focused verification: `python -m py_compile autonomous_ai/action_approval.py autonomous_ai/runtime.py tests/test_action_approval.py tests/test_runtime.py` passed. `python -m unittest tests.test_action_approval tests.test_runtime tests.test_scheduler tests.test_store -q` passed 55/55 in 3.486s. `git diff --check` passed. No full suite, live desktop interaction, service launch, or old-action replay is part of this task.

## Known issues and cross-module impact

The public wrapper appeared in the shared checkout during this task; this module's focused tests use deterministic fake implementations and do not perform live UIA validation. The wrapper's foreground sampling must remain read-only, bounded, non-activating, and keep the helper's final foreground fingerprint check. Dashboard ownership remains separate and no dashboard files were changed. A new real WPF execution still requires a fresh explicit confirmation.

## Decisions needing approval

None for the runtime slice; the 20-second maximum and fail-closed transition were approved in `docs/project/M18I_FOREGROUND_HANDOFF_APPROVAL.md`.

## Recommended next step

Review the combined 02/05 diff and retain the focused test evidence. Keep the uncertain prior action untouched; any live validation must use a newly proposed and explicitly confirmed action.
