# M24B — verified clipboard text helper/adapter preflight

- Date: 2026-11-03 (Asia/Shanghai)
- Owner: Module 05 — computer control
- Status: technical preflight proposal only; implementation and live clipboard access remain unapproved
- Scope: dedicated bounded Windows helper and parent adapter design for one approved plain-text clipboard replacement followed by independent readback

## Goal and safety boundary

M24B approves contract/security/Windows feasibility preflight only. It does not authorize implementation, a new action allowlist/route/persistence/interface, or any real clipboard read/write. This task did not call clipboard APIs and did not inspect current clipboard contents. No UIA, keyboard input, temporary file, shell command containing text, service, or prior uncertain desktop action was used.

The approved user action replaces the global clipboard with one explicitly supplied 1–2,000-character non-sensitive plain-text value, then reads back only the just-written `CF_UNICODETEXT` value to verify it. It never reads or backs up the prior clipboard. Every operation requires fresh exact confirmation that displays the complete canonical text, counts and digest, warns the previous clipboard will be replaced and other local applications may observe the new text, and requires the user to attest the text is not sensitive. The model cannot make that attestation.

## Recommended helper/adapter shape

Use a pinned, dedicated one-shot .NET helper executable and a narrow Python adapter. Do not reuse `WindowsUIAAdapter`, the UIA PowerShell write helper, `powershell.exe`, Run dialog, clipboard package wrappers, or a general-purpose shell. A dedicated .NET helper avoids inheriting the existing PowerShell helper's UIA/write protocol and permits explicit Win32 ownership, phase reporting and exact buffer bounds.

- The parent starts the helper with a fixed executable path and **no content-bearing command-line arguments**. Send one exact-schema, length-bounded UTF-8 JSON request on the child stdin pipe. The content is present transiently in the parent/helper process memory and pipe buffers only.
- The helper's main entry runs on one dedicated STA thread. Win32 clipboard APIs themselves are not documented as requiring STA; STA is used as the helper's fixed single-thread execution policy and is mandatory if a later implementation uses `System.Windows.Forms.Clipboard`. Do not call clipboard APIs concurrently from runtime worker threads.
- Create one non-visible owner HWND on that STA thread. It must not activate, show, focus, or interact with another application. Pass this HWND to every `OpenClipboard` call: Microsoft documents that `OpenClipboard(NULL)` followed by `EmptyClipboard` makes `SetClipboardData` fail because the owner is NULL.
- Prefer direct P/Invoke to a small explicit API set (`OpenClipboard`, `CloseClipboard`, `EmptyClipboard`, `SetClipboardData`, `IsClipboardFormatAvailable`, `GetClipboardData`, `GetClipboardOwner`, `GetClipboardSequenceNumber`, `GlobalAlloc`, `GlobalLock`, `GlobalUnlock`, `GlobalSize`, `GlobalFree`). Keep the only published format `CF_UNICODETEXT`; do not publish HTML, RTF, ANSI, file, image or delayed-rendered formats.
- Validate the exact protocol and pre-allocate/encode the clipboard block before opening/emptying the clipboard. This keeps the exclusive open interval short and confines known no-effect failures to pre-mutation work.

WinForms is a possible implementation alternative: Microsoft documents `Clipboard.SetText` as clearing and setting the clipboard, raising `ThreadStateException` outside STA and `ExternalException` when clipboard operations fail (commonly because another process is using it). It does not expose whether a failed `SetText` was before or after the old clipboard was cleared, so a wrapper exception must not be treated as safe-to-retry. Direct Win32 gives this design an explicit `EmptyClipboard` mutation boundary and a documented movable-memory ownership transfer. [Clipboard.SetText](https://learn.microsoft.com/en-us/dotnet/api/system.windows.forms.clipboard.settext)

## Text and format contract

Apply these validations in both the approval builder and helper; the helper is the final fail-closed input boundary:

1. Accept exactly one text string in the controller's 1–2,000 Unicode-scalar contract. Reject empty strings, unpaired UTF-16 surrogates, NUL, and Unicode control characters except CR, LF and TAB. No secret/sensitive data, HTML/rich text, binary data, files or images.
2. Canonicalize line endings before preview and approval: convert CRLF, lone CR, and lone LF to CRLF. Count Unicode scalar values and UTF-8 bytes **after canonicalization**; require 1–2,000 scalars and at most 8,000 UTF-8 bytes. Display and confirm this canonical text/count/digest so the confirmation binds the exact clipboard representation. TAB remains TAB.
3. Encode as UTF-16LE with no BOM and exactly one UTF-16 NUL terminator. `CF_UNICODETEXT` uses CR-LF for line endings and NUL termination. The canonical cap is at most 4,000 UTF-16 code units plus the two-byte terminator, so the requested movable HGLOBAL is at most 8,002 bytes.
4. SHA-256 is over the canonical UTF-8 bytes used for the approved value. The helper independently verifies the UTF-16 readback by decoding strictly, canonical re-encoding to UTF-8, and comparing the exact canonical UTF-8 bytes in memory. It returns only the matching digest/counts/status, never the clipboard value.

The exact preview, normalized counts and digest must be bound by the existing per-action approval record after a future separately approved interface update. Do not persist plaintext or rely on model claims.

## One-shot native operation and ownership

The recommended operation order is:

1. Read one bounded stdin frame; reject extra/missing keys, excess length, invalid UTF-8/JSON, invalid scalar sequences or any limit violation. Compute canonical text bytes/digest/counts. Do not write input to stdout/stderr or diagnostics.
2. On the one STA helper thread, allocate `HGLOBAL` with `GMEM_MOVEABLE` for canonical UTF-16LE bytes plus NUL; lock, copy, write the NUL, then unlock. Complete all allocations and validation before clipboard mutation.
3. Check cancellation before any clipboard API work. Attempt `OpenClipboard(ownerHwnd)` only for a short bounded pre-write contention window (proposed overall 500 ms with capped 25/50/100/200 ms waits and cancellation checks). A failed `OpenClipboard` has not changed clipboard content; if the cap expires, free the still-owned allocation and report a fixed pre-write `clipboard_busy` outcome. Do not inspect or log `GetOpenClipboardWindow` or prior data.
4. Once opened, recheck cancellation before the mutation boundary. If cancelled, `CloseClipboard` in `finally`, free the buffer and report known `clipboard_cancelled_before_write`. Call `EmptyClipboard` only after exact confirmation and the durable action has been marked execution-started. From the first attempt at `EmptyClipboard` onward, treat every failure, timeout, cancellation, crash, malformed/missing protocol response or ambiguous commit as `uncertain` and do not retry. The prior clipboard is intentionally not read, backed up or restored.
5. If `EmptyClipboard` succeeds, call `SetClipboardData(CF_UNICODETEXT, hGlobal)`. On success, ownership of the HGLOBAL transfers to Windows: clear the helper's local ownership marker and never unlock/free/reuse that HGLOBAL. On failure, the helper still owns the HGLOBAL and must unlock/free it; the clipboard may already be empty, so report an uncertain post-mutation result. The owner HWND must be valid and is the same window used for `OpenClipboard`.
6. Always call `CloseClipboard` after every successful `OpenClipboard`, in a `finally`-equivalent path. A close failure after mutation is uncertain. No clipboard call happens after the helper begins shutting down the owner window.
7. After a successful set and close, independently call `OpenClipboard(ownerHwnd)` again under a separate short readback contention bound. Require the current clipboard owner still equals this helper's owner HWND and `GetClipboardSequenceNumber()` still equals the sequence sampled after the set/close; this detects replacement/change between write and verification. Check `IsClipboardFormatAvailable(CF_UNICODETEXT)`, call `GetClipboardData(CF_UNICODETEXT)`, and copy/read only that clipboard-owned HGLOBAL while it is locked. Never free the handle returned by `GetClipboardData`, and unlock/close promptly. Enforce a strict size/terminator bound, decode UTF-16LE strictly, and compare exact canonical text bytes in memory.
8. If the owner/sequence changed, the format/readback is unavailable, bytes differ, readback open stays busy, or close fails, return a fixed uncertain outcome. Never issue a second write. On exact equality, return `verified` with action ID, canonical SHA-256, character/UTF-8 byte counts, and timestamp only.

Clipboard sequence number is only an extra change detector; it is not content evidence and is not a polling mechanism. `GetClipboardSequenceNumber` may return zero without window-station clipboard access, which must fail closed. Owner plus sequence checks and an independent second open make the readback distinguishable from the in-memory input without inspecting the previous value. [Clipboard operations](https://learn.microsoft.com/en-us/windows/win32/dataxchg/clipboard-operations), [OpenClipboard](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-openclipboard), [EmptyClipboard](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-emptyclipboard), [SetClipboardData](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setclipboarddata), [GetClipboardData](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getclipboarddata), [CF_UNICODETEXT](https://learn.microsoft.com/en-us/windows/win32/dataxchg/standard-clipboard-formats), [GetClipboardSequenceNumber](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getclipboardsequencenumber)

## Timeout, cancellation and unknown outcome

Use one monotonic parent deadline and one helper deadline, proposed at 3 seconds overall for the one native operation, with the 500 ms pre-write and 500 ms independent-readback contention sub-bounds inside that cap. The exact constants need controller/01/02 review before implementation. `OpenClipboard` busy retries occur **only before** `EmptyClipboard` is attempted. After mutation starts, no automatic retry at any layer.

- Before helper start: fixed `helper_start_failed`, provably no clipboard effect.
- Helper returns a valid fixed envelope with `execution_started=false`: safe pre-write cancellation/contention/validation failure; no clipboard API side effect and no replay of this confirmation.
- Helper returns valid `execution_started=true` but not verified: action state is `uncertain`; do not retry. User must inspect clipboard manually and create a fresh action if they still want the operation.
- Helper timeout, forced process termination, broken pipe after child start, crash, exit without a valid envelope, stdout overflow, invalid protocol, or lost response: conservative `uncertain`, because the parent cannot prove whether `EmptyClipboard` ran.
- Do not use `Thread.Abort` or interrupt an in-flight Win32 call as a recovery mechanism. Cancellation is checked before mutation and between bounded native phases. If parent watchdog must terminate a hung child after the overall deadline, persist only `uncertain`.
- No helper exception message, Win32 last-error prose/code, stack trace, stdin, or stderr reaches persistence, Dashboard, or user error output. Only a closed error enum and generic message are exposed.

## IPC and output protocol

Suggested parent-to-helper request: exact UTF-8 JSON object `{protocol_version:1, action_id:<canonical UUID>, content:<canonical text>, content_sha256:<lowercase hex>, content_chars:<int>, content_utf8_bytes:<int>}`. Send as one bounded stdin frame, proposed hard maximum 24 KiB after serialization; reject any trailing bytes/second frame. The text is never placed in process arguments, environment variables, files, PowerShell transcript, shell history or log. If stdin transmission or process lifetime becomes ambiguous after helper start, the runtime conservatively records `uncertain` unless a valid pre-write response proves no mutation.

Suggested helper stdout is one single bounded JSON line, at most 1 KiB, with an exact closed field set and no plaintext:

```json
{
  "protocol_version": 1,
  "action_id": "<canonical UUID>",
  "status": "verified",
  "execution_started": true,
  "content_sha256": "<lowercase SHA-256>",
  "content_chars": 123,
  "content_utf8_bytes": 456,
  "captured_at": "<UTC timestamp>"
}
```

For non-success use `status="error"` plus one fixed `error_code`, `execution_started` exact boolean, and the same action ID; do not include content, Win32 messages, owner HWND, clipboard sequence, memory handle, prior value, stack trace, stderr or free-form diagnostics. `stderr` is redirected to a sink by the parent; the helper catches all managed exceptions and emits no stderr. The parent reads stdout with a hard byte cap (not unbounded `communicate()` capture), validates exact keys/types/UUID/hash/counts/codes, and maps unknown or malformed response to `helper_protocol_invalid`/`uncertain` after child start. Persist only fields explicitly allowed by M24B: IDs, fixed status/error, content SHA-256, byte/character counts, attempt count and timestamps.

Candidate fixed error codes (final allowlist is an implementation review decision):

- Pre-execution: `clipboard_invalid_request`, `clipboard_cancelled_before_write`, `clipboard_busy`, `helper_start_failed`.
- After mutation boundary / uncertain: `clipboard_empty_failed`, `clipboard_set_failed`, `clipboard_readback_busy`, `clipboard_readback_unavailable`, `clipboard_readback_mismatch`, `clipboard_owner_changed`, `clipboard_sequence_changed`, `helper_timeout`, `helper_protocol_invalid`, `helper_failed_unknown`.

The persisted public state should collapse all post-boundary failures into status `uncertain`; codes only explain the reason and never authorize retry.

## Static and disposable-test design

No helper, API call, clipboard state or test was run in this preflight. Suitable future unit tests should inject a fake native clipboard interface and fake monotonic clock into the adapter/helper operation coordinator; they must never call the real OS clipboard. Cover:

- Input bounds, UTF-8/scalar counting, invalid surrogate/NUL/control rejection, CR/LF normalization, TAB preservation, digest binding and UTF-16LE/NUL buffer construction.
- Exact API order: allocate/fill/unlock before opening; pre-write `OpenClipboard` busy backoff; only one `EmptyClipboard` and one `SetClipboardData`; successful HGLOBAL ownership transfer; cleanup on each failure; every successful open paired with one close.
- Cancellation before mutation gives zero `EmptyClipboard`/`SetClipboardData`; busy deadline gives zero mutation; cancellation after mutation begins is uncertain and does not repeat.
- Independent second open/readback, owner/sequence changes, missing format, null `GetClipboardData`, oversized/unterminated data, wrong encoding, mismatch and exact match.
- Timeout, process crash/no envelope, malformed/extra/oversized stdout, output flood, and stderr noise never leak request text and never trigger retry.
- Parent process command line contains no content; helper stdin is bounded; stdout has only the fixed metadata protocol; stderr is discarded; SQLite/events/dashboard are scanned with sentinel content to prove no plaintext persistence.
- A disposable fake helper or injected native adapter can exercise the full protocol without reading/writing the live clipboard. Any later live acceptance is a separately approved action against a non-sensitive unique sentinel and needs exact fresh user confirmation; no such live write is approved here.

## Repository evidence and exact inspection

- Read root `AGENTS.md` and `docs/project/M24B_CLIPBOARD_SET_APPROVAL.md`; the latter explicitly authorizes only design/feasibility/security preflight and forbids clipboard reads/writes and code/interface/service changes.
- Read `autonomous_ai/desktop.py` and `autonomous_ai/windows_uia_action.ps1`. Current desktop execution sends JSON via helper stdin rather than command-line arguments, but its PowerShell helper is specifically a UIA `ValuePattern.SetValue` writer; this design does not reuse it. Current adapter uses subprocess deadlines/cancellation and safe closed error codes; Python implementation details still need a separately authorized slice.
- `git status --short` showed pre-existing modifications to `autonomous_ai/desktop.py` and `autonomous_ai/windows_uia_action.ps1`, plus untracked `AGENTS.md` and the M24B approval. They were preserved and not edited.
- Official docs reviewed: WinForms clipboard STA requirement and SetText clearing behavior; Win32 Open/Close/Empty/Set/Get clipboard semantics; `CF_UNICODETEXT` CR-LF/NUL format; movable HGLOBAL requirement and ownership transfer; and clipboard sequence number semantics. References are linked inline above.
- No tests run, no fake native adapter executed, no helper started, no current clipboard read/write, no service start/stop, and no old action inspection/replay.

## Handoff summary

Goal/scope: determine a dedicated helper/adapter design for one confirmed bounded plain-text Windows clipboard set followed by independent readback. Modified file: `docs/handoffs/m24b-clipboard-preflight.md` only. Interface changes: none. Verification: approval/rule/code inspection and official Microsoft Win32/.NET documentation review; no implementation or tests. Known issues: timing constants, exact Windows helper packaging/owner-HWND construction, and final fixed error set remain design choices for review; behavior has not been exercised against the OS clipboard. Cross-module impact if implementation is later approved: 01 contract, 02 runtime/approval, 05 helper/adapter, 08 confirmation/security/tests. Decision needed: Module 00 to review this handoff and separately authorize implementation; live write remains separately gated. Recommended next step: 01/08 review these IPC, boundary and privacy decisions, then 00 may decide whether to authorize a disjoint implementation task. No clipboard state was accessed in this task.
