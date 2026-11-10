# M24B clipboard integration — Phase 2 implementation approval

Date: 2026-11-03  
Controller decision: **approved for fake-adapter integration only; live Windows clipboard access remains prohibited**

## Preconditions and architecture

The isolated clipboard adapter core is accepted within its fake-native scope, and the unified `assistant-run` host Phase 1 has passed controller tests and final Module 08 review. Phase 2 may now connect a narrowly typed volatile clipboard workflow to that unified host. `PersistentAutonomyService` and its scheduler remain the authority owner. Dashboard request threads remain untrusted input/UI threads and may never call `WindowsClipboardAdapter`, `AgentRuntime`, the store writer, goal budget methods, or a generic service locator directly.

Standalone `dashboard` and `autonomy-run` commands must remain clipboard-unavailable. Only `assistant-run` may receive the narrow integration capability. M15 `ModuleHost` remains a fixed module lifecycle host and is not extended into a runtime service locator.

## Authorized product flow

1. The user enters one bounded plain-text value in the local Dashboard. Validate the exact fixed schema, 1–2,000 Unicode scalars, at most 8,000 UTF-8 bytes, and the existing clipboard core character rules before admission.
2. Keep the exact text only in a short-lived in-process volatile record owned by a dedicated scheduler-side clipboard coordinator. Do not place plaintext in SQLite, events, logs, URLs, command arguments, environment variables, temporary files, generic snapshots, receipts, exception text, or model prompts.
3. Display the full exact text with character/byte counts, SHA-256 digest, a warning that the previous clipboard value will be replaced and local applications may observe the new value, plus a required user assertion that the value is non-sensitive.
4. Require a fresh explicit confirmation bound to request ID, exact digest/counts, operation, expiry, current run ID, lifecycle lease owner, scheduler owner, goal ID and budget snapshot. Edit, reload, expiry, stop/pause, lease loss, coordinator restart or duplicate submit invalidates the volatile request.
5. The scheduler-side coordinator atomically claims the one-shot confirmation, rechecks lifecycle/lease/scheduler/goal budget, writes a metadata-only durable `prepared` marker, consumes exactly one goal tool-call budget, and invokes one injected clipboard adapter call. Readback is part of that one call.
6. Only an exact independent adapter readback becomes `verified`. Any failure after mutation may have begun becomes terminal `uncertain`. A prepared record without a durable verified result is terminal uncertain on restart. There is no automatic retry, replay, old-value read, backup, restore, paste, keystroke or alternate action.
7. Dashboard shows only a fixed status/error vocabulary and metadata after execution. Volatile plaintext is cleared after denial, expiry, claim, terminal result, close, lifecycle stop or host fault.

## Authorized implementation slices

### Phase 2A — contract and coordinator

- Freeze typed request/preview/confirmation/result interfaces and metadata-only persistence/event vocabulary in `docs/project/INTERFACES.md` and a handoff.
- Add a dedicated coordinator module and focused tests. It must accept an injected adapter; all automated tests use a fake adapter.
- Reuse existing lifecycle, lease, scheduler-owner and goal-budget primitives rather than duplicating authority.
- If a new durable marker cannot be represented safely by existing event/state interfaces without a schema migration, stop and submit the exact migration proposal before changing schema.

### Phase 2B — unified-host and Dashboard bridge

- Inject only a narrow proposal/confirm/status capability into the integrated Dashboard construction path.
- Add POST-only, same-origin, control-token authenticated, strict-size/exact-schema, `no-store` routes. No plaintext in GET/query/snapshot/receipt/catalog routes.
- Render preview text only with `textContent`; clear it on close, expiry, edit, stale response and page teardown where practical.
- Preserve the Phase 1 admission/drain/abort ordering. A late handler after drain timeout must not execute or replay a clipboard operation.
- Standalone Dashboard returns capability unavailable and never constructs a coordinator or adapter.

### Phase 2C — fake-adapter integration gate

- Exercise the full browser/HTTP → volatile coordinator → lifecycle/budget/prepared → injected fake adapter → verified/uncertain status path.
- Test concurrent confirms, duplicate/expired/stale requests, pause/stop/lease loss, budget exhaustion, prepared crash recovery, Dashboard restart, host shutdown/drain timeout, lost response, adapter timeout and exact no-replay behavior.
- Scan the test database, events, logs, snapshots and public result structures for plaintext sentinels.
- Run focused suites plus affected Dashboard, runtime, scheduler, goal, approval, host and recovery regression suites. Module 08 must issue an independent acceptance review.

## Explicitly prohibited in Phase 2

- Calling the real Windows clipboard API or default `WindowsClipboardAdapter` in any test, service or manual drill.
- Reading the preexisting clipboard, monitoring clipboard history, restoring the previous value, or using formats other than `CF_UNICODETEXT` in the already approved core.
- Making the operation model-callable, autonomous, proactive or silently approved.
- Giving Dashboard handlers direct adapter/runtime/store/budget authority or adding a generic service locator.
- Persisting plaintext or weakening existing content-free Dashboard/action projections.
- Retrying or replaying after `prepared`, timeout, uncertain outcome, process restart or lost response.
- Changing the persistence schema without a separate written controller amendment.

## Ownership and file boundaries

- Module 01: interface/contract freeze and cross-module invariants.
- Module 02: scheduler-owned volatile coordinator, lifecycle/budget/prepared/no-replay integration, host injection and focused runtime tests.
- Module 05: adapter seam consultation only; do not change or call the native adapter unless a reviewed defect requires a separately recorded correction.
- Module 08: Dashboard transient route/UI implementation or review as assigned, privacy scan, concurrency/recovery review and final integration decision.
- Controller: resolve contract conflicts, run combined tests, inspect durable/public surfaces, and authorize any later live acceptance separately.

Implementation handoffs must list exact files, interfaces, commands/results, known limits and cross-module impact. Modules must not edit each other's owned files concurrently without controller coordination.

## Acceptance boundary

Phase 2 is complete only when the entire integrated path passes with an injected fake adapter, plaintext exclusion is evidenced, restart/no-replay behavior is verified, and Module 08 accepts it. That result still does **not** prove the Windows ctypes boundary or authorize a live clipboard operation. Any live acceptance requires a new user-facing request naming the exact text/consequence and a separate controller approval.
