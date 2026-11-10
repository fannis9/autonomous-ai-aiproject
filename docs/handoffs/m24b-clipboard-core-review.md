# M24B clipboard adapter core — independent review

- Date: 2026-11-03
- Reviewer: Module 08 — safety/integration
- Decision: **ACCEPT** for the isolated, fake-native core scope
- Status: source review complete; Windows native API path and live clipboard remain unverified and unapproved

## Scope and decision

Reviewed `AGENTS.md`, `docs/project/M24B_CLIPBOARD_IMPLEMENTATION_APPROVAL.md`, `autonomous_ai/clipboard.py`, `tests/test_clipboard.py`, and `docs/handoffs/m24b-clipboard-core.md`. The implementation is isolated as approved: no runtime registration, UI, approval bridge, persistence, packaging, or interface wiring is present. The core design is bounded and conservative about failures after the mutation boundary. No actual clipboard API was called.

**ACCEPT** for the isolated adapter core after re-reviewing the close-failure fix and its tests. No clear ctypes ABI/type or text-buffer defect was found by static inspection. The production ctypes boundary remains unverified: fake-native tests cannot establish native ABI correctness, owner HWND behavior, or HGLOBAL ownership against Windows. Preserve this limitation in all integration and acceptance claims; this core review is not Windows-native validation.

This review does not authorize live clipboard access or runtime/UI integration.

## Findings

### Required before integration

1. **Close failure cleanup is resolved in the current source.** The write-close path leaves `clipboard_open` true when the first close fails; the final cleanup makes one best-effort retry on the same worker before owner destruction. The readback-close path does the same. New fake tests cover write-close and readback-close failure, assert an uncertain outcome, and prove there is no second Empty/Set. This addresses the previous blocking finding.

2. **The production ctypes boundary remains an unverified limitation, not a core-scope rejection.** The declared signatures appear width-correct for Windows (`HWND`/`HANDLE` as `c_void_p`, `SIZE_T` as `c_size_t`, DWORD/UINT as `c_uint`, BOOL as `c_int`), `SetClipboardData` transfers the movable HGLOBAL only on success, and `GlobalUnlock` distinguishes zero lock count from failure via `GetLastError`. These are static conclusions only. Fake tests bypass `_WindowsClipboardNative._bind_functions`, pointer conversions, actual GlobalSize behavior, and Win32 owner/window calls. Do not describe the adapter as Windows-validated until that boundary has been verified without using the live clipboard under a separate authorized plan.

3. **Retain the timeout limitation in any future caller contract.** The adapter can return at its deadline while a synchronous Win32 worker remains blocked. The process-wide lock prevents another adapter call from starting until that worker returns, but the caller must treat the operation as uncertain whenever execution began and must not retry or discard state needed by the worker. The handoff documents this behavior; any process-isolated alternative needs separate design approval.

### Reviewed controls that appear sound by source inspection

- Text is canonicalized to logical LF, CRLF/lone CR normalize to LF, strict UTF-8 rejects unpaired surrogates, NUL and Cc controls are rejected except LF/TAB, and scalar/UTF-8/UTF-16 buffer bounds align with the approved limits. UTF-16LE output has exactly one appended NUL; readback copies at most the expected maximum and requires a terminator and exact expected bytes.
- The HGLOBAL is allocated as movable memory and populated before opening the clipboard. On successful `SetClipboardData`, local ownership is relinquished; on unsuccessful transfer, the adapter frees the block. The production reader locks only the clipboard-owned handle, copies bounded bytes, and unlocks it without freeing it.
- The native call sequence is one owner creation, one bounded pre-mutation open sequence, one `EmptyClipboard` attempt, at most one `SetClipboardData(CF_UNICODETEXT, ...)`, close, then a distinct readback open/owner/sequence/format/read/close. No prior clipboard data is fetched, saved, or restored.
- A non-null hidden `STATIC` owner HWND is created and destroyed on the worker thread, with no show/activate/focus call. Only `CF_UNICODETEXT` is set/read. The module does not invoke UIA, PowerShell, subprocesses, files, environment variables, or network services.
- The mutation boundary is synchronized before the first Empty attempt. Every post-boundary failure, cancellation, or timeout maps to `uncertain`; no write retry exists. Busy backoff before mutation and read-only reopen backoff are bounded. The operation lock remains held by a blocked worker.
- The result/error dataclasses and exception message expose fixed metadata only. Text is absent from the result, error fields, and helper output surface; the helper/API seam exists only in process memory. `attempt_count` is one for a started mutation.
- Fake tests cover input limits, normalization, NUL/UTF-16 representation, owner and sequence changes, bounded reads, pre-write contention/cancel/timeout, Empty/Set/readback failures, no-retry semantics, metadata-only values, blocked-worker serialization, and non-Windows failure.

## Test and verification status

The updated implementation handoff/controller report records 23 fake-native tests passing and `py_compile`/diff checks passing after the close-cleanup change. I re-reviewed the changed source and two new fake tests but could not independently rerun commands in this environment: execution of `C:\Users\Cypress\AppData\Local\Python\bin\python.exe` was denied, `python` was not on PATH, and `py -3` reported no installed Python. No live clipboard call or native API probe was attempted. The existing worktree contains broad pre-existing dirty/untracked work; this review changed only this review handoff.

## Minimum follow-up checks

| Area | Required case | Assertion |
|---|---|---|
| Close cleanup | **Covered by the newly added fake tests:** write-close returns false then cleanup succeeds; readback-close returns false then cleanup succeeds | Best-effort close is attempted on the worker thread; no duplicate Empty/Set; uncertain outcome after mutation. |
| Native ABI | fake ctypes library/signature inspection for all bound functions, pointer/HGLOBAL conversions, BOOL and SIZE_T returns (follow-up validation) | Exact signatures and null/failure conversion; no real User32/Kernel32 clipboard invocation. |
| Ownership | GlobalLock/Unlock failure, GlobalFree failure, SetClipboardData success/failure transfer, owner create/destroy failure | Only untransferred memory is freed; transferred memory is never freed locally; cleanup errors remain metadata-only and safe status. |
| Buffer protocol | max astral scalars, max newlines, exact maximum bytes, missing/embedded/trailing NUL, GlobalSize below/above bounds | No out-of-bounds read; exact representation only; malformed values fail closed. |
| Timeout worker | block at Open, Empty, Set, Close, read and DestroyWindow; release before/after caller deadline | Pre-mutation timeout is unexecutable and cannot cross mutation boundary later; post-mutation timeout uncertain; lock prevents concurrent adapter call until cleanup. |
| Non-Windows/privacy | default adapter on non-Windows; sentinels in successful result/error repr/fields | Unsupported platform fails before native API construction; no plaintext in metadata surfaces. |

## Handoff summary

Goal/scope: independently review the approved M24B low-level clipboard implementation for ctypes correctness, memory ownership, owner HWND, call ordering, bounded read/NUL handling, sequence/owner checks, single write, timeout worker/locking, uncertainty, metadata-only behavior, real clipboard isolation, and test coverage. Modified file: `docs/handoffs/m24b-clipboard-core-review.md` only. Interface changes: none. Decision: ACCEPT for the isolated fake-native core; this is not Windows-native validation. Verification: re-reviewed the close-cleanup fix and both new fake tests; controller reports 23/23 fake tests plus py_compile/diff-check passing. Independent command rerun was unavailable because the configured Python executable was denied and no Python launcher was installed. No live clipboard access. Known limitation: production ctypes/API/window/memory behavior remains unexercised; timeout can leave a synchronous worker blocked until native return. Cross-module impact: none in this slice; future runtime/UI bridge needs separate review and approval. Decision still needed: controller authorization for integration and separately for any live clipboard operation. Recommended next step: retain the native-boundary caveat, then request the separate integration review/approval path.
