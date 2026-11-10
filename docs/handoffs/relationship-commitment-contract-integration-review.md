# Handoff: Relationship/commitment contract integration review

- Date: 2026-10-30 (Asia/Shanghai)
- Owner/module: 08 — Safety, testing and integration
- Status: **ACCEPT — revised proposal closes prior required changes; implementation remains unauthorized**

## Goal and scope

Independently reviewed the Module 10 Phase 2A relationship/commitment assertion proposal against its two project documents and the current contracts, MemoryStore, GoalManager, SQLite event store, reflection path, and accepted Phase 1 timeline. This is a documentation-only architecture review. No production code, database, or tests were changed; no tests were run. Existing worktree changes were preserved.

## Reviewed sources and current implementation evidence

- `docs/project/EXPERIENCE_SELF_RELATIONSHIP_PLAN.md` — Phase 1 and Phase 2A proposal/status boundaries
- `docs/project/INTERFACES.md` — proposed continuity concepts and Phase 2A status language
- `docs/handoffs/relationship-commitment-contract-proposal.md`
- `docs/research/MAIBOT_DESIGN_AUDIT.md`
- `autonomous_ai/contracts.py` — `Event` has arbitrary `payload: dict[str, Any]`; `PlanProposal` is an untrusted model proposal
- `autonomous_ai/memory.py` — free-text memory content, `self_state` category, confidence/source IDs, update/history/conflict operations
- `autonomous_ai/reflection.py` — model-produced memory candidates include `self_state`; reflection can also admit tightly constrained read-only goals
- `autonomous_ai/goals.py` — `GoalKind.COMMITMENT` is an executable/schedulable goal class with its own status/budgets/admission
- `autonomous_ai/store.py` — WAL, append-only event APIs, versioned state, idempotent event/state transactions and backup API
- `autonomous_ai/experience.py` — fixed 14-event Phase 1 pure projection

## Review findings

### Authority and source isolation

The proposal correctly says that only exact user authorship/confirmation can create an active assertion; model/reflection output, ordinary chat, desktop observations, existing memory and evidence references cannot confer authority. It also correctly says a confirmation attests that the user expressed a structured assertion, not its external truth. The current repository has no assertion subsystem: `PlanProposal` is untrusted, reflection creates ordinary memory candidates (including `self_state`), and `MemoryStore.add()` accepts caller-supplied text/category/source event without proving user authorship. Those records cannot be treated as authority.

**Required before implementation:** the command boundary must receive a trusted, host-injected authoring/confirmation context that is not supplied as caller-controlled `authority` or `source` fields. Direct authoring must be distinguished from model/tool/quoted/transcribed content, and confirmation must bind the exact normalized scope, kind, value, validity interval and command/request ID. The proposed local-operator identity limitation is acceptable for an in-memory prototype only if the host-owned trust boundary is explicit. A `user_agent_commitment` with owner `agent`/`both` must remain a record of what the user asserted; it must not represent an agent promise, capability, consent or completed work.

### Closed state machine and conflict behavior

The transition concept is conservative, terminal revisions do not reactivate, correction is append-new-and-link, revocation removes an assertion from active use, and expiration is checked at decision/read time. However, the contract is not yet closed:

- The declared status enum omits `contested`, while conflict handling says active assertions may be “marked contested.” The alternative “return a conflict result” does not specify whether the existing assertion remains usable, whether the new item remains pending, or what the read model returns.
- `corrected` and `superseded` overlap. The table allows `active -> corrected + successor candidate/pending`; elsewhere an active row becomes `superseded` only after a successor is active. Define which terminal state the predecessor takes, when, and atomically with successor activation.
- `pending_confirmation` has no abandonment/rejection/expiry terminal rule. Candidate discard is mentioned, but whether an ephemeral candidate/pending item has an ID, revision, request receipt, or tombstone is unclear.
- `valid_until` and `expires_at` are separate, but their exact relationship to `expired`, half-open boundaries, future `valid_from`, and read-time exclusion is underspecified. Define one effective-active predicate and the one deterministic transition/result when either deadline is reached.
- The conflict criteria refer to incompatible values and cross-kind rules without a frozen incompatibility table for the proposed closed value types.

**Required before implementation:** publish a complete transition table, including rejected/abandoned pending records, explicit contested/conflict result semantics, correction versus supersession, all validity/expiry boundaries, and a frozen conflict matrix for the initial value vocabulary. Successor activation and predecessor terminalization must be one atomic in-memory command result; no point in the command may expose two incompatible active revisions.

### Idempotency, versioning and concurrent commands

The proposal has the right primitives—stable request ID, canonical fingerprint, expected version, exact replay, changed-payload conflict and no last-write-wins. Current SQLite state/event helpers can provide durable CAS/replay for other domains, but Phase 2A expressly forbids SQLite. Therefore the in-memory command processor cannot promise restart-durable receipts or cross-process exactly-once behavior.

**Required before implementation:** scope replay guarantees to a single processor instance/process lifetime, explicitly state that restart loses the in-memory state and deduplication map, and make no durable/audit claim. Specify assertion lineage ID versus revision ID versus command ID, canonicalization/fingerprint fields, and which version(s) each correction/revoke/delete command checks. For a concurrent-style test guarantee, serialize commands or protect the compare/update transition with a lock; sequential test cases alone do not prevent two concurrent activations from both observing the same old state.

### Privacy and free-text limits

The prohibition on default free text, raw chat/desktop content, screenshots, prompts, model output, secrets, third-party details and reversible content hashes is strong. Evidence references are opaque and intended for provenance only. But the proposed `user_stated_relationship_label` kind has no closed label vocabulary, while its description requires preserving the user’s own wording; that conflicts with the no-free-text rule. `commitment_action_code` is also named but no actual Phase 2A vocabulary is frozen. `authority`, `source`, evidence references and even enum/timestamp combinations are correctly identified as sensitive.

**Required before implementation:** remove `user_stated_relationship_label` from Phase 2A or define an explicitly reviewed finite label enum; freeze the exact commitment/boundary/preference code/value schema with no `other` escape hatch. Define that evidence references are opaque handles validated by the trusted caller and never dereferenced by this pure processor. No raw content, source payload, prompt, transcript, event body, free-form reason, or content-derived digest may enter the object or errors.

### Permissions, Goal and module boundaries

The isolation rules are sound and consistent with repository facts. `GoalKind.COMMITMENT` is a scheduling kind, not evidence of user authorship; existing goals have independent lifecycle, budgets and admission. A relationship assertion must not create/authorize/prioritize/resume a Goal or change permissions/tools/budgets. If user wants work tracked, the proposal correctly requires a separately confirmed request through `GoalManager`. MemoryStore's `self_state` is a category, not a canonical profile/authority domain; reflection writes model-derived `self_state` candidates and cannot be promoted. Event payload privacy is caller-enforced, so future journaling must not copy assertion values. Phase 1 timeline's fixed allowlist and output fields have no relationship/commitment path and must stay unchanged.

The proposed minimum slice—closed domain types/validators and a pure in-memory command processor with no DB, MemoryStore, GoalManager, event journal, model, reflection, desktop, UI, export or side effect—is sufficiently narrow once the required semantics above are fixed. Keep all domain inputs synthetic and use a trusted test authority context; do not wire it to current reflection, chat, memory, runtime or goal paths.

### Deletion and physical erasure honesty

The proposal accurately distinguishes logical `deleted`/read denial from physical erasure and explicitly says this repository cannot guarantee erasure across append-only events, WAL, backups, caches, logs and snapshots. `SQLiteStore` sets `journal_mode=WAL`, exposes append-only event APIs and a backup API; it has no general event/backup deletion propagation contract. `MemoryStore` has update/history but no general delete API and stores free-text content in memory rows and event/history payloads. Thus no user-facing or system claim of physical erasure is supportable today.

For the in-memory Phase 2A slice, deletion can only mean removal from that processor's in-memory active state plus a content-free in-memory tombstone; it is volatile and disappears on process restart. Do not call that durable logical deletion, a deletion receipt, or physical erasure. Persistent tombstones, receipt retention, WAL/checkpoint/backup rotation, cache/log purge and verified physical cleanup are all deferrable only to a separately approved persistence/privacy design with Module 02/03/08.

### Status accuracy and MaiBot boundary

The project plan labels Phase 2A `Proposal only / Not implemented`; `INTERFACES.md` says `Proposed / Not implemented / Not approved`; the handoff is `Proposed / Not implemented / Not approved`. Phase 1 is separately labeled accepted. These labels are consistent and do not claim implementation, persistence, user deletion, relationship truth or consciousness. Preserve those labels until controller approval and implementation; approval of this contract review is not authority to code or persist.

The MaiBot audit distinguishes useful high-level provenance/correction ideas from automatic profile extraction, persona/style learning, chat mining, proactive scheduling, plugins and broad computer authority; it records GPL-3.0 and states no source/prompts/data were copied. The proposal's user-controlled structured assertions, no inference and no raw transcript path are aligned. No MaiBot dependency or copied implementation is in the reviewed proposal. Continue to treat MaiBot only as an architectural reference and retain the formal license gate for any future code adaptation.

## Required proposal changes before Phase 2A implementation

1. Define a trusted, host-injected authorship/confirmation context; bind confirmation to the exact canonical structured command and ensure only a direct user route can supply it.
2. Close the state machine: add/remove `contested` consistently, define pending/candidate discard/expiry, distinguish corrected from superseded, formalize validity/expiry semantics and atomic conflict/successor behavior.
3. Specify request/id/version identities and canonical fingerprint; explicitly limit replay to volatile in-process behavior, or stop promising replay beyond process lifetime. Serialize concurrent commands for the pure processor.
4. Remove or finite-enumerate `user_stated_relationship_label`; freeze the exact no-text value enums and values for every Phase 2A kind; define evidence refs as non-dereferenced opaque handles.
5. State that in-memory delete/tombstones are volatile access removal only, not durable deletion or physical erasure. Keep all persistent deletion and receipt claims behind a later approved design.
6. Narrow `INTERFACES.md` wording for the Phase 2A slice so its `ContinuityCandidate`/`ContinuityDecision` umbrella does not silently expand this task into self-state, rhythm, attention or inferred-candidate processing.

## Deferrable to separately approved stages

- SQLite schema, migrations, event journal, durable request receipts, multi-process concurrency, MemoryStore/GoalManager/timeline integration, model/candidate generation, UI/Dashboard, export, user identity/account management, and any permission or tool integration.
- Retention periods, encryption/key management, backup rotation and physical erasure proof. They are release blockers for persistence, but need not be solved to implement a clearly volatile, in-memory prototype.
- Any free-text label or narrative, user profile, third-party relationship graph, trust/intimacy/loyalty score, rhythm/attention inference, or automatic extraction is outside Phase 2A and should remain deferred/rejected.

## Decision and frozen implementation boundary

**ACCEPT WITH REQUIRED CHANGES.** The architecture direction is acceptable after the six contract clarifications above. This review does not approve implementation yet; update the proposal and obtain controller/affected-owner approval first.

Once those changes are accepted, freeze Module 10 Phase 2A to: pure domain data types, closed no-text validators, a single user-agent assertion scope, trusted injected user-authority context, deterministic in-memory command processor, fixed UTC clock injection, request-ID/version handling with process-local replay only, deterministic conflict rejection/contested results, corrections/revocation/expiry and volatile content-free tombstones, synthetic tests and explicit no-side-effect checks. No database, journal, persistence, migrations, durable replay, MemoryStore, GoalManager, timeline, model/reflection, desktop/chat extraction, UI, export, permissions, budgets or tools. Any scope expansion requires a new proposal and review.

## Verification and modified files

- Documentation/code review only; no test suite run, as requested.
- `git diff --check` — run after adding this handoff; only pre-existing line-ending normalization warnings were present, no whitespace errors.
- Only `docs/handoffs/relationship-commitment-contract-integration-review.md` was created. No interface, implementation, database or test file was modified.

## Final re-review follow-up — 2026-10-30

**Final disposition: ACCEPT.** I re-reviewed the revised Module 10 Phase 2A contract against the six required changes above and the corresponding Phase 2A sections in `docs/project/EXPERIENCE_SELF_RELATIONSHIP_PLAN.md` and `docs/project/INTERFACES.md`. The revisions close those documentation findings. This accepts the proposed contract for the bounded slice below; it does not approve implementation. The proposal and both project documents correctly remain **Proposed / Not implemented / Not approved**.

### Closure of prior required changes

1. **Trusted authorship and confirmation:** authority is injected by the host from the direct-user boundary, not accepted in command fields. Confirmation is one-use and binds the canonical scope, kind, value, validity fields and request ID. Model, tool, quoted, transcript, desktop and reflection content have no authority. `agent`/`both` commitment ownership records only what the user stated.
2. **Closed lifecycle and conflicts:** the finite state machine removes `contested`; conflicts return a fixed rejection without mutating either record. Candidate/pending terminal outcomes, corrected versus superseded meaning, atomic successor/predecessor updates, half-open UTC validity and expiry, and effective-active behavior are specified. The frozen three-family conflict matrix defines duplicates, opposing values and cross-code coexistence.
3. **IDs, replay and concurrency:** lineage, immutable assertion revision and request IDs are distinct. Expected revision targets a named assertion; successor commands check the predecessor. Canonical fingerprint fields and normalization are specified. A processor lock serializes compare/update, and replay is limited to the processor lifetime with restart loss stated explicitly.
4. **Closed values and evidence:** the free-text relationship label is removed. The three kinds have finite value codes with no `other` path or extra keys. Evidence references are host-validated opaque handles and are never dereferenced. Raw content and content-derived digests are excluded from records, results and errors.
5. **Deletion limits:** deletion is volatile access removal with only an optional content-free in-memory tombstone until process exit. The proposal disclaims durable deletion, receipts and physical erasure; persistence cleanup is deferred.
6. **Scope boundary:** the plan and `INTERFACES.md` explicitly prevent broad `ContinuityCandidate`/`ContinuityDecision` concepts from expanding Phase 2A into self-state, rhythm, attention or inference. Persistence, integrations, UI, export, permissions and side effects remain excluded.

### Frozen boundary if implementation is separately authorized

- **Files:** add only `autonomous_ai/relationship_assertions.py` for the isolated pure domain contract and processor, and `tests/test_relationship_assertions.py` for synthetic tests. No existing module files, schemas, migrations, project interfaces, Phase 1 projection, or runtime wiring are in scope. Any additional file or dependency requires a new review.
- **Types and commands:** implement only the proposal's one `user_agent_pair` scope; the three kinds and exact finite values; listed statuses and opaque IDs; host-injected author/confirmation capabilities; evidence handles; validity fields; and deterministic in-memory commands for author/confirm, correction or supersession, revoke, expiry observation and volatile delete. Do not add general candidate ingestion, free text, `other`, caller-supplied authority, persistence, logging of assertion contents, or cross-kind semantics.
- **Dependencies and effects:** standard-library/pure domain behavior only, with injected UTC clock and one lock-serialized processor. No DB, event journal, MemoryStore, GoalManager, timeline, model, reflection, desktop, chat, UI, export, tools, permissions or budgets. State and replay data disappear at process exit.
- **Test boundary:** synthetic fixtures only. Cover closed schema and hostile/unknown fields; authority spoofing and exact confirmation binding; finite vocabularies and opaque evidence handling; lifecycle and exact half-open boundaries; conflict/duplicate matrix; stale revisions and atomic successor behavior; same/different-payload request replay; serialized competing commands; fixed, non-content-bearing errors; and volatile deletion/restart semantics. Tests must not use live user data, external services, databases or runtime wiring. No persistence, integration, performance, or physical-erasure claims follow from this suite.
- **Authorization gate:** these boundaries describe a future implementation task only. Start no code or tests until the project controller separately authorizes implementation. That authorization should point to this accepted review and retain the explicit file and effect limits above.

### Verification and impact

This follow-up changes only this review handoff. No code or tests were changed or run. `git diff --check` was run for the documentation change; the final review text was also checked for trailing whitespace. Existing unrelated worktree changes were left untouched. Cross-module impact is documentation-only; no interface or persistence behavior changed. Next step: submit the accepted, still-unapproved proposal for the project's separate implementation authorization.