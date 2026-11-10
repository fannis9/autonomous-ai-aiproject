# M24 Calculator Display Check — minimal fixed contract

Date: 2026-11-03 (Asia/Shanghai)
Status: contract convergence only; no code implementation approved. The M23 second-action proposal is the scope source. This document fixes the smallest read-only confirmation boundary; all fields marked **05 preflight** remain provisional until measured on the acceptance Windows host.

## Purpose and non-goals

One foreground-only, one-shot read of the displayed result in the already-open official Windows Calculator, compared exactly with the short expected integer supplied by the user. It reports what Calculator displays; it does not calculate, establish mathematical correctness, change app state, or grant desktop-write permission. No launch/activation/focus/switch, keystroke, click, submit, screenshot, history/memory read, other-window scan, model judgment, polling, or retry is allowed.

M18I approval covers `desktop_set_value` foreground wait and write only. M24 is a separate read-only confirmation seam, not an expansion of that write tool. Existing `validate_action_projection` currently admits only `desktop_set_value` and `workspace_create_note`; an M24 implementation must add a separately fixed read projection/approval path under a later implementation approval, not smuggle a new operation through either schema.

## Minimal request and confirmation binding

A single explicit foreground user request creates an ephemeral proposal with these fixed fields:

- `request_id`: canonical lowercase UUID, unique for this check.
- `operation`: literal `calculator_result_check`.
- `expected_value`: transient short plain decimal integer string (initial policy: 1–12 ASCII digits, no sign, separators, decimal point, exponent, whitespace or locale normalization).
- `target`: bound identity snapshot: app identity/version descriptor, process ID, HWND, foreground fingerprint, selector ID constant, and UIA read pattern (exact field names and identity material are **05 preflight**).
- `issued_at`, `expires_at`: short bounded confirmation lifetime (proposed 60 seconds; **05/08 preflight** may tighten based on helper timing/UI flow).

The user-facing confirmation must state “read one displayed Windows Calculator result,” show the exact expected value, and identify the currently foreground Calculator target using a safe app label plus a non-reversible target fingerprint. It is bound to `request_id`, expected-value digest and length, exact target snapshot, operation and expiry. Confirmation is single-use; edits, expiry, target/fingerprint/app-version change, or a new request invalidates it. No approval decision or result can be replayed by reusing a request ID with changed inputs.

The expected value remains only in process memory until exact comparison. Durable receipt/checkpoint/event stores only request/action/goal IDs, fixed operation and status/error codes, target fingerprint, fixed selector constant, expected/result SHA-256 digests and character lengths, attempt count, timestamps, and confirmation consumption state. Do not store either raw value, title, package path, UIA tree/control names beyond the fixed selector, helper output, stderr, exception prose, or screenshot. A current authenticated response may return the observed value solely to answer this explicit request; it is `no-store` and must not be copied into generic snapshot/status or logs.

## Target identity and one-read rule

The target must already be the foreground root at proposal and confirmation. Before helper/read: revalidate exact foreground fingerprint, PID/HWND, verified installed Calculator identity, app/version binding, and one current selector under that HWND. Perform at most one bounded UIA read of the one unique visible/enabled/non-password result element. Immediately after reading, recheck the same foreground identity and selector binding; if it changed, discard the transient value without comparison/reporting. No fallback to another control, title, nearby text, broad observer, or another window.

Fixed selector proposed by M23 is `CalculatorResults`; this remains **provisional until 05 preflight** confirms it exists uniquely on the installed acceptance build and confirms the exact Value/Text pattern, visibility/enabled semantics, app identity source and result formatting. The helper output must be a small, strict versioned schema containing only operation/status, target identity snapshot, selector constant, one bounded result string (transient only), and fixed error code. Exact helper fields, size limits, timeout and identity fields await 05 measurements; malformed/extra/oversized output fails closed.

## Result states

Persist only these fixed terminal outcomes:

- `matched`: unique bound value was read once, foreground/app/selector checks passed before and after, and raw expected string equals raw observed string byte-for-byte under the agreed encoding.
- `mismatch`: same valid one-read conditions, but exact strings differ. The authenticated response to the active request may display the observed value; durable state stores only digests/lengths.
- `could_not_verify`: target/app/selector absent, duplicate, unsupported or changed; foreground changed; timeout/cancel/restart; invalid helper result; read failure; expired/consumed confirmation; or unsupported display format. No match/mismatch comparison is claimed unless the full before/read/after check succeeded.
- `pending_confirmation`: ephemeral request awaiting the exact user confirmation; expires to `expired` without a read.
- `unexecutable`: pre-read lifecycle/scheduler/target/confirmation gate failed. Zero UIA read attempts.

A timeout or exception after the helper might have read the value is `could_not_verify` with `read_outcome=unknown`; do not retry within that confirmation. A fresh request and fresh confirmation are required. On process restart, discard transient expected/observed strings and confirmations; persist only safe terminal evidence. No action replay or implicit reconfirmation.

For initial acceptance, display formats outside a short unsigned decimal integer, empty/error display, commas, decimal point, sign, exponent, scientific/history/memory modes or locale-specific forms yield `could_not_verify`; do not parse or normalize. `matched`/`mismatch` attest the displayed string comparison only, never computation correctness.

## Lifecycle, budget, and write isolation

Require the same active lifecycle/scheduler owner/run and exact user-request binding before the read. Cancellation, stop/pause, lease loss, deadline, foreground change or expired confirmation before read means no UIA read. Recheck immediately before and after the helper call. The operation is strictly read-only and consumes **zero goal tool-call budget**; do not call `GoalManager.consume_tool_call`, `ActionApprovalService.begin_execution`, `WindowsSetValueTool`, write helper, or desktop write projection. It has no `tool_calls_used` side effect and cannot increase write authority. A later implementation must use a dedicated fixed read executor/receipt with one-shot claim/consume semantics, not treat the read as an approved `Tool.execute` write action. If current runtime cannot bind a read-only action without entering write execution/budget semantics, stop and return to controller rather than bypassing approval invariants.

There remains a separate typed user confirmation before the read. It must be bound atomically to request/target/expected digest and current lifecycle/scheduler snapshots. M18I's 20-second foreground wait semantics may inspire cancellation checks, but M24 does not wait for or activate Calculator: if not foreground at read gate, fail and request a fresh user action. No background waiting loop.

## Data boundary and verification evidence

Only one fixed bounded target fingerprint and safe hashes/lengths may persist. The observed raw value exists only long enough to compare and answer the current request, then is discarded. Events/status expose fixed codes and digest/length evidence, never raw UIA or request values. A decision receipt or `approval accepted` is not success evidence. Success evidence is a completed one-read receipt with `matched` or `mismatch`, exact target binding, pre/post foreground checks, selector uniqueness, and one attempt. `could_not_verify` never turns into match based on a later observation.

## Fields 05 must measure before this contract can be frozen

1. Installed Calculator identity method: package family/name or executable/process signature, reliable version/build descriptor, and how process ID/HWND is tied to that identity without a title-only check.
2. Whether `AutomationId=CalculatorResults` is present exactly once under the foreground HWND on the target OS/build, and the exact accessible pattern/property containing the displayed value (`ValuePattern`, `TextPattern`, or other); visibility/enabled semantics and provider quirks.
3. Actual value formatting for the acceptance integer scenario (including leading/trailing whitespace, Unicode digits, separators, error/empty states) and a strict bounded result-character ceiling. Do not broaden accepted formats based on speculation.
4. Exact foreground fingerprint input/algorithm already used by this checkout and whether it binds HWND/PID robustly across reuse; safe non-reversible value for confirmation display.
5. Dedicated helper protocol fields/version, maximum stdout/result bytes, read timeout, cancellation behavior and whether timeout can occur after the read. Confirm no unrelated UIA values escape helper.
6. Confirmation TTL needed for the real Web flow and safe failure/status mapping. Proposed 60 seconds is provisional.

05 preflight is read-only, one known disposable calculation, and must not inspect/replay the historical uncertain M18 action. Until those observations are recorded, selector/app/value-protocol details above are proposals, not frozen implementation facts.

## Ownership and current decision

- **01:** owns this fixed cross-module contract text and reviews safe persistence/authorization boundary.
- **05:** measures the six preflight items and reports only app/build identity, selector/pattern, bounds and fixed error behavior; no broad tree dumps or raw values in handoff.
- **02:** later implementation owner for one-shot request/confirmation binding, receipt, lifecycle checks, zero-tool-budget seam and no-replay state machine, only after explicit implementation approval.
- **08:** later Web confirmation and transient result rendering, only after 05 fields and 02 interface are stable.
- **00:** must separately approve code implementation and the one real acceptance. This handoff authorizes neither.

## Handoff summary

Goal: converge a minimal fixed contract for one read-only, one-shot, foreground Windows Calculator display comparison. Modified file: `docs/handoffs/m24-calculator-contract.md` only. Interface changes: none; code implementation not approved. Verification: read-only inspection of repository rules, M23 calculator proposal, M18I approval/review, current action approval/projection/runtime/desktop boundaries; no tests, services, Calculator app or UIA reads. Known limits: app identity, selector/value pattern, result bounds and helper protocol remain for 05 preflight. Cross-module impact if later approved: 01/02/05/08. Decision needed: 05 must report measured fields; 00 then freezes any remaining details and separately authorizes implementation. Recommended next step: 05 technical preflight only.
