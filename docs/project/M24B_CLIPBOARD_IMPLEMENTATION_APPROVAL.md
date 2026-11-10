# M24B verified clipboard text — core implementation approval

Date: 2026-11-03
Controller decision: **core Windows adapter implementation approved; UI/runtime integration and live clipboard access remain unapproved**

## Evidence reviewed

The controller reviewed the M24B contract, Windows preflight and security pre-review. The host has no `dotnet`, `csc.exe` or `msbuild.exe`, so a separately compiled .NET helper is not a deployable zero-dependency choice for this repository. The existing project is Python 3.11+ with no runtime dependencies.

## Controller resolution

1. Implement the core as a dedicated Python module with a narrow injectable native-API boundary. The production Windows implementation may use `ctypes` to call the fixed User32/Kernel32 clipboard APIs directly on one dedicated worker thread. It must not invoke PowerShell, a shell, UIA, keyboard input, temporary files, environment variables, subprocess command lines or network services.
2. The module is not a public tool yet. It exposes a bounded one-shot adapter/coordinator that future runtime integration can call only after separate approval.
3. Tests use an injected fake native API/clock/cancellation source and must never read or write the live OS clipboard.
4. Canonical user text uses LF as the logical representation shown in preview and hashed as strict UTF-8 without BOM. CRLF/lone CR/lone LF canonicalize to LF before validation. The deterministic `CF_UNICODETEXT` representation converts logical LF to CRLF, encodes UTF-16LE and appends one UTF-16 NUL terminator. Readback must be byte-for-byte equal to the exact clipboard representation before converting CRLF back to logical LF for digest/count evidence. No Unicode normalization or trimming.
5. Limits are 1–2,000 Unicode scalar values and at most 8,000 logical UTF-8 bytes. Reject NUL, unpaired surrogates and Cc controls other than LF/TAB after canonicalization.
6. Pre-mutation contention may use bounded monotonic backoff. From the first `EmptyClipboard` attempt onward, every failure, cancellation, timeout or unknown state is `uncertain`; never perform another write, restore prior contents or auto-replay.
7. A hidden/message-only owner window must never be shown or activated. Only `CF_UNICODETEXT` may be published. The prior clipboard is never read.
8. Success requires close, a second independent open, unchanged owner/sequence evidence when available, exact bounded `CF_UNICODETEXT` readback and close. The adapter returns metadata only: fixed status/error, digest/counts, attempt/phase evidence and timestamps—never plaintext.

## Authorized files for Module 05

- `autonomous_ai/clipboard.py` (new)
- `tests/test_clipboard.py` (new)
- `docs/handoffs/m24b-clipboard-core.md` (new)

No other production, test, project or handoff file may be edited in this slice. In particular, do not change `__init__.py`, CLI, runtime, action approval/projections, Dashboard, persistence, packaging or shared interfaces.

## Required focused evidence

- Exact validation/canonicalization boundaries, surrogate/control rejection and buffer construction.
- Native call ordering, ownership transfer and cleanup for every pre/post-mutation failure.
- Bounded pre-write busy backoff, cancellation and deadline behavior.
- Exactly one mutation attempt, independent reopen/readback, owner/sequence change, malformed/oversized/unterminated data and exact match.
- Metadata-only result and sentinel scans proving no plaintext in returned structures/errors.
- Platform guard: importing/testing on non-Windows remains deterministic; production native calls fail closed when unsupported.

## Separate integration design task

Module 02 may document, but not implement, the volatile cross-process bridge needed for the Dashboard to hand confirmed plaintext to the autonomy runtime without database/temp-file persistence. It must compare a secured same-user Windows named pipe, a single-process combined host, and an operator-only Dashboard executor against the actual final architecture. The controller will not accept an operator-only shortcut as Stage 2 runtime integration unless its limitation is explicit and a compatible migration path exists.

## Still not approved

- Any live clipboard read/write.
- Dashboard/CLI/model access, runtime/action approval integration, IPC server/client, persistence or shared-interface changes.
- Any test that calls the real Windows clipboard.
