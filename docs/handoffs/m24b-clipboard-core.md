# M24B — clipboard adapter core implementation

- Date: 2026-11-03 (Asia/Shanghai)
- Owner: Module 05 — computer control
- Status: core adapter implemented and fake-native focused tests pass; no UI/runtime integration or live clipboard access
- Authorization: `docs/project/M24B_CLIPBOARD_IMPLEMENTATION_APPROVAL.md`

## Goal and scope

Implement the authorized low-level one-shot clipboard set/readback coordinator and a ctypes Windows boundary, with injectable native API, clock and cancellation behavior. This module is not registered as a runtime tool and does not create a confirmation UI, approval path, persistence, action allowlist, or caller integration. Real clipboard reads/writes remain explicitly unapproved and were not performed.

## Modified files

- `autonomous_ai/clipboard.py` — new adapter, fixed metadata result/error types, text canonicalization, one-shot coordinator, and lazy Windows ctypes API boundary.
- `tests/test_clipboard.py` — new tests using an in-memory fake native API only.
- `docs/handoffs/m24b-clipboard-core.md` — this handoff.

No other files were edited for this task. Pre-existing dirty files were preserved.

## Implemented behavior

- `WindowsClipboardAdapter.set_text(text, *, action_id, confirmed, non_sensitive_attested, cancel_check)` requires the explicit caller flags, validates a canonical lowercase UUID, and returns a frozen metadata-only `ClipboardResult`. `ClipboardOperationError` exposes only a fixed error code and bounded metadata; neither type includes the text.
- Logical text uses LF: CRLF and lone CR normalize to LF before approval hash/count representation. It accepts 1–2,000 Unicode scalar values and at most 8,000 strict UTF-8 bytes; rejects NUL, unpaired surrogates and Cc controls other than LF/TAB. It does not trim or Unicode-normalize.
- Windows clipboard bytes replace each logical LF with CRLF, encode UTF-16LE without BOM, and append one UTF-16 NUL. The maximum generated block is 8,002 bytes. Readback permits allocator padding after the terminator, since those bytes are not CF_UNICODETEXT content; the first UTF-16 NUL must still occur exactly after the expected content. An early NUL produces a mismatch.
- The production boundary is lazy and non-Windows fails closed before native access. It calls only the narrowly bound user32/kernel32 APIs through ctypes. It creates a non-visible owner HWND and does not show/activate/focus it. Win32 clipboard APIs are not COM APIs and are not documented as requiring STA; calls are serialized onto one dedicated worker thread, with no UIA, PowerShell, subprocess, temporary file, environment-variable or command-line content path.
- The input HGLOBAL is allocated and populated before opening the clipboard. `OpenClipboard` has a bounded monotonic retry schedule (initial attempt plus four retries with 25/50/100/200 ms waits). Busy/cancel/timeout here is `unexecutable` and causes zero Empty/Set calls.
- The coordinator marks execution started exactly once immediately before the first `EmptyClipboard` attempt. Every outcome after that boundary is `uncertain` unless the independent readback succeeds. There is one Empty attempt and at most one Set attempt; no retry or restoration path exists.
- The helper opens with its non-null owner HWND, empties once, sets only `CF_UNICODETEXT`, and relinquishes the HGLOBAL only after successful `SetClipboardData`. Untransferred memory is freed; a failed Close retains open state for one best-effort retry during final cleanup. Even if that retry succeeds, the result remains uncertain. The same owner window remains alive through the separate readback open.
- After write-close, it captures the sequence number, independently reopens, checks owner and unchanged sequence, requests only CF_UNICODETEXT, bounds/validates the NUL-terminated UTF-16LE readback, and compares the exact protocol bytes in memory. No pre-write clipboard content is read.
- Readback-open contention has a bounded read-only retry schedule (initial attempt plus three retries with 25/50/100 ms waits). A readback failure, mismatch, changed owner/sequence, cancellation, timeout, or cleanup error is uncertain; none causes another write.
- A process-wide single-flight lock prevents another adapter instance from beginning a second clipboard operation while a timed-out native worker has not yet returned and cleaned up. The adapter signals cancellation at its deadline and never interrupts a synchronous native call unsafely.
- Results/errors carry action ID, fixed status/error, content SHA-256, scalar/UTF-8 byte counts, attempt counts, phase and UTC timestamps only. There is no content-bearing logging or output surface.

## Verification performed

Using the controller-provided interpreter path:

- `& 'C:\Users\Cypress\AppData\Local\Python\bin\python.exe' -m py_compile autonomous_ai/clipboard.py tests/test_clipboard.py` — **PASS**, exit 0.
- `& 'C:\Users\Cypress\AppData\Local\Python\bin\python.exe' -m unittest tests.test_clipboard -v` — **PASS**, 23 tests in 0.210 seconds.
- The suite covers normalization/format bytes and limits, invalid Unicode/control input, confirmation/attestation, exact one-write call counts, pre-write bounded busy backoff, pre-write cancellation/timeout, uncertain Empty/Set/close/readback/cancel/timeout paths, including one best-effort cleanup Close retry after write-close and readback-close failures, cleanup and ownership transfer, independent reopen, owner/sequence change, missing/oversized/unterminated/mismatched readback, metadata-only results/errors, serialization while a timed-out worker remains blocked, and non-Windows fail-closed behavior.
- Every test uses `FakeNative` in memory. The fake is not wired to ctypes and has no method that calls the actual OS clipboard. No live clipboard state was read or written.
- `git diff --no-index --check -- NUL <each authorized new file>` — **PASS**, no whitespace diagnostics. Exit code 1 is expected for each because the authorized files are new/untracked; the command reports no formatting errors.
- `git status --short -- autonomous_ai/clipboard.py tests/test_clipboard.py docs/handoffs/m24b-clipboard-core.md autonomous_ai/desktop.py autonomous_ai/windows_uia_action.ps1` showed only the three authorized new files plus the two pre-existing modified desktop files; the latter were untouched.

## Known limits and risks

- The production ctypes boundary was syntax-checked but not exercised against Windows APIs. Hidden owner HWND creation, API binding details, clipboard-manager interaction, HGLOBAL behavior, and real OS cleanup remain unvalidated on a Windows acceptance host.
- Synchronous Win32 calls cannot be safely cancelled from Python. The adapter returns by its configured deadline and reports uncertain after execution starts, but a native call that remains blocked can leave its daemon worker alive until that call returns. The process-wide lock blocks a subsequent clipboard operation while that worker remains alive. A real implementation/integration review must retain this limitation or separately approve a process-isolated helper design.
- If a timeout/cancel occurs while `EmptyClipboard` is in progress, the call may finish and empty the clipboard; the worker then checks cancellation/deadline and will not proceed to `SetClipboardData`. The only report is `uncertain` and no retry is issued.
- The 3-second total deadline and contention schedules are local adapter bounds; runtime integration must align the outer lifecycle/action deadline and budget with them in a separately approved task.
- `confirmed` and `non_sensitive_attested` are explicit booleans at this low-level seam. They are not proof of a signed/volatile confirmation binding. Only a future reviewed caller may supply them after binding exact content digest, action/goal, lifecycle/scheduler and expiry as required by the controller contract.
- No privacy guarantee is made about the live clipboard after a future authorized set; other local applications may observe it. This adapter never reads or restores the old clipboard.

## Cross-module impact and approval boundary

This is a new Module 05-local module with no changes to `__init__.py`, runtime, scheduler, action approval/projection, Dashboard, persistence, packaging, or `docs/project/INTERFACES.md`. It creates no public tool registration. Future use requires separate 01/02/08 contract, security, confirmation, budget, lifecycle and runtime integration approval. A live clipboard operation requires a further explicit controller/user authorization.

## Decisions needing approval

None for this core slice. Before integration, review the low-level confirmation booleans, the 3-second bound, native Windows hidden-window behavior, process-local lock semantics, and how a timed-out blocked worker is handled by the final host architecture. No live write is authorized by this handoff.

## Recommended next step

Have Module 08 independently review the adapter and fake-native tests, especially the timeout/blocked-worker behavior and metadata-only boundary. Then Module 00 may separately decide whether to authorize the volatile confirmation-to-runtime bridge/integration design. Do not run a live clipboard acceptance under this core approval.

## Saveable summary

Module 05 implemented a standalone, non-registered Python clipboard adapter in `autonomous_ai/clipboard.py`, plus 23 fake-native tests. It canonicalizes logical LF and Windows CRLF/UTF-16LE/NUL bytes within the approved limits; performs one Empty/Set attempt; independently reopens and verifies CF_UNICODETEXT with owner/sequence checks; returns metadata only; and fails closed on non-Windows. Focused unittest and py_compile both pass. No actual clipboard API was accessed, no integration was added, and live clipboard access remains unapproved. The main known limit is that Python cannot interrupt a synchronous Win32 call; a timed-out worker stays serialized behind a process lock until the call returns.
