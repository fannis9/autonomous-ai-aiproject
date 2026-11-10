# Module 10 Phase 2C Production Security Architecture Review

- Date: 2026-10-30 (Asia/Shanghai)
- Reviewer: Module 08 — Safety, testing and integration
- Review round: 1
- Verdict: **ACCEPT WITH REQUIRED CHANGES — architecture direction only; no implementation authorization**
- Scope: independent review of the Phase 2C production plan and proposal against the frozen Phase 2B contract and the current synthetic implementation/tests.
- Reviewed: `AGENTS.md`, worktree status, `docs/project/RELATIONSHIP_ASSERTION_PRODUCTION_PLAN.md`, `docs/handoffs/relationship-assertion-production-proposal.md`, Phase 2B frozen plan/proposal, Phase 2B security/architecture review trail and final implementation review, `autonomous_ai/relationship_assertion_store.py`, and `tests/test_relationship_assertion_store.py`.

## Decision

The production proposal has the right safety posture: it explicitly denies implementation authority, separates production from the synthetic plaintext store, keeps model output outside the authority chain, requires authenticated human input and a distinct confirmation gesture, makes encryption and encrypted backup mandatory, documents failure-closed behavior, and stages runtime/real-user rollout behind new approvals. The Phase 2B final ACCEPT is accurately scoped to the isolated synthetic prototype; it does not validate or authorize any production trust provider.

The production architecture is **not yet ready for an unconditional ACCEPT**. Several central requirements remain contradictory or underspecified in ways that could permit deletion resurrection, make replay claims impossible to implement as written, or leave cross-user isolation and fencing dependent on unstated deployment assumptions. The controller policy stage is also not explicitly a prerequisite for every later stage. Close the required changes below in the authoritative plan/proposal, then request a new Module 08 review. Do not implement production code or connect real-user data in the meantime.

## Required changes before any production implementation authorization

### 1. Prevent deleted assertions from returning after restore

The deletion section (plan lines 88–94) describes live-store deletion, tombstones and propagation, while the restore section (lines 45–49) allows a controlled workflow to validate and promote a backup under a fresh epoch. A tombstone stored only in the restored database cannot protect a backup created before that tombstone: an authorized restore can assign the backup a new epoch and return it to `ACTIVE`, bringing a deleted assertion back. The plan does not yet specify a durable deletion record outside the replaceable backup or an equivalent reapplication step.

**Required:** define a rollback-independent deletion/revocation ledger or an equivalent cryptographically authenticated deletion watermark outside the data being restored. State how a restore enumerates deletions that postdate its backup, reapplies them before activation, and preserves deletion acknowledgements across repeated restore and migration. If the external ledger is unavailable, restore must remain locked. Add an acceptance test that restores a valid pre-deletion backup after a completed deletion and proves the assertion is neither readable nor reprojected after recovery; repeat the restore to prove it cannot recur. Keep backup-expiry and physical-erasure claims separate from this logical anti-resurrection guarantee.

### 2. Make the registry fence effective through the actual commit point

The trust/fencing design (plan lines 40–49) says the same operation guard remains valid through DB commit and that a stale actor cannot commit after ownership changes. Its sequence still describes a fence assertion immediately before a SQLite commit. If maintenance can take ownership after that check but before the DB commit, the prior operation can commit under stale authority. An external registry update and a local database commit are not one atomic transaction; an abstract guard alone does not show how the storage resource rejects a stale writer.

**Required:** freeze a provider-independent coordinator contract that rules out this gap, then select a concrete implementation mechanism before store implementation. For example, maintenance may be unable to advance fencing ownership until every guarded operation has irrevocably released its non-expiring/renewed guard, or the storage commit path may enforce a monotonically increasing fence token. Define behavior when a process pauses, loses connectivity, misses lease renewal, or is presumed dead: takeover must not permit the old process to commit afterward. Add a deterministic test that pauses a writer after its final guard validation and before commit, races maintenance into `RESTORE_PENDING`, and proves either the writer commits before maintenance owns the fence or the writer is rejected/rolled back. Cover corresponding crash and timeout recovery. A second registry read is not sufficient.

### 3. Freeze an explicit user/tenant authorization boundary

The plan says a server derives identity from an authenticated session, projections are subject-scoped, and Stage 3 must test cross-user authorization (lines 55–59, 86, 117). However, the proposed trust snapshot/command fields and production data model do not name a stable authenticated subject or tenant binding. The controller has not decided whether a deployment is single-user, multi-user, or synchronized across devices (line 125). A fixed `user_agent_pair` scope is not itself an authorization check. Without a frozen boundary, a valid command or opaque record ID could be replayed through another user's route, or a backup/projection could be attached to the wrong subject.

**Required:** before trust-service or repository implementation, choose and document either (a) a strictly single-user deployment with per-user isolated service/database/key namespace and no cross-user API, or (b) a multi-user model with an authenticated subject/tenant identifier bound into broker authorization, signed command audience/context, database namespace, encryption associated data, backup manifest, and every read/change/delete/projection operation. Client-supplied user IDs must never establish scope. Define migration/sync behavior for subject changes. Add adversarial tests for cross-user record-ID access, forged subject, command replay in a different subject/audience, and backup/restore namespace swap; require fixed non-disclosing failures.

### 4. Resolve the request-ID replay contradiction

The replay section (plan line 102) promises that exact replay returns a generic outcome and changed payload under an occupied request ID conflicts. It also requires value/evidence-free receipts and does not specify a retained payload-binding value. A receipt containing only the request ID and generic outcome cannot distinguish an exact retry from a changed payload using that same ID. Reusing the command signature or nonce does not solve cross-restart comparison unless the service persists or can recover a binding. This conflicts with the frozen Phase 2B decision to abandon changed-payload comparison rather than retain a second sensitive copy.

**Required:** choose one implementable policy and make the API, receipt schema, deletion behavior and tests agree. Preferred privacy-minimizing choice: any request with an already occupied request ID returns the same content-free prior outcome and never reexecutes, regardless of payload; remove the “changed payload conflicts” claim. If the conflict distinction is a hard requirement, specify a keyed, non-reversible payload-binding mechanism (not an unkeyed hash), its key/version/rotation and outage behavior, whether it enables cross-record correlation, and how deletion and backup restore treat it; then prove it cannot reveal assertion/evidence content and include exact-replay, changed-payload, key-loss and restore tests. Do not leave the two semantics implicit.

### 5. Specify the encrypted-at-rest boundary and its plaintext metadata

The encryption section (lines 63–73) correctly requires authenticated encryption and covers WAL, journals, temporary files, dumps, swap, snapshots and staging in the threat model. It mandates encryption of values and evidence references but does not freeze whether IDs, lineage links, assertion kind/code/setting/owner, validity timestamps, statuses, receipts, indexes and tombstones are also sensitive, or whether a whole-database encryption layer is required. Those fields can expose user relationships and behavior even when the value column is encrypted; SQLite WAL and indexes preserve whatever representation the application writes.

**Required:** before repository implementation, classify every persistent field and derived index/manifest field, document which are plaintext, encrypted, or intentionally omitted, and justify residual metadata leakage against the controller-approved attacker model. Specify that the chosen storage approach protects primary DB, WAL/journal, temp/staging, exports and backups without plaintext fallback, and define associated-data binding for subject/tenant, database identity, table/field, schema/envelope version and key version. Name/approve a maintained crypto/provider boundary, algorithms and key-management contract before Stage 2; this may remain deferred during the current architecture proposal, but must not be deferred into or discovered during implementation. Add tests that inspect durable files and all SQLite sidecar forms for forbidden plaintext, and tamper with ciphertext/AAD and metadata to prove authentication failure is fail-closed.

### 6. Make stage ordering and file authorization an enforceable gate

The plan correctly calls every file list a proposed maximum and says each stage needs fresh controller authorization (lines 108–120), but it does not state that Stage 0 must be completed and approved before Stage 1 or any other implementation stage. Stage 0 decisions include deployment identity, author/confirm policy, data/retention promises, key-loss outcome and trust-root hosting (lines 123–135); these choices affect the trust contract and data model, so allowing Stage 1 to proceed independently would let code harden an unapproved policy. Some stage descriptions also permit dependency/packaging work “if required,” which is broader than a concrete file authorization.

**Required:** state that no implementation stage can begin until Stage 0 threat model and controller decisions are closed and approved by Modules 01 and 08; stages are sequential unless a written controller exception names prerequisites and boundaries. Each authorization must enumerate exact files, dependencies, deployment environment, data classification and prohibited integrations; “if required” is not permission. Preserve the current explicit prohibition on production runtime/real-user use until a separate release gate and end-to-end acceptance.

## Review of the requested risk areas

- **Keys/encryption:** Not wrongly omitted from the architecture: authenticated encryption, envelope-key separation, rotation, compromise response, key loss and encrypted backups are mandatory. Deferring algorithms/provider details is acceptable only because the status is proposal-only and the document says they require Module 08/controller approval before implementation. Finding 5 makes that sequencing and coverage explicit.
- **Trust roots, broker and human confirmation:** The separation of registry, coordinator, verifier and broker is directionally sound, and ordinary chat text, quoted/imported text, tools and model summaries are explicitly not confirmation. Broker-only signing and exact-payload binding are good requirements. Provider-backed attestation, key custody, session binding, gesture freshness and compromised-client assumptions still need to be settled in the approved threat model and concrete trust contract.
- **External state and fail-closed behavior:** Registry/key/fence/clock/integrity uncertainty is explicitly unavailable/unknown, not permissive absence. The anti-rollback root is honestly named as a catastrophic trust boundary. Finding 2 requires a demonstrable commit-time fencing protocol; finding 1 requires deletion state to survive an otherwise valid restore.
- **Plaintext leakage:** The proposal enumerates logs, events, memory, dashboard, telemetry, errors, WAL, backups, crash dumps and temporary storage and proposes explicit projection allowlists. The unresolved metadata classification is the remaining architecture-level gap. Audit retention and operational access also require controller approval.
- **Migration/downgrade:** A new production service/schema/envelope version, no in-place Phase 2B upgrade, maintenance fencing, backup-first migrations, unknown-version lockout and no silent downgrade are appropriate. Migration rollback must obey the same external fence, deletion ledger, key-epoch and replay rules; tests must include interrupted migration and restoration of pre-migration backups.
- **Real-user authorization:** The architecture forbids current real-user entry and rollout, and Stage 3 proposes anti-spoof/CSRF tests. The subject/tenant ambiguity remains a blocker before those stages.
- **Phase 2B boundary:** The actual `relationship_assertion_store.py` is still a separate stdlib-only SQLite prototype with injected verifier/coordinator and no production provider. The final Module 08 implementation review accepts only that synthetic scope; its 36 reported tests and test-local synthetic verifier/coordinator do not evidence production crypto, identity, fencing, backup, deletion, or UI security. The production proposal appropriately disclaims those guarantees.

## Worktree, scope and verification

- Goal/scope: review Phase 2C production architecture and record required security changes; no implementation or real-user data activity.
- Modified file: only `docs/handoffs/relationship-assertion-production-security-review.md` is authorized for this task. No interface change is made by this review.
- Worktree: `git status --short` showed extensive pre-existing modifications and untracked files, including the production plan/proposal and Phase 2B materials. They were preserved. Their attribution is not inferred from their untracked/modified status.
- Tests: none run; this is documentation-only review and no production code exists to test.
- Required verification: `git diff --check` and a trailing-whitespace scan are run after writing this handoff; exact results are recorded in the completion message below.
- Cross-module impact: no code/API change. Future work potentially affects Modules 01 (architecture/trust contract), 02 (persistence/key/backup/restore), 05 (human interaction/broker), 03/06 (projections and consumers), and 08 (security acceptance). No other module is authorized by this review.
- Decisions needing approval: close Stage 0 policy choices and settle the six required-change items; controller approval and owner reviews remain mandatory before implementation.
- Recommended next step: revise the Phase 2C plan/proposal in a separately authorized documentation task to close these findings, then request Module 08 re-review. Keep implementation, runtime wiring, and real-user data blocked.

## Audit history

### Round 1 — 2026-10-30

**ACCEPT WITH REQUIRED CHANGES.** The architecture direction is suitable for continued design, but the six required-change groups above block an unconditional architecture acceptance and all implementation authorization. No code, tests, Phase 2C plan, or Phase 2C proposal was changed in this round.

## Saveable summary

Phase 2C's proposal correctly keeps production use unapproved and sets strong requirements for human confirmation, encryption, trust services, minimized projections, retention and failure handling. Module 08 accepts the direction only with required changes: ensure deletion survives backup restore, make coordinator fencing effective at the real DB commit point, bind every record/command/projection to an explicit user or isolated single-user boundary, reconcile replay claims with value-free receipts, classify encrypted versus plaintext metadata, and require Stage 0 policy approval before any implementation stage. The Phase 2B ACCEPT remains synthetic-only and supplies no production evidence.
## Round 2 — 2026-10-30

**Verdict: ACCEPT WITH REQUIRED CHANGES — the architecture may proceed only with separately authorized Stage 0 documentation work. No trust-service implementation, production store, UI/runtime integration, deployment, or real-user use is approved.** The six Round 1 findings are substantially closed in the revised authoritative plan and proposal. One deletion ordering gap remains blocking before Stage 0 can be closed or any implementation stage can begin.

### Round 1 closure verification

| Round 1 finding | Round 2 result | Evidence in revised plan |
|---|---|---|
| 1. Deletion resurrection after restoring old backups | **Partly closed; one residual blocker.** A separate authenticated ledger outside the replaceable DB/backup set is required; restore replays all newer deletions before activation, persists external acknowledgements, repeats on every restore/migration rollback, and locks on missing/tampered/interrupted ledger. Tests explicitly restore a pre-deletion backup twice. However, the ordinary deletion path never specifies that the ledger marker is durably written before deletion is acknowledged, nor a crash-safe state machine tying that marker to primary and projection cleanup. | `RELATIONSHIP_ASSERTION_PRODUCTION_PLAN.md`, “Deletion/revocation ledger independent of restorable data” and Stage 2 test gates; deletion request behavior under “Encrypted backup, retention, deletion, and physical cleanup.” |
| 2. Fence at actual commit | **Closed as an architecture contract; provider choice remains a mandatory pre-implementation gate.** The revised contract makes ownership non-transferable while a stale writer can commit, defines `commit_if_owner(token, transaction)` at the storage commit authority, prohibits takeover on mere timeout/death suspicion, and locks if fencing cannot be proven. Concrete mechanism is selected and Module 08 reviewed before Stage 1; Stage 2 may not weaken it. Deterministic pause-before-durable-commit and takeover tests are required. | Plan, “Provider-independent ownership/guard contract” and Stage 1/2 acceptance rows. This is a proposed property and test plan, not evidence a provider currently satisfies it. |
| 3. User/tenant boundary | **Closed for the stated single-user default.** Namespace is per OS user/project service, DB, trust and key; the service derives it; client identities cannot select it. Commands, every record operation, projections, backup and restore bind to that namespace and AAD. Startup checks ownership/identity and locks on swaps. Controller rejection blocks Stage 1 pending a separate multi-user design. | Plan, “Frozen user boundary: strict single user” and Stage 1/3 tests. |
| 4. Occupied request-ID semantics | **Closed.** The revision no longer promises detection of changed payloads. Any occupied ID returns the same content-free outcome, reveals no result body, consumes no nonce and never executes, whether exact, changed, or a different command. Delete/restore preserve no-reexecution. | Plan, “Migration, versioning, failures, audit, and replay” and Stage 1/2 tests. |
| 5. Encryption/metadata boundary | **Closed at the architecture-requirement level.** Field-by-field classification now covers identifiers, assertion fields, status/times, receipts/nonces, indexes, tombstones, manifests and audit. It requires encrypted DB pages and sidecars (or an equivalent full-file/container boundary), no plaintext fallback, AAD binding, Stage 0 crypto/provider selection, and Stage 2 artifact scans plus ciphertext/AAD tamper tests. | Plan, “Persistent field classification and metadata leakage,” “Encryption and key lifecycle,” and Stage 2 acceptance row. Provider strength and test evidence are intentionally not claimed before implementation review. |
| 6. Stage order/file authorization | **Closed.** Stage 0 is a hard prerequisite, must be approved by controller and Modules 01/08, and freezes threat model, crypto/provider, guard and field classification. Serial stages and exact per-stage file/dependency/environment/data-class authorization are explicit; no wildcard or implied scope. Stage 5 grants no rollout authority. | Plan, “Staged implementation proposal and authorization boundaries.” |

### Required residual change: make deletion-ledger admission precede deletion completion

The restore side is now designed to withstand repeated restoration of a valid old backup, provided the authenticated ledger contains the deletion. The ordinary delete path (plan’s deletion section) still only says to block reads/writes, scrub current rows/receipts, emit a content-free marker and propagate revocation. It does not establish a crash-safe ordering between the external ledger append and the primary DB/projection effects. If a DB delete is acknowledged and the process crashes before the ledger marker is durable, a later permitted restore of a pre-delete backup has no marker to replay. Conversely, a marker-first partial failure needs a defined way to keep the item unavailable and finish idempotently.

**Required before Stage 0 is considered closed:** specify a deletion state machine that durably appends an authenticated, idempotent ledger marker and makes that marker block reads/projections before returning deletion success; then scrub the primary authoritative record and invalidate/retract every projection/outbox/cache; acknowledge completion outside the replaceable DB only after the required logical effects are verified. A crash or failure at any step must leave the lineage blocked and resumable, never “delete complete” without a durable ledger entry. Define request replay and user-visible status for `pending` versus complete without exposing record content. Add fault-injection acceptance cases for ledger append failure, crash after marker/before DB scrub, DB scrub failure, projection invalidation failure, crash before external completion acknowledgement, retry, and restore of a pre-delete backup at each pending/completed point. If projection systems cannot be atomically coordinated, explicitly make the ledger marker the immediate read-deny authority and specify how each projection rejects stale state until acknowledged.

### New-text review

- The `commit_if_owner` text is no longer merely “check the fence just before commit”: it expressly binds ownership to the real storage commit and disallows takeover while an old commit remains possible. Requiring the concrete provider and Module 08 review before Stage 1 places the provider decision ahead of production-store implementation. Availability may remain locked while ownership is uncertain; this is a safe failure mode.
- Strict single-user namespace binding is end-to-end across signed context, AAD, operations, projection, DB, backup and restore. It is materially narrower than assuming `user_agent_pair` itself is authorization.
- Replay semantics are now implementable with value-free receipts and do not contradict Phase 2B; Phase 2B remains untouched.
- The field table plus encrypted-container requirement closes the prior possibility that column-only encryption leaves IDs/status/times in SQLite indexes or WAL. Exact provider/algorithms are deferred only to Stage 0, before Stage 1/2 implementation as specified. This is a correct policy gate, not a reason to choose cryptography in this documentation review.
- Stage 0 cannot be skipped for implementation. The newly proposed Stage 0 threat-model handoff is still a proposal-only document and needs its own exact task authorization. Stage 1+ retain separate fresh controller authorization and cross-module review. No implementation or real-user authorization is implied by this Round 2 review.
- No other new architecture blocker was found in the revised documents. Human confirmation remains explicitly separate from ordinary chat/model text, and the unresolved assurance/author-confirm policy is still a Stage 0 controller decision. Backups, deletion, key destruction and physical-media claims remain separately and honestly bounded. Migration/restore must use the same fence and deletion ledger. Main-store/runtime consumers remain disabled pending named later approvals.

### Round 2 scope and verification

- Reviewed the full revised production plan, revised production proposal and unchanged Round 1 review; also rechecked Phase 2B plan/proposal, final security/implementation review and current synthetic repository/test boundary.
- No tests run: documentation-only review; no implementation was changed.
- Only this security-review handoff is modified in this round. No interface change is made.
- Worktree remains broadly dirty with pre-existing modified/untracked files; no attribution is inferred and no unrelated files were changed.
- `git diff --check` and an explicit trailing-whitespace scan were run after appending this round; results are recorded in the final completion message.
- Cross-module impact/approval: Module 10 may continue only with an explicitly authorized Stage 0 documentation task. The residual deletion protocol must be written and approved by the controller and Modules 01/02/08 before Stage 0 closes. Stage 1 trust-service work remains blocked pending that closure and a fresh exact authorization. No code, deployment, UI, runtime, or real-user data use is approved.

### Round 2 audit disposition

**ACCEPT WITH REQUIRED CHANGES.** The revised proposal closes five Round 1 findings and most of the sixth, but deletion-ledger durability is not yet connected to the ordinary delete acknowledgement/crash path. This verdict permits at most separately authorized Stage 0 documentation; it does not accept Phase 2C for implementation and does not approve real-user use. Preserve the Round 1 verdict and findings above as audit history.

## Round 3 — 2026-10-30

**Final verdict: ACCEPT WITH REQUIRED CHANGES.** The Round 2 deletion-ordering gap is now closed for marker durability and crash-resumable cleanup, but one concurrent read/projection linearization race remains unspecified. The architecture may continue only with separately authorized Stage 0 documentation/policy work. This verdict does not close Stage 0, approve Stage 1, authorize implementation or deployment, or permit real-user data.

### Round 2 residual finding: verified closures

1. **Ledger marker admission precedes acknowledgement:** closed. The state machine now commits an authenticated, idempotent external `DELETE_PENDING` marker before returning `pending`; failed or ambiguous marker append does not permit DB/projection mutation or successful admission, and resolves using the same operation reference. The marker is specified as the immediate deny authority.
2. **DB/receipt/outbox/cache/projection cleanup and completion:** closed at the proposed contract level. Cleanup is idempotent and fenced. Completion requires verifying no live authoritative rows/evidence, no content-bearing receipt result, no actionable outbox item, and either withdrawn projections/caches or marker checks that deny them. `DELETE_COMPLETE` is durable externally and is the only success/completion authority; marker remains in force.
3. **Pending/complete and replay:** closed. The initial delete returns a content-free `pending` admission receipt; replay of that request never re-executes and returns the same generic receipt. A separate authorized status query reads the ledger for current `pending`/`complete`. Repeated operation references are idempotent, and a new delete request against an already pending/completed lineage cannot remove the marker or recreate data.
4. **Old backup restoration:** closed at the proposed contract level. Restore applies pending or completed ledger markers before activating reads/projections, repeats scrub and verification for each restore, and remains locked on failures. The matrix covers repeated pre-delete backup restore while pending and after completion.
5. **Crash/fault matrix:** covers marker append failure, crash after marker before DB scrub, DB scrub failure, projection/cache/outbox withdrawal failure, crash after verified effects before completion acknowledgement, ambiguous completion acknowledgement, retry, and old-backup restore in pending and complete states. Each required result keeps the item denied and never reports completion without a durable complete acknowledgement. These remain proposed acceptance tests, not executed evidence.

### New blocking finding: linearize reads/projections against marker admission

The plan now makes `DELETE_PENDING` the deny authority and requires every non-atomic consumer to check the ledger before serving a projection. It does not define the race between a reader that observes “no marker” and a deletion that commits the marker before the reader actually returns its body. A check immediately before returning still has a check/serve gap: the marker can become durable after the check but before response delivery. Consequently, the statement that the marker immediately denies **every** read/projection is not yet guaranteed by the stated protocol.

**Required before Stage 0 closes:** define and test a read/delete linearization point. A delete marker may become authoritative only after all earlier authorized reads/projection deliveries have completed, or each read must possess a delivery authorization that is atomically fenced/validated at the point its body becomes observable. After marker admission, no read or projection can newly become authorized or return a body. Define how this applies to remote consumers, in-flight responses, streaming, queued outbox work, and caches; simply checking the ledger before starting a query or before formatting the response is not sufficient. Add a deterministic race test that pauses a reader after its “no marker” observation but before body delivery, admits deletion concurrently, and proves the body is either delivered before marker admission or denied; it must never be delivered after the marker's linearization point. Include ledger outage during that race and require unavailable/deny behavior. The current guard language may provide the mechanism, but the delete/read contract must explicitly bind marker admission to it.

### Other requested consistency checks

- `DELETE_PENDING` is externally durable before the API can return pending and is the deny authority; `DELETE_COMPLETE` is not reported until externally durable effects verification. Ambiguous ledger writes are queried by the same idempotency reference.
- Cleanup failure and process crash leave a pending marker that survives restarts. Recovery resumes from the first unverified effect and never clears the marker to restore availability. Effects include receipt/outbox/cache/projection paths.
- Replay of the original request ID is intentionally a stable generic admission receipt; the current lifecycle status is a separate status query. Repeated delete operations preserve the marker. This is consistent with the previously accepted privacy-first occupied-ID rule.
- Old pre-delete backups restored while pending or complete are re-scrubbed from external ledger state; repeated restores do not rely on backup tombstones or local acknowledgement state.
- The specified fault matrix covers every crash point named in Round 2 plus retry and restore states. Add the new read-delivery/marker race and outage cases above.
- No other new contradiction or blocker was found in the revised state machine. The authenticated ledger's rollback/loss remains explicitly a catastrophic trust-root boundary; the document does not falsely claim local detection after compromise of that root. Phase 2B remains frozen and synthetic-only.

### Final scope and authorization status

The primary plan explicitly keeps Phase 2C proposal-only. Stage 0 is a hard gate for all implementation stages, but it is not yet completed: threat-model choices, key/provider selection, trust-root/recovery policy, confirmation assurance, retention and deletion policy still require controller/Module 01/08 approval. This review accepts neither Stage 0 completion nor any implementation stage. A separately authorized documentation task may continue Stage 0 and close the read/delete linearization finding. Stage 1, production trust provider/store, deployment, runtime/UI integration, and all real-user data use remain blocked until Stage 0 is approved, the new blocker is closed and re-reviewed, and each later stage receives exact authorization. A future rollout still needs its own explicit release approval and end-to-end Module 08 acceptance.

- Tests run: none; documentation-only review.
- Changed path: only this review handoff is authorized; no source, tests, plan or proposal modified in this round.
- Worktree: extensive pre-existing modified/untracked files remain; preserved.
- `git diff --check` and a trailing-whitespace scan were run after this append; see the final response for their exact outcome.
- Next step: update the authoritative plan/proposal in a separately authorized documentation task to define read/projection delivery fencing against marker admission, add the race/outage acceptance cases, and request Round 4 review. Do not begin Stage 1 or implementation.

### Round 3 audit disposition

**ACCEPT WITH REQUIRED CHANGES.** Round 2's ledger-first admission and crash-safe cleanup requirements are now specified, including pending/complete, replay, repeated old-backup restore and the requested fault matrix. The remaining read/projection delivery race blocks an unconditional architecture ACCEPT. This disposition permits only separately authorized Stage 0 documentation; Stage 0 remains unapproved/incomplete, and implementation, deployment and real-user data remain unauthorized. Rounds 1 and 2 are preserved above as historical audit records.

## Round 4 — 2026-10-30

**Verdict: ACCEPT — Phase 2C 方案获准进入另行授权的 Stage 0 文档/政策冻结.** This is an architecture-direction acceptance only. Stage 0 is not complete or approved by this review; Stage 1, implementation, deployment, runtime/UI integration, and real-user data remain blocked. The prior three round decisions and findings are preserved above.

### Round 3 read-delivery finding: closed at proposal level

The revised plan establishes a shared, linearizable ownership order for read publication and delete-marker admission:

- A body-capable read must acquire non-transferable delivery ownership for the server-derived namespace and lineage before reading authoritative state. The token remains held from the deny check through the final publication point.
- `publish_complete(response, delivery_token)` is defined as the complete bounded body's synchronous write/flush at the service's final local response-transport boundary. Publication and `append_pending_if_drained(delete_token, marker)` are serialized by the same ownership authority. A handler return, no-marker check, staged buffer, queued send, or deferred flush does not count as publication.
- Delete closes new delivery admission, drains readers that publish while holding ownership or cancels/discards their buffers, and only then appends durable `DELETE_PENDING`. The marker commit denies every later delivery; a paused pre-marker reader cannot publish afterward.
- Releasing delivery ownership before publication, retaining a buffer for later send, or flushing after release is forbidden. If complete synchronous publication cannot be guaranteed, the body is discarded and the read fails closed. If gate, ledger, or transport state is uncertain, no new body publication is allowed.
- Phase 2C explicitly excludes streaming, raw-value push, offline cached bodies, pre-authorized/deferred raw payloads, and remote/cross-device raw consumers. Outbox payloads are fixed and content-free. Every cache/projection/outbox delivery must reacquire the same gate and check the marker; previously generated derived state is not standing authorization.

These requirements directly close the check/serve race identified in Round 3. The local publication boundary is deliberately narrower than end-user receipt over an arbitrary remote or asynchronous transport; those transports are excluded from this phase and require a separate protocol/review before expansion.

### Race matrix and state-machine consistency

The plan’s matrix covers both valid orderings for a reader paused after observing no marker: either complete publication happens first and delete waits, or delete closes admission and cancels/drops the response before marker append. It also covers new readers after marker, ledger outage at check/publication, reader crash before/after publication, delete deadline while draining, outbox/cache/projection races, and release-before-flush rejection. This is consistent with the delete state machine: `DELETE_PENDING` is appended only after drain/cancel, remains the deny authority during cleanup and recovery, and cannot be removed by retry or `DELETE_COMPLETE`.

The prior Round 2 failure matrix remains in force: ledger append failure, crash after marker, DB scrub failure, projection/cache/outbox withdrawal failure, crash before completion acknowledgement, ambiguous completion acknowledgement, retries and repeated old-backup restoration in pending and complete states all remain fail-closed and idempotent. Pending request replay remains a stable content-free admission receipt; current completion is queried separately from the ledger. No new contradiction was found between these rules.

The required tests are future acceptance criteria, not implementation evidence. Stage 1 fake-contract tests should prove the ownership state machine and race matrix; a later concrete transport implementation must prove that `publish_complete` is genuinely synchronous and cannot leave a deferred flush after token release. If an approved provider cannot meet that contract, raw-body reads are unavailable and that transport cannot be introduced under the current architecture.

### New-text and boundary review

- The transport requirement is explicit about the linearization point, token lifetime, cancellation/discard, and shared gate; it is no longer a standalone “check ledger before responding.”
- Outbox, cache and projection returns are expressly delivery operations under that gate. Offline/raw deferred access and remote raw consumers are prohibited, preventing a bypass around the local publication ordering.
- `DELETE_PENDING` only commits after prior delivery ownership is resolved; no later delivery token may be granted. This gives the marker an unambiguous position in the same serialization order.
- No new blocker or policy contradiction was found in the Round 4 additions. Provider implementation and transport evidence remain deferred to later, separately authorized stages, which is appropriate because this review accepts only entry into Stage 0 design/policy freeze.

### Final authorization boundary

This ACCEPT means only that the architecture direction may enter a separately authorized Stage 0 documentation/policy-freeze task. Stage 0 choices and artifacts remain unfinished and need controller plus Module 01/08 approval. It does not approve Stage 0 as complete, Stage 1 trust-service code, any production repository, UI/runtime wiring, deployment, rollout, or real-user data. Every later stage still needs exact controller authorization and required owner/security acceptance; real-user release requires its own separate gate and end-to-end Module 08 acceptance. Phase 2B remains unchanged and accepted only as the synthetic-only prototype.

- Tests run: none; this was a documentation-only review.
- Changed path: only `docs/handoffs/relationship-assertion-production-security-review.md` was modified in this round. No plan, proposal, code, test or interface was changed.
- Worktree: pre-existing modified/untracked files remain untouched.
- `git diff --check` and a trailing-whitespace scan were run after appending Round 4; exact outcome is in the completion message.
- Next step: obtain separate authorization for Stage 0 documentation/policy freeze. Keep Stage 1, implementation, deployment and real-user data blocked until Stage 0 is approved and each subsequent review gate is met.

### Round 4 audit disposition

**ACCEPT — Phase 2C 方案获准进入另行授权的 Stage 0 文档/政策冻结.** Stage 0 itself remains uncompleted/unapproved. Stage 1, implementation, deployment and real-user data use remain expressly blocked. Preserve Rounds 1–3 above as the audit trail.
