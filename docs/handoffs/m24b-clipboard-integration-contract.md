# M24B clipboard integration contract — Phase 2A freeze

- Date: 2026-11-03 (Asia/Shanghai)
- Owner: Module 01 — interface and cross-module contract
- Status: Phase 2A contract frozen for the authorized fake-adapter integration; no live clipboard access authorized.
- Modified files: `docs/project/INTERFACES.md` and this handoff only.

## Goal and scope

Freeze the typed proposal/preview/confirm/status records, scheduler-owned volatile plaintext lifecycle, complete request/action/goal/lifecycle/scheduler/budget binding, one-shot claim and atomic prepared/budget ordering, durable metadata/privacy rules, status/error vocabulary, narrow Dashboard capability, standalone unavailability, assistant-host drain/late-handler behavior, recovery matrix, and Phase 2B/2C authorization boundary.

This contract assumes the unified `assistant-run` host and keeps `PersistentAutonomyService`/scheduler as authority owners. It does not change code, database schema, generic action allowlists, or native clipboard behavior. No service was stopped and no clipboard was accessed.

## Sources reviewed

- `AGENTS.md`
- `docs/project/M24B_CLIPBOARD_INTEGRATION_APPROVAL.md`
- `docs/handoffs/m24b-integration-architecture-decision.md`
- `docs/handoffs/m24b-combined-host-security-review.md`
- `docs/handoffs/m24b-clipboard-contract.md`
- `docs/handoffs/m24b-clipboard-core-review.md`
- `docs/handoffs/m24b-assistant-host-phase1-review.md`
- `docs/handoffs/m24b-assistant-host-phase1.md`
- `docs/project/INTERFACES.md`
- `autonomous_ai/assistant_host.py`, `autonomy.py`, `scheduler.py`, `goals.py`, `action_approval.py`, `runtime.py`, `store.py`, `dashboard.py`

The checkout contains extensive pre-existing modified/untracked work, including the current host/runtime implementation. Those files were not altered by this task.

## Frozen interface summary

`INTERFACES.md` now specifies immutable exact-field `ClipboardProposalIn`, `ClipboardPreview`, `ClipboardConfirmIn`, and `ClipboardStatus` records; closed status/error values; capability methods; plaintext handling; atomic sequencing; durable whitelist; recovery rules; and phase boundaries. Key decisions:

- Only the scheduler-owned serialized coordinator keeps admitted plaintext and invokes an injected adapter. HTTP handlers only validate and send narrow bounded messages.
- `assistant-run` alone receives a `ClipboardCapability` with `propose`, `confirm`, and content-free `status`. Both standalone commands are clipboard-unavailable. Existing `ActionApprovalService` allowlist/projection is not widened.
- Proposal fields are exact `{request_id, operation, goal_id, text}`; confirm carries exact IDs, operation, hash/counts, explicit confirmation and non-sensitive attestation, but no body. Preview is the only full-text response and contains the complete canonical text and required warning/metadata.
- One active pending proposal and one bounded mailbox slot; TTL is 60 seconds from scheduler admission, monotonic for enforcement. All captured identity/budget values are authoritative server-side binding data, never client authority.
- On confirm, scheduler actor validates and consumes the one-shot volatile claim. A single existing-store transaction writes `prepared`, increments the goal's tool-call use once, and updates its runtime checkpoint, rechecking snapshots/fresh leases. The adapter runs only when the transaction reports a newly created commit; idempotent replay returns durable status and never calls the adapter. Readback belongs to this one tool-call budget unit.
- Plaintext never enters durable data or diagnostics. Durable state/event records use only the enumerated IDs, fixed operation/state/error, digest/counts, attempt/timing data, identity/lease/budget snapshot metadata and fixed verification labels.
- `prepared` without a durable verified receipt always recovers as terminal `uncertain`; no request/action ID is replayed. Preview, confirmation claim, busy wait, or failed prepare transaction consumes no budget. A call attempted after prepared but known to fail before mutation is terminal `unexecutable` and the consumed tool-call budget is not refunded.
- Host shutdown closes/increments bridge epoch, closes HTTP admission, performs bounded drain and abort/grace, closes Dashboard, then signals autonomy. Drain timeout is always a fault. Late old-epoch handler calls cannot commit or execute; a prepared action remains subject to terminal verified/uncertain recovery.

## Current-interface fit and persistence decision

The current store schema is v3 and `SQLiteStore.update_states_with_idempotent_event` supports atomic expected-state validation, transaction-time fresh-lease checks, one idempotent event and multiple state-row updates in one SQLite transaction. Existing state keys are JSON snapshots, so a dedicated fixed clipboard receipt key can be committed alongside the existing `goal:<goal_id>` state and `runtime:<goal_id>` checkpoint without adding a table or column.

`GoalManager.consume_tool_call` and the current `ActionApprovalService` flow each perform separate calls today; they do not provide the required atomic cross-state transition as-is. The contract therefore requires a dedicated coordinator transaction using the existing generic multi-state store primitive, not sequential calls to those helpers. Any inability to safely encode the enumerated fixed metadata in generic state/event JSON is a stop condition and requires an exact schema-migration proposal before implementation.

**Conclusion: Phase 2A is implementable without a schema migration** using the existing event and versioned-state primitives, provided the prepared marker, goal budget increment and runtime prepared checkpoint are written in that single transaction. This is a contract feasibility conclusion, not evidence that the required implementation already exists or has been tested.

## Persistence privacy boundary

Durable whitelist is limited to request/action/goal IDs, fixed operation/status/error, canonical content SHA-256 and scalar/UTF-8 byte counts, attempt count, created/expiry/confirmation/prepared/completion timestamps, goal version and budget snapshot, autonomy run ID/lifecycle lease owner, scheduler run/owner/parent, fixed encoding/verification labels, event/correlation IDs, and existing goal usage/checkpoint metadata.

Absolutely forbidden from SQLite state/events/receipts, logs, exception text, telemetry, generic snapshots/projections, CLI output, crash diagnostics, URLs, command line, environment, temp files, browser persistence, and generic module/worker messages: raw text, encoded/reversible text, snippets, old clipboard contents, complete DTOs, prompts/responses, confirmation secrets/nonces, arbitrary native error prose. Full canonical text is permitted only in the explicitly authenticated transient preview response with no-store and literal UI rendering.

## Host drain and late handlers

Phase 1 review accepts bounded handler tracking and drain: shutdown closes admission; the host drains to the configured bound; on timeout it aborts active client sockets and waits a short bounded grace; it closes Dashboard resources and only then signals autonomy. Timeout remains a fixed host fault even if handlers later exit. Python cannot forcibly terminate a handler stuck in application code, so such a daemon thread may outlive the fault result.

Phase 2 bridge handlers must capture a host epoch and use only the narrow capability. Shutdown invalidates the epoch and coordinator admission before HTTP stop. A queued or late call from an old epoch is rejected without store writes or adapter invocation. Socket abort/lost response is not proof of handler cancellation. If the coordinator already committed prepared, that action is not canceled/replayed; it must resolve to verified/uncertain or remain prepared and recover as uncertain. Host must not label unresolved prepared work cleanly stopped.

## Phase 2 authorization and file boundary

- **Phase 2A:** authorized by `M24B_CLIPBOARD_INTEGRATION_APPROVAL.md`: freeze this contract; implement dedicated scheduler-owned coordinator and focused tests using injected fake adapter only. No routes, real adapter, schema change, or live clipboard access. This documentation task modified only the two authorized documents.
- **Phase 2B:** separate slice under the same approval: `assistant-run`-only capability injection and Dashboard authenticated POST/preview/confirm/status/UI wiring. Candidate owner paths are Module 02 (`autonomous_ai/assistant_host.py`, `autonomous_ai/__main__.py`) and Module 08 (`autonomous_ai/dashboard.py`, `autonomous_ai/dashboard_static/`). These are not concurrent-edit authorization; exact file ownership must be coordinated before changes. Preserve no-store, strict bounds, literal rendering, standalone unavailable, host epoch and drain behavior; no generic action permission widening.
- **Phase 2C:** separate acceptance slice: end-to-end HTTP/runtime/fake-adapter tests, privacy scanning, concurrency, stale/duplicate/expiry, budget/lifecycle, prepared recovery, shutdown/drain, lost response and no-replay tests, followed by independent Module 08 review. Exact test paths/run list must be agreed in that task handoff. No real clipboard API.
- Any schema migration, capability in standalone mode, permission allowlist expansion, default/native adapter call, changed host topology, or real OS clipboard access is outside these boundaries and requires a written controller amendment; live access requires a separate explicit authorization.

## Verification and handoff

- Documentation only; no tests run, no services started/stopped, no schema/code changes and no clipboard API access.
- `git diff --no-index --check -- NUL docs/project/INTERFACES.md` and `git diff --no-index --check -- NUL docs/handoffs/m24b-clipboard-integration-contract.md` — passed with no whitespace diagnostics. Git's no-index mode returns 1 because these files are untracked in this worktree.
- Interface change: approved contract baseline recorded in `INTERFACES.md`; implementation remains future work within the separate Phase 2A authorization.
- Cross-module impact: Modules 01/02/05/08; Phase 2B requires 02/08 file coordination.
- Recommended next step: Module 02 implements the Phase 2A coordinator exactly against the frozen transaction/DTO contract with fake adapter only, then requests review before Phase 2B wiring.

## Saveable summary

M24B Phase 2A now has a frozen typed, scheduler-owned clipboard contract in `INTERFACES.md` and this handoff. The integrated host alone may inject a narrow proposal/confirm/status capability; standalone commands remain unavailable. The scheduler actor atomically claims confirmation and commits prepared state, one goal tool-budget increment and runtime checkpoint in one existing-store transaction before a single fake-adapter call. Plaintext stays volatile and is strictly excluded from durable/diagnostic fields. Prepared without verified always recovers uncertain and cannot replay. The generic v3 store can express the required transaction, so no schema migration is needed. Phase 2B Dashboard wiring and Phase 2C fake end-to-end acceptance remain separately bounded; no native clipboard access was performed or authorized here.

## Normative amendment — 2026-11-04

This contract is amended by [the Module 08 required-changes amendment](m24b-clipboard-integration-contract-amendment.md), which supersedes conflicting earlier wording. It freezes scheduler-actor/SQLite thread affinity; exact goal-lease CAS and action-scoped lease claim/release; permanent immutable prepared idempotency receipt separate from advancing current-status receipts; host-owned private generation capability and revocation linearization; a total phase-aware map for every core adapter error; permanent atomic budget+prepared semantics; fake adapter as mandatory constructor injection; and the detailed minimum test matrix. The no-schema-migration conclusion remains valid using current schema-v3 generic state/event transactions only, and requires a migration proposal if those atomic CAS/update guarantees cannot be met. No code/schema change or live clipboard access is authorized by this documentation amendment.
