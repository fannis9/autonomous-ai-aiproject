# Module 10 Phase 2C — Production Relationship Assertion Persistence and Confirmation

**Status: Architecture proposal only; not approved for implementation.** Phase 2B remains an accepted, isolated synthetic-only plaintext repository prototype. This proposal does not alter its frozen schema v1, capability v1, transaction/receipt matrix, guard protocol, or deletion semantics. No production code, real-user data path, UI, runtime integration, or key material is authorized by this document.

**Review history:** Module 08 Round 1 returned **ACCEPT WITH REQUIRED CHANGES — architecture direction only; no implementation authorization**. This revision addresses the six required-change groups for re-review; it does not imply acceptance. Phase 2C remains unapproved for implementation.

**Review history, Round 2:** Module 08 again returned **ACCEPT WITH REQUIRED CHANGES**; deletion-ledger admission ordering and crash-safe completion remain blocking. This revision proposes the required state machine and fault-injection matrix. Neither round authorizes Stage 1, production implementation, deployment, or real-user use. Phase 2B remains unchanged.

**Review history, Round 3:** Module 08 returned **ACCEPT WITH REQUIRED CHANGES**; a read/projection delivery versus marker-admission race remained blocking. The following contract and deterministic race matrix are proposed for re-review only. Stage 0 remains incomplete and Stage 1 remains blocked.

## Purpose and scope

Define the architecture and approval gates for a future production-backed relationship assertion service with human-authored input, explicit human confirmation, encrypted storage and backups, recoverable external trust state, bounded consumers, and honest deletion guarantees. The initial production design should use a separate encrypted persistence domain and a dedicated service boundary. It must not silently inherit authority from Phase 2B's synthetic verifier/coordinator or from the main event store.

This is a proposal, not an implementation contract. Terms such as “must” state proposed security requirements; they do not authorize work. The Phase 2B repository and its acceptance remain unchanged. Any change to its schema, signed capability, receipts, nonce semantics, restore guard, or logical deletion requires a separately numbered change request (CR), Module 01 architecture review, Module 02 persistence review, Module 08 security review, and controller approval before implementation.

## Existing baseline and non-goals

Phase 2A is an isolated volatile processor. Phase 2B is an isolated synthetic-only plaintext SQLite repository using schema v1, `synthetic_only=True`, and injected verifier/coordinator protocols with test-only synthetic implementations. Its reported 36/36 focused tests establish only synthetic prototype behavior. The source itself states it has no production authentication, encryption, logging, or physical-erasure capability. It is not a production credential, confirmation service, registry, key broker, or integration precedent.

The production proposal retains the closed assertion vocabulary and one user-agent-pair scope unless a reviewed change request expands them. Assertions remain descriptive records. They cannot grant OS/application permissions, budgets, tools, access, or authority; create or advance goals; certify relationship truth; or establish AI intention, consent, fulfillment, or consciousness. Raw assertion values and evidence handles are sensitive and do not belong in the main event stream, ordinary memory, status output, or dashboard.

## Proposed trust and data-flow model

```text
Human entry surface ──authenticated, typed intent──> Confirmation broker
                                                     │ signed short-lived command
                                                     ▼
External trust service: registry + coordinator + verifier + key broker/HSM
                 │ fenced authorization snapshot   │ key handles
                 └──────────────────────────────────▼
                                      Production assertion service
                                      ├─ encrypted assertion database
                                      ├─ encrypted backup/retention service
                                      └─ minimized derived-state adapter
                                              ├─ runtime (allowlisted booleans/enums)
                                              ├─ event journal (IDs/status only)
                                              ├─ memory (no raw value; normally none)
                                              └─ dashboard (counts/status, no value)
```

The trust service and encrypted database are separate failure domains. The database is not authoritative when registry state, key state, epoch, service identity, or fencing cannot be verified. The confirmation broker authenticates the human session and binds a human gesture to a complete immutable assertion payload. Model output is never an identity, signature, confirmation, or authority source.

### Frozen user boundary: strict single user

Default deployment is strictly single-user: one service instance, database, trust namespace and key namespace per OS user and project instance, with no cross-user API. The service derives the namespace from its authenticated OS/service identity and protected configuration. A client may not supply or override `subject`, `user_id`, tenant, namespace, DB identity, key slot or backup namespace to establish authority. Any such client field is ignored or rejected; authorization is always computed server-side. There is no list/search endpoint across namespaces.

Every command, read, correction, revoke, delete, projection, backup manifest and restore operation is bound to the server-derived namespace in the signed context and AAD. On startup/restore, verify OS ownership, service instance identity, registry namespace, encrypted DB identity and backup manifest namespace all match before mounting or decrypting. A namespace mismatch, wrong OS user, copied DB, or backup attached to a different project instance remains `LOCKED` and returns a fixed non-disclosing error. Tests must try forged client subject values, cross-namespace record-ID access, command replay under a different namespace/audience, copied service/database/key namespace swaps, and backup/restore namespace swapping; all fail without revealing record existence or content. If this single-user boundary is not accepted by the controller, implementation is blocked until a distinct multi-user proposal binds authenticated subject/tenant to every one of these surfaces.

### External registry, coordinator, verifier, and broker

- **Registry:** durable, access-controlled source of expected database instance identity, monotonically advanced restore/key epochs, active signing-key versions, lifecycle mode (`ACTIVE`, `RESTORE_PENDING`, `KEY_ROTATION_PENDING`, `LOCKED`), and policy version. It must itself have replicated, access-logged, rollback-resistant storage. If its trust root is lost or cannot be attested, reads and writes fail closed; do not reconstruct authority from the database.
- **Coordinator:** owns mutually exclusive operation and maintenance guards. Every operation obtains an immutable snapshot containing mode, DB instance, restore epoch, key epoch, policy version, issuer/key version, and a fencing token. The same guard remains valid through the database commit. Maintenance (restore, migration, key transition) blocks new operations, waits only within an explicit deadline, and fences stale actors. A stale process must be unable to commit after ownership changes.
- **Verifier:** validates a canonical, versioned, signed command against the coordinator snapshot and service audience. It checks issuer/key status, audience, operation, exact payload digest, issue/expiry bounds, nonce, epochs, and confirmation provenance. Verification is not delegated to a model or caller-supplied fields. Key compromise, revocation, registry unavailability, clock uncertainty outside policy, or signature ambiguity fails closed.
- **Broker:** translates authenticated human actions into signed commands through a narrow service API. The broker is the only production command issuer. Key material is non-exportable where feasible and signing is rate-limited, purpose-separated, audited, and bound to the authenticated session. The persistence service receives a verifiable command, not a browser/session cookie or model-authored “user confirmed” flag.

### Fencing, recovery, and anti-rollback

Before an ordinary read or write, acquire the bounded operation guard; verify current registry mode and obtain a snapshot; authenticate the signed command when applicable; compare DB instance/schema/epoch/key epoch with that snapshot; perform a transaction; validate the same fencing token immediately before commit; then release the guard. A second registry lookup without mutual exclusion/fencing is insufficient.

Restore, migration, or key transition first enters a maintenance mode and advances a monotonic maintenance/restore epoch in the external trust domain before replacing or rewriting data. It blocks new requests, waits for in-flight operations to finish within a bounded window, and invalidates old capabilities. Recovery is resumable only by a dedicated maintenance workflow with an idempotent journal outside the database being replaced. Ordinary operations remain blocked while pending. Completion requires a fresh database identity, attested schema, fresh key/epoch state, verified backup provenance, and atomic return to `ACTIVE`. Registry rollback/tampering or loss of its root remains a catastrophic trust failure; fail closed rather than claiming it can always be detected.
#### Provider-independent ownership/guard contract (required before provider selection)

The coordinator provides exclusive ownership, not an expiring lease that can be taken over while a stale process can still commit. A granted operation guard is a non-transferable ownership token whose validity is enforced by the storage commit authority. Maintenance may request takeover, but cannot publish `RESTORE_PENDING` ownership or activate another writer until every prior guard has completed its real durable commit/rollback and released ownership, or its storage transaction has been irrevocably fenced from committing. A timeout, heartbeat loss, death suspicion, final pre-commit check, or second registry read alone is not proof of fencing.

Freeze provider-independent operations: `acquire_operation(deadline)`, `validate_owner(token)`, `commit_if_owner(token, transaction)`, `release(token)`, `request_maintenance(mode, deadline)`, `recover_owner(dead_owner, proof)`, and `finish_maintenance(token, new_snapshot)`. The provider must guarantee linearizable ownership at the database's actual commit point. It may use a storage resource that rejects monotonically stale tokens, or a coordinator that cannot transfer ownership until it proves the previous transaction cannot commit. Select and have Module 08 review the concrete mechanism before Stage 1; Stage 2 cannot invent a weaker interpretation.

If a writer pauses, disconnects, loses renewal, or is presumed dead, ownership remains unavailable until the provider proves the old commit path fenced or the transaction resolves. No takeover overlaps an unfenced writer. A resumed process must fail at `commit_if_owner`; rollback is required where possible. If proof is unavailable, remain `LOCKED`/maintenance-pending even at the cost of availability. Crash recovery determines whether commit was durable before acknowledging it and resolves uncertainty only through a value-free receipt after a new valid owner is established.

Required deterministic tests pause a writer after its last ordinary validation and immediately before the actual durable commit, race maintenance, and prove either the write commits before maintenance ownership or is rejected/rolled back. Also test pause/unpause, coordinator partition, lease-renewal loss, suspected-dead owner, takeover-proof failure, commit ambiguity, timeout, and recovery. These are future acceptance gates, not evidence already obtained.

#### Provider-independent read-delivery ownership and delete admission linearization

Every request that could return assertion or projection body must acquire non-transferable **read-delivery ownership** for the same server-derived namespace and lineage before reading authoritative state. This ownership cannot be taken over by timeout alone and remains held from the ledger deny check through the local response-publication linearization point. A reader cannot release ownership, queue a body, and send/flush it later.

The local service publication point is the atomic `publish_complete(response, delivery_token)` operation at the service's final synchronous response-transport boundary. It completes the entire bounded body write/flush while the delivery token is still held; it is serialized against `append_pending_if_drained(delete_token, marker)` by the same ownership authority. Only a response whose complete publication operation linearizes before the durable `DELETE_PENDING` append counts as occurring first. Merely checking “no marker,” preparing a buffer, enqueueing a send, or returning from a handler is not publication. No streaming is permitted. A private staging buffer is bound to the live delivery token and is never publishable after token release; cancellation zeroes/discards it. If the transport cannot provide complete synchronous publication under the held token, the service cancels/discards the buffer and reports unavailable; it must not defer a flush.

Delete acquires **exclusive admission ownership** for the same namespace/lineage. It first closes admission to new readers/projection deliveries, then waits for every earlier owner either to complete publication at the defined point or to be cancelled with its body discarded. Only after all such ownership is resolved may it durably append `DELETE_PENDING`. Thus a reader paused after observing “no marker” but before publication must either publish while still owning the gate before marker admission (delete waits), or be cancelled/dropped so marker admission proceeds; it can never publish after the marker. Once the marker commits, no new read-delivery ownership may be granted for that lineage. The admission gate and marker commit must share a linearizable coordinator ordering; a preflight check or later ledger lookup alone is insufficient.

The provider-independent coordinator operations are `acquire_delivery(namespace, lineage, deadline)`, `publish_complete(response, delivery_token)`, `discard(delivery_token)`, `request_delete_admission(namespace, lineage, operation_ref, deadline)`, and `append_pending_if_drained(delete_token, marker)`, in addition to the previously frozen ownership operations. `publish_complete` and `append_pending_if_drained` share one linearization order: either the whole response publishes first and then marker append may proceed, or delete admission closes deliveries/cancels buffers and marker append happens first. The contract must prevent an implementation from splitting this into an unlocked check plus later send. Ownership, cancellation/discard, and publication completion have the same no-timeout-takeover guarantees as `commit_if_owner`.

A delete deadline before marker admission returns only fixed `unavailable/not_admitted`, never pending/complete; it may release admission only after proving no marker committed and all response buffers are resolved. If marker status is ambiguous or the ledger/gate is unavailable, retain the deny/lock state and resolve by the same idempotency reference. Ledger outage or any gate uncertainty means no new body publication and no new delivery authorization. Marker durability still remains the delete admission point.

Current Phase 2C explicitly forbids streaming responses, push delivery of raw values, offline cached assertion bodies, pre-authorized/deferred payload buffers, and cross-device or remote raw-data consumers. Adding any requires a separate end-to-end delivery protocol and Module 01/02/08 review before implementation. Queued outbox work may contain only fixed, content-free notifications; every outbox delivery must acquire the same delivery ownership and be denied after marker admission. Cache/projection access is a delivery and must reacquire ownership and check the ledger on every outward return; a previously generated projection is not a standing authorization.

#### Future read/delete race acceptance matrix

| Interleaving/failure | Required linearized outcome |
|---|---|
| Reader pauses after no-marker check, before publication; delete requests admission | Either reader publishes the complete response while still holding ownership and before marker commit, after which delete may append marker; or delete closes admission, cancels/drops the response, then appends marker. Never publish that response after marker. |
| Delete closes admission while earlier reader owns delivery | No later reader is admitted; delete waits for prior publication completion or confirmed cancellation/discard before marker append. |
| Reader attempts after durable marker | No read/projection delivery ownership is granted; fixed unavailable/denied response with no body. |
| Ledger outage before check or at publication point | No new delivery authorization/publication; return unavailable. If marker append is ambiguous, hold lock and resolve same operation reference. |
| Reader crashes before publication | Buffer is discarded; ownership is not treated as released until old process/transport cannot publish. Delete waits or fences it; no post-crash flush. |
| Reader crashes after publication | Publication linearized before marker; delete may proceed after ownership resolves. No replay of body after release. |
| Delete deadline expires while draining readers | No marker and no pending/complete success claim; cancel admission only after proving no marker and resolving buffers, otherwise remain locked. |
| Queued outbox/cache/projection delivery races with delete | Fixed no-value outbox payload only; every delivery/cache/projection return takes same ownership. It either publishes before marker or is cancelled/denied; raw queued payload and post-release flush are prohibited. |
| Response buffer exists when ownership is released | Test must fail: release-before-publication/deferred flush is forbidden. |

These are future deterministic concurrency/fault tests, not tests run or implementation evidence.

#### Deletion/revocation ledger independent of restorable data

Before any production backup is restored, deletion and security-revocation state must be read from an authenticated, rollback-independent ledger outside the replaceable database and backup set. It is a monotonic source of deletion watermarks keyed by the production namespace plus opaque lineage/record handle and deletion epoch, with authenticated append entries and integrity chaining. The ledger has independent access control and replication; its own trust-root rollback/loss is catastrophic and fails closed. A tombstone in a backup is insufficient.

Restore obtains exclusive maintenance ownership, enters `RESTORE_PENDING`, validates backup provenance, then reads and verifies a consistent ledger snapshot. Before the restored DB becomes readable or any projection is emitted, it reapplies every deletion/revocation newer than the backup to restored state and projection/outbox queues, records the applied sequence, verifies deleted lineages are not queryable, and only then permits `ACTIVE`. Acknowledgements are monotonic and external to the restored DB; migration journals must preserve the applied ledger sequence outside the replaceable DB as well. Replay is idempotent. Every later restore or migration rollback repeats this process from the ledger, even if an earlier operation applied the same deletion. Ledger access/authentication/continuity/namespace/ack failure keeps the system `LOCKED`.

Required tests restore a valid pre-deletion backup after deletion and prove the lineage is neither readable nor projected; restore it again and prove the same; inject missing, rolled-back or tampered ledger; interrupt replay; and fail acknowledgement. In each failure case the system stays locked and leaks no data. This anti-resurrection guarantee is logical visibility only, separate from backup expiry, key destruction and physical erasure.

#### Frozen delete state machine and ordering

1. **Unadmitted:** No durable ledger marker exists. Acquire exclusive fenced ownership; validate the server-derived namespace; reserve an opaque delete operation reference. Do not mutate database, receipt, outbox, cache or projection before admission.
2. **Pending / marker admitted:** First append and durably commit an authenticated `DELETE_PENDING` entry to the external ledger, idempotently keyed by namespace + opaque lineage handle + operation reference. This append is the admission point and immediate deny authority for every read and projection. Only after durable confirmation may the request be reported as `pending`. If append fails, do not mutate local state or claim admission/completion; fail closed for deletion, keeping the namespace/lineage unavailable until ledger status resolves. Resolve ambiguous append by querying the same idempotency reference; never blindly issue a second delete.
3. **Cleanup pending:** With the marker already authoritative, scrub the primary DB lineage, value-bearing receipts, outbox entries and derived local state in idempotent fenced transactions. Invalidate caches and withdraw/rebuild projections. If a consumer/projection cannot be atomically coordinated with the ledger, it must check the ledger deny marker before every return/serve; inability to check means unavailable, and stale projection is never served. Any DB, receipt, outbox, cache or projection failure leaves `DELETE_PENDING`, blocks the lineage (or locks the namespace if marker state cannot be checked), and allows idempotent recovery. Never roll back/remove the deny marker to regain availability.
4. **Effects verified:** Under valid ownership verify that primary storage has no live lineage/assertion/evidence, receipts expose no result content, outbox has no actionable item, and every projection/cache either confirms withdrawal or enforces the marker check. Record only content-free fixed effect codes and sequence watermarks in the protected control plane. Incomplete verification remains pending.
5. **Complete acknowledged:** Only after step 4 succeeds, append an authenticated `DELETE_COMPLETE` acknowledgement to the external ledger, tied to the pending marker and verified effect watermarks. The durable completion acknowledgement is the only authority for reporting `complete`/success. If its append fails or is ambiguous, keep deny active and report pending until an idempotent status query/retry resolves it. Never return `complete` before the acknowledgement.

The deny marker remains authoritative after completion; completion never permits a deleted lineage to be read or projected. Backup expiry, key destruction and physical cleanup are separate claims.

#### Pending/complete API, replay, and repeated delete

Delete responses and status queries are content-free fixed states such as `{status: pending}` or `{status: complete}`. They never return assertion IDs, values, evidence, revisions, or whether a supplied unrelated record exists. The initial delete call returns `pending` after durable admission even if cleanup runs immediately. Current state is obtained through a separate authorized status query using an opaque operation reference; only a durable `DELETE_COMPLETE` entry yields `complete`.

An occupied request ID is never re-executed. Replay of the original delete request returns the same content-free admission receipt (`pending`), does not change ledger/DB/projection state, and consumes no new nonce; status query reports current state separately. Reusing the request ID with another payload or command still returns the same generic receipt and performs no comparison/action. Repeating the same delete operation reference is idempotent: pending remains pending until verified effects and completion acknowledgement; complete remains complete and deny stays active. A new delete request for an already pending/completed lineage returns only its content-free pending/complete state and cannot recreate data or weaken the marker. Unknown operation references and unauthorized namespaces return the same fixed unavailable response.

#### Restore of an old backup in every delete state

Restore never trusts deletion state from the backup. Under exclusive maintenance ownership it verifies the external ledger and applies every marker before allowing reads/projections. A pre-delete backup restored while a marker is pending remains `RESTORE_PENDING`/`LOCKED` for that lineage; the workflow idempotently scrubs primary rows, receipts, outbox and projections, verifies effects, and obtains completion acknowledgement before activation. Any failure stays locked/pending. A pre-delete backup restored after completion is scrubbed again from the ledger, preserves the completed acknowledgement externally, and never exposes the lineage. Every repeated restore repeats the deny/replay process. Completion state and applied watermarks are never stored solely in replaceable data.

#### Future deletion fault-injection acceptance matrix

| Injected point/state | Required result | Restore pre-delete backup | Retry behavior |
|---|---|---|---|
| Ledger append fails before marker admission | No DB/projection mutation; no pending/complete success claim; unavailable until ledger status resolves | Locked if ledger cannot be verified; never serve from backup | Resolve same operation reference; admit once ledger is available |
| Crash after durable marker, before DB scrub | Marker immediately denies reads/projections; pending | Remains locked/pending; replay marker before activation | Resume scrub idempotently; marker is never removed |
| DB scrub fails/rolls back | Marker still denies; pending | Scrub restored copy before any activation | Retry scrub; no completion acknowledgement |
| Projection/cache/outbox withdrawal fails | Marker check blocks stale data at every consumer; pending | Replay marker; remain locked if readers cannot enforce it | Retry withdrawal/rebuild; do not acknowledge completion |
| Crash after verified effects, before completion ack | Deny remains; externally pending until ack is found | Reapply marker and verify before activation | Reverify idempotently, then append/resolve ack |
| Completion ack append fails or result is ambiguous | Never report complete without durable ack; deny remains | Locked/pending until authenticated ledger status | Query same idempotency reference; append once if absent |
| Retry after any pending failure | No content disclosure, duplicate destructive effect, or marker removal | Same anti-resurrection rules | Reuse operation reference; continue at first unverified step |
| Restore old backup in pending state | Lineage never readable/projectable | Stay pending/locked until scrub, verification and ack | Repeat restore/replay safely |
| Restore old backup in complete state, including repeated restore | Lineage never readable/projectable; completion ack preserved | Replay/scrub from ledger before activation every time | Idempotent; never resurrect |

These are future tests, not tests run or guarantees implemented. Anti-resurrection is logical visibility only, separate from backup expiry, key destruction and physical erasure.

## Human-authored input and explicit confirmation

### `direct_user_entry`

A direct assertion must originate from an authenticated, first-party user interaction with clear attribution and a bounded structured form. The server derives the identity and authority class from the authenticated session; clients cannot set `authority`, `source_class`, issuer, or confirmation status. The entry surface shows the exact closed-vocabulary assertion and its scope, expiry, and consequences before submission. Text/model extraction may populate an untrusted draft only. A draft cannot become `direct_user_entry` until the user reviews and submits the structured fields through the trusted route.

### `explicit_confirmation`

Confirmation is a distinct, recent user gesture in a trusted confirmation surface, separate from model generation and ordinary chat text. Show the full canonical assertion fields (kind/code/setting or owner, scope, validity and expiry) and identify the action as saving a durable assertion. Require a deliberate control (for example, a second-step confirm action or re-authentication based on risk); exact strength and timeout require controller approval. The broker signs the exact payload digest, target revision, lineage, evidence references, nonce, issuer, audience, database/restore/key epochs, and short validity window. Any changed field invalidates confirmation and requires a new gesture.

Messages such as “yes”, quoted text, imported transcripts, tool output, model summaries, synthetic tests, or UI text not emitted by the trusted confirmation component are not confirmation. No agent/model can call the confirmation signer, set a trusted provenance bit, or reuse an old confirmation for another payload. Confirmation should be independent from the person/service proposing an assertion where operationally possible; whether one person may author and confirm a record is a controller policy decision, not an implementation default.


### Persistent field classification and metadata leakage

The default is application-level encryption for every assertion-specific field plus an encrypted container or equivalent full-file protection for DB pages and sidecars. Exact implementation/provider is a Stage 0 decision; any plaintext exception needs explicit controller-approved threat-model rationale and Module 08 review.

| Field class | Classification | Proposed persisted representation |
|---|---|---|
| User/subject, namespace, service instance, DB identity | Encrypted where stored; opaque KMS/registry selector only if routing requires it | Authenticated namespace bound to AAD/manifest; no client-supplied subject or human-readable selector. |
| Assertion ID, lineage/predecessor/target IDs, evidence references | Encrypted | No plaintext IDs in DB indexes, filenames, exports, logs or backups. |
| `kind`, `code`, `setting`, `owner`, scope, authority, source class | Encrypted | No plaintext searchable index; search only after authorized decryption. |
| Status, revision, validity/expiry/created/confirmed/revoked times | Encrypted | No plaintext status/time index. Any external keyed bucket needs Stage 0 approval. |
| Request IDs, command type, outcomes, receipt result fields, nonce | Encrypted or omitted | Minimum encrypted content-free replay outcome only. No signature, raw command, capability or payload digest; nonce has no assertion link. |
| Evidence body/content | Omitted | No evidence body copy. Approved opaque refs are encrypted. |
| Tombstone/deletion ledger identifiers and sequence | Encrypted payload; minimal opaque keyed namespace selector/monotonic sequence may remain visible | No assertion value, human-readable ID or plaintext reason. |
| Schema/envelope/key version and cryptographic metadata | Minimal plaintext only if needed for decryption; authenticated | No personal or assertion semantics; bind all to AAD. |
| Backup manifest | Minimized plaintext transport fields plus authenticated encrypted manifest payload | External object ID, ciphertext size, opaque namespace selector, format/key slot and ciphertext digest only as needed. No subject, assertion IDs/counts/status/times or deletion content. |
| Audit | Minimal fixed action/result class and opaque non-correlating operation token; payload omitted | Privileged operator identity only in separately protected audit; no values/evidence/signatures/nonces. |

Indexes, uniqueness constraints and tombstone keys inherit their source classification: they must not leak plaintext IDs, values, status or timing. If selected storage cannot encrypt SQLite schema/index/WAL/journal content, use a reviewed encrypted DB/VFS or authenticated full-file/page container; column encryption alone is insufficient.
## Encryption and key lifecycle

Production persistence must use authenticated encryption at rest with a reviewed, maintained implementation. Prefer envelope encryption: a random per-database or per-record data-encryption key (DEK) encrypts data; a key-management service/HSM holds or wraps key-encryption keys (KEKs). Keys must not be stored beside the database, in source/config files, ordinary logs, event payloads, or user backups. Threat model must include temporary files, WAL/journal files, exports, crash dumps, process memory, swap, filesystem snapshots, and backup staging. No plaintext fallback is allowed in database, WAL, rollback journal, temp/staging files, export, backup, or recovery. If encryption is unavailable or misconfigured, fail before writing and keep the namespace locked; never switch to plaintext SQLite or unencrypted backup.

- Encrypt sensitive values and evidence references before durable write; authenticate namespace/subject binding, database identity, table/field purpose, schema version, envelope version and key version as AAD. AAD is canonical/versioned and reconstructed from authenticated external state, never caller-supplied identity.
- Registry tracks active and decrypt-only key versions, rotation epoch, status, and permitted database identities. Rotation uses a staged dual-read/single-write migration under maintenance fencing; old keys are retained only for the approved overlap/backup window, then revoked and destroyed according to provider guarantees.
- Routine key rotation must be distinguishable from compromise response. Compromise requires immediate signing-key revocation, command invalidation, write lock, new key/epoch, assessment of exposed backups, and possibly restore from a known-good encrypted backup. Re-encryption alone cannot undo prior disclosure.
- Key loss must not silently fall back to plaintext or recreate the same authority. Recovery may use separately protected escrow/recovery keys with quorum or an explicitly approved recovery ceremony. If no authorized recovery path exists, data becomes unavailable and the user is told that loss may be permanent. The controller must choose availability versus confidentiality policy.
- Signing keys and encryption keys are purpose-separated. Service credentials, admin credentials, backup keys, and audit-signing keys have separate identities and least privilege. Access, rotation, revocation, recovery, and destruction operations are auditable without logging key material or assertion values.

Algorithms, provider, hardware boundary, key sizes, rotation cadence, escrow, disaster recovery, and cryptoperiod remain for Stage 0; the controller and Module 08 must approve and freeze them before Stage 2. Implementers may not choose or change them ad hoc during repository work.

## Minimal derived-state and consumer contract

Raw `value`, free text, confirmation payload, evidence handles, signatures, nonces, issuer/key data, encryption metadata, and precise user-entered timestamps remain inside the assertion service. There is no generic “assertion event” containing values. Consumers call a narrow authenticated projection API; they never read the database, decrypt records, enumerate history, or infer authority from event/memory state.

| Consumer | Proposed allowed fields | Forbidden fields / behavior |
|---|---|---|
| Runtime | Fixed assertion ID or opaque stable handle only where needed; closed kind/code; boolean/enum value only for a specifically approved decision; effective status; bounded validity/expiry; policy version and freshness | Raw text, evidence refs, signature/capability, issuer/key, arbitrary values, hidden permissions; assertions cannot authorize tools/actions or override runtime confirmation/budget |
| Main event journal | Opaque assertion ID, fixed event type (`assertion_projection_changed`), revision, status transition code, timestamp, projection version | Raw values, text, evidence, confirmation payload, keys, signatures, nonce, DB path, or free-form exception details |
| Memory | Default: no copy. If a separately approved use requires a derived fact, only a source-linked opaque reference plus minimal fixed status; retain revocation/deletion propagation | Raw sensitive values/evidence, model paraphrase represented as fact, durable duplicate with independent authority, or resurrection after source deletion |
| Dashboard/operator surface | Aggregate counts, fixed status, expiry bucket, freshness, generic failure reason; user may inspect their own exact assertion only through an authenticated private detail route after separate approval | Cross-user listing, values in general status, logs, HTML/JS source, telemetry, URLs, notifications, analytics, error strings, or unauthenticated exports |

Projection must be explicitly allowlisted by consumer, purpose, and field. Default-deny unknown fields. Reads are subject-scoped, bounded, no-cache where feasible, and audited using opaque IDs only. Failure, stale data, or decryption/registry error produces “unavailable/unknown,” never a permissive default. User-facing display of raw values requires a separately approved private view and access-control design.

## Encrypted backup, retention, deletion, and physical cleanup

Backups must be encrypted with keys protected independently from the backup medium and primary DB; authenticate manifest, schema, DB identity, restore epoch, key versions, creation time, retention deadline, and integrity digest. Backup access is separate from application access, logged, and tested for restore. Do not claim encryption makes backups erasable if copied keys or plaintext staging exists.

Retention must be a controller-approved schedule covering primary DB, WAL/journals, encrypted backups, replicas, exports, caches, logs, crash dumps, and derived projections. Production deletion follows the frozen state machine above: external authenticated pending marker first and immediate deny authority, then idempotent DB/receipt/outbox/cache/projection cleanup and verification, then durable external completion acknowledgement. No marker admission means no deletion acknowledgement; any post-marker failure remains blocked/pending and resumable. The Phase 2B logical-delete design remains frozen and is not rewritten by this proposal.

“Logical deletion” means the live service no longer returns the data; it does not erase stale backups. “Cryptographic erasure” is supportable only if all copies of the applicable data-encryption key are known, independently controlled, and destroyed, and if no plaintext copies survive. “Physical cleanup” may require expiry/destruction of immutable backups, replicas, WAL, snapshots and media under provider-specific procedures. Report an honest state (`logical_delete_complete`, `backup_expiry_pending`, `key_destroyed_verified`, `physical_media_status_unknown`) rather than a single unsupported “erased” claim. A tombstone should carry only the minimum opaque identifier and deletion epoch needed to prevent resurrection, with separate retention approval.

The controller must select retention periods, legal-hold behavior, backup expiry windows, deletion propagation SLA, and what evidence of key/media destruction may be retained. No physical-erasure or immediate backup-erasure guarantee is proposed without provider-backed evidence and Module 08 review.

## Migration, versioning, failures, audit, and replay

Phase 2C must begin with a new production schema and service identity; do not repurpose or in-place upgrade Phase 2B schema v1. Keep the synthetic repository and production repository separate in package, configuration, DB path, credentials, and deployment. Define a new schema version (proposed `1` for a new product store) and a separately versioned encrypted envelope/ciphertext format. Migrations are explicit, offline or maintenance-fenced, backup-first, idempotent, and rollback-tested. Unknown versions, partial migrations, authentication failures, registry mismatch, or failed integrity checks lock the store; no silent repair or downgrade.

Use purpose-specific, cryptographically random request IDs and single-use nonces. A production receipt must not retain assertion values or evidence. Privacy-first replay: if a request ID is occupied, return exactly the same content-free result class stored for it, never expose result IDs/status/revision/value, never compare the new payload, and never execute a command or consume a nonce. This applies to byte-identical and changed payloads. Do not report changed-payload conflict or promise detecting it; the occupied ID is permanently non-executable. Deletion and restore preserve this generic no-reexecution behavior. Request/nonce uniqueness and mutation commit atomically with enforced storage ownership. After ambiguous commit, query only the value-free receipt. Never retry a possibly committed human confirmation with a new confirmation implicitly. This removes Phase 2C's earlier changed-payload-conflict claim and does not alter Phase 2B. Required tests cover initial execution, exact and changed-payload replay, changed command type, nonce reuse, delete/replay, backup-restore/replay and concurrent duplicates; all occupied-ID cases return the same content-free outcome, alter no row/nonce, and never reexecute.

Failure policy is fail closed: trust service unavailable, stale/invalid fence, unknown key, untrusted clock, DB/key mismatch, integrity/authentication error, restore/rotation pending, or policy version mismatch blocks reads/writes that need authority and returns fixed non-sensitive codes. Do not expose SQL, paths, values, evidence, tokens, or key status details to the client. An unavailable authoritative store must not be treated as “no assertion” when doing so would broaden behavior; return unknown/unavailable.

Audit should record operator/service identity, action class, opaque record/operation IDs, result code, policy/schema/key/restore epochs, timestamp source, and correlation to approved change/incident. It must exclude assertion values, raw user messages, evidence handles, keys, signatures, nonces, and plaintext SQL parameters. Audit retention and tamper protection require separate approval. Security monitoring should detect unusual confirmation rates, replay/conflict bursts, key use outside purpose, registry/fence failures, backup restore, mass reads/deletes, and policy drift without collecting raw values.

## Staged implementation proposal and authorization boundaries

Stage 0 is a hard prerequisite for every implementation stage. No implementation begins until the threat model and decisions are closed in writing and approved by the controller and Modules 01 and 08, and the Stage 0 review freezes trust provider/crypto boundary and field classification. Stages run in listed order by default. Parallel work requires a written controller exception naming stages, prerequisites, owners, files, interfaces and isolation controls. Every stage needs fresh controller authorization enumerating exact files, dependencies, deployment environment, data classification/test data and prohibited integrations. No “if required”, wildcard or implied file/dependency authority is valid. Table test descriptions are future acceptance requirements, not tests run now.

| Stage | Work and proposed maximum file authorization | Required review and acceptance evidence |
|---|---|---|
| 0. Threat model and policy decision (no implementation) | Exact docs: `docs/project/RELATIONSHIP_ASSERTION_PRODUCTION_PLAN.md`, `docs/handoffs/relationship-assertion-production-proposal.md`, and proposed new `docs/handoffs/relationship-assertion-production-threat-model.md`. No dependencies. Documentation only; no credentials, DB, or assertion records. Disabled: code, UI, runtime, persistence, deployment and user-data integration. | Controller chooses deployment/attacker model, strict single-user boundary, fields/classification, retention/availability, identity, author/confirm policy, assurance, legal/incident constraints, crypto provider/algorithms/key-loss and trust-root recovery. Modules 01/08 approve. Output freezes Stage 1 interfaces, guard, crypto/provider boundary and leakage. |
| 1. Trust-service contract and deterministic fakes | Exact proposed files: `autonomous_ai/relationship_assertion_trust.py`, `tests/test_relationship_assertion_trust.py`. No dependencies. Isolated test process; deterministic fake trust and synthetic non-user fixtures. Disabled: production credentials, DB, UI, runtime, network provider and real-user data. | Module 01/02/08 review envelope, protocols, linearizable write/read-delivery ownership, namespace and crypto boundary. Tests cover payload/audience/issuer/key/epoch/expiry/nonce, forged subject/namespace swap, writer commit race, paused reader vs delete admission, marker-after-reader denial, outage, crash/buffer discard, deadline and release-before-flush rejection. |
| 2. Encrypted repository in isolation | Exact proposed files: `autonomous_ai/relationship_assertion_production_store.py`, `tests/test_relationship_assertion_production_store.py`, plus only dependency/lockfile paths explicitly named by a new authorization. No dependency is authorized by this plan. Isolated test namespace, synthetic non-user records and approved test keys. Disabled: production credentials, main `store.py`, Phase 2B DB/schema, UI, runtime and real-user data. | Module 02 owns persistence; Module 08 reviews. Stage 0 crypto/provider choice is binding. Tests scan DB/WAL/journal/temp/export/backup for forbidden plaintext; test AAD/ciphertext tamper, key lifecycle, schema, crash/replay, actual-commit fencing, restore/repeated anti-resurrection via authenticated ledger, and locked ledger outage. |
| 3. Human entry and confirmation broker | Exact proposed files: `autonomous_ai/relationship_assertion_confirmation.py`, `tests/test_relationship_assertion_confirmation.py`. No dependencies. Isolated test identity and synthetic fixtures. Disabled: existing chat/model/desktop routes, production signer, real-user data, UI integration and runtime actions. | Tests prove OS-user namespace, authenticated route, no client subject authority, direct-entry attribution, spoof resistance, exact display/sign binding, fresh gesture, CSRF/replay defense, author/confirm policy, rate limits, redaction and no bypass. Modules 05/08 review. No streaming, push raw values, offline body cache, pre-authorized payload, or remote/cross-device raw consumer. |
| 4. Minimized projections | Exact proposed files: `autonomous_ai/relationship_assertion_projection.py`, `tests/test_relationship_assertion_projection.py`. No dependencies. Isolated synthetic fixtures. Disabled: generic memory ingestion, broad Dashboard value display, goal/permission/tool creation and main-store schema changes. | Modules 02/03/06/08 approve fields. Tests scan event, memory, status, dashboard, logs, exceptions, export and telemetry; stale/failure returns unknown; deletion/revocation and restored ledger invalidate projections. Each outward read reacquires delivery ownership and checks deny marker; queued notifications are fixed/no-value and delivery-gated. |
| 5. Controlled limited rollout | No file/dependency/environment/data authority is granted by this proposal. A separate release authorization must list every exact deployment, configuration, operations and rollback file, dependency/version, environment, data class and disabled integration before rollout. | Synthetic → internal canary → opt-in users only after threat review, Module 08 end-to-end acceptance, rollback, restore/key-loss/deletion-ledger drills, access review and retention notice; explicit controller release approval required. |

No stage authorizes changes to `store.py`/schema v3, `memory.py`, `goals.py`, `reflection.py`, `runtime.py`, dashboard, desktop, or production packaging unless that exact file and behavior appears in the approved stage authorization. This plan itself adds no interface or grants implementation permission.

## Decisions reserved for the project controller

Before Stage 0 can close, the controller must decide or assign an owner for:

1. Target deployment and attacker model: local account, malware/admin compromise, backup theft, cloud sync, and provider/operator access. **Default: strict single user**, one isolated service/database/key namespace per OS user and project instance, with no cross-user API. Rejecting this default is a blocking controller decision requiring a separately reviewed multi-user architecture before Stage 1; do not assume multi-tenancy.
2. Whether assertions persist on one device or sync within the single-user namespace; data residency and identity/session authority.
3. What exact closed assertion fields may be persisted and which runtime decisions, if any, may consume each field.
4. Whether author and confirmer must be different; confirmation strength, recency, accessibility, revocation, and dispute process.
5. Key provider/HSM, algorithms, rotation/cryptoperiod, escrow/quorum, compromise response, and acceptable permanent data loss on key loss.
6. Retention periods for primary data, backups, tombstones, audit, and projections; legal holds and deletion SLA; what “verified erasure” may claim.
7. External registry/coordinator hosting, independent trust root, rollback resistance, availability objective, recovery authority, and break-glass process.
8. Whether to retain a separate database or propose a new main-store integration. Any Phase 2B contract change requires a numbered CR; do not silently merge schemas.
9. User inspection/export/correction/deletion UI, notification, support, and incident response ownership.
10. Rollout population, opt-in/consent, monitoring, kill switch, rollback threshold, and release acceptance criteria.

## Required Module 08 review questions

Module 08 must independently evaluate: cryptographic design and nonce/replay semantics; key/registry compromise and recovery; linearizable fencing across DB and external state; model/input spoofing and confirmation UX; cross-user authorization/IDOR; plaintext leakage through WAL, backups, logs, crash dumps, dashboard, telemetry and errors; migration/restore downgrade; deletion/tombstone resurrection; side-channel and rate-limit risks; dependency/provider lifecycle; failure-mode behavior; end-to-end tests using production-like but non-real identities; and whether acceptance claims match measured evidence. Acceptance must name the exact files, environment, test set, and excluded guarantees.

## Change request record

No Phase 2B contract change is included or implied. If production requirements cannot be satisfied without changing the frozen v1 schema/capability/receipt/restore/deletion contract, first submit a numbered CR describing the exact delta, compatibility and migration effects, security rationale, alternatives, tests, affected modules, and rollback. Obtain Module 01, Module 02 and Module 08 review plus controller approval before editing either the Phase 2B implementation or its frozen contract documents.
