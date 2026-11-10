# Handoff: Module 10 Phase 2C Production Persistence Proposal

**Date:** 2026-10-30

**Disposition:** Architecture proposal only; no implementation authorization.
**Primary plan:** [RELATIONSHIP_ASSERTION_PRODUCTION_PLAN.md](../project/RELATIONSHIP_ASSERTION_PRODUCTION_PLAN.md)

**Review history:** Module 08 Round 1 was **ACCEPT WITH REQUIRED CHANGES — architecture direction only; no implementation authorization**. This revision closes the six documentary findings for a new review request; it does not change that verdict or authorize implementation.

**Round 2 review history:** Module 08 returned **ACCEPT WITH REQUIRED CHANGES** again. Five Round 1 findings and most of the deletion anti-resurrection design were accepted at architecture level; deletion admission ordering and crash-safe completion remained blocking. The new state machine below addresses that residual item for re-review only. Stage 1 remains blocked; no implementation is authorized.

**Round 3 review history:** Module 08 returned **ACCEPT WITH REQUIRED CHANGES**. Round 2's ledger-first deletion workflow was accepted at proposal level, but read/projection delivery could still race marker admission. This revision addresses that finding for re-review only; Stage 0 remains unclosed and Stage 1 blocked.

## Goal and scope

Propose a production architecture for encrypted relationship-assertion persistence and a genuine human confirmation entry. The authorized output in this task is documentation only. No code, tests, schema, UI, runtime wiring, credential, or real-user data path was added. Only this handoff and the primary plan are in scope.

Phase 2B remains frozen and accepted only as an isolated synthetic-only plaintext separate-DB prototype. Its schema v1, capability v1, transaction/receipt matrix, fencing contract, and logical deletion are not modified by this proposal. Phase 2B's reported 36/36 synthetic tests are not production verification. The source explicitly says it lacks production authentication, encryption, logging, and physical erasure.

## Proposed architecture

The proposal separates an authenticated human entry surface, a confirmation broker, an external registry/coordinator/verifier/key service, an encrypted production repository, encrypted backup/retention services, and minimal derived-state adapters. Signed commands bind the exact closed assertion payload, human/session provenance, audience, target/revision, nonce, expiry, and trust epochs. Models may produce untrusted drafts but cannot authenticate users, sign commands, or confirm records.

The service holds an operation fence through transaction commit. Restore/migration/key changes enter a maintenance state and advance an external monotonic epoch before data replacement. Registry, key, integrity, clock, or fence uncertainty fails closed. Consumers receive only explicit allowlisted status/enum projections; raw values and evidence remain inside the service and are excluded from main events, ordinary memory, status, dashboard, logs, and telemetry.

Encryption and backup provisions cover authenticated encryption, envelope keys, separation of signing/encryption keys, rotation/revocation, key-loss policy, encrypted backup manifests, retention and expiry across WAL/replicas/exports, and accurately bounded logical deletion, cryptographic erasure, and physical cleanup claims. New production schema and envelope versioning are separate from Phase 2B; migration, replay, failures, audit, and staged implementation gates are specified in the main plan.

## Proposed staged authorization

1. **Threat model and policy:** documentation only; controller chooses attacker model, data/retention/availability promises, identity, confirmation assurance, recovery and rollout owners.
2. **Trust contract:** separately authorized interface and fake-service tests; no DB/UI/credentials.
3. **Encrypted repository:** separately authorized production store and tests; no runtime caller.
4. **Human entry and broker:** separately authorized narrow backend/UI surface and anti-spoofing tests.
5. **Minimized projections:** separately approved adapters and leakage/deletion tests.
6. **Limited rollout:** separately approved deployment files, opt-in gate, restore/key-loss/rollback drills, Module 08 end-to-end acceptance, then explicit release approval before any real-user data.

The file sets in the plan are proposed maxima only. Each phase needs exact controller authorization, owner review, and Module 08 acceptance before real-user use.

## Decisions requiring controller approval

The controller must decide deployment and attacker model; single-device versus sync; permitted assertion fields and runtime use; author/confirm separation and confirmation strength; key provider, rotation, escrow, compromise and key-loss outcomes; retention, legal holds and deletion SLA; trust-root hosting and break-glass recovery; separate database versus a separately proposed main-store change; user inspection/export/correction/deletion; and rollout population, opt-in, monitoring, kill switch and release criteria.

Any requirement that changes Phase 2B needs a numbered change request, compatibility/migration analysis, Module 01/02/08 review, and controller approval before implementation. No change to the frozen Phase 2B contract is proposed here.

## Module 08 security review requested

Review the cryptographic/provider design; key and registry compromise; transaction fencing across independent trust state; genuine confirmation and model/input spoof resistance; cross-user authorization; plaintext leakage via WAL, backups, logs, dashboard, telemetry and errors; restore/migration downgrade and resurrection; deletion claims; replay, rate limits and side channels; failure behavior; dependency lifecycle; production-like end-to-end tests; and whether each acceptance claim is no broader than its evidence. Any acceptance must state exact files/environment/tests and excluded guarantees.

## Round 1 required-change closure map

| Module 08 finding | Plan revision and proposed acceptance test |
|---|---|
| 1. Deletion resurrection after restore | Added authenticated rollback-independent deletion/revocation ledger outside DB/backups; restore replays later entries before any reads/projections, persists monotonic acknowledgement externally, repeats idempotently on every restore, and stays `LOCKED` if unavailable or invalid. Tests restore pre-deletion backup, restore it a second time, check reads/projections, and inject ledger/replay/ack failures. |
| 2. Fence-to-real-commit race | Added provider-independent exclusive ownership contract with `commit_if_owner` enforced at the storage commit authority; a final pre-commit check/timeout/death suspicion is insufficient. Ownership cannot transfer until old transaction commits/releases or is irrevocably fenced. Deterministic tests pause before actual durable commit and race maintenance, plus partition, lost renewal, death takeover, timeout and recovery cases. |
| 3. User/tenant boundary | Default frozen as strict single user: per OS user/project service, DB, trust and key namespace, no cross-user API. Subject/namespace are server-derived; client values cannot establish authority. Namespace is bound to commands, AAD, projections and backup/restore. Tests cover forged subject, cross-namespace ID, different-audience replay, namespace swaps and wrong backup attachment. Rejecting this default blocks Stage 1 pending a separate multi-user proposal. |
| 4. Replay contradiction | Replaced changed-payload conflict promise with privacy-first policy: any occupied `request_id` always returns the same content-free result, never exposes values/IDs/status/revision, never compares the new payload, consumes no nonce and never reexecutes. Tests cover exact/changed payload, changed command, deletion, restore and concurrency. Phase 2B remains unchanged. |
| 5. Encryption boundary and metadata | Added field-by-field plaintext/encrypted/omitted classification including identifiers, lineage, values, status/times, receipts/nonces, indexes, tombstones, audit and backup manifest. Prohibits plaintext fallback in DB/WAL/journal/temp/export/backup/recovery; binds namespace, DB, table/field, schema/envelope/key versions in AAD. Stage 2 requires durable artifact scans and ciphertext/AAD tamper tests. Provider/algorithms remain Stage 0 choices, mandatory approval before Stage 2; no implementation-time selection. |
| 6. Stage gates and exact scope | Stage 0 is a hard prerequisite approved by controller and Modules 01/08; default sequence is serial and parallel exceptions need written controller approval. Future stage tables name exact proposed source/test files, dependencies (none unless separately enumerated), environment, data class and disabled integrations. Rollout has no file authority here. No wildcard, implied, or “if required” authorization remains. |

The first-round review and its findings remain in [Module 08 security review](relationship-assertion-production-security-review.md). A new review is still required before any implementation authorization.

## Round 2 residual deletion blocker closure map

| Module 08 Round 2 requirement | Plan revision and proposed acceptance test |
|---|---|
| Ledger marker precedes delete acknowledgement | Added explicit `Unadmitted → Pending/marker admitted → Cleanup pending → Effects verified → Complete acknowledged` ordering. The external authenticated marker must durably commit before `pending` is returned and immediately denies reads/projections. Ledger append failure causes no DB/projection mutation and no admission/completion acknowledgment. |
| Crash-safe cleanup and completion | After the marker, DB lineage/receipts/outbox/cache/projections are scrubbed idempotently. Completion is appended externally only after fixed, content-free logical effects are verified. Every post-marker failure/crash remains pending/blocked and recoverable; completion-ack uncertainty is resolved by querying the same operation reference. |
| Non-atomic projections | Any consumer not transactionally coordinated with ledger must check the deny marker before every return/serve; unavailable marker means unavailable, and stale projections are not served. |
| Pending/complete and replay behavior | Delete call returns content-free `pending` after admission; a separate authorized status query returns current `pending` or `complete` only from ledger state. Replaying an occupied request ID returns the same no-value admission receipt and never reexecutes; status is queried separately. Repeated delete is idempotent and never removes the deny marker. |
| Old backups in every state | Restore replays pending and completed markers before activation, scrubs/verifies before completion/activation, remains locked on any failure, and repeats on every restore. Added matrix cases cover pending and complete pre-delete-backup restores, including repeated restore. |
| Future tests | Added fault-injection rows for ledger append failure, crash after marker/before DB scrub, DB scrub failure, projection/cache/outbox withdrawal failure, crash before completion acknowledgement, ambiguous completion ack, retry, and old-backup restore while pending and complete. Every case requires no resurrection. |

Round 2 remains **ACCEPT WITH REQUIRED CHANGES** until Module 08 reviews this closure. Stage 0 is not considered closed; Stage 1 remains blocked. The first-round and second-round verdicts remain in the security-review audit trail.

## Round 3 read-delivery/admission race closure map

| Module 08 Round 3 finding | Plan revision and proposed deterministic acceptance test |
|---|---|
| Read/projection check-to-publication gap | Every body-capable request requires non-transferable read-delivery ownership through `publish_complete(response, delivery_token)`, a whole bounded body synchronous write/flush serialized with marker append. A private staging buffer is token-bound and discarded on cancellation; release-before-publication or deferred flush is forbidden. |
| DELETE_PENDING admission ordering | Delete acquires exclusive admission ownership for the same namespace/lineage, blocks new deliveries, waits until earlier readers publish or are cancelled/discarded, and only then durably appends the marker. A paused no-marker reader either publishes before marker admission or is dropped; never after. Marker commit prevents granting new delivery ownership. |
| Ledger outage/gate uncertainty | No new delivery grant or body publication; fixed unavailable/deny. Ambiguous marker remains locked and resolves through the same idempotency reference. |
| Streaming, remote delivery, outbox and cache | Phase 2C forbids streaming, push raw values, offline cached bodies, pre-authorized/deferred payloads, and remote/cross-device raw consumers. Outbox may carry only fixed no-value notifications; each outbox/cache/projection return checks the ledger under the same delivery gate. Expansion requires separate protocol and review. |
| Race acceptance matrix | Added cases for reader paused after no-marker/before publication with concurrent delete (both valid orders), new reader after marker, ledger outage at check/publication, reader crash, delete deadline, queued outbox/cache/projection races, and forbidden release-before-flush. |

Round 3 remains **ACCEPT WITH REQUIRED CHANGES** until Module 08 re-reviews the closure. Stage 0 remains incomplete; Stage 1 remains blocked. Rounds 1 and 2 verdicts remain preserved in the review audit trail.

## Actual verification and known risks

- Read the repository `AGENTS.md`, current `git status`, Phase 2A/2B plans and proposal, Module 01 architecture review, Module 08 security and final implementation reviews, interface/module/status summaries, and the actual Phase 2B repository and tests before drafting.
- No tests were run because this is documentation-only proposal work.
- The worktree contained extensive pre-existing modified and untracked files before this task. They are outside scope and must remain untouched.
- `git diff --check`: completed with exit code 0. Because both proposal files are untracked, a separate trailing-whitespace scan was also run and passed. Git emitted LF-to-CRLF working-copy warnings for unrelated pre-existing files. No tests were run.
- Known design risks remain open: trust-root/ledger availability and independent recovery, concrete provider proof of write and delivery fencing, exact transport publication guarantees, key loss versus recoverability, confirmation assurance and author/confirm separation, encrypted backup and physical-cleanup evidence, crypto/provider selection, OS/service namespace binding, cross-device sync policy, and future runtime projection consequences. Deletion/delivery state machines and race matrices are proposed only; none of their effects or tests are implemented or verified.

## Cross-module impact and next step

Potential owners include Module 01 (architecture/contract), 02 (trust and persistence), 03 (memory projection if any), 05 (entry surface), 06 (no goal authority), and 08 (independent security/integration review). No interface or code change is made in this handoff. The next step is a new Module 08 review of the Round 1, Round 2, and Round 3 closure mappings, followed by controller resolution of Stage 0 policy choices. Implementation remains blocked until Stage 0 is approved and each sequential stage receives exact file/dependency/environment/data-class authorization.

## Saveable summary

Phase 2C production persistence and genuine human confirmation remain proposed, not approved. Round 1 findings and Round 2 deletion closure remain recorded. Round 3's read/delete race is addressed with read-delivery ownership through final local response publication, exclusive delete admission that drains or cancels prior readers before marker commit, and no new delivery after marker. Streaming, pushed/offline/pre-authorized raw payloads and remote raw consumers are prohibited; outbox/cache/projection delivery is gated. A deterministic race matrix is specified. Round 3 remains ACCEPT WITH REQUIRED CHANGES pending re-review; Stage 0 is incomplete and Stage 1 blocked. Phase 2B is untouched. No implementation, real-user data use, or tests occurred in this revision.
