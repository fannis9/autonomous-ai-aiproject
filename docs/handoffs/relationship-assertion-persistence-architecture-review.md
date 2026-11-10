# Module 01 Architecture Review: Relationship Assertion Persistence Proposal

- Date: 2026-10-30 (Asia/Shanghai)
- Reviewer: Module 01 — Architecture and standards
- Scope: independent architecture review of the Module 10 Phase 2B persistence/deletion proposal
- Initial verdict (first review): **ACCEPT WITH REQUIRED CHANGES**
- Second review verdict: **REJECT — proposal consistency and recovery semantics still needed revision**
- Third review verdict: **REJECT — nonce-consumption tombstone can still reverse-link assertion receipts**
- Fourth review verdict: **ACCEPT for Module 08 security review; implementation remains unauthorized**
- Implementation authorization: **None.** The two reviewed proposal documents remain **Proposed / Not implemented / Not approved**.

## Reviewed materials

- `docs/project/RELATIONSHIP_ASSERTION_PERSISTENCE_PLAN.md`
- `docs/handoffs/relationship-assertion-persistence-proposal.md`
- `autonomous_ai/store.py`
- `autonomous_ai/relationship_assertions.py`
- `autonomous_ai/memory.py`
- `autonomous_ai/goals.py`
- `docs/project/INTERFACES.md`
- `docs/handoffs/relationship-commitment-contract-proposal.md`
- `docs/handoffs/relationship-commitment-contract-integration-review.md`
- `docs/handoffs/relationship-commitment-phase2a-integration-review.md`

The worktree already contains extensive unrelated modified and untracked files. This review changed only this new handoff. The two Phase 2B proposal documents were not edited.

## Initial review decision summary — retained for audit

The proposal has a sound safety direction: a dedicated durable authority, closed fields, no assertion-valued generic events, no promotion from Memory/Goal/reflection, one-transaction mutation intent, explicit stale-backup resurrection concerns, and no physical-erasure promise. Its deletion and unencrypted-SQLite caveats are substantially honest.

Before any implementation, Module 02 and the proposal owner must close the required items below. In particular, the proposal has not yet resolved how a cross-restart confirmation is cryptographically trusted and consumed atomically with SQLite state; how exact replay avoids retaining a second sensitive copy of the assertion value/evidence in request receipts and backups; or how its proposed adapter/migration uses the actual private transaction/migration surfaces and schema version 3. The Phase 2A object-identity capabilities are process-local and cannot simply be persisted as authority.

This verdict accepts the direction for continued design only. It does not approve a schema, migration, code, tests, persistence, backup changes, confirmation broker, or integration.

## Repository facts and interface mapping

### Current SQLiteStore surface

- `autonomous_ai/store.py` declares `SCHEMA_VERSION = 3`; `_migrate()` creates/migrates versions 1, 2 and 3 and rejects a database with `user_version > SCHEMA_VERSION` by raising `RuntimeError`. An older v3 binary therefore fails startup against a v4 database; the current code does not transparently open it read-only.
- `SQLiteStore._transaction()` is private. It opens `BEGIN IMMEDIATE`, yields the connection, commits on success and rolls back on an exception. It is mechanically suitable for serializing SQLite writers, but is not a declared public domain-repository transaction contract.
- `update_state()` atomically appends a generic event and updates one JSON state row. `update_states_with_idempotent_event()` atomically appends an event and updates related JSON state/receipt rows; the event payload is persisted in the append-only `events` table. These helpers do not directly implement the proposed relational assertion tables and should not receive assertion values/evidence/fingerprints.
- `append_event()` is append-only and accepts caller-defined payload. `backup_to()` uses SQLite's online backup API and copies committed database contents, including committed WAL state; it does not encrypt or erase prior backups.
- There is no current public assertion repository, transaction callback, schema migration hook for a module-owned relational table, encryption option, deletion propagation, or backup-retention/deletion ledger.

The proposal's `BEGIN IMMEDIATE`/CAS approach is compatible with SQLite's mechanics. It is not yet mapped onto an approved public `SQLiteStore` seam. A relationship adapter must not quietly reach into `_connection` or `_transaction` and thereby make private methods a cross-module API. Module 02 must either approve/document a narrow transaction/migration seam or own the adapter inside the store boundary.

### Phase 2A and domain ownership

`AssertionProcessor` is currently a volatile, lock-serialized authority. It owns assertion records, confirmation identity/nonce indexes, process-local replay results and tombstones. The frozen contract and final Module 08 review accept only this in-memory scope. It does not define a repository protocol or persistence adapter. Its host authority capabilities use object identity and disappear on restart; they are not durable proof tokens.

The persistence proposal names a `RelationshipAssertionRepository` as sole durable authority, then says the processor may become a facade or be replaced. This is directionally right but needs one unambiguous ownership model. A persistent processor must not keep a second independently writable record/replay authority. Recommended layering: a domain command service holds validation and transition rules but no authoritative mutable records; a repository performs transaction-time reads, CAS, conflicts, mutation, confirmation consumption and receipt writes; reads after commit come from that repository. Any cache is disposable and read-through only. The repository alone is the durable source of truth.

### Other domains remain separate

- `MemoryStore` stores free-text memory and history, with a `self_state` category and source-event links. It is neither assertion authority nor an import source. No migration/reconstruction/promotion from `Memory`, `memory_history`, reflection candidates or self_state is allowed.
- `GoalKind.COMMITMENT` is a scheduled Goal type with independent lifecycle and budgets. It is not assertion evidence or a projection target. No GoalManager import, lookup, dual write, goal creation/progression or priority/budget effect belongs in this persistence slice.
- The event journal is append-only with arbitrary caller payload. Assertion values, evidence refs, request tuples, tokens and content-derived fingerprints must not be copied there. Avoid a generic event for assertion mutations. A future content-free audit stream is a separate retained data copy and needs separate approval/retention.
- Phase 1 timeline is a deterministic read-only projection over a fixed runtime/goal event allowlist. It cannot recover or represent assertion state. Do not add assertion events to its allowlist or make persistence depend on timeline/cursor state.

These dependency directions avoid dual authority and cycles if the dedicated repository owns all durable transitions. Current plan is mostly clear on domain isolation, but should explicitly state the command-service/repository split and whether Phase 2A `AssertionProcessor` is replaced, adapted, or left as a separate volatile API. There must be no implicit dual-write or fallback to in-memory records when the repository is unavailable.

## Required changes before implementation approval

### 1. Freeze sole authority and component responsibilities

Choose exactly one durable authority: the relationship assertion repository. Specify whether the existing `AssertionProcessor` remains only a separate Phase 2A volatile prototype, is refactored into a stateless command/domain service, or is replaced. No adapter may keep a second mutable authoritative map. Domain invariants may be shared, but the persistent repository must make authoritative reads and transaction-time decisions. No relationship dependency on MemoryStore, GoalManager, the generic event journal, Phase 1 timeline, runtime, models or reflection.

Identify the trusted user host/broker as an external authority boundary. Phase 2B's synthetic repository tests do not create a real user/chat/desktop entry point and cannot establish that real users are authenticated or that confirmation UI showed the exact tuple.

### 2. Specify a cross-restart confirmation proof that is atomic with consumption

Current Phase 2A capabilities are host-injected Python object identities. A database row containing `capability_id`, fields, issuer/key version and timestamps is data, not proof that the user confirmed it. Freeze a verifiable host-authenticated capability format (or explicitly keep live confirmation out of scope): it must bind the exact scope/kind/value/validity, target and predecessor revision, command/request ID, expiry and unique nonce. The trusted host/broker must verify issuer authenticity before the repository transaction; command input cannot name its own authority.

The database's unique capability/nonce consumption must be committed atomically with the assertion transition and request receipt. Do not consume one-use state in a separate broker/database step before or after the SQLite transaction; that creates a two-phase crash gap. A viable shape is an immutable signed capability verified without consuming external state, with the repository's unique nonce row as the transactional one-use consumption record. Define key rotation/revocation and behavior if verification is unavailable. A DB row alone must never mint authority.

Backup restore can roll back the consumed-nonce table and replay a still-valid signed capability. Require a restore epoch/key-rotation/fail-closed confirmation invalidation mechanism outside the rollback-prone backup, or require fresh direct-user confirmation after every restore. Do not claim replay prevention after restore without this control. Tests for the isolated slice can use a synthetic verifier only; real host proof remains a later gate.

### 3. Close transaction, receipt and response-loss semantics

One SQLite transaction must include all state whose atomicity the proposal promises: request-ID reservation/receipt, expected lineage/predecessor revision CAS, conflict/expiry recheck at one transaction-time instant, successor insert, predecessor terminalization, evidence association changes, capability nonce consumption, and deletion/revocation updates. All rows commit or roll back together. No pre-commit mutation in an external broker and no post-commit receipt write.

Current `_transaction()` provides `BEGIN IMMEDIATE` mechanics. Current generic idempotent-event helpers are not suitable because they place payloads in append-only events. Specify a store-owned transaction path for these relational tables and fixed result codes, not an assertion-valued event plus JSON state workaround.

For response lost after commit, retrying the same request ID must find the receipt first and never reapply the transition or return a deleted/old assertion body. Define what a receipt can return and how the caller obtains current state: receipt should contain only opaque IDs, command/outcome/status/revision/time; a separate repository read returns only the current authorized non-deleted revision. If the target was later deleted, retry must return a content-free generic processed/deleted outcome. The request receipt must remain transactionally coupled to the original command.

### 4. Resolve replay privacy and backup copies

The candidate `relationship_assertion_requests` table stores a live canonical request tuple for exact same/different-payload replay. That tuple includes `value` and `evidence_refs`; it is an additional sensitive copy even though it is closed-enum data and is not a hash. Confirmation rows may duplicate the same values. `SQLiteStore.backup_to()` copies these rows into every backup. Thus the proposal's no-event/no-log rule does not mean values are stored only once or absent from backups.

Before approval, choose and document the trade-off. Preferred minimization: consume request IDs once and keep a value-free receipt with a fixed generic replay outcome; do not persist request payloads or content-derived digests solely to detect changed-payload reuse. If exact changed-payload conflict detection remains required, name every duplicate copy, its retention, deletion, encryption and backup consequences, and obtain 08/privacy approval. Never put a request fingerprint, evidence handles, confirmation tuple or assertion value in append-only events, generic `state.value_json`, logs, metrics, exception text or dashboard snapshots.

Backup destination ACL, encryption, rotation, retention, inventory, restore controls and deletion lifecycle need to cover every allowed sensitive copy. A “content-free receipt” does not erase a stale backup containing the assertion row or request tuple.

### 5. Make migration/version compatibility concrete

The existing shared database is at `SCHEMA_VERSION = 3`. If the approved choice is additive tables in this DB, the migration is necessarily a Module 02 change to `autonomous_ai/store.py` (schema 4 or a deliberately chosen migration scheme), not just a new relationship adapter. Include an owner-approved migration step, old v1/v2/v3 fixture coverage, failure rollback, fresh DB creation, integrity/reopen checks and newer-version rejection. Current older binaries fail startup when `user_version` is newer; document this deployment/rollback behavior rather than promising read-only compatibility.

Do not downgrade the schema or drop assertion tables automatically. Rollback means restoring a pre-migration backup under an explicit data-loss decision, which removes any Phase 2B assertions created since that backup. Do not copy or infer legacy Memory/Goal/reflection/event data. Decide same shared DB vs separate DB before the file freeze: separate DB improves schema isolation but duplicates transaction, backup, encryption and delete handling; same DB enables one SQLite transaction but couples versioning and backup lifecycle.

The migration must not leave partial tables with an old version or advance `user_version` before all constraints are installed. Match actual Python `sqlite3` transaction behavior and exercise the real migration code; do not merely unit-test a detached SQL string.

### 6. Define deletion and receipt semantics end to end

Logical delete/revoke needs a precise transaction and read contract: remove assertion values and evidence associations from all live reads; invalidate outstanding bound confirmation rows; preserve only a content-free tombstone and the explicitly allowed minimal receipt; prevent lineage traversal, replay, predecessor/successor reads, restore reconciliation and backup APIs from returning deleted content. Clarify that this mutates/scrubs an otherwise immutable assertion revision as a deletion exception. Replaying receipts after deletion may not recover the prior value or evidence reference.

Reconcile live request receipts, consumed confirmation rows and tombstones with backup restore. A stale backup can restore both assertion rows and old unused confirmation state. Until all controlled backups expire or an independently protected deletion/restore epoch is reconciled, deletion is logical only and the record may reappear from restore. Do not call a tombstone proof of physical erasure.

### 7. Preserve honest physical-erasure and encryption gates

The proposal correctly states that SQLite is plaintext by default, WAL/checkpoint/VACUUM/secure_delete are not proof of physical erasure, backup copies and unknown system copies remain, and the strongest initial statement is limited to removal from active assertion storage. Keep those limits. Add an explicit gate that no real-user assertion may be stored while SQLite/WAL/backups are unencrypted or until the chosen at-rest protection, key storage, rotation, loss/recovery and backup handling are tested and accepted by 08/02. Current `SQLiteStore` has no encryption option.

SQLCipher/full-database encryption is a plausible option but changes native packaging, backup handling, compatibility and key recovery; application-field encryption is possible but leaks metadata and complicates indexing/rotation. Neither is selected by this review. An unencrypted prototype may use synthetic-only data with an enforced no-real-user rule. Encryption does not protect a compromised live process, local administrator or memory dump, and does not by itself prevent backup rollback or prove erasure.

## Questions requiring Module 02 and Module 08 decisions

1. Same database with schema version 4, or separate versioned database? If same DB, what 02-owned public transaction/migration seam will the relationship adapter use instead of private `_transaction`/`_connection`?
2. Is the repository the only mutable durable authority, with a stateless command/domain service, and what becomes of the separate volatile `AssertionProcessor` API?
3. Which host-authenticated confirmation proof survives process restart, how is it verified, and how does restore invalidate outstanding/replayed nonces without a two-phase consume gap?
4. Do we accept request-ID-only value-free receipts, or exact payload comparison with duplicated sensitive values? What are receipt/capability/tombstone retention periods?
5. What is the fail-closed restore policy for stale backups and old binaries encountering schema version 4? What explicit rollback/data-loss decision is required?
6. What encryption/key strategy is required before real-user data, and what backup destination/rotation/deletion tests are release gates?
7. Does deletion scrub evidence/capability/replay/lineage references in the same transaction, and what exact generic response is returned on post-delete replay?

## Recommended frozen Phase 2B slice after changes and approvals

Keep it isolated and synthetic-only. Suggested files:

- `autonomous_ai/relationship_assertion_store.py` — repository protocol/adapter, with no production caller or domain integration.
- `autonomous_ai/store.py` — only if using the current shared database: Module 02-owned additive migration and a documented transaction seam; add schema version 4 only after migration/rollback policy is decided.
- `tests/test_relationship_assertion_store.py` and the necessary `tests/test_store.py` coverage/fixtures — synthetic temporary databases, reopen and crash-boundary tests only.
- `docs/project/INTERFACES.md` and the Phase 2B plan/handoff — update only after contract/owner approval, keeping integration Not approved.

Do not modify or wire the real entry point, `relationship_assertions.py`, MemoryStore, GoalManager, Phase 1 timeline, runtime, models/reflection, desktop/chat, Dashboard/UI or export in this slice. No real-user data, confirmation broker integration, permissions, budgets, tools or goal effects. If a separate DB is chosen, revise the file list and test the independently owned migration, transaction and backup behavior rather than claiming it uses current `SQLiteStore` transactions.

Minimum synthetic acceptance evidence: migrations from fresh and supported v1/v2/v3 DBs; transactional DDL rollback; close/reopen and crash-before/after-commit; CAS race with exactly one successor; receipt response-loss recovery; consumed confirmation atomicity and nonce replay; no events/state/log/error leakage; deletion/replay no-body behavior; backup/restore stale-state behavior; no legacy promotion; unrelated Memory/Goal/event/timeline data unchanged. Passing this suite would validate only the synthetic repository boundary, not real host confirmation, encryption, production deployment or physical erasure.

## Module 08 security/privacy review questions

- Can a database row, restored backup, caller-controlled field, model/tool/quoted text, or reused capability forge or replay user confirmation? Verify signature/host proof plus transactionally one-use nonce and restore epoch behavior.
- Are sensitive values/evidence duplicated in assertion, request, confirmation, receipt, event, generic state, exception/log, backup, WAL or export paths? Is the replay policy minimized and deletion-complete?
- Are predecessor/successor, receipt, confirmation consumption, expiry and delete all atomic across commit/crash/reopen? Can any retry return stale/deleted content?
- Do migration and older-binary behaviors fail closed without silent downgrade, partial migration, legacy data promotion or user-data loss hidden as success?
- Are stale backup resurrection and physical-erasure limits stated to the user without claims based on checkpoint/VACUUM/secure_delete alone?
- Is encryption/key handling adequate for the named threat model, with synthetic-only enforcement until accepted? What risks remain for live process, same-account malware, local admin and memory dumps?
- Do tests prove there is no dependency or side effect to MemoryStore, GoalManager, event journal, Phase 1 timeline, runtime, dashboard, model/reflection, desktop/chat, permissions, budgets or tools?
- Does the review retain the Phase 2A three-REJECT/fourth-ACCEPT audit and MaiBot reference-only/no-GPL-copying boundary?

## Deferred items and cross-module impact

**Must close before implementation approval:** authority/repository ownership; durable confirmation proof and restore replay boundary; request tuple/receipt privacy; exact transaction/response-loss behavior; schema v3 migration and old-binary rollback; deletion/backup resurrection semantics; and synthetic-only vs real-user encryption gate.

**Can remain deferred if the prototype is explicitly synthetic-only:** live chat/desktop/user entry, production host broker, Dashboard/UI/export, Memory/Goal/runtime integration, multi-user identity, remote sync, retention product controls, complete physical-erasure verification, legal/compliance policy and operational deployment. Their absence must remain visible and cannot be inferred from repository acceptance.

Affected owners: Module 02 (SQLiteStore/schema/transactions/backups), Module 10 (assertion domain/repository), Module 08 (security/privacy acceptance), Module 01 (shared interface and authority rules), with Module 03/06 consulted only to confirm isolation—not to integrate their stores or goals.

## MaiBot and proposal status

MaiBot remains reference-only for high-level evidence/claim separation and correction lifecycle. No MaiBot code, schema, prompt, text or implementation is approved for copying; preserve the project's license boundary.

The reviewed Phase 2B plan and handoff both remain **Proposed / Not implemented / Not approved**. This review changes neither status and authorizes no implementation. Recommended next step: return the required decisions to Module 02 for proposal revision, then request a fresh 01/08 review before any code task.

## Verification and modified files

- `git diff --check` — run after adding this handoff; exit code 0. Git emitted LF/CRLF normalization notices for unrelated dirty files; no whitespace errors were reported.
- No tests run; this was architecture review only.
- Modified path: this new review handoff only. The two reviewed Phase 2B proposal files, code, schema, tests, UI and runtime were not modified.

## Initial saveable summary — retained for audit

Module 01 first-review verdict: **ACCEPT WITH REQUIRED CHANGES; no implementation approval**. The persistence proposal was directionally sound but needed to resolve sole durable authority, cross-restart host proof and nonce consumption, exact transaction/receipt recovery, sensitive canonical request tuple duplication into backups, schema v3 migration/old-binary behavior, and stale-backup deletion/replay. Keep Phase 2B isolated and synthetic-only; no real user path or domain integrations. MaiBot is reference-only with no code/schema/prompt copying.

## Second architecture review — 2026-10-30

**Current verdict: REJECT pending the targeted corrections below. No implementation is authorized.** I re-read both revised Phase 2B documents and compared them with the current Phase 2A implementation/contract, the original accepted/rejected review trail, and actual `SQLiteStore` interfaces. The new proposal closes the major first-review decisions: separate DB schema v1; no use/change to the main v3 store; repository as sole durable authority; Phase 2A processor remains separate; synthetic verifier/epoch only; same-transaction transition/nonce/value-free receipt; process-local vs persistent replay distinction; no real-user path; narrow two-file implementation candidate; and clear encryption/physical-erasure gates. These are meaningful closures, but a few contradictions and one incomplete anti-rollback representation keep the design from a final ACCEPT.

### Re-review closure findings

1. **Separate database and ownership:** closed. Dedicated repository owns its schema/backup/delete lifecycle; main `SQLiteStore` schema v3, events/state and `backup_to()` remain untouched. The Phase 2A processor is explicitly not a facade, cache, fallback, or dual-write path.
2. **Current SQLite mapping:** closed by the separate-database choice. The proposal no longer relies on private `SQLiteStore._transaction()` or specialized event/state methods. A separate repository must implement and test its own SQLite transaction/migration/backup behavior. Main store facts remain correctly reported (`SCHEMA_VERSION=3`, `BEGIN IMMEDIATE` private transaction, append-only event helpers, backup API).
3. **Broker and transaction:** closed for synthetic-only Phase 2B. No real broker is included; synthetic verification is test-only and DB fields do not establish authority. The proposed transaction includes request-ID reservation, CAS, expiry/conflict, nonce consumption, mutations and value-free receipt. Pre-commit failure rolls back; post-commit response loss replays a generic result.
4. **Replay payload privacy:** the revised request receipt is explicitly value/evidence/tuple/token/nonce/signature/digest-free, request IDs are single-use, and cross-restart changed-payload comparison is intentionally abandoned.
5. **Scope and compatibility:** the candidate implementation is only `autonomous_ai/relationship_assertion_store.py` plus `tests/test_relationship_assertion_store.py`, with synthetic verifier/epoch fixtures in that test file. No real entry or other module integration. The Phase 2B status remains proposal-only and MaiBot remains reference-only/no-copy.
6. **Physical erase/encryption:** wording remains appropriately limited. SQLite/backup copies may persist, WAL/checkpoint/VACUUM/secure_delete do not prove erasure, and plaintext storage is allowed only for synthetic/no-real-user tests. Encryption and key/backup lifecycle are production gates.

### Remaining blockers to return to Module 02

1. **Scrub consumed confirmation tuples on delete.** The schema stores an exact bound closed tuple in `confirmations`, but the delete rule currently scrubs only *outstanding* confirmations. A consumed confirmation row may therefore retain the assertion value after assertion/evidence scrub, contradicting the stated result that only a content-free tombstone/receipt remains. Specify atomically deleting or nulling the value-bearing tuple from every confirmation row bound to the assertion/lineage, including consumed rows. Retain only the minimum nonce-consumption tombstone necessary to prevent reuse, with no tuple/signature/token; or justify a different content-free design. Add a test proving post-delete DB rows, receipts and replay paths cannot recover the value/evidence.
2. **Remove the event-ID alternative from receipt schema.** The plan's `Receipts and audit` section still permits an “approved event/receipt ID,” while the frozen design prohibits assertion events and leaves the main event journal unchanged. Define only a repository-local opaque receipt/request ID; no event ID or generic event is written. Ensure both docs agree and receipt fields are exactly value-free.
3. **Freeze which rejected commands consume request IDs.** The plan explicitly leaves “which transactional rejections write/consume a receipt” to be frozen before implementation. That is part of idempotency/crash semantics, not an implementation detail. Enumerate pre-transaction failures (no ID reservation) versus transaction-entered fixed results (which outcomes commit a value-free consumed-ID receipt). State how retry behaves for stale revision, conflict, expiry, invalid transition, authorization/verifier rejection and nonce-used results. No retry may later execute a command after it already returned a terminal result for that ID.
4. **Represent external restore epoch in the isolated DB and define controlled restore.** The text requires an external current epoch and says restored stale backups fail closed, but the proposed `meta` table lists only schema version and random DB instance ID; no persisted DB epoch/generation is named for comparison. Add a `restore_epoch` (or equally explicit generation) to the DB metadata and define open/read/write comparison against trusted external state. Only the repository's controlled restore procedure may restore: advance/invalidate external epoch before replacing DB, then require an explicit reconciliation/rebind step. State that out-of-band file replacement cannot be reliably detected unless the external registry tracks the expected DB instance/generation; if that registry is missing/unavailable/mismatched, all assertion reads/writes fail closed. Test old backup restore both before and after reconciliation and prove old capabilities cannot revive.
5. **Close deletion lineage/receipt consistency.** Specify precisely which IDs/links remain in the tombstone and how lineage `current_assertion` and predecessor links are scrubbed without leaving a traversal path to deleted data. Reconfirm the same transaction clears all value/evidence/confirmation material and that receipt replay exposes only a generic outcome. Avoid calling the tombstone a physical-erasure proof.
6. **Freeze schema v1 rather than leaving it a candidate.** The new section names the tables and constraint/index families, and lists open/reopen/unknown/corrupt/partial-create tests, but the proposal still calls the DDL “candidate” and does not close exact column nullability/CHECK combinations, composite same-lineage predecessor key, lifecycle/status constraints, exact indexes, or the `meta` version/epoch compare. Since implementation is frozen to two code/test files, require the proposal itself to freeze those table constraints and indexes first; tests must exercise that exact DDL and fail-closed partial creation/open behavior.

These are direct, bounded edits to the two Phase 2B proposal documents; no source/schema change is requested by this review. After 02 closes them, request a final 01 re-review and then a separate 08 review. The current verdict is not implementation approval.

### Recommended Module 08 questions after the corrections

- Does the synthetic verifier prove capability authenticity independently of database fields and bind the exact command, request ID, target/predecessor revision, values, interval, issuer/key version, nonce and epoch?
- Are nonce consumption, assertion change, value-free receipt and all confirmation tuple scrubbing atomic at every crash point?
- Are request IDs consumed consistently for every persisted result, including rejected/conflicted/expired commands, without storing payload fingerprints?
- Can controlled and out-of-band stale-backup restoration be detected using DB metadata plus external epoch state, and do unavailable/mismatched epochs fail closed?
- After delete, are there no value/evidence copies in confirmation rows, requests, lineage links, events, logs, backups exposed by live APIs, or replay bodies?
- Are schema v1 constraints, unique nonce/request/revision indexes, foreign keys, partial-create rollback, corrupt/unknown version behavior and reopen/crash tests complete?
- Do tests prove no change to main `store.py`, schema v3, event/state/backup, Phase 2A processor, MemoryStore, GoalManager, timeline, runtime, Dashboard, model/reflection, desktop/chat, permissions, budgets or tools?
- Is plaintext strictly restricted to synthetic data, with encryption/key/backup and real-user entry as explicit release blockers? Are physical-erasure claims limited to what can actually be verified?
- Does the implementation review retain the three Phase 2A REJECT decisions and fourth ACCEPT as bounded evidence, and preserve the MaiBot reference-only/no-GPL-copying boundary?

### Current status and verification

- Phase 2B proposal files remain **Proposed / Not implemented / Not approved**. This is a review decision only; no code implementation is authorized.
- Modified in this review: `docs/handoffs/relationship-assertion-persistence-architecture-review.md` only. The two proposal documents and all code/schema/tests/UI/runtime remain unchanged.
- No tests run; `git diff --check` was run after the review update and exited 0. Git emitted LF/CRLF notices for unrelated dirty files.

## Current saveable summary

Module 01 second-review verdict: **REJECT; no implementation approval**. The separate DB and synthetic-only design close most prior architecture requirements, but Module 02 must scrub consumed confirmation tuples on delete, remove the event-ID receipt ambiguity, freeze request-ID consumption for each transactional rejection, add a comparable DB restore epoch/controlled restore protocol, close lineage/tombstone traversal semantics, and freeze exact schema v1 constraints/indexes rather than leave a candidate. Then request final 01 and 08 review. MaiBot remains reference-only; no GPL content is copied.

## Third architecture review — 2026-10-30

**Current verdict: REJECT pending one targeted schema correction. No implementation is authorized.** The new authoritative “third-review revision” in the plan and handoff closes the second-review findings. I checked the exact DDL and flow definitions against every requested point, while retaining the first two verdicts and their findings above.

### Closure check

1. **Confirmation material:** closed tuple/token/signature/value/evidence are no longer persisted. Confirmation verification is stateless and precedes the transaction; only a unique content-free nonce tombstone is inserted transactionally. See remaining linkage finding below.
2. **Receipt:** exact columns and fixed enums are frozen. Receipts contain no event ID/generic event, assertion value, evidence, tuple, token, nonce, signature/digest or free text.
3. **Request IDs:** the pre-BEGIN failure list does not occupy IDs; every fixed result after entering the authoritative transaction gets a receipt and consumes the ID; rollback consumes neither; committed response-loss retries return the generic stored result; changed-payload comparison is explicitly abandoned.
4. **Restore epoch:** DB `meta` and the trusted external registry now define instance/epoch/key matching. Controlled restore uses `RESTORE_PENDING`, replacement, validation, reconciliation with new epoch/instance, then `ACTIVE`; crashes remain fail-closed and recover through the controlled flow. Out-of-band replacement is detectable only while the external registry remains intact; registry rollback/tampering/loss is explicitly outside the guarantee.
5. **Lineage deletion:** one transaction removes every revision, value, validity interval, evidence link, predecessor link and live lineage; receipts are scrubbed to generic results; only a minimal lineage tombstone remains. Stale backups and physical-erasure limits are stated honestly.
6. **Schema v1:** plan supplies exact DDL for all tables, columns, nullability, closed checks, unique/FK constraints, indexes, `user_version=1` initialization, exact-object open validation, and fail-closed unknown/corrupt/partial-create behavior with corresponding tests.
7. **Isolation:** separate DB only, main v3 store untouched, repository sole durable authority, Phase 2A processor independent with no facade/fallback/cache/dual-write, no other module dependencies, exact two-file implementation candidate, synthetic-only/no-real-user gate, and encryption/key/backup requirements before production.
8. **Status/licensing:** both proposal headers retain **Proposed / Not implemented / Not approved** and say no implementation is authorized. MaiBot remains reference-only with no GPL copying.

### Remaining blocker

The exact DDL still defines:

```sql
nonce_consumptions(
  nonce_handle PRIMARY KEY,
  issuer_id,
  key_version,
  restore_epoch,
  consumed_at,
  request_id,
  outcome
)
```

`request_id` is also the primary key of `request_receipts`, whose live `result_id` can identify an assertion. Therefore the nonce tombstone can join back to a receipt and, before lineage deletion, to assertion identity/status. That is a reverse link, contrary to the frozen requirement that nonce-consumption tombstones remain unlinked to assertion content. The delete procedure scrubs receipts after deletion, but the design's invariant should hold before and after deletion and should not depend on later cleanup.

**Required direct edit for Module 02:** remove `request_id` from `nonce_consumptions` and from its prose/schema/tests. Keep nonce uniqueness as the tombstone's one-use guard. Same-transaction atomicity does not require a foreign/correlation ID: nonce insertion and request receipt are committed or rolled back together. Retain only fields needed for nonce uniqueness, issuer/key/restore validation, consumption time and a fixed outcome. Add a schema test proving that no nonce row can be joined to `request_receipts`, a lineage, or an assertion. If 02 believes a correlation field is indispensable, propose a non-joinable value-free design and return for Module 01 review instead of preserving `request_id`.

No other blocker was found in the frozen proposal for the stated architecture-only phase. After this correction, request final 01 confirmation and Module 08 security/privacy review; acceptance still does not grant implementation authority.

### Current status and verification

- Current third-review verdict: **REJECT pending removal of the nonce-to-receipt reverse link**. No code implementation is authorized.
- The Phase 2B proposal documents remain **Proposed / Not implemented / Not approved**. Only this architecture review handoff was updated; the two proposal documents, code, schema, tests, UI and runtime were not modified.
- No tests run. `git diff --check` was run after this review update and exited 0; Git emitted LF/CRLF notices for unrelated dirty files.

## Third-round saveable summary

The third revision closes the substantive schema, transaction, replay, restore-epoch, whole-lineage deletion, isolation, encryption-gate and status requirements. One exact schema field remains unsafe: `nonce_consumptions.request_id` joins the nonce tombstone to a receipt and potentially an assertion. Module 02 should remove that field and prove non-linkability, then request final 01 and 08 review. No implementation is authorized; MaiBot remains reference-only.

## Fourth architecture review — 2026-10-30

**Final verdict: ACCEPT — architecture accepted for Module 08 security review; implementation still not authorized.** The fourth-review revision closes the single third-review blocker. The first three rounds and their findings remain above as the full review trail.

### Required-scope verification

1. **Nonce tombstone shape:** verified in both authoritative revisions as exactly `nonce`, finite `issuer_id`, finite `key_version`, `restore_epoch`, and `consumed_at`. There is no outcome, request/assertion/lineage/receipt/evidence/target column, token/signature/value/tuple, foreign key, or link field.
2. **Indexes and reverse joins:** exact DDL gives `nonce` the primary key and defines no secondary nonce index. The proposal explicitly requires checking `PRAGMA foreign_key_list(nonce_consumptions)`, exact columns and schema objects, and query/export/join paths. No nonce-to-receipt or nonce-to-assertion mapping remains in the stated design.
3. **Atomicity without navigation:** nonce insert and request receipt are co-committed with the state transition in one SQLite transaction, with no cross-table correlation. A crash before commit rolls all back; response loss after commit is recovered by the independent request receipt. The nonce tombstone provides uniqueness/replay prevention but cannot identify the associated record.
4. **Whole-lineage delete:** all assertion revisions, values, validity data, evidence and predecessor links are removed; live lineage is removed; receipts that could return lineage IDs/status/revisions are made generic; only a minimal lineage tombstone remains. Global nonce rows remain unchanged and cannot be used to locate a request or lineage. Delete replay returns only a generic result.
5. **Schema/test consistency:** the plan contains exact schema v1 DDL with the five-column nonce table; the handoff restates the same columns, says no secondary index or relation, and requires PRAGMA/schema/join and delete tests. No column, FK or index mismatch was found between those authoritative sections.
6. **Prior closures preserved:** separate DB and main store v3 untouched; repository is sole durable authority; Phase 2A processor remains independent; synthetic verifier/registry only; receipts are value-free; request-ID outcomes and crash behavior are frozen; external restore epoch and controlled restore are fail-closed; synthetic/no-real-user and encryption gates remain; only the two approved candidate files are in scope; no other-module dependency is added.
7. **Status and licensing:** both proposal documents remain **Proposed / Not implemented / Not approved** and explicitly say no implementation is authorized. MaiBot remains reference-only; no GPL code, schema, prompts or text are copied.

### Frozen Module 08 security/privacy checklist

Module 08 should review this exact persistence boundary and require evidence for each item:

- Inspect the actual DDL against the frozen schema: exact table/column set; nonce table has exactly five allowed fields; no nonce FK, explicit secondary index, correlation column, trigger or view that creates a reverse path. SQLite's implicit primary-key autoindex is expected.
- Execute `PRAGMA table_info(nonce_consumptions)`, `PRAGMA foreign_key_list(nonce_consumptions)`, `PRAGMA index_list(nonce_consumptions)`, and inspect `sqlite_master`; allow only the primary-key autoindex and prove no nonce→request/receipt/assertion/lineage/evidence query, API, export or log path exists.
- Verify synthetic signed-capability validation is external to DB fields; malformed/forged capability and unavailable/mismatched issuer, key or epoch fail closed. Confirm no capability tuple, token, signature, value or evidence is persisted.
- Race duplicate nonce uses and concurrent mutations. Verify nonce, request receipt and assertion transition co-commit or all roll back; a request receipt alone handles response-loss replay and the nonce tombstone stays unlinked.
- Exercise the full request-ID matrix: pre-BEGIN failures do not occupy IDs; every fixed transaction result does; rollback occupies neither; post-commit retries return only the fixed generic receipt, including changed-payload reuse.
- Exercise create/open/reopen, exact schema object validation, `user_version`, unknown higher version, corrupt/partial DB and partial-create rollback. Confirm failure is closed and performs no auto-repair.
- Exercise controlled restore at each crash point, RESTORE_PENDING behavior, external instance/epoch/key comparisons, stale-backup block/reconcile, and old capability rejection after restore. Confirm external registry loss/tamper remains an explicit trust limit and fails closed where detectable.
- Delete a multi-revision lineage and verify in the same transaction that all values, validity, evidence, revision links and returnable receipt bodies disappear; only the documented lineage tombstone remains; nonce rows are byte/field unchanged and cannot identify the deleted lineage; replay gives only generic DELETED.
- Inspect all database, receipt, nonce, error, log, backup and test fixture paths for assertion/evidence/fingerprint leakage. Verify the synthetic-only/no-real-user gate and avoid reading live user data.
- Confirm backup/restore wording does not claim physical erasure; WAL, checkpoint, secure_delete and VACUUM are not treated as proof. Verify encryption, key lifecycle and encrypted backups remain real-user release blockers.
- Confirm no changes/dependencies to the main store/schema/events/state/backup, Phase 2A processor, MemoryStore, GoalManager, timeline, runtime, Dashboard, model/reflection, desktop/chat, permissions, budgets or tools.
- Preserve the Phase 2A three-REJECT/fourth-ACCEPT audit and the MaiBot reference-only/no-GPL-copying boundary.

### Gate before any implementation

This architecture ACCEPT is permission to proceed to Module 08 security/privacy review only. It does **not** authorize implementation. Before a code task, require Module 08 ACCEPT for the exact schema, nonce non-linkability, request-ID matrix, restore/backup threat boundary, deletion semantics and synthetic test plan; explicit controller authorization of exactly `autonomous_ai/relationship_assertion_store.py` and `tests/test_relationship_assertion_store.py`; synthetic-only enforcement; and no-real-user/no-production-entry-point guardrails. Any additional file, module dependency, real confirmation broker, main DB change, UI/runtime wiring, production data or encryption/backup policy requires a new proposal and review.

### Current status and verification

- Phase 2B plan and proposal remain **Proposed / Not implemented / Not approved**. The result is **architecture accepted for 08 security review, implementation still not authorized**.
- Only `docs/handoffs/relationship-assertion-persistence-architecture-review.md` was updated. No proposal, code, schema, test, UI or runtime file was changed.
- No tests run. `git diff --check` was run after this review update and exited 0; Git emitted LF/CRLF normalization notices for unrelated dirty files.

## Fourth-round saveable summary

Module 01 final verdict: **ACCEPT for Module 08 security review; implementation remains unauthorized**. The nonce reverse-link risk is closed: nonce tombstones are independent, content-free, non-navigable rows whose only atomic relation to a mutation is shared transaction commit/rollback. Whole-lineage delete, receipts, restore epoch, exact schema and scope gates are consistent. Module 08 should apply the frozen checklist above; any implementation still requires its ACCEPT and separate controller authorization. MaiBot remains reference-only with no GPL copying.
