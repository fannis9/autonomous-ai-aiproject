# M24 — Windows Calculator read-only technical preflight

- Date: 2026-11-03 (Asia/Shanghai)
- Owner: Module 05 — computer control
- Status: partial static preflight; live installed-app/UIA verification blocked
- Scope: determine a safe Calculator process/package identity method, available foreground binding, and evidence for `AutomationId=CalculatorResults` without launching, activating, switching to, or writing to Calculator

## Result

This environment did not expose a usable interactive foreground HWND to the PowerShell probe (`GetForegroundWindow` returned `0x0`), and current-user package/process/start-menu queries returned no Calculator entries. The all-users package query was denied. I therefore did **not** read UIA from any window, did not start Calculator, and cannot establish whether Calculator is installed for the interactive user or whether its result control is exposed by the installed build.

The selector is supported by current upstream Microsoft Calculator source: its XAML sets `AutomationId="CalculatorResults"` on the result display and binds the displayed result to `DisplayValue`. This is static source evidence only; it does not prove what the installed version exposes through UI Automation. [Microsoft Calculator `Calculator.xaml`](https://github.com/microsoft/calculator/blob/main/src/Calculator/Views/Calculator.xaml)

## Repository and implementation evidence

- Read `AGENTS.md`: preserve dirty work, do not replay uncertain actions, modify only the authorized handoff, and for documentation-only work run a whitespace check and scope review.
- Read `docs/handoffs/m23-second-action-proposal.md`: M24 is a read-only Calculator result check proposal; no implementation approval or new action permission is implied.
- Read `autonomous_ai/desktop.py`, `autonomous_ai/windows_uia.ps1`, `autonomous_ai/windows_uia_action.ps1`, and relevant portions of `tests/test_desktop.py`.
- Existing foreground fingerprint is `sha256(f"{process_id}:{window_handle}:{window_title}")[:16]`, from `DesktopObservation.window_fingerprint` in `desktop.py`. The current foreground observer gets HWND, PID and title via Win32, then queries that HWND's UIA subtree. This fingerprint binds one observed window instance for the current check; it does **not** authenticate the process/package by itself.
- Existing `windows_uia.ps1` walks a bounded raw-view subtree and may read `TextPattern`, `ValuePattern`, or control names for many elements. Its password handling is protective, but using the broad observer verbatim would read more than the proposed Calculator result. The action helper `windows_uia_action.ps1` is a write helper and must not be used for this read-only task.
- Existing runtime safe action projection currently covers `desktop_set_value` and `workspace_create_note`; M18I approval covers only the existing desktop write flow. No current approval grants this proposed Calculator read.

## Local checks performed

All PowerShell/package/process checks were read-only. No Calculator process was launched and no window activation/focus/input API was called.

| Command/check | Observed result |
|---|---|
| `Get-AppxPackage -Name Microsoft.WindowsCalculator -ErrorAction SilentlyContinue | Select-Object Name,PackageFullName,Version,InstallLocation,Status,PackageFamilyName | Format-List` | No package rows returned for the current user. |
| `Get-Process -Name CalculatorApp -ErrorAction SilentlyContinue | Select-Object Id,ProcessName,Path,MainWindowHandle,MainWindowTitle | Format-List` | No process rows returned. |
| `Get-StartApps | Where-Object { $_.Name -match 'Calculator' -or $_.AppID -match 'WindowsCalculator' } | Select-Object Name,AppID | Format-List` | No matching Start Apps rows returned. |
| `Get-AppxPackage -AllUsers -Name Microsoft.WindowsCalculator -ErrorAction SilentlyContinue | Select-Object Name,PackageFullName,Version,InstallLocation,Status,PackageFamilyName | Format-List` | `Access denied`; no all-user install conclusion is possible. |
| Read-only Win32 foreground probe using `GetForegroundWindow` and `GetWindowThreadProcessId` from a child `pwsh` process | HWND `0x0`, PID `0`, process resolved as `Idle`; this execution host did not provide a usable foreground window. It is not evidence about the user's visible Calculator state. |
| Initial foreground probe attempt | Invalid: PowerShell's automatic read-only `$PID` variable was accidentally reused. The result was discarded; a corrected probe then returned HWND `0x0`. |

The Windows API documents that `GetForegroundWindow` may return `NULL` in some circumstances. `GetWindowThreadProcessId` maps a nonzero HWND to its creating PID. For package identity, Windows provides `GetPackageFamilyNameFromToken`; it returns `APPMODEL_ERROR_NO_PACKAGE` for a token without package identity. These are suitable read-only primitives for a later interactive preflight, not evidence that they were exercised against Calculator here. [GetForegroundWindow](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getforegroundwindow), [GetWindowThreadProcessId](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getwindowthreadprocessid), [GetPackageFamilyNameFromToken](https://learn.microsoft.com/en-us/windows/win32/api/appmodel/nf-appmodel-getpackagefamilynamefromtoken)

## Identity and foreground binding recommendation

For a future authorized preflight, require the user to bring the intended Calculator window to the foreground themselves. Sample only the current HWND. If it is null, stop with `foreground_unavailable`; do not search windows, launch an app, or wait by polling.

Bind the sample with the existing foreground fingerprint (PID, HWND, title digest) and independently validate the foreground process package family from its process token. Compare that package family with the current-user registered Calculator package's `PackageFamilyName` returned by `Get-AppxPackage -Name Microsoft.WindowsCalculator`. Resolve the registered package in that user's context; do not rely on a guessed install path, executable filename, or window title as the sole app identity. If package registration, process token/package identity, access, or equality cannot be established, return a fixed identity error and do not query UIA. Recheck the same foreground HWND/PID/fingerprint after the one UIA read; any change discards the value.

This is a proposed verification method only. The package registration lookup and process-token package identity comparison were not executable against a Calculator installation in this run. `Get-AppxPackage -AllUsers` access denial means the check must run in the target interactive user's context rather than being bypassed with elevated access.

## `CalculatorResults` feasibility

Static evidence: current upstream XAML contains a `Results` element with `AutomationId="CalculatorResults"`; the result is bound from `ViewModel.DisplayValue`, and an adjacent expression element uses `CalculatorExpression`. That supports the selector as a candidate for a narrowly scoped check.

Not established locally:

- Whether a Calculator package exists for the interactive user and which version is installed.
- Whether that version exposes the result as `ControlType.Text`, `Name`, `TextPattern`, `ValuePattern`, or a different UIA representation.
- Whether exactly one visible matching AutomationId exists across Standard mode and the tested window state.
- Whether the helper can read the value without traversing or returning unrelated UIA elements.

Therefore, M24 did not claim a successful selector read. An operator-present check is required: the user manually foregrounds Calculator with a disposable known display, then a separately approved read-only diagnostic queries only that HWND's matching selector and reports sanitized metadata. If the selector is absent/duplicated or the value pattern is unclear, stop and return the actual bounded UIA metadata to the controller without broadening to screenshot, other controls, or app activation.

## Proposed fixed protocol (not implemented)

Use a dedicated read-only helper path, not `windows_uia_action.ps1` and not the existing whole-window observer. A closed success schema could be:

```json
{
  "protocol_version": 1,
  "status": "ok",
  "operation": "read_calculator_result",
  "window_fingerprint": "<16 lowercase hex>",
  "package_family_match": true,
  "automation_id": "CalculatorResults",
  "match_count": 1,
  "value_source": "name|text_pattern|value_pattern",
  "display_value": "<bounded transient value>"
}
```

The `display_value` should be bounded (for the proposed first integer-only scenario, at most 32 characters), decoded and compared in memory against the exact user-provided expected value, returned only to that explicit caller, and never persisted. Durable status, approval projection and logs should contain only operation/action IDs, fingerprint, fixed outcome/error code, value SHA-256 and character count, and safe timestamps. The helper must emit no unrelated element text, title, paths, exception prose or stderr in the protocol.

Candidate closed error codes:

- `foreground_unavailable`
- `foreground_mismatch`
- `app_identity_unavailable`
- `app_identity_mismatch`
- `selector_missing`
- `selector_ambiguous`
- `result_pattern_unavailable`
- `result_value_invalid`
- `foreground_changed`
- `helper_timeout`
- `helper_protocol_invalid`
- `helper_failed_unknown`

Require an exact top-level key set and exact scalar types, reject unknown codes/extra fields, and map malformed helper output to `helper_protocol_invalid`. Error detail, raw output and observed value must not enter durable state. A repeated read would be harmless to Calculator state but should not occur automatically under a consumed confirmation; a retry requires a fresh user request/confirmation.

## Stop behavior and blocked evidence

- If the foreground HWND is null, not Calculator, or cannot be package-authenticated: stop before UIA.
- If the one exact AutomationId match is missing, ambiguous, unavailable, hidden, disabled, or unreadable: report `could_not_verify`; do not substitute another control.
- If the foreground identity changes during the read or helper protocol is uncertain: discard the transient value, return a fixed failure, and do not auto-repeat.
- No application is opened, focused, restored, clicked, typed into, or modified by this preflight.
- No earlier M18/M18H uncertain desktop action was queried, replayed, resolved, or changed.

## Next step

The blocker is lack of an interactive foreground window and lack of current-user Calculator registration evidence. Ask the operator to manually open/foreground Calculator and authorize a new read-only technical preflight. In that user-owned session, first confirm current-user package identity and current foreground HWND/PID/package family. Only if they match should a dedicated bounded UIA diagnostic read the unique `CalculatorResults` element once. Do not add a runtime tool, approval projection, route, persistence field, helper change, or interface contract until 00 separately approves implementation.

## Handoff summary

Goal/scope: read-only M24 technical preflight for Calculator identity, foreground binding, and selector feasibility. Modified file: `docs/handoffs/m24-calculator-preflight.md` only. Interface changes: none. Verification performed: repository/rules/code inspection; current-user package/process/Start Apps queries; one corrected foreground API sample; upstream Microsoft Calculator source and Microsoft Learn API documentation review. No tests, Calculator launch, UIA tree query, service operation or write occurred. Known issue: real installed app and UIA selector cannot be verified in this noninteractive context; all-user package query was denied. Cross-module impact: documentation only; any future implementation would require 01/02/05/08 review. Decision needed: controller to authorize a user-present interactive read-only preflight before deciding implementation. Recommended next step: operator foregrounds Calculator manually and starts a newly approved diagnostic; stop on any identity or selector ambiguity.
