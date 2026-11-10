# Module 10 Phase 2B persistence security and privacy review

- Date: 2026-10-30 (Asia/Shanghai)
- Owner: Module 08 — Safety, testing and integration
- Verdict: **ACCEPT — synthetic-only repository prototype; implementation still unauthorized**
- Scope: independent proposal/documentation review of the Phase 2B persistence and deletion design against the current repository and the accepted Phase 2A boundary.
- Reviewed: `docs/project/RELATIONSHIP_ASSERTION_PERSISTENCE_PLAN.md`, `docs/handoffs/relationship-assertion-persistence-proposal.md`, `docs/handoffs/relationship-assertion-persistence-architecture-review.md`, Phase 2A contract/reviews, and current `autonomous_ai/relationship_assertions.py`, `store.py`, `memory.py`, and `goals.py`.

## Decision

The separate-database, synthetic-only direction is acceptable for a bounded prototype after the blockers below are resolved in the proposal and implementation contract. The architecture review’s fourth-round ACCEPT permits this Module 08 security review only. **Phase 2B implementation remains Proposed / Not implemented / Not approved and requires a separate controller authorization after Module 08 acceptance.**

The three earlier Module 01 REJECT rounds and fourth-round ACCEPT remain recorded in `relationship-assertion-persistence-architecture-review.md`. Phase 2A’s three implementation-review REJECT decisions and fourth ACCEPT remain in its review handoff. Neither acceptance authorizes persistence or integration.

## Required changes before implementation authorization

### 1. Freeze the exact signed capability payload and verification boundary

The proposal says the synthetic verifier checks “authenticity plus exact binding,” but does not enumerate one canonical signed payload. Freeze an exact versioned tuple and canonicalization that binds, at minimum: command type, request ID, scope, kind and closed value, validity interval and expiry, target assertion ID and expected revision, lineage ID, predecessor assertion ID and expected predecessor revision where applicable, nonce, issuer ID, key ID/version, restore epoch, and DB instance ID. State which fields are absent for create/confirm versus correction/revoke/delete and reject unknown fields. Do not bind authority by reading DB row/caller metadata.

The verifier and external registry must be injected trust dependencies. The repository must fail closed before authoritative reads or writes if either is missing, unavailable, pending restore, invalid, or inconsistent. The synthetic verifier is test machinery only; it must not be described as real user authentication, a production broker, or proof that an actual issuer/key service exists. Tests should exercise altered field, target/revision, issuer/key, epoch and nonce cases.

### 2. Close the registry/SQLite transaction race during restore

The restore plan checks the external registry before operations and then uses a separate SQLite transaction. As written, a normal operation can pass the ACTIVE/epoch check, pause, and commit after another actor has changed the registry to RESTORE_PENDING or advanced the epoch. The proposal does not define mutual exclusion, leases, or a commit-time epoch fence across that boundary.

Define a synchronization protocol that prevents restore from entering replacement while an authorized DB operation is in flight, and prevents an operation authorized under a stale registry snapshot from committing after RESTORE_PENDING. Specify lock/lease ownership, timeout/failure behavior, and crash recovery for both the operation and restore. A second unsynchronized registry read alone is not sufficient. Add deterministic race tests around preflight, BEGIN, nonce insert, DB commit and pending-mode transition. Registry rollback/tampering/loss may remain an explicit trust boundary as the proposal already states; do not claim detection when the external root itself is compromised.

### 3. Make the exact schema enforce its declared key and deletion invariants

SQLite rowid tables permit NULL in many non-`INTEGER PRIMARY KEY` declarations unless `NOT NULL`, `WITHOUT ROWID`, or an equivalent strict-table guarantee is used. The proposed `lineages.lineage_id`, `assertion_revisions.assertion_id`, `request_receipts.request_id`, `nonce_consumptions.nonce`, and `lineage_tombstones.lineage_id` are declared `TEXT PRIMARY KEY` without explicit `NOT NULL`. In particular, multiple NULL nonce keys can bypass the intended uniqueness guard. Add explicit `NOT NULL` (or freeze an equivalent table form) and test NULL insertion and duplicate nonce rejection against the actual DDL.

Also freeze schema-level checks for receipt deletion consistency: a `sentinel='deleted'` row must not retain `result_id`, `result_status`, or `result_revision`; define the allowed `outcome`/sentinel combinations. The whole-lineage delete invariant must be enforced by repository validation and tested across every receipt form, not merely described as an update convention. Tie `authority` to `source_class` (user_authored/direct_user_entry versus user_confirmed/explicit_confirmation) and define required confirmation/status timestamp relationships so persisted rows cannot claim impossible provenance/lifecycle combinations.

The predecessor FK enforces same-lineage existence, but not revision adjacency, non-self-reference, acyclicity, or a legal predecessor status. Specify and test those repository-level transaction checks, since the two-file design intentionally has no trigger/table expansion. Ensure a lineage tombstone prevents the repository from recreating the same lineage ID. Define a fixed-width canonical UTC timestamp representation or compare parsed instants in application logic; SQLite’s lexical `valid_until > valid_from` check is safe only when canonical text ordering is guaranteed.

### 4. Define receipt result-ID semantics so delete can scrub every body reference

`request_receipts.result_id` is described only as opaque. Whole-lineage delete scrubs receipts whose result IDs match the lineage’s assertion IDs. Freeze that every non-null result ID is an assertion revision ID, never a lineage ID, or make delete scrub all permitted ID forms. The receipt contract should require the generic deleted sentinel plus NULL result fields after delete and ensure API/replay never returns the old result body. Add tests for create, confirm, correct, supersede, revoke and delete receipts, response-loss retries, and delete replay.

### 5. Resolve documentation status and exact two-file dependency boundary

The Phase 2B plan and proposal headers still say Module 01 “third review: REJECT, pending fourth review,” while the architecture-review document records the final fourth-round ACCEPT for Module 08 review. Update those status references in a separately authorized proposal-document task before implementation; retain the earlier REJECTs as history and state that the current architecture disposition is ACCEPT for security review only.

The proposed two files can host a synthetic prototype if `relationship_assertion_store.py` defines narrow injected verifier/registry interfaces and fails closed when they are unavailable; test-only synthetic implementations can live in `test_relationship_assertion_store.py`. Those two files cannot provide a production external anti-rollback registry, key lifecycle, or real confirmation broker without adding a provider/deployment dependency. Keep those absent from this prototype and explicitly require a new proposal/review before adding them. If the repository cannot construct a safe instance without hidden external state, the constructor must require that dependency explicitly rather than silently defaulting to an in-memory registry or trusting DB metadata.

## Threat review: closures and remaining gates

### Authority, nonce and replay

The proposal correctly says DB rows and caller fields do not mint authority; verification is stateless and occurs before BEGIN; capabilities are not persisted; nonce tombstones contain exactly five independent fields and no FK/correlation/secondary index; nonce, mutation and receipt co-commit or roll back together; and delete leaves nonce rows unchanged. The request-ID matrix distinguishes pre-BEGIN failures from transaction outcomes and abandons cross-restart changed-payload comparison without permitting re-execution. These protections depend on closing the exact signed tuple and restore-race findings above and proving every transaction path in tests.

### Receipt privacy and deletion

The proposed receipt column set is substantially value-free and excludes events, assertion values, evidence, capability tuples, tokens, signatures, nonces, hashes and free text. Whole-lineage deletion removes revisions, evidence and predecessor links, scrubs result identifiers and leaves only a lineage tombstone; replay returns a generic result. This is logical deletion only. Stale backups, WAL/filesystem copies, snapshots and crash artifacts may still contain prior bytes; `secure_delete`, checkpoint and `VACUUM` are not erasure proofs. Backup encryption/rotation and tested key lifecycle remain production release blockers.

### Restore and local threat boundary

The external instance/epoch registry and RESTORE_PENDING flow address stale backup and out-of-band replacement while that registry remains trusted and intact. The proposal honestly excludes detection of registry rollback/tampering/loss. Local administrator access, a live process, memory dumps and plaintext prototype DB access remain risks. Missing/mismatched registry/key must leave data inaccessible; recovery must not weaken the fail-closed gate.

### Isolation and current repository evidence

The current main `SQLiteStore` is schema v3, enables foreign keys, uses WAL and `BEGIN IMMEDIATE`, has append-only event APIs, versioned state/idempotency helpers, and a `backup_to()` path that copies committed WAL data. It has no general physical-erasure guarantee. Those facilities do not satisfy or authorize Phase 2B; a separate DB/repository is required, and its foreign-key setting and transaction policy must be configured on every connection independently.

`MemoryStore` persists free-text memory and history and has no general delete API. `GoalKind.COMMITMENT` is a schedulable Goal lifecycle, not relationship authority. The proposal correctly excludes main `store.py` schema/events/state/backup, MemoryStore, GoalManager, timeline, Phase 2A processor fallback/dual-write, runtime, Dashboard, models/reflection, desktop/chat, tools, permissions and budgets. MaiBot remains reference-only; no GPL implementation is approved or needed.

### Synthetic-only and frozen implementation/test boundary

The proposed candidate file scope is sufficient only for the isolated synthetic prototype after the required contracts are clarified:

- `autonomous_ai/relationship_assertion_store.py`: separate SQLite repository, exact schema/open validation, transaction/state lifecycle, injected verifier and external-registry interfaces with fail-closed defaults, request receipts, nonce tombstones, lineage deletion, and no runtime wiring.
- `tests/test_relationship_assertion_store.py`: synthetic-only verifier/registry fixtures and tests for schema/nullability/FKs/indexes, request matrix, nonce races, capability field tampering, DB failures, transaction/crash/response-loss behavior, restore races/crash points, delete scrubbing, backup limits, and unchanged main DB/Phase 2A/Memory/Goal/event behavior.

No implementation or production provider may be added outside those files under this proposal. Real-user entry, UI/chat/desktop routes, production verifier/key or restore-registry implementation, main-store modification, encryption/key/backup rollout and other modules require separate review and authorization. Plaintext SQLite is restricted to synthetic data.

## Verification and handoff

- Documentation and read-only source review only; no tests were run, as requested.
- `git diff --check` is required after creating this handoff; report its result below.
- Only this new security-review document is modified by this task. Existing dirty and untracked worktree content is preserved.
- Next step: obtain approval to revise the proposal documents to close the five required-change groups, then request a focused Module 08 re-review. Even after that acceptance, obtain separate controller authorization before implementing.

## First-review final disposition (historical)

**ACCEPT WITH REQUIRED CHANGES for the architecture direction; Phase 2B implementation is not authorized.** The blockers are the exact capability binding, restore/transaction coordination race, schema enforcement gaps, receipt result-ID/delete invariant, and stale proposal status/file-boundary precision described above. The approved review trail remains intact and no implementation permission is implied.

## Proposal revision re-review — 2026-10-30

**Final disposition: REJECT.** The original **ACCEPT WITH REQUIRED CHANGES** and its full findings above are retained. The proposal revision closes most required-change groups, but two security invariants are still not fully frozen in the authoritative capability matrix/DDL, and one guard-to-capability epoch comparison remains ambiguous. No implementation is authorized.

### Verified closures

1. **Capability format and most command bindings:** the authoritative plan now defines canonical UTF-8 compact sorted-key JSON, exact v1 keys, unknown-key rejection, null distinct from empty, fixed-width timestamps, issuer/key/nonce/restore epoch/DB instance/issued/expiry fields, and per-command target/revision/predecessor null/present requirements. Create/correct/supersede/revoke/delete bindings are substantially specified. The verifier is stateless and cannot mint authority from DB/caller fields.
2. **Operation/restore serialization:** injected verifier and registry are required; no in-memory or production default exists. A shared coordinator exposes mutually exclusive operation and restore guards. Operation guard covers meta check through SQLite commit/rollback with a pre-commit fence assertion; restore waits for operations, times out without touching files, enters RESTORE_PENDING before replacement and reconciles before ACTIVE. This closes the prior race at the protocol level, provided the capability epoch/instance is checked against the guard's validated snapshot as noted below.
3. **Schema primary keys and lifecycle protections:** all listed textual PKs now explicitly say NOT NULL. The plan adds required repository checks for predecessor adjacency, self/cycles/status, tombstone ID reuse, and fixed-width UTC timestamps, plus authority/source and basic lifecycle checks. Receipt sentinel checks now require NULL result fields for deleted rows and non-deleted outcome for processed rows.
4. **Delete/result-ID contract:** non-null result IDs are limited in prose to assertion revision IDs. Delete scrubs related receipts and its own receipt to generic deleted/null result fields before removing all revisions, evidence, links and the live lineage, then writes the minimal tombstone. Nonce rows remain independent and unchanged; response replay is generic.
5. **State, scope and release gates:** headers now accurately report Module 01 fourth-review ACCEPT for Module 08 review, Module 08 ACCEPT WITH REQUIRED CHANGES, and implementation unapproved. The two-file candidate is explicitly synthetic-only, with injected protocols and only test-local fixtures; production registry/key/broker, encryption and real-user entry are out of scope and require new review. The independent DB, no fallback/dual-write, nonce non-linkability, request-ID matrix, restore epoch limits, backup/WAL caveats, local-admin/live-process/memory-dump risks, and MaiBot reference-only/no-copy boundary remain intact.

### Remaining blockers

1. **Confirm does not explicitly bind all persisted pending fields.** The canonical schema contains `evidence_refs`, `valid_from`, `valid_until`, and assertion `expires_at`, but the command binding matrix says confirm requires target/revision/lineage and that `kind/value` exactly match the authoritative pending row. It does not explicitly require confirmation capability evidence refs and all validity/expiry fields to exactly match that pending row (or specify a deliberate null/present rule for them). The general statement that relevant fields are compared is not a command-specific binding rule. Freeze the exact equality/null matrix and require the repository to compare these fields before activation. Otherwise a signed confirmation may authorize a materially different evidence/validity record than the pending row.
2. **The authoritative DDL still does not encode all claimed receipt constraints.** `request_receipts.result_id` is declared `TEXT` without a reference to `assertion_revisions(assertion_id)`; the prose below the DDL says to “Add CHECKs” restricting it to revision IDs, but such a cross-table check needs an FK or repository invariant, and no FK appears in the DDL. The actual CHECKs also do not enumerate allowed command/outcome/result_status/result_revision combinations; they only distinguish deleted versus processed and all-null versus all-non-null result fields. The plan calls this an exact frozen schema while leaving those clauses as implementation instructions. Freeze the exact nullable/deferred FK (compatible with scrub-before-delete) or an explicitly accepted repository-only invariant, and the full command/outcome/result matrix in the authoritative DDL/contract. Test direct invalid inserts against the actual schema and repository API.
3. **Compare capability restore epoch/instance to the held guard snapshot.** The guard now prevents the external registry from changing during a transaction, which closes the original race. Specify explicitly that verifier validation is performed while holding `operation_guard`, or that the signed capability's `restore_epoch` and `db_instance_id` are compared to the exact registry/DB snapshot held by that guard before any authoritative read and rechecked/fenced through commit. A signature valid against a pre-restore snapshot must not become usable after the operation acquires a guard for a newer epoch/instance.

These are contract-level security gaps, so the final result remains REJECT until the two proposals freeze the missing checks. Implementation/test details cannot silently fill gaps left in the approved design boundary.

### Frozen implementation boundary if a later review accepts

The proposed two files are sufficient **only** for an isolated synthetic repository prototype, assuming the repository defines narrow injected verifier/registry protocols and fails closed with missing, invalid or stale dependencies. Freeze exactly:

- `autonomous_ai/relationship_assertion_store.py`: separate SQLite schema v1 and open validation; connection-level foreign-key enforcement; transaction/replay/nonce/receipt lifecycle; strict repository validation; whole-lineage delete; injected operation/restore guards and verifier; no main-store, Phase 2A, runtime, UI or other-service wiring.
- `tests/test_relationship_assertion_store.py`: synthetic verifier and registry coordinator only; no real user data, production broker, key service, provider or extra fixture file.

Required tests before implementation acceptance: exact DDL and object set; NULL/duplicate primary and nonce keys; invalid provenance/lifecycle/receipt combinations; same-lineage adjacency/non-self/cycle/status and tombstone-reuse rejection; fixed-width timestamps; exact canonical capability keys and every command null/present/equality field including evidence, target, revision, nonce, issuer/key, epoch, instance and expiry; unknown/altered fields and unavailable dependencies; nonce race and same-transaction rollback/commit/response-loss; full request-ID matrix; receipt replay/change-payload no reexecution; delete scrubbing across every command receipt while nonce tombstones remain unchanged; guard/restore races at preflight, BEGIN, nonce insert, precommit, commit and each restore crash point; timeout/fence/RESTORE_PENDING fail-closed behavior; stale/out-of-band backup block and reconciliation under a synthetic registry; schema corruption/partial DDL/unknown higher version; and unchanged main DB, Phase 2A processor, Memory, Goal, event, timeline and backup paths.

Acceptance of that synthetic prototype would still not authorize real-user persistence, production restoration, production registry/key/verifier services, encryption/key management/encrypted backup, or any runtime entry point. Each remains a separately reviewed and authorized release gate.

### Verification and change record

- Documentation-only review; no tests run, as requested.
- `git diff --check` was run after updating this document; no whitespace errors were reported (Git may emit unrelated LF/CRLF normalization notices).
- Only `docs/handoffs/relationship-assertion-persistence-security-review.md` was changed. Existing proposal/code/test work was preserved.
- Final disposition: **REJECT pending explicit confirm-field binding, receipt DDL closure, and guard-snapshot epoch/instance comparison.**

## Second security re-review — 2026-10-30

**Final disposition: ACCEPT, limited to a synthetic-only separate-repository prototype. Implementation remains Proposed / Not implemented / Not approved and requires separate controller authorization.** The first **ACCEPT WITH REQUIRED CHANGES** and first-review **REJECT** sections above remain intact as the security-review audit trail.

### Re-review of prior blockers

1. **Capability v1 and confirm binding: closed.** The authoritative plan now freezes the exact canonical JSON key set, rejects unknown/missing keys, distinguishes null from empty, specifies fixed-width UTC fields, and binds issuer/key, nonce, expiry, restore epoch and DB instance. The command matrix gives command-specific presence/null rules. In particular, confirm requires target, expected revision, lineage, kind/value, evidence refs and all validity/expiry fields; each must equal the persisted pending row field-by-field, with evidence refs canonicalized, and predecessor fields null. Repository comparison occurs after BEGIN while the operation guard is held. The stateless verifier does not consume nonce state; DB/caller fields do not mint authority.
2. **Guard snapshot and restore fence: closed at the protocol level.** The operation guard and immutable snapshot are acquired first. Verifier authentication runs inside the guard against that same snapshot; capability instance/epoch/issuer/key must match it. DB meta comparison, transaction, nonce/mutation/receipt, precommit `assert_valid(fence_token)`, and commit/rollback all remain under the guard. Restore obtains the exclusive guard, waits for operations, enters RESTORE_PENDING before touching the DB, and does not return ACTIVE until reconciliation. Timeouts leave files untouched; missing provider, mismatch, lost guard and pending restore fail closed. No pre-guard verifier result authorizes a later operation.
3. **Receipt result references and DDL matrix: closed.** The authoritative DDL now defines nullable `result_id REFERENCES assertion_revisions(assertion_id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED`; all identity text primary keys are explicitly NOT NULL. Its CHECK expresses command/outcome, body/generic/deleted, result status/revision and all-null/all-present combinations. The prose limits non-null result IDs to assertion revision IDs. Direct-invalid-insert tests are specified.
4. **Delete/FK ordering: consistent.** The procedure scrubs every lineage-related receipt to `sentinel=deleted`, `outcome=deleted`, and NULL result fields before deleting assertion revisions. That removes deferred FK references before revision deletion; `RESTRICT` is therefore compatible. Evidence/revision/lineage removal and tombstone insertion share the transaction. The delete command's own receipt is generic from the outset; prior receipts cannot return old results. Nonce rows are independent and unchanged. No contradictory DDL action was found by static inspection.
5. **Prior closures and status: retained.** Nonce table remains exactly five content-free fields with no FK or secondary index; nonce consumption, mutation and receipt co-commit; request IDs cannot reexecute after commit; changed-payload comparison across restart remains explicitly abandoned. Restore epoch/instance gates, registry-compromise boundary, whole-lineage delete, stale-backup/WAL/physical-erasure honesty, separate DB, no Phase 2A fallback/dual-write, no Memory/Goal/event/timeline/runtime/UI/model/reflection/tool/permission/budget paths, synthetic-only/no-real-user restriction, plaintext release block, encryption/key/backup release gate, and MaiBot reference-only/no-GPL-copying boundary remain. Headers now say Module 01 fourth-round ACCEPT for security review, Module 08 current REJECT pending this second review, and implementation not approved.

### Schema consistency notes

Static inspection of the authoritative DDL found no syntax or internal constraint-order conflict. The deferred `result_id` FK and scrub-first deletion order are compatible. The remaining invariants intentionally assigned to repository transaction checks—predecessor adjacency/non-self/acyclic/legal status and tombstone ID reuse—are named with tests. The two-file prototype must implement those checks rather than treating the prose as optional. Every connection must enable foreign keys and verify the setting before transactions; the existing main store does this independently, but the new repository must not rely on it.

### Frozen two-file implementation and test boundary

The proposal is sufficient for a **synthetic-only repository prototype** within exactly these files, after a separate controller authorization:

- `autonomous_ai/relationship_assertion_store.py`: isolated SQLite schema v1/open validation; connection-level foreign-key enforcement; strict ID/timestamp/schema validation; transaction and command state machine; request receipts and independent nonce tombstones; injected verifier and registry protocols; operation/restore guards and fencing; whole-lineage delete; no production provider, main-store changes or runtime integration.
- `tests/test_relationship_assertion_store.py`: synthetic verifier and synthetic lock/condition/fence registry fixtures only; no live user data, production broker/key/registry, external provider or third fixture file.

Mandatory tests for that exact scope:

- Exact DDL/object set and `user_version`; fresh/open/reopen; atomic DDL failure; partial/version-0, unknown higher version, missing/extra objects and corrupt DB fail closed without repair.
- NULL and duplicate identity/nonce/request keys; foreign-key enablement; invalid enum/value, authority/source, lifecycle/body/outcome combinations; result-ID FK behavior; predecessor self/cross-lineage/nonadjacent/cyclic/status cases; tombstone ID reuse; fixed-width timestamp and lexical ordering.
- Canonical capability exact keys, canonicalization, null/empty distinction, unknown/missing fields, and every command binding including confirm-vs-pending equality for evidence, target, revision, lineage and all validity/expiry fields. Tamper each issuer/key/nonce/epoch/instance/expiry field; test unavailable verifier/registry and stale pre-guard authorization.
- Guard races and timeouts at preflight, verifier, BEGIN, nonce insert, row mutation, precommit fence, commit/rollback and restore transition. Restore crash points, RESTORE_PENDING fail-closed behavior, stale/out-of-band backup blocking, reconciliation and external-registry trust limits.
- Request-ID matrix for every command/outcome; nonce uniqueness/reuse; rollback versus committed response-loss; no double execution; generic replay for changed payload after restart; no receipt/body leaks.
- Whole-lineage delete with every receipt-producing operation, delete's own receipt, FK ordering, absence of values/evidence/revisions/links, unchanged nonce table, tombstone behavior, and generic deleted replay.
- Assert unchanged main store DB/schema v3/events/state/backup, Phase 2A processor, MemoryStore, GoalManager, event/timeline, reflection and runtime paths. No performance or physical-erasure claims.

This acceptance covers only the isolated synthetic repository design and its synthetic fixtures. **It does not approve implementation yet.** After Module 08 acceptance of the frozen files and tests, the project controller must separately authorize exactly these two files. Real-user persistence/entry points, a production registry/verifier/key service or restore coordinator, encryption/key lifecycle/encrypted backups, UI/runtime wiring and any extra file remain unapproved and require new proposals/reviews.

### Verification and change record

- Documentation-only review; tests were not run, as requested.
- `git diff --check` was run after updating this handoff; no whitespace errors were reported (Git may emit line-ending normalization notices for unrelated dirty files).
- Only `docs/handoffs/relationship-assertion-persistence-security-review.md` was modified. Proposal, source and tests were not changed.
- Current final status: **ACCEPT for the synthetic-only two-file repository prototype design; implementation remains unapproved.**
