# Handoff: Computer-control baseline verification

- Date: 2026-10-29
- Owner/module: 05 — Computer control
- Status: delivered

## Goal and scope

Review the existing bounded Windows UI Automation observation and single-field write boundary, run the requested desktop unit tests, and record a baseline. No real desktop write was performed.

## Modified files

- `docs/handoffs/computer-control-baseline.md` (this handoff only)

## Interface changes

None. No implementation, script, interface, or test file was changed.

## Verification performed

- Command: `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_desktop -v`
- Result: **PASS**, 14 tests, 0 failures, exit code 0.
- Command: `git diff --check`
- Result: **PASS**, exit code 0. Git emitted existing line-ending normalization warnings for pre-existing modified files; no whitespace errors were reported.
- Path check: `git status --short -- docs/handoffs/computer-control-baseline.md` shows only this new handoff. Other files already present in the untracked `docs/handoffs/` directory were observed before this task and left untouched.

The automated tests exercise observer parsing and bounds, fingerprint construction, sanitized helper errors, explicit action confirmation, prepared/verified/uncertain persistence without the user value, timeout and cancellation behavior, no automatic retry, verification evidence matching, and human review state transition. The action PowerShell helper implements exact foreground fingerprint checking and requires exactly one enabled, non-password Edit control with matching AutomationId and accessible name before a single `ValuePattern.SetValue` followed by read-back.

## Known issues and limitations

- Unit tests stub the PowerShell process; they do not prove that UI Automation works against arbitrary applications or providers.
- README reports real acceptance against a controlled WPF test window. That evidence has a deliberately narrow scope and cannot establish general application compatibility. Password masking, unique-control matching, or read-back behavior may vary with a provider.
- The action helper uses an explicit one-shot SetValue contract. It does not click, submit, or send keystrokes; adding operations requires a separate approved safety contract and acceptance criteria.

## Cross-module impact

None. Existing boundaries remain: the supervisor consumes a `WindowsUIAObserver` through `ForegroundUIASource`, and model interpretation does not itself authorize or execute desktop actions. Durable prepared/uncertain/reviewed action state remains the persistence/runtime boundary.

## Decisions requiring approval

None for this baseline. Any expansion beyond the existing single Edit-field write requires controller approval of a safety contract before implementation.

## Recommended next step

Smallest useful follow-up: one controlled WPF acceptance task that records reproducible evidence for observing a foreground window, masking a password control, matching a unique Edit selector, confirming one harmless SetValue, and validating read-back. Keep it isolated from other application compatibility claims and never retry uncertain outcomes.

## Gate conclusion

**Baseline gate: PASS for the bounded, mocked unit-test contract; PARTIAL for real desktop compatibility.** The 14 tests pass and the code/ADR support the stated single-operation boundary. Controlled WPF acceptance is limited evidence and neither it nor these unit tests prove compatibility with arbitrary software. Do not expand the action surface on this evidence alone.
