# M24B Phase 2A clipboard coordinator handoff

- Date: 2026-11-04 (Asia/Shanghai)
- Scope: scheduler actor coordinator, focused tests and this handoff only.
- Contract basis: `INTERFACES.md`, the M24B integration contract and its 2026-11-04 Module 08 amendment.

## Implemented

`autonomous_ai/clipboard_coordinator.py` adds frozen input/preview/status DTOs, a mandatory injected adapter, bounded volatile pending text, one pending confirmation, strict UUID/content validation, digest/count binding, monotonic expiry, and body-free persisted metadata. Coordinator entry points enforce the constructing actor thread. Its private generation capability checks at entry/dequeue, and the prepare commit shares a revocation gate with generation invalidation.

Proposal snapshots lifecycle/scheduler identities and leases, goal/runtime state and the exact `runtime-lease:<goal_id>` row. A live runtime goal owner is rejected. The prepared transaction CASes the saved request/action/goal/runtime and runtime-lease snapshots, checks fresh lifecycle and scheduler leases, increments the goal tool budget, updates the runtime prepared marker, writes both current status receipts, writes the permanent `clipboard:prepared-receipt:<action_id>`, and claims `runtime-lease:<goal_id>` as `clipboard:<action_id>`. The adapter is called only on a newly created prepare transaction. Terminal transitions update both current receipts and release only the matching action-scoped lease; the immutable receipt remains untouched. Startup turns pending requests into expired and prepared requests into uncertain without restoring a body or replaying the adapter.

The adapter result/error boundary checks exact metadata, action/digest/count binding, phase, status and attempt count. The core error map follows the amendment table and unknown/malformed errors fail closed. The coordinator module does not construct or reference a native adapter.

## Tests and verification

`tests/test_clipboard_coordinator.py` covers verified completion and atomic budget use, reentrant/concurrent confirmation rejection, terminal replay, generation revocation, runtime lease contention, goal version race, restart recovery, core error mapping representatives for all core codes, mandatory injection, and plaintext sentinel absence from persistence/status representations.

- `py_compile` passed for coordinator and focused tests using the bundled Python interpreter.
- A direct bundled-Python fake-adapter smoke check passed: verified result, exactly one tool-budget increment, action-scoped goal lease released, and terminal replay returned verified without another adapter call.
- Static search found no `WindowsClipboardAdapter` construction, `_WindowsClipboardNative` reference, or plaintext sentinel in the coordinator.
- `git diff --check` passed for the three authorized paths.
- Focused tests use the repository's standard `unittest` runner; `python -m unittest tests.test_clipboard_coordinator -v` passed (9 tests). No full-suite tests were run.

## Limits

This slice does not wire an HTTP handler or scheduler mailbox; an integrated host must marshal immutable capability calls onto the same scheduler actor that owns the SQLite connection. No Dashboard route, schema migration, native clipboard access, or live clipboard operation was added or performed. Phase 2B/2C remain outside this handoff.
