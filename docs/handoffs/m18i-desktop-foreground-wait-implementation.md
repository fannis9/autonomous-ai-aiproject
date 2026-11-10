# Handoff: M18I-05 desktop foreground wait and safe helper errors

- Date: 2026-11-02
- Owner/module: 05 — Computer control
- Status: delivered

## Goal and scope

Implement the approved bounded wait for an already approved target window and a versioned fixed-code PowerShell helper failure envelope. Preserve the final helper fingerprint check, selector matching, independent value verification and no-replay behavior. No runtime, action-approval, Dashboard or interface registry files were modified. No service, real desktop operation or replay was performed.

## Modified files

- `autonomous_ai/desktop.py`
- `autonomous_ai/windows_uia_action.ps1`
- `tests/test_desktop.py`
- `docs/handoffs/m18i-desktop-foreground-wait-implementation.md`

## Interface changes

- Added `WindowsSetValueTool.wait_for_target(arguments, *, timeout_seconds, cancel_check) -> bool`. It validates the exact existing `desktop_set_value` schema, caps wait at 20 seconds, uses short bounded foreground-only samples, returns true only for the bound window fingerprint, and false on timeout. Cancellation or a broken callback raises `ObservationError(error_code="helper_cancelled")`. It does not write observations, enumerate/activate/focus windows, invoke the action helper or perform an action.
- The public tool method delegates to the adapter's same-named implementation after validating arguments; runtime does not need to reach through the tool to its adapter.
- Added `ObservationError.error_code` with a closed `DESKTOP_FAILURE_CODES` allowlist. Unknown codes normalize to `helper_failed_unknown`; exception messages contain only fixed generic text.
- `windows_uia_action.ps1` now emits a version-1 base64 JSON envelope on success and controlled failure. Error envelopes contain only `protocol_version`, `status`, and a fixed `error_code`; no stderr or raw PowerShell exception text is propagated. Python bounds and validates the envelope and rejects unknown/malformed codes. Existing legacy success fixtures without `protocol_version` remain accepted; newly versioned successes require `status="success"`.
- 02 may call the wait after claim and before tool-budget reservation / `begin_execution`, with its existing live control/lease callback, then execute once only on true. The helper still verifies the foreground fingerprint immediately before target lookup/write. A false wait must invalidate/close the claim as pre-execution unexecutable without consuming tool budget; this caller integration was not part of this module task.

## Verification performed

- `python -m unittest tests.test_desktop -v` using the configured bundled Python — **PASS**, 21 tests.
- `python -m py_compile autonomous_ai/desktop.py tests/test_desktop.py` — **PASS**.
- `git diff --check` — **PASS**, exit code 0. Git reports LF-to-CRLF normalization warnings for existing working-tree files; no whitespace errors.
- No full suite, service, real UIA helper, or desktop action was run.

Focused coverage includes matching fingerprint, wrong-window timeout, immediate cancellation, approved foreground helper error mapping, malicious unknown error code normalization, stderr/value secrecy, and existing one-shot verification/no-retry cases.

## Known issues and limitations

- Wait cancellation is checked before and after each read-only foreground sample. Each sample has a short subprocess timeout, so cancellation latency is bounded by that sample duration plus polling overhead, not instantaneous.
- A foreground switch after a successful wait sample is still rejected by the helper's final fingerprint check. Because the helper has started, its result remains uncertain and must not be replayed.
- The code and tests do not establish real WPF behavior. A new real fixture action requires fresh explicit approval as stated by the controller approval.
- Caller-side runtime/approval integration is required before this method changes end-to-end behavior.

## Cross-module impact

02 runtime/approval must call `wait_for_target` before reserving the tool call and before `begin_execution`; it must pass a callback that continuously validates goal/control/deadline and live lifecycle/scheduler binding. False/exception outcomes before helper start must close the claim as unexecutable without tool-budget consumption. After `begin_execution`, existing uncertain/no-replay semantics remain. 09 may surface only the bounded status and fixed error code; it must not expose helper stderr or raw arguments.

## Decisions requiring approval

None beyond the existing controller approval. Runtime call ordering and Dashboard presentation remain owned by 02 and 09.

## Recommended next step

02 should integrate the wait in the approved order, add caller-side tests for timeout/stop/lease loss with zero budget use and zero helper calls, and keep repeated approvals/claims non-replayable. 09 may then separately present the safe waiting/error status. Only after both integrations pass should a new WPF action be considered with fresh explicit user approval.

## Follow-up correction: lightweight fingerprint sampling and strict success schema

The initial implementation used a fresh PowerShell/UIA observer with a 0.5-second timeout on every poll. Independent read-only evidence showed this cold-start bound was too short on this host. The wait now samples only the current foreground HWND through `GetForegroundWindow`, `GetWindowTextW`, and `GetWindowThreadProcessId`, computes the exact existing `sha256(f"pid:hwnd:title")[:16]` fingerprint, and polls at 50 ms under the same monotonic 20-second cap. It does not instantiate UIA, launch PowerShell, enumerate windows, or call a focus/activation API. Cancellation is checked before sampling and again before returning a match; a Win32 sample itself consists only of bounded synchronous getters.

The success-envelope parser now requires a JSON object and a closed exact field set, validates exact scalar types (including rejecting boolean protocol versions), and rejects non-object JSON, extra fields and malformed data with fixed `helper_protocol_invalid`. Legacy unversioned success fixtures are accepted only with their exact legacy field set. No raw result/error text is included in the safe exception.

Follow-up verification: `tests.test_desktop` — **PASS**, 26 tests; bundled-Python `py_compile` for `autonomous_ai/desktop.py` and `tests/test_desktop.py` — **PASS**; `git diff --check` — **PASS**, exit code 0. No desktop or helper process was run.
