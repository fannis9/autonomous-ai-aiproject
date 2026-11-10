# M23 proposal — verify a displayed Windows Calculator result

- Date: 2026-11-03
- Status: proposal for Module 00 decision; no implementation approval implied
- Owner: Module 05, with 01/02/08 review for the approval and operator interface
- Scope: one read-only verification of one explicitly identified result in the current foreground Windows Calculator window

## Why this is a useful next action

Stage 2 calls for independently verifiable tasks in real applications. The current desktop path can identify the foreground window, perform a bounded UI Automation read, fingerprint that window, and redact password controls. It can write one uniquely identified Edit field only through a distinct individually approved action; this proposal adds no write, click, keystroke, activation, or submit behavior.

The user value is a simple check after the user has already performed a calculation: ask the assistant to confirm that the result visible in Calculator matches an expected value the user supplies. This is distinct from summarizing a file and is immediately verifiable by comparing the exact approved UIA result value with the expected value. It verifies what Calculator displays; it does not independently prove the mathematical correctness of Calculator or its engine.

The upstream Microsoft Calculator XAML currently assigns `AutomationId="CalculatorResults"` to its result display. That gives the proposal a concrete selector to validate against the installed app at runtime, while still failing closed if a different version or mode does not expose exactly one matching result element. [Microsoft Calculator source](https://github.com/microsoft/calculator/blob/main/src/Calculator/Views/Calculator.xaml)

M18I remains scoped accurately: its 115 focused checks and integration review establish code-level wait/approval behavior, not a successful live WPF write. The prior action is uncertain, its cause remains unconfirmed, and it is not involved in this proposal. Nothing here replays, resolves, or inspects that old action.

## Concrete user task

The user manually enters a simple expression in the official Windows Calculator, leaves Calculator in the foreground, and asks: “Check that Calculator currently displays 42.” The assistant performs one read-only observation and reports one of:

- **Matched:** the exact unique result display in the exact foreground Calculator window reads `42`.
- **Mismatch:** a unique display was read, but its value does not exactly equal the user-supplied expected value; report only the bounded observed result to the requesting user.
- **Could not verify:** the window, app identity, selector, value, or foreground state was missing, ambiguous, changed, unsupported, or timed out. Do not infer a match.

For the first acceptance, restrict values to a short plain decimal integer with no locale-dependent separators, sign, decimal point, history, memory or scientific modes. Expand formats only after a separate reviewed acceptance. The action does not change Calculator state.

## Exact inputs, permission, and target binding

1. The user explicitly requests this one verification and supplies the expected display value. No background observation or polling is started by this action.
2. The user brings the intended Calculator window to the foreground. The action must not launch, activate, restore, focus, or switch windows.
3. The confirmation names the operation (read one Calculator result), expected value, and identified foreground target. A separate exact per-action confirmation is required before reading. The expected value is held transiently for comparison; persistent state/events retain only its digest and character count.
4. Bind the request to the foreground fingerprint already used by the desktop flow (PID, HWND and title digest) and verify the foreground process image/package identity is the installed Microsoft Calculator. Do not trust a title alone. This proposal does not prescribe a package path until 05 verifies the installed-app identity method on the target Windows versions.
5. From the exact foreground HWND, search only its bounded UIA subtree for `AutomationId=CalculatorResults`. Require exactly one visible, enabled, non-password result element with the expected Text/Value read pattern. Require the selector to remain within the same foreground root and recheck the fingerprint immediately before and after reading. Do not enumerate other windows or capture their content.
6. Return the result value only to the current explicit request for the comparison/report. Durable checkpoints, events, approval projection and Dashboard status contain only fixed operation/status, action and goal IDs, fingerprint, selector constant, expected/result digests and lengths, timestamp, and fixed error code. Never persist the expected or observed value, full UIA tree, window title, unrelated control names, screenshot, helper stdout/stderr, or exception prose.

The current `WindowsUIAObserver` walks a bounded foreground UIA tree and collects text/ValuePattern data. Reusing that broad observer verbatim for this action would read more UI than necessary. Implementation should add a narrowly scoped result read on the exact foreground root (or an equivalent strict filter) and prove that only the `CalculatorResults` value leaves the helper. It must not widen `desktop_set_value` or route this action through a write helper.

## Independent verification and uniqueness

The target is uniquely identified by the current foreground fingerprint, verified Calculator process/package identity, and exactly one matching `CalculatorResults` element under that HWND. The action is one read, no more than once per fresh confirmation. The verifier compares the exact UIA value returned by the helper with the exact expected value in volatile memory; it computes no answer and asks no model to judge a match.

Success evidence requires a durable `verified_match` status with action ID and result digest/length, and a fresh read-only inspection of the same foreground target showing the same value during the verification operation. The user-facing report may show the value they asked to check. A confirmation receipt alone, title match, stale observation, model claim, or ambiguous selector is not success evidence.

## Stop, failure, and uncertainty behavior

- If the target is not already foreground, cancellation is requested, the action deadline expires, or the approval/goal/lifecycle binding changes before reading, stop with a fixed pre-execution status and perform zero UIA reads. Ask the user to bring the intended Calculator window forward and create a fresh request/confirmation.
- If app identity or `CalculatorResults` is absent, duplicated, hidden, disabled, password-marked, unsupported, or not readable, return `could_not_verify` with a fixed error code. Never broaden to a nearby text element, title scraping, screenshot, another window, or a write action.
- If the foreground fingerprint changes before or after the read, discard the captured value and return `could_not_verify`; do not compare or publish stale data.
- If helper output is malformed, oversized, timed out, or throws after the read may have occurred, report `could_not_verify`/unknown read outcome with no raw helper output. Because the operation is read-only there is no external mutation to retry, but do not auto-repeat inside the same approval; any repeat needs a fresh user request and confirmation.
- If the app displays an error, empty value, or formatting outside the initial integer contract, do not normalize heuristically. Return `could_not_verify` and show the user a fixed reason.
- If process restart occurs before the result is verified, do not restore the transient value or approval arguments. Require a new request and fresh read. No action is replayed after an uncertain helper outcome.

## Approval and module boundary

This proposal is not already authorized by M18I. Current approval projection allowlists `desktop_set_value` and `workspace_create_note`; it does not approve a new read operation. Before coding, Module 00 must approve this proposal, and 01/02/05/08 must agree whether to add one fixed `desktop_read_calculator_result` allowlisted action or a separately reviewed read-only confirmation seam. The choice must preserve exact goal/action binding, single-use confirmation, lifecycle/scheduler checks, bounded status projection, and fail-closed behavior. Update `docs/project/INTERFACES.md` only as part of that approved implementation task.

## Files and owners if approved

- **05 Computer control:** own the narrow UIA helper/adapter path and focused desktop tests, likely in `autonomous_ai/desktop.py`, a new dedicated PowerShell helper or a strictly scoped helper mode. Preserve the existing `desktop_set_value` helper semantics and ownership boundary.
- **02 Runtime/persistence/approval:** own any approved action binding, confirmation consumption, fixed checkpoint/error fields, lifecycle/lease gate and no-replay path in runtime/approval code and tests.
- **01 Architecture:** review the read scope, safe projection and data handling before implementation.
- **08 Safety/integration/Dashboard:** own confirmation and outcome display if exposed through the Dashboard, with UI/API security tests; never show it as a write or confuse approval with successful verification.
- **Controller:** approve the proposal and later own one real acceptance run and evidence handoff. No shared code/contracts are changed by this proposal.

No file-summary implementation, browser file upload, or any change to the separate `desktop-assistant` repository is included.

## One real acceptance scenario

On a Windows machine with the official Calculator installed, the operator manually enters `6 × 7`, confirms Calculator is the foreground window, and requests a check against `42`. After fresh exact confirmation, the implementation reads only the unique `CalculatorResults` value and reports a match. Independently inspect the action record for one read attempt, `verified_match`, exact foreground fingerprint binding, result digest/length and no raw value in durable state/events/status. Then repeat with expected value `41` and verify a mismatch without any app state change. A negative case switches foreground or duplicates/removes the selector before the read; it must yield `could_not_verify`, no comparison result, no window activation, no other-window read, and no automatic retry. Record app/version identity, safe action IDs, statuses, hashes, and counts only. Do not record full UIA trees, unrelated window text, raw errors, or the previously uncertain M18 action's data.

This acceptance proves only a read of one displayed result on the tested Windows Calculator build. It does not prove arithmetic correctness, broader application coverage, compatibility with future Calculator versions, general screen understanding, or write permission.

## Implementation slices after approval

1. **05 technical preflight:** verify the installed app identity and UIA selector on the acceptance host using a disposable known calculation; determine whether a dedicated helper is required. Keep this read-only and do not touch the old uncertain action.
2. **01/02/05 contract review:** settle the fixed argument schema, exact action approval binding, helper result schema, closed error enum, privacy projection and single-use/restart semantics. If current architecture cannot bind it cleanly, return to 00 with that seam rather than bypassing approval.
3. **05 implementation:** add the restricted foreground-root selector/read and bounded fixed-schema result. Add focused tests for unique/missing/duplicate selector, app mismatch, foreground switch, malformed output, timeout, cancellation and no unrelated UIA value extraction.
4. **02/08 integration:** wire the one-shot read into the approved runtime/confirmation/status surface; verify no tool write budget or desktop write path is invoked, and no raw values enter durable or dashboard surfaces.
5. **08/00 acceptance:** review the final diff, run focused module checks, execute the single real scenario and negative cases under fresh approvals, then write a controller integration record with limits.

## Alternative design retained — browser-selected file summary

The earlier M23 draft proposed summarizing one user-selected local `.txt`/`.md` file through the M22 workflow. Module 00 has clarified that standard Web `<input type=file>` gives the page the selected bytes and basename, not a trustworthy local path, volume serial or file ID. The original proposal's native-path and file-ID assumptions therefore do not fit the current Dashboard architecture. Module 00 selected a browser-byte-upload source design for file summarization; that is outside this 05 task and is not implemented here. This section retains the earlier design context as an alternative record only; it does not request implementation of the path-based approach or change shared code/contracts.

## Handoff summary

Goal: propose one independently verifiable read-only real-app task adjacent to existing Windows UIA, checking one displayed Windows Calculator result. Modified file: this handoff only. Interface changes: none. Verification: read-only inspection of `AGENTS.md`, current scoped git status, desktop observer/action/helper code, M18I approval and integration review, and M18H uncertain-outcome record; Microsoft Calculator's upstream source was consulted for its `CalculatorResults` AutomationId. No tests, app launch, UIA read, service operation or old-action inspection/replay was performed. Known limits: app package identity, selector behavior and helper output are proposals pending a safe technical preflight; visible result matching does not establish arithmetic correctness. Cross-module impact if approved: 01, 02, 05 and 08. Decision needed: Module 00 approval before implementation. Recommended next step: 00 review the fixed read-only scope and choose the approval seam; then authorize only the bounded 05 technical preflight.
