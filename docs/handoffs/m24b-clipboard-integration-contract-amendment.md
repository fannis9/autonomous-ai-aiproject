# M24B Phase 2A contract amendment — Module 08 required changes

- Date: 2026-11-04 (Asia/Shanghai)
- Status: normative amendment to `m24b-clipboard-integration-contract.md` and its `INTERFACES.md` entry; this amendment supersedes conflicting earlier wording.
- Scope: documentation only. No code, schema, service or clipboard operation changed/performed.

This amendment resolves the four blocking gates in `m24b-clipboard-integration-contract-review.md` and synchronizes atomicity, recovery, fake-adapter isolation and minimum Phase 2A tests. If this amendment and the earlier contract differ, this amendment governs.

## 1. Coordinator thread, SQLite connection and goal-run exclusion

The `PersistentGoalScheduler` owner/actor thread owns the coordinator object and the exact `SQLiteStore` connection passed to it. Construct the store, construct the coordinator, perform startup reconciliation, and call every coordinator method on that same scheduler worker thread. Dashboard HTTP threads receive only the revocable narrow capability and enqueue bounded immutable messages; they never share the store or call coordinator persistence methods. Do not create a second coordinator actor around the same store. If the scheduler actor is moved to another thread in a later approved design, create/open its own SQLite connection on that thread and marshal all coordinator calls there.

At proposal admission, snapshot `runtime-lease:<goal_id>` with its exact value and version, alongside `goal:<goal_id>`, `runtime:<goal_id>`, lifecycle run/lease/control, scheduler run/lease/control and current clipboard receipt rows. If `runtime-lease:<goal_id>` has a nonempty owner and `expires_at` is later than current UTC, reject with `clipboard_busy`; a newly proposed clipboard action never steals a live AgentRuntime goal lease. A missing lease, owner `None`/empty, or expired lease is an admissible no-owner snapshot. The ordinary AgentRuntime lease is not required to remain live at confirmation.

The prepare transaction includes the exact runtime-goal-lease snapshot in `expected_states`. In the transaction, before writing any state, the coordinator's transaction builder verifies the snapshotted lease was absent/unowned/expired at the captured transaction precondition and replaces that same row with an action-scoped lease owner `clipboard:<action_id>`, acquisition time and a bounded expiry. Because the transaction compares the exact observed state/version under `BEGIN IMMEDIATE`, a concurrently acquired/renewed runtime lease changes the row and makes the CAS fail; a lease that was already expired cannot become live without such a write. The temporary owner prevents an AgentRuntime from acquiring the same goal while the clipboard operation is in flight. The terminal-status transaction releases the temporary lease only if its owner is still exactly `clipboard:<action_id>`; startup reconciliation also releases only that exact stale owner. Never clear or overwrite a different owner. The runtime lease schema remains unchanged and no invented `run_id` is required for this row.

If the store primitive used by implementation cannot validate the exact snapshot and update the runtime lease, goal budget, runtime checkpoint, clipboard receipts and event atomically, stop before implementation and submit a narrowly scoped migration/primitive proposal. Do not use a pre-transaction read as a substitute for CAS.

## 2. Immutable prepared receipt plus current-status receipt

Use these existing JSON state keys (no schema change):

| Key | Meaning | Mutation rule |
|---|---|---|
| `clipboard:prepared-receipt:<action_id>` | Permanent immutable result of the one prepared transaction: action/request/goal IDs, prepared event ID, fixed digest/counts/operation, binding and budget snapshot metadata | Written exactly once in the prepared+budget transaction; never updated or deleted |
| `clipboard:request:<request_id>` | Current metadata-only status receipt for request lookup | Updated by proposal, prepared and terminal transitions |
| `clipboard:action:<action_id>` | Current metadata-only status receipt for action lookup | Updated in lockstep with request status |

The prepared transaction uses deterministic event ID `clipboard-prepared:<action_id>`, an idempotency payload binding all immutable prepared metadata, and `clipboard:prepared-receipt:<action_id>` as the idempotency primitive's `receipt_state_key`. It also updates both current-status keys, the exact `goal:<goal_id>` usage snapshot (`tool_calls_used + 1`), `runtime:<goal_id>.last_action=prepared`, and the action-scoped `runtime-lease:<goal_id>` owner in that same transaction. Terminal events update the two current-status keys (and release the matching action-scoped goal lease) but never touch the prepared receipt row. This keeps the idempotency primitive's receipt pointer fixed at the original prepared event while current status advances.

Before any prepare attempt for an existing request/action, first resolve both current-status keys and the permanent prepared receipt. If a valid prepared receipt exists, validate its fixed binding/idempotency data, return the current status, and invoke the adapter zero times regardless of whether current status is prepared, verified, uncertain, or unexecutable. `created=False` from the prepared transaction is also an unconditional zero-adapter-call path; read current status by the current-status keys and return it. The adapter is called exactly once only after the original prepared transaction returns `created=True` and all post-commit gates pass.

Same request/action ID with altered immutable payload is a conflict/fixed `clipboard_invalid_request` response; it never overwrites a receipt. Missing/corrupt prepared receipt, mismatching current status keys, broken `last_event_id` pointer, or disagreement with the deterministic prepared event fails closed: invoke no adapter, expose only conservative `uncertain/clipboard_unknown` if a prepared effect may exist, otherwise fixed unavailable/unknown metadata. Never repair by replaying the adapter. Persist current status in both keys atomically so request and action lookup cannot diverge.

## 3. Host-owned private capability and epoch linearization

`AssistantApplication` owns a private, monotonically increasing host-generation authority and the coordinator admission gate. It issues an immutable in-process `ClipboardCapability` whose closures capture the current generation. The generation/capability object is server-side only: never include it in DTOs, HTTP fields, logs, events, or durable state. Standalone Dashboard receives no capability.

Every `propose`, `confirm`, and any `status` call that can reconcile `prepared` checks the captured generation at capability entry and again after its message reaches the scheduler actor. `confirm` checks it a third time immediately before consuming the volatile claim; then it checks it again at the prepare gate. The final check and prepared database transaction are linearized against revocation by a host-owned private gate lock: the actor holds this lock from the last generation check through transaction commit; shutdown takes the same lock, closes admission and increments generation before proceeding. No lock is held across the clipboard adapter call. A call from an old generation returns fixed `clipboard_host_stopping` and performs no new state mutation.

Shutdown order is fixed: (1) under the generation gate, close capability admission and increment generation; (2) ask Dashboard server to stop accepting new HTTP requests; (3) bounded-drain accepted handlers; (4) if drain times out, abort active sockets and wait only the configured grace, retaining fixed `dashboard_drain_timeout`; (5) close Dashboard resources; (6) signal scheduler/lifecycle stop and bounded-join. A handler may outlive socket abort, but its captured generation is stale and it cannot create/claim/prepare a request. Status reads that do not mutate may return only content-free stale/stopping metadata; they may not reconcile state using a stale capability.

If shutdown wins the generation gate before prepared commit, the operation is unexecutable and the adapter is not called. If prepared commit wins first, it is permanently non-replayable. Generation revocation does not erase or silently roll back it; the scheduler-owned in-flight adapter call is allowed one bounded completion/cancellation path and must persist verified or a closed terminal result where possible. If shutdown/restart prevents a terminal commit, immutable prepared receipt remains and current status is conservatively treated as uncertain. Never signal success solely because the HTTP handler drained or its response was sent.

## 4. Total phase-aware core error mapping

The coordinator accepts exactly `ClipboardOperationError` with strictly validated metadata. Require exact `bool` `execution_started`; `status` must equal `unexecutable` when false and `uncertain` when true; `action_id`, digest/counts must match the pending request; phase must be a known core phase; `attempt_count` must be 0 when false and exactly 1 when true. Any invalid type, mismatched field, invalid phase, contradictory status/attempt count, unknown code, or unknown exception type is mapped to `uncertain/clipboard_unknown`. Unknown exception types never prove pre-mutation, even if their text suggests otherwise. Exception message/repr/traceback/native detail is never exposed.

For a well-formed typed `ClipboardOperationError`, only a valid pre-mutation code/phase tuple with `execution_started=False` may map to `unexecutable`. The table is total over every code in `autonomous_ai/clipboard.py`'s `_ERROR_CODES`; “other flag value” means the metadata is contradictory and therefore maps to `uncertain/clipboard_unknown`.

| Core `error_code` | Valid phase(s) when `execution_started=False` | False → status / outward error | Valid phase(s) when `execution_started=True` | True → status / outward error |
|---|---|---|---|---|
| `clipboard_invalid_request` | `validation` | `unexecutable / clipboard_invalid_request` | none | contradictory → `uncertain / clipboard_unknown` |
| `clipboard_confirmation_required` | `validation` | `unexecutable / clipboard_confirmation_required` | none | contradictory → `uncertain / clipboard_unknown` |
| `clipboard_non_sensitive_attestation_required` | `validation` | `unexecutable / clipboard_non_sensitive_attestation_required` | none | contradictory → `uncertain / clipboard_unknown` |
| `clipboard_cancelled_before_write` | `pre_write`, `cancelled`, or a pre-mutation phase (`owner_window`, `allocate`, `open_write`) | `unexecutable / clipboard_cancelled_before_write` | none | contradictory → `uncertain / clipboard_unknown` |
| `clipboard_timeout_before_write` | `pre_write`, `timeout`, or a pre-mutation phase (`owner_window`, `allocate`, `open_write`) | `unexecutable / clipboard_timeout_before_write` | none | contradictory → `uncertain / clipboard_unknown` |
| `clipboard_busy` | `validation` or `open_write` | `unexecutable / clipboard_busy` | none | contradictory → `uncertain / clipboard_unknown` |
| `platform_unsupported` | `validation` | `unexecutable / clipboard_unavailable` | none | contradictory → `uncertain / clipboard_unknown` |
| `clipboard_unavailable` | `owner_window` or `allocate` | `unexecutable / clipboard_unavailable` | `empty`, `close_write`, `open_readback`, `readback`, `close_readback`, or `complete` | `uncertain / clipboard_unavailable` |
| `clipboard_empty_failed` | none | contradictory → `uncertain / clipboard_unknown` | `empty` | `uncertain / clipboard_write_failed` |
| `clipboard_set_failed` | none | contradictory → `uncertain / clipboard_unknown` | `set` | `uncertain / clipboard_write_failed` |
| `clipboard_close_failed` | none | contradictory → `uncertain / clipboard_unknown` | `close_write` or readback-close phase (`readback`) | `uncertain / clipboard_write_failed` for `close_write`; `uncertain / clipboard_readback_failed` for readback close |
| `clipboard_readback_busy` | none | contradictory → `uncertain / clipboard_unknown` | `open_readback` | `uncertain / clipboard_readback_failed` |
| `clipboard_readback_unavailable` | none | contradictory → `uncertain / clipboard_unknown` | `open_readback` or `readback` | `uncertain / clipboard_readback_failed` |
| `clipboard_readback_mismatch` | none | contradictory → `uncertain / clipboard_unknown` | `readback` | `uncertain / clipboard_readback_mismatch` |
| `clipboard_owner_changed` | none | contradictory → `uncertain / clipboard_unknown` | `readback` | `uncertain / clipboard_readback_mismatch` |
| `clipboard_sequence_changed` | none | contradictory → `uncertain / clipboard_unknown` | `readback` | `uncertain / clipboard_readback_mismatch` |
| `clipboard_protocol_invalid` | none | contradictory → `uncertain / clipboard_unknown` | `readback` | `uncertain / clipboard_protocol_invalid` |
| `clipboard_timeout` | none | contradictory → `uncertain / clipboard_unknown` | any known phase from `empty` onward, plus `timeout`/`cancelled` | `uncertain / clipboard_timeout` |
| `clipboard_cancelled` | none | contradictory → `uncertain / clipboard_unknown` | any known phase from `empty` onward, plus `timeout`/`cancelled` | `uncertain / clipboard_cancelled` |
| `clipboard_unknown` | `validation`, `owner_window`, `allocate`, `open_write`, `pre_write`, `cancelled`, or `timeout` | `unexecutable / clipboard_unknown` | `empty`, `set`, `close_write`, `open_readback`, `readback`, `close_readback`, or `complete` | `uncertain / clipboard_unknown` |

For `clipboard_close_failed`, the core currently reports write-close as `close_write` and readback-close as `readback`; map exactly as tabled. It does not report `close_readback` for that failure path. An error-code/phase pair outside the table is contradictory and fails closed as `uncertain/clipboard_unknown`. Exact `ClipboardResult(status="verified", verified=True, matching action/digest/counts, phase="complete", attempt_count=1)` alone maps to `verified` with no error. Any malformed success result maps to `uncertain/clipboard_protocol_invalid`.

## 5. Atomic budget, prepare, recovery and fake-only boundary

The prepared transaction is all-or-nothing across the immutable prepared receipt, both current-status receipts, existing goal counter `+1`, runtime prepared checkpoint, exact action-scoped runtime goal lease, and one metadata-only event. It uses expected value/version snapshots for every updated row and fresh transaction-time lifecycle/scheduler lease checks. Budget exhaustion, competing goal lease, changed goal/runtime/control/lease snapshot, expired lifecycle/scheduler lease, database conflict or transaction failure means zero adapter calls and no partial increments. Only `created=True` from this exact transaction permits one adapter call. Idempotent `created=False` and every error path call it zero times.

The one tool-call budget unit is permanently consumed once the prepared transaction commits, including known pre-mutation adapter failure/contention/timeout/platform unsupported; no refund or same-action retry. Before that commit, admission/claim/failed CAS consumes zero. Crash after commit but before adapter call is recovered as uncertain. After an adapter exception, status is unexecutable only for strictly valid typed `execution_started=False`; otherwise uncertain. Failure to durably commit a terminal status leaves immutable prepared evidence and is treated as uncertain. Successful adapter readback is not reported verified until its metadata-only verified current-status event/state commit succeeds.

Clipboard is not registered in `AgentRuntime.tools`, generic action approval, or generic `recover_action`. Startup reconciliation discards bodies, pending claims and old capability generations. For each permanent prepared receipt without current `verified`, atomically mark current status uncertain when possible and release only its matching `clipboard:<action_id>` runtime lease; if reconciliation cannot commit, continue to present uncertain and prohibit execution. The receipt is never fed to cognition or used to reconstruct text.

Coordinator construction requires a non-null injected adapter protocol; it has no default argument and never constructs `WindowsClipboardAdapter` or `_WindowsClipboardNative`. All Phase 2A coordinator tests use a recording fake adapter. Test setup patches the `WindowsClipboardAdapter` default/native construction path to raise and proves the complete coordinator test suite still passes. The isolated core's existing fake-native tests remain separate; coordinator tests must not instantiate the native implementation.

## 6. Minimum Phase 2A tests

| Area | Required cases and assertions |
|---|---|
| Thread/SQLite affinity | create/store/coordinator and every persistence method on scheduler actor thread; handler thread uses only capability; wrong-thread coordinator call fails before DB or adapter; standalone gets no capability |
| Goal lease CAS | absent, unowned, expired, active competitor, acquisition race, renew/version race; prepared transaction claims action-scoped owner and terminal/recovery releases only exact owner |
| Atomic transaction/budget | success; each expected row changed; fresh lifecycle/scheduler lease expired; exhausted budget; competing goal lease; injected failure/rollback; no partial writes; exactly one increment |
| Permanent/current receipts | replay while prepared and after verified/uncertain/unexecutable; altered immutable payload; missing/corrupt prepared receipt; stale last-event pointer; current-key divergence; all replay cases zero adapter calls and return conservative current metadata |
| Epoch | old-generation before proposal, queued then revoked, confirm revoked before claim, revoked between claim/prepare gate, revocation after prepared, late handler after drain timeout, lost response; no stale mutation/call; prepared action never replayed |
| Error mapping | table-driven every core code × both execution_started values; each valid phase; invalid/unknown phase; mismatched status/attempt/action/hash/count; unknown code/exception; verified malformed result; no prose leak |
| Volatile privacy | exact DTO/Unicode/normalization/limits; sentinel only in preview/core memory; absent from every SQLite event/state/receipt, log/error/status/repr; clear on terminal/invalidation/restart |
| Restart boundaries | before prepared; after commit before adapter; in adapter; after adapter before terminal commit; after verified commit before response; no body restore and no replay |
| Budget/lifecycle | no budget before commit; one permanent increment after commit even pre-mutation error; pause/stop/control/lease loss/budget/goal version races fail safely |
| Native isolation | mandatory fake injection; patch default/native construction to raise across suite; static search proves no coordinator/host/Dashboard registration can reach native adapter by default |

## 7. Schema migration conclusion

**No schema migration is required**, provided implementation uses the existing schema-v3 JSON state and event rows for the three receipt keys, `goal:<id>`, `runtime:<id>`, and `runtime-lease:<id>`, and commits all prepared-time changes through one existing multi-state/event transaction. Both immutable and current receipts are ordinary versioned state values; the runtime lease is already an ordinary state value. This is compatible with the current store's fixed tables and atomic transaction API. The code must stop and ask for a schema/primitive amendment if it cannot atomically compare/update these rows or enforce runtime-lease expiry/CAS; it may not weaken the contract to fit sequential helper calls.

## Handoff

Changed documentation only: `docs/project/INTERFACES.md`, `docs/handoffs/m24b-clipboard-integration-contract.md`, and this amendment. No code/schema/service/clipboard operation changed or ran. Required verification is documentation whitespace/diff check only; no tests are run for this documentation task. Phase 2A implementation remains fake-adapter-only. Phase 2B/2C boundaries remain as frozen in the base contract and integration approval.
