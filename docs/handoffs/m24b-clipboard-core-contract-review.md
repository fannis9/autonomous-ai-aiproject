# M24B clipboard core contract review

- Date: 2026-11-03 (Asia/Shanghai)
- Reviewer: Module 01
- Scope: read-only review of the M24B contract, implementation approval, core adapter, focused tests and Module 05 core handoff.
- Modified file: this handoff only.

## Reviewed sources

- `AGENTS.md`
- `docs/handoffs/m24b-clipboard-contract.md`
- `docs/project/M24B_CLIPBOARD_IMPLEMENTATION_APPROVAL.md`
- `autonomous_ai/clipboard.py`
- `tests/test_clipboard.py`
- `docs/handoffs/m24b-clipboard-core.md`
- `docs/handoffs/m24b-volatile-bridge-design.md`

The working tree contains extensive unrelated user changes. This review leaves them intact and does not modify implementation, tests, or `docs/project/INTERFACES.md`.

## Contract comparison

### Text representation, counts and digest

The implementation matches the canonical representation: CRLF and lone CR become logical LF; there is no trimming or Unicode normalization; strict UTF-8 bytes without BOM are hashed and counted; the Windows payload converts LF to CRLF, encodes UTF-16LE without BOM, and appends one UTF-16 NUL. Validation enforces 1–2,000 Python Unicode code points, at most 8,000 UTF-8 bytes, rejects NUL, unpaired surrogates and `Cc` controls except LF/TAB. Python string length counts supplementary characters as one code point, consistent with the scalar-value limit after strict encoding.

The implementation verifies the protocol representation byte-for-byte, including its terminator. One point needs explicit contract clarification before a public integration freezes: the contract says readback requires “exactly one final terminator” and no embedded NUL. The core reader finds the first aligned UTF-16 NUL and returns bytes through that terminator; it does not inspect the remainder of the clipboard allocation for trailing bytes or a second terminator. Since `CF_UNICODETEXT` is NUL-terminated and the API copies only the bounded expected extent, define whether “exactly one” means one framing terminator in the compared string or no trailing allocation bytes. The current behavior enforces the former and exact intended bytes, not the latter.

### State, errors, budget and confirmation

The adapter has the correct local mutation boundary: it marks execution started immediately before the first `EmptyClipboard` attempt, makes one Empty attempt and at most one Set attempt, and represents all post-boundary failures/cancellation/timeouts as uncertain. Pre-write contention/cancel/timeout stay unexecutable. Independent reopen, exact readback, close, owner and sequence checks are present. The core neither reads prior clipboard data nor retries a mutation.

The adapter does not consume a goal tool-call budget or persist a prepared/executing marker. That is appropriate for the approved low-level slice, but integration must couple exactly one goal tool-call budget and a durable non-replayable prepared transition to the single external write effect; readback remains part of that same effect and consumes no second budget unit. The core's `attempt_count` records its one mutation boundary, not the outer goal budget.

`confirmed` and `non_sensitive_attested` are booleans, so they only assert that a caller already did the required work. They do not bind confirmation to request/action/goal IDs, body digest and lengths, operation, lifecycle/scheduler snapshot, attestation, or expiry. The approved scope explicitly defers that authority to a future caller. The runtime/pipe owner must make and atomically consume that exact volatile binding; it must not treat these booleans as authorization by themselves. A failed/ambiguous native call after the boundary remains terminal uncertain and cannot be replayed after cancellation, disconnect or restart.

### Privacy and API exposure

`_PreparedText`, `_NativeClipboard`, worker state and native methods are private module details. `ClipboardResult`, `ClipboardOperationError` and `WindowsClipboardAdapter` are public Python names, but the adapter is not exported through package `__init__`, registered as a runtime tool, or integrated with UI/runtime. Results and exceptions contain metadata only. The plaintext is transiently held in adapter-local objects and the native buffer, as required for the core operation.

The core result/error carries `action_id` but not `request_id` or `goal_id`; those are outer-runtime receipt/binding fields. It also accepts plaintext as a Python string, which is suitable for the in-process adapter but is not a named-pipe wire schema. The existing volatile bridge handoff correctly proposes a separate versioned bounded protocol and scheduler-owned authority. The named pipe must not expose this method directly or let Dashboard invoke the core. Its future adapter-facing request must preserve canonical UTF-8 limits and carry only already-bound volatile content to the scheduler-owned caller. The current method signature is therefore stable enough as a private in-process core seam, but not as a public IPC or runtime contract.

## Findings and required clarifications

1. **Keep scope classification explicit.** Freeze `WindowsClipboardAdapter.set_text` only as an internal low-level core seam, with caller-supplied truth flags treated as preconditions/assertions. Do not freeze it as the future public tool or named-pipe signature.
2. **Define the terminator rule.** Clarify in the owning contract whether readback accepts the first NUL terminator as protocol framing and ignores bytes beyond it, or requires the entire bounded allocation to contain exactly the expected bytes. This review does not change the contract or implementation.
3. **Carry authority outside the core.** Before integration, specify a typed volatile request/confirmation binding for request/action/goal IDs, canonical digest and lengths, fixed operation, lifecycle/scheduler identity, expiry and non-sensitive attestation; consume it once, then couple the one goal budget unit and durable prepared marker to execution. Never reconstruct the body from persisted metadata.
4. **Maintain one-effect budget and no-replay.** Count the Empty/Set operation as the one external write effect. Readback is verification inside that same effect. Any post-boundary ambiguity remains uncertain, with no reconnect/retry/restart replay.
5. **Keep runtime and pipe boundaries separate.** The scheduler-owned runtime remains the sole authority and calls this in-process adapter only after live binding and budget checks. A named-pipe protocol is a distinct future interface needing its own approval and bounded framing; it does not alter `INTERFACES.md` in this review.
6. **Retain platform acceptance gate.** Fake-native tests establish the Python coordinator behavior only. They do not validate Win32 hidden-window creation, HGLOBAL details, clipboard manager behavior, or real Windows readback. No live clipboard operation is authorized by the core approval.

## Verdict

The core seam can be frozen **as a private, in-process adapter contract**, subject to the terminator wording clarification and the explicitly deferred caller authority/budget obligations above. It cannot be frozen as a public runtime or named-pipe API. No implementation or test change is required by this review; the identified points are contract/integration clarifications for the separately approved caller work.

## Verification and impact

- Read-only source comparison; no tests run and no clipboard API accessed.
- Required documentation check: `git diff --check -- docs/handoffs/m24b-clipboard-core-contract-review.md` — pending at authoring time.
- Interface changes: none. No edits to implementation, tests, or `docs/project/INTERFACES.md`.
- Cross-module impact: future integration concerns Modules 01/02/05/08 and must use a separately approved slice.
- Decision needed: owner/controller to settle the exact terminator interpretation before public integration contract freeze; the current internal core may remain unchanged meanwhile.
- Recommended next step: record the terminator interpretation in the approved M24B contract update and ensure the coordinated runtime/pipe approval binds confirmation, lifecycle, budget and non-replay semantics before code integration.

## Saveable summary

Module 01 reviewed the M24B clipboard core against its contract and approval. Canonical LF/UTF-8 hashing and counts, CRLF/UTF-16LE/NUL output, single mutation boundary, uncertain/no-replay behavior and metadata-only results align with the approved core slice. The seam is suitable to freeze only as a private in-process adapter. Clarify whether readback must reject trailing bytes after the first NUL; the current reader compares through the first terminator. The booleans do not constitute a confirmation binding, and the core does not own runtime budget or durable prepared state; these belong to the separately approved scheduler/pipe integration. No live clipboard was accessed.
