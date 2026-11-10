# Module 10 Phase 2A: Relationship and Commitment Assertions Contract Proposal

**Status: Contract approved; bounded volatile in-memory prototype implemented and accepted by Module 08.** Architecture review accepted the revised contract; three implementation reviews rejected earlier revisions, and the fourth review accepted the corrected implementation within the already-authorized Phase 2A boundary. Persistence and integration are **Not approved**. See [architecture review](relationship-commitment-contract-integration-review.md) and [implementation review with full audit trail](relationship-commitment-phase2a-integration-review.md).

## Repository facts checked

- Phase 1 `project_experience_timeline()` is a deterministic, read-only, non-persisted projection; its 14-event allowlist and no-payload boundary are unchanged.
- `MemoryStore` persists free-text content, source event IDs, confidence, validity, status/conflict metadata and history. `self_state` is only a category; no general deletion API was found.
- `Event` has arbitrary payload; payload privacy depends on callers. `SQLiteStore` uses WAL, append-only events, expected-version state writes and event-ID idempotency. No general physical-erasure guarantee for journal/WAL/backups/copies exists.
- `GoalKind.COMMITMENT` is a schedulable Goal kind, not evidence of user authorship or a relationship assertion. `GoalManager` owns separate Goal lifecycle/admission/budgets.

These are observations, not approval to extend those systems.

## Purpose, scope and non-goals

Propose a narrow, structured record of what one user explicitly stated about the user↔agent interaction, boundaries, communication mode, or a user-stated commitment. It says only that the user expressed/confirmed a structured value; it does not prove external truth, mutual agreement, AI capability, AI consent, AI promise, performance, completion, relationship quality, or consciousness.

Phase 2A is exactly one user-agent scope and the three closed kinds with the value sets below. It excludes self-state, rhythm, attention, model-inference candidates, personality/preferences beyond the enumerated communication codes, and all broad `ContinuityCandidate`/`ContinuityDecision` concepts. Those remain separate unapproved proposals.

Non-goals: profile mining from chat/desktop, natural-language extraction, third-party graph, arbitrary relationship narratives, sentiment/trust/intimacy scores, automatic commitment creation, permission/consent inference, goal creation, persistence, UI, or export.

## Trusted authority context

Authority cannot be supplied as a normal command field. The host must inject an unforgeable `TrustedAuthorityContext` obtained only from the direct user-entry boundary; the processor accepts the context object by identity/capability and never derives it from command data. The direct-user entry boundary must mark input provenance before model/tool processing. Model output, tool output, quoted/referenced material, imported text, transcript/replay content, desktop observation and reflection have no authoring capability, even if their text resembles a user command.

Two capabilities are proposed: `DIRECT_USER_AUTHOR` for a structured command entered directly by the user, and `EXACT_USER_CONFIRMATION` for an explicit confirmation of a displayed candidate. The confirmation capability is bound to the canonical tuple `(scope, kind, value, valid_from, valid_until, expires_at, request_id)` and a one-use confirmation nonce. Any change to one bound field invalidates it. The host, not the model or processor caller, creates and consumes the capability. User-authored candidate content is parsed into the closed schema at the trusted boundary; raw message text is never passed to or retained by the domain processor.

`owner=user|agent|both` on a commitment means only “the user stated that this structured commitment concerns this named owner.” For `agent` or `both`, it must never be rendered or used as evidence that the AI has promised, agreed, consented, is capable, or completed the commitment. The object is a user assertion, not an AI undertaking. Any AI commitment requires a separate explicitly authorized product contract and is out of scope.

## Frozen Phase 2A object and closed vocabulary

These conceptual names are frozen for the proposed slice only. No `other`, custom, string, prose, URL, names, secrets, or free-text escape hatch is allowed.

| Field | Frozen proposal |
|---|---|
| `lineage_id` | Opaque random ID for a correction lineage; not content-derived. |
| `assertion_id` | Opaque random ID for one immutable revision. Distinct from lineage ID. |
| `scope` | Exactly `user_agent_pair`; processor instance is bound to one opaque user ID and one fixed agent ID outside command-controlled data. No third-party/cross-user scope. |
| `kind` | Exactly `interaction_boundary`, `communication_preference`, or `user_agent_commitment`. `user_stated_relationship_label` is removed from Phase 2A. |
| `value` | Exactly one closed value record from the frozen sets below. Reject unknown keys and extra fields. |
| `authority` | Derived from trusted context: `user_authored` or `user_confirmed`; never accepted as caller-supplied data. |
| `source_class` | Derived from trusted context: `direct_user_entry` or `explicit_confirmation`; never accepted from model/tool/transcript metadata or caller-supplied command fields. |
| `evidence_refs` | Zero or more bounded opaque handles supplied and validated by the trusted host. Processor stores/compares handles only and never resolves/dereferences them. No source payload is accepted. |
| timestamps | `created_at`, `confirmed_at`, optional `valid_from`, `valid_until`, `expires_at`, `revoked_at`, `deleted_at`; trusted fixed UTC clock supplies generated timestamps. |
| `revision` | Positive integer within lineage; each accepted successor is previous revision + 1. |
| `status` | Closed enum below; no `contested` state. Conflicts are command results, not object states. |
| `privacy_class`, `retention_class` | Exactly `sensitive_user_assertion` and `volatile_process_only`. No persistent retention class is defined in Phase 2A. |
| `predecessor_assertion_id` | Optional link for correction/supersession; same lineage only. |

Frozen values:

- `interaction_boundary`: `{boundary_code, setting}` where `boundary_code` is `no_unsolicited_desktop_action`, `ask_before_external_side_effect`, or `no_sensitive_detail_recall`; `setting` is `enabled` or `disabled`. This records a user-stated interaction boundary only; it is not a permission or a complete consent policy.
- `communication_preference`: `{preference_code, setting}` where `preference_code` is `concise_responses`, `ask_one_question_at_a_time`, or `avoid_unsolicited_follow_up`; `setting` is `enabled` or `disabled`. This does not authorize memory or profiling.
- `user_agent_commitment`: `{commitment_code, owner}` where `commitment_code` is `provide_status_update`, `review_user_supplied_material`, or `complete_user_defined_checklist`; `owner` is `user`, `agent`, or `both`. These codes record the user's stated structured assertion only. In particular `agent`/`both` never means the AI agreed or can perform it.

No parameters, durations, dates inside values, or additional codes are supported in this first slice. Validity timestamps are separate fields. Adding any enum value requires a new review.

## Evidence and privacy

Evidence references are opaque handles. The trusted host validates that a handle refers to an eligible direct authorship/confirmation receipt before passing it; the pure processor never dereferences, looks up or fetches it. Missing or invalid authority context rejects the command. The processor and all domain errors/results must not contain raw content, source payload, prompt, transcript, event body, arbitrary reason text, or content-derived digest. Error results use fixed reason codes and opaque IDs only.

No raw chat/desktop material, model/tool output, screenshot, UIA tree, transcript, prompt, or copied evidence is accepted or retained. Structured values and timestamps remain sensitive. There is no Dashboard, log, export or UI contract in Phase 2A. A future surface needs a separate proposal. No persisted privacy/retention promise is defined here.

## Closed lifecycle and effective-active rule

Statuses are exactly `candidate`, `pending_confirmation`, `active`, `corrected`, `superseded`, `revoked`, `expired`, `rejected`, `abandoned`, and `deleted`. `contested` is deliberately removed: a conflict is an atomic command rejection/result and never a stored assertion state.

```text
candidate -> active (only with `DIRECT_USER_AUTHOR`) | pending_confirmation | rejected | abandoned | expired | deleted
pending_confirmation -> active | rejected | abandoned | expired | deleted
active -> corrected | superseded | revoked | expired | deleted
corrected/superseded/revoked/expired/rejected/abandoned -> deleted
deleted -> (no transitions)
```

`candidate`, `pending_confirmation`, and all terminal non-active records are never readable as active context. A trusted direct user authorship command may move its candidate directly to `active` and supplies `confirmed_at`; a user-authored draft without that direct-author capability can only move to `pending_confirmation` and requires a separately bound exact user confirmation to activate. Phase 2A accepts no model/tool/reflection/desktop/chat-derived candidate input. `rejected`, `abandoned`, and candidate/pending `expired` are volatile terminal records: they contain no source text, may retain only their opaque IDs/status in the live processor, and disappear on process exit. The processor may instead discard them immediately; either behavior must not retain content or imply durable audit. A rejected/abandoned record cannot be reactivated; start a fresh lineage/command.

`corrected` means the predecessor's user assertion was explicitly corrected by a newly confirmed successor. `superseded` means an active assertion was replaced by a newly confirmed successor without claiming the old assertion was factually wrong. These are distinct, terminal and mutually exclusive. The successor becomes active in the same atomic in-memory command that sets the predecessor to `corrected` or `superseded`; no intermediate result may expose both as effective active. Successor confirmation must bind its predecessor and the entire canonical successor tuple.

All times are timezone-aware UTC instants. Validity is half-open `[valid_from, valid_until)`: absent lower bound is negative infinity; absent upper bound is positive infinity. `expires_at`, when present, is a separate lifecycle cap, also exclusive. `effective_active(record, now)` is true iff status is `active`, `confirmed_at` exists, `valid_from` is absent or `now >= valid_from`, `valid_until` is absent or `now < valid_until`, `expires_at` is absent or `now < expires_at`, and `revoked_at`/`deleted_at` are absent. The in-memory processor deterministically materializes `expired` on the first serialized command/read at which `now >= expires_at` or `now >= valid_until`; clock injection is fixed UTC and monotonic within a command sequence. At exact upper bound it is not effective-active. `valid_from` in the future leaves status active but effective-active false. Revocation is immediate in the command that records it.

## Initial conflict matrix

Before activation, conflict check compares the new assertion with every nonterminal `active` assertion of the same exact scope whose half-open validity/expiry intervals overlap, even if one interval starts in the future or is not effective at the current instant. This prevents future overlap from exposing two conflicting active assertions. Different families are non-conflicting in Phase 2A. For the same family/code, records with identical setting/owner are duplicate only for an exact replay of the same request; a new command is rejected as duplicate/conflict rather than creating a second active record. Opposite settings conflict.

| Kind/code | Conflict rule |
|---|---|
| `interaction_boundary` + same `boundary_code` | Any pair with different `setting` conflicts; same setting is duplicate and second activation is rejected. |
| `communication_preference` + same `preference_code` | Any pair with different `setting` conflicts; same setting is duplicate and second activation is rejected. |
| `user_agent_commitment` + same `commitment_code` | Any pair with different `owner` conflicts; same owner is duplicate and second activation is rejected. |
| Different codes or different kinds | No conflict rule is defined; coexist. No semantic or cross-kind inference. |

Conflict is returned as a fixed `assertion_conflict` result, with no winner and no confidence ordering. A confirmed successor may replace a predecessor only through the atomic correction/supersession command. That command checks the matrix against all other effective-active assertions before changing either record; on conflict, neither record changes.

## IDs, versioning, replay and concurrency

Three identifiers have distinct jobs: `lineage_id` groups revisions; `assertion_id` identifies one immutable revision; `request_id` identifies one command attempt and its replay key. None is derived from content. Expected version applies to the targeted current `assertion_id` and its supplied `revision`; successor creation also checks the predecessor assertion/revision. It does not apply globally to the processor or lineage without a named predecessor.

Canonical fingerprint is the canonical JSON tuple (not a hash/digest) of exactly `{request_id, command_type, lineage_id, target_assertion_id, expected_revision, predecessor_assertion_id, scope, kind, value, valid_from, valid_until, expires_at, authority_capability_nonce, evidence_refs}` using UTF-8, sorted object keys, compact separators, normalized enum values, sorted unique evidence handles, and UTC timestamps in fixed RFC 3339 `Z` form. No source content or content-derived field enters the tuple. Capability nonces are opaque one-use handles; processor does not derive them from content. The process-local replay map keeps this canonical tuple only until process exit; neither tuple nor digest appears in assertion objects, errors, logs or results.

Replay guarantees are strictly process-local: one processor instance serializes commands under one lock and keeps an in-memory request-ID→fingerprint/result map. Same ID/same fingerprint during that processor lifetime returns the prior result; same ID/different fingerprint returns fixed `idempotency_conflict`. Restart loses all assertions, tombstones, lock state and dedup map. There is no durable audit, exactly-once guarantee across restarts, or recovery promise. Stale expected revision rejects without mutation. Concurrent commands are serialized through compare-and-update under the processor lock; no caller-managed check-then-write interval and no last-write-wins.

## Revocation and volatile deletion

Revocation is an explicit user command with current expected revision; it changes the active assertion to terminal `revoked` and immediately prevents effective-active reads. It does not imply deletion.

`delete` in this proposal means only volatile in-memory access removal. The processor atomically removes the value and evidence refs from accessible state and may retain a content-free tombstone containing only opaque assertion/lineage IDs, terminal revision, `deleted` status, and deletion time until process exit. This is not durable logical deletion, a deletion receipt, or physical erasure. Process restart removes both volatile state and tombstones; no claim is made about any external source or copy. Persistent tombstones, WAL/backup/cache/log purging and verification of physical erasure are deferred to separate Module 02/03/08 persistence and privacy design. Phase 2A has no persistence to purge.

## Dependency and authority isolation

- **MemoryStore:** no dependency, dual write, lookup, or automatic promotion; its `self_state` and other memories are not authority.
- **GoalManager:** no dependency or side effect. A user who wants a commitment to become work must separately invoke existing GoalManager admission; no automatic Goal creation, priority, resume, budget change or status synchronization.
- **Event journal / Phase 1 timeline:** no dependency, event write, timeline addition, or reconstruction. Phase 1 allowlist remains unchanged.
- **Models/reflection/desktop/tools/chat:** excluded as authority producers and runtime dependencies; ordinary chat/transcript or quoted content is never parsed into assertions. Host direct-user entry context is the sole authority root.
- **Permissions/budgets/tools:** assertions cannot grant permission or consent, select/invoke tools, authorize actions, or increase any budget.

## Frozen Phase 2A implementation scope — implemented and accepted

`autonomous_ai/relationship_assertions.py` implements pure domain types and closed no-text validators for the exact enums/values above; one user-agent scope; trusted capability identity; deterministic lock-serialized commands; process-local replay; correction/supersession/revoke/expiry and volatile delete with a content-free in-memory tombstone. `tests/test_relationship_assertions.py` contains the focused synthetic suite. The controller reports `python -m unittest tests.test_relationship_assertions -v` — 32/32 passed. Module 08's fourth implementation review ACCEPT is limited to this frozen slice; the first three REJECT decisions and findings remain in the review handoff. This evidence does not validate real entry points, production behavior, or external systems.

Explicit exclusions: DB, event journal, persistence, migration, durable replay/audit, MemoryStore, GoalManager, timeline, runtime, model, reflection, desktop, real user/chat entry, UI, Dashboard, export, permissions, budgets, tools, or any other action side effect. Processor restart loses all records, dedup/replay entries and tombstones. No durable audit, cross-restart exactly-once or physical-erasure guarantee follows.

## Proposed Module 08 checklist for resubmission

1. Verify unforgeable host authority context; direct user authorship is separated from model/tool/quoted/transcript content; confirmation binds exact normalized scope/kind/value/validity/request ID and is one-use.
2. Verify `agent`/`both` commitment owner cannot be represented as AI agreement, promise, capability, consent or completion.
3. Verify closed status machine, candidate terminal outcomes, no `contested` state, unique correction/supersession semantics, atomic successor/predecessor update, effective-active UTC boundaries and deterministic expiry.
4. Verify frozen conflict matrix, no duplicate active records, fixed conflict errors, IDs/version meanings, canonical fingerprint, processor lock, and process-local-only replay claims.
5. Verify all kind/value sets reject arbitrary text/extra keys; evidence handles are caller-validated opaque values and never dereferenced; objects/errors contain no source content or content-derived digest.
6. Verify deletion is described only as volatile access removal and content-free process-local tombstone; no durable deletion/receipt/physical erasure claim; persistence cleanup deferred.
7. Verify exact Phase 2A inclusion/exclusion list and that proposal text does not broaden via `ContinuityCandidate/Decision`.
8. Confirm no code/schema/UI/test change is authorized by this documentation revision; any implementation requires subsequent controller authorization.

## Recommended Module 10 task after authorization

The bounded pure in-memory slice is implemented and accepted. The next work, if desired, is a separate proposal for persistence or integration that defines deletion/retention, backup/WAL behavior, and affected module interfaces. No such work is approved by Phase 2A acceptance; Module 08 and controller approval are required before expanding scope.

## Threat model and non-goals

Threats: model/tool/quoted-content authority spoofing; replayed or altered confirmations; stale/concurrent writes; duplicate/conflicting active records; raw content leaking through values, errors or logs; owner wording implying AI promise; assertions accidentally changing permissions/goals; and volatile deletion being misrepresented as durable erasure. Fail closed on absent/invalid capability, changed confirmation tuple, invalid handle, stale revision, unknown enum, conflict, or non-UTC/invalid time.

Out of scope: identity proof beyond trusted host context; durable audit/replay; encryption/key management; multi-user/third-party scope; legal retention policy; remote sync; semantic truth verification; persistent deletion across SQLite/WAL/backups; UI/export; and any AI-authored commitment. Revisit before any persistent product design.

## Audit trail

The architecture review initially returned **ACCEPT WITH REQUIRED CHANGES** and explicitly did not authorize implementation. The implementation review then recorded three REJECT decisions and their defects before the fourth review's final **ACCEPT** for the corrected bounded prototype. The full chronology remains in the implementation review handoff. Contract/prototype status is now **approved and implemented only within the frozen volatile in-memory scope**; future persistence, integration, UI and cross-module effects remain **Not approved**.
