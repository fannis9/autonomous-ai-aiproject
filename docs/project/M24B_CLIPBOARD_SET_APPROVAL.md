# M24B verified clipboard text — design/preflight approval

Date: 2026-11-03
Controller decision: **contract, Windows feasibility and security preflight approved; code implementation and live clipboard write not yet approved**

## Product purpose

Add one broadly useful desktop-assistant action: place an explicitly supplied short, non-sensitive plain-text value into the current Windows clipboard and independently read it back. This is a global desktop state change that overwrites the prior clipboard value, so every operation requires an exact, fresh user confirmation. It is not background clipboard monitoring, clipboard history, paste/input injection or permission to read an existing clipboard.

## Approved work now

- Module 01 defines the fixed request, confirmation, volatile-content, execution, verification, uncertainty and no-replay contract.
- Module 05 verifies a narrow Windows clipboard helper design without reading or writing the live clipboard. It may use documented APIs and disposable unit-level adapters only.
- Module 08 reviews privacy/security/integration and produces the minimum focused test matrix.
- Each module writes only its own handoff. No Python, PowerShell, Dashboard, database, shared interface or live clipboard change is authorized by this preflight.

## Required initial boundary

- One explicit user request supplies one 1–2,000-character UTF-8 plain-text value. NUL and control characters other than CR/LF/TAB are rejected; no HTML, files, images or rich formats.
- The user-facing confirmation must display the complete exact text, character/byte counts, digest, and an explicit warning that the previous clipboard will be replaced and other local applications may observe the new value.
- Initial scope excludes passwords, API keys, authentication codes, financial/medical/legal identifiers and other sensitive data. The UI must require the user to attest that the content is non-sensitive; model output cannot make that decision.
- Plaintext exists only in process memory and the live system clipboard. It must not enter SQLite, events, logs, generic Dashboard snapshots, command lines, temporary files or helper stderr/stdout beyond the tightly bounded immediate protocol.
- The write is single-use and individually confirmed. Confirmation binds request/action/goal IDs, exact content digest/length, operation, lifecycle/scheduler snapshot and expiry.
- Use a dedicated fixed helper/API path; do not emulate keystrokes, paste into an application, use the Windows Run dialog or reuse the UIA ValuePattern write helper.
- After setting, independently reopen/read the Windows clipboard and compare exact normalized protocol bytes. Success requires exact readback; mismatch/open failure/timeout is `uncertain` because the clipboard may already have changed. Never retry automatically or replay after restart.
- Persist only IDs, fixed status/error codes, content SHA256, byte/character counts, attempt count and timestamps. No prior clipboard content is read, backed up or restored in the initial scope.
- The capability does not grant paste, application input, file, process or network authority.

## Explicitly not approved yet

- Any live clipboard read or write.
- Any implementation, new action allowlist, route, helper, persistence or shared-interface change.
- Clipboard monitoring/history, reading existing content, restoring the old clipboard, automatic retry, pasting into apps, keyboard injection or sensitive content.

## Implementation decision gate

The controller will separately decide code implementation after reviewing:

- `docs/handoffs/m24b-clipboard-contract.md`
- `docs/handoffs/m24b-clipboard-preflight.md`
- `docs/handoffs/m24b-clipboard-security-review.md`

The final decision must settle helper IPC and size bounds, STA/thread requirements, clipboard contention/timeout behavior, exact line-ending semantics, volatile confirmation UI, action budget semantics, closed errors and regression tests.
