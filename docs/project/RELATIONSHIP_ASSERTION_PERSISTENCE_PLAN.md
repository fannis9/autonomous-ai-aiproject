# Module 10 Phase 2B — Relationship Assertion Persistence and Deletion Governance

**Status: Phase 2B contract approved; isolated synthetic-only plaintext separate-DB repository prototype implemented and accepted by Module 08 within its frozen scope.** The controller reports 36/36 synthetic focused tests; this is not production or real-user verification. Production persistence and all runtime/user-path integration remain **Not approved**. Phase 2A remains volatile and unchanged.

## Module 01 fourth-review revision — final frozen proposal

**Status: Frozen contract and accepted synthetic prototype boundary.** Module 01 fourth-review architecture: ACCEPT for security review; Module 08 security and implementation re-reviews: ACCEPT within the synthetic-only repository scope. This section supersedes conflicting historical status text elsewhere. Production persistence and integration remain unapproved.

### Exact separate database schema v1

Separate DB only; no main-store schema/API/event/backup use. Exactly these tables and indexes are proposed; no event table or confirmation-tuple table. New file creation is one DDL transaction: create every table/index, set PRAGMA user_version=1 last, commit. Open accepts only user_version=1 and exact expected objects. Version 0 with partial objects, missing/extra objects, unknown higher version, corruption, or registry mismatch fails closed without auto-repair. App strictly validates bounded opaque ASCII IDs and canonical UTC RFC3339 Z text; SQLite stores timestamps as TEXT.

    CREATE TABLE meta (
      singleton INTEGER PRIMARY KEY CHECK(singleton=1),
      schema_version INTEGER NOT NULL CHECK(schema_version=1),
      db_instance_id TEXT NOT NULL UNIQUE,
      restore_epoch INTEGER NOT NULL CHECK(restore_epoch>=0)
    );
    CREATE TABLE lineages (
      lineage_id TEXT PRIMARY KEY NOT NULL,
      created_at TEXT NOT NULL,
      CHECK(length(lineage_id) BETWEEN 1 AND 128)
    );
    CREATE TABLE assertion_revisions (
      assertion_id TEXT PRIMARY KEY NOT NULL,
      lineage_id TEXT NOT NULL REFERENCES lineages(lineage_id) ON DELETE CASCADE,
      revision INTEGER NOT NULL CHECK(revision>0),
      predecessor_assertion_id TEXT,
      scope TEXT NOT NULL CHECK(scope='user_agent_pair'),
      kind TEXT NOT NULL CHECK(kind IN ('interaction_boundary','communication_preference','user_agent_commitment')),
      code TEXT NOT NULL,
      setting TEXT,
      owner TEXT,
      authority TEXT NOT NULL CHECK(authority IN ('user_authored','user_confirmed')),
      source_class TEXT NOT NULL CHECK(source_class IN ('direct_user_entry','explicit_confirmation')),
      status TEXT NOT NULL CHECK(status IN ('candidate','pending_confirmation','active','corrected','superseded','revoked','expired','rejected','abandoned')),
      created_at TEXT NOT NULL,
      confirmed_at TEXT,
      valid_from TEXT,
      valid_until TEXT,
      expires_at TEXT,
      revoked_at TEXT,
      privacy_class TEXT NOT NULL CHECK(privacy_class='sensitive_user_assertion'),
      retention_class TEXT NOT NULL CHECK(retention_class='synthetic_prototype_only'),
      UNIQUE(lineage_id,revision),
      UNIQUE(lineage_id,assertion_id),
      FOREIGN KEY(lineage_id,predecessor_assertion_id) REFERENCES assertion_revisions(lineage_id,assertion_id),
      CHECK(valid_from IS NULL OR valid_until IS NULL OR valid_until>valid_from),
      CHECK((authority='user_authored' AND source_class='direct_user_entry') OR (authority='user_confirmed' AND source_class='explicit_confirmation')),
      CHECK((status='active' AND confirmed_at IS NOT NULL) OR (status IN ('candidate','pending_confirmation') AND confirmed_at IS NULL) OR status IN ('corrected','superseded','revoked','expired','rejected','abandoned')),
      CHECK(status!='revoked' OR revoked_at IS NOT NULL),
      CHECK(predecessor_assertion_id IS NULL OR predecessor_assertion_id!=assertion_id),
      CHECK(
       (kind='interaction_boundary' AND code IN ('no_unsolicited_desktop_action','ask_before_external_side_effect','no_sensitive_detail_recall') AND setting IN ('enabled','disabled') AND owner IS NULL)
       OR (kind='communication_preference' AND code IN ('concise_responses','ask_one_question_at_a_time','avoid_unsolicited_follow_up') AND setting IN ('enabled','disabled') AND owner IS NULL)
       OR (kind='user_agent_commitment' AND code IN ('provide_status_update','review_user_supplied_material','complete_user_defined_checklist') AND setting IS NULL AND owner IN ('user','agent','both'))
      )
    );
    CREATE TABLE assertion_evidence (
      assertion_id TEXT NOT NULL REFERENCES assertion_revisions(assertion_id) ON DELETE CASCADE,
      evidence_ref TEXT NOT NULL,
      PRIMARY KEY(assertion_id,evidence_ref)
    );
    CREATE TABLE request_receipts (
      request_id TEXT PRIMARY KEY NOT NULL,
      command_type TEXT NOT NULL CHECK(command_type IN ('create_direct','create_draft','confirm','correct','supersede','revoke','delete_lineage')),
      outcome TEXT NOT NULL CHECK(outcome IN ('accepted','pending_confirmation','confirmed','corrected','superseded','revoked','deleted','expired','stale_revision','assertion_conflict','invalid_transition','assertion_not_found','nonce_used','limit_exceeded')),
      result_id TEXT REFERENCES assertion_revisions(assertion_id) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED,
      result_status TEXT CHECK(result_status IS NULL OR result_status IN ('active','pending_confirmation','revoked')),
      result_revision INTEGER CHECK(result_revision IS NULL OR result_revision>=1),
      processed_at TEXT NOT NULL,
      sentinel TEXT NOT NULL CHECK(sentinel IN ('processed','deleted')),
      CHECK(
       (sentinel='deleted' AND outcome='deleted' AND result_id IS NULL AND result_status IS NULL AND result_revision IS NULL)
       OR (sentinel='processed' AND (
        (command_type='create_direct' AND outcome IN ('accepted','expired','assertion_conflict','limit_exceeded','nonce_used'))
        OR (command_type='create_draft' AND outcome IN ('pending_confirmation','expired','limit_exceeded','nonce_used'))
        OR (command_type='confirm' AND outcome IN ('confirmed','expired','stale_revision','assertion_conflict','invalid_transition','assertion_not_found','nonce_used'))
        OR (command_type='correct' AND outcome IN ('corrected','expired','stale_revision','assertion_conflict','invalid_transition','assertion_not_found','nonce_used','limit_exceeded'))
        OR (command_type='supersede' AND outcome IN ('superseded','expired','stale_revision','assertion_conflict','invalid_transition','assertion_not_found','nonce_used','limit_exceeded'))
        OR (command_type='revoke' AND outcome IN ('revoked','expired','stale_revision','invalid_transition','assertion_not_found','nonce_used'))
        OR (command_type='delete_lineage' AND outcome IN ('deleted','stale_revision','invalid_transition','assertion_not_found','nonce_used'))
       ) AND (
        (outcome IN ('accepted','pending_confirmation','confirmed','corrected','superseded','revoked') AND result_id IS NOT NULL AND result_status IS NOT NULL AND result_revision IS NOT NULL AND result_status=CASE outcome WHEN 'accepted' THEN 'active' WHEN 'pending_confirmation' THEN 'pending_confirmation' WHEN 'confirmed' THEN 'active' WHEN 'corrected' THEN 'active' WHEN 'superseded' THEN 'active' WHEN 'revoked' THEN 'revoked' END)
        OR (outcome IN ('expired','stale_revision','assertion_conflict','invalid_transition','assertion_not_found','nonce_used','limit_exceeded') AND result_id IS NULL AND result_status IS NULL AND result_revision IS NULL)
       )))
    );
    CREATE TABLE nonce_consumptions (
      nonce TEXT PRIMARY KEY NOT NULL,
      issuer_id TEXT NOT NULL CHECK(issuer_id IN ('synthetic_test_issuer')),
      key_version TEXT NOT NULL CHECK(key_version IN ('synthetic_v1')),
      restore_epoch INTEGER NOT NULL CHECK(restore_epoch>=0),
      consumed_at TEXT NOT NULL
    );
    CREATE TABLE lineage_tombstones (
      lineage_id TEXT PRIMARY KEY NOT NULL,
      terminal_revision INTEGER NOT NULL CHECK(terminal_revision>0),
      deleted_at TEXT NOT NULL,
      status TEXT NOT NULL CHECK(status='deleted'),
      restore_epoch INTEGER NOT NULL CHECK(restore_epoch>=0)
    );
    CREATE UNIQUE INDEX one_active_assertion_per_lineage ON assertion_revisions(lineage_id) WHERE status='active';
    CREATE INDEX assertion_revisions_lineage_revision ON assertion_revisions(lineage_id,revision);
    CREATE INDEX assertion_revisions_predecessor ON assertion_revisions(lineage_id,predecessor_assertion_id);
    CREATE INDEX assertion_revisions_status_expiry ON assertion_revisions(status,valid_until,expires_at);
    CREATE INDEX assertion_evidence_ref_lookup ON assertion_evidence(evidence_ref);
    CREATE INDEX request_receipts_processed ON request_receipts(processed_at);

SQLite TEXT PRIMARY KEY columns are explicitly NOT NULL above, including identity and tombstone keys; do not rely on SQLite's historical nullable TEXT primary-key behavior. Add a trigger or repository invariant preventing insertion of a live lineage whose ID exists in lineage_tombstones. Predecessor writes must be non-self, same-lineage, exactly revision-1, acyclic, and point to an allowed predecessor status; enforce what is expressible in DDL and recheck all of it in the repository transaction. Every identity and unique key must reject NULL and duplicates. Timestamps are normalized before writes to fixed-width UTC `YYYY-MM-DDTHH:MM:SS.ffffffZ`; the application validates this exact form and SQLite lexical comparisons are used only after that validation.

Authority is the exact pair user_authored/direct_user_entry or user_confirmed/explicit_confirmation. Lifecycle checks require active rows to have confirmed_at, candidate and pending_confirmation rows to have no confirmed_at, revoked rows to have revoked_at, and deleted rows to exist only as tombstones. Validity intervals must be ordered. Schema tests cover NULL identity keys, duplicates, invalid authority/source pairs, every invalid lifecycle pairing, self/cross-lineage/non-adjacent/cyclic predecessor chains, tombstone ID reuse, and noncanonical timestamps.

Capability v1 is canonical JSON encoded UTF-8 with sorted keys, compact separators, exact required keys, and rejection of unknown keys; null and empty are distinct and fields are never silently omitted. Keys are capability_version=1, command_type, request_id, scope, kind, value, evidence_refs (sorted unique opaque handles), valid_from, valid_until, expires_at (assertion lifecycle expiry), target_assertion_id, expected_revision, lineage_id, predecessor_assertion_id, expected_predecessor_revision, nonce, issuer_id, key_version, restore_epoch, db_instance_id, issued_at, and capability_expires_at. Timestamps use fixed-width UTC `YYYY-MM-DDTHH:MM:SS.ffffffZ`. The value is either null or the exact closed frozen value object; no extra properties.

Command binding matrix: create_direct/create_draft require null target, revision, lineage and predecessor fields, with kind/value set. confirm requires kind, value, evidence_refs, valid_from, valid_until, expires_at, target_assertion_id, expected_revision and lineage_id all present and non-null; scope is user_agent_pair. Those fields must equal the authoritative pending row field-by-field, including evidence_refs after canonical sorting, and validity/expiry either exact canonical Z timestamps or null as stored. predecessor_assertion_id and expected_predecessor_revision must be null. Confirmation cannot change any bound field. correct/supersede require target=current predecessor, expected revision and lineage; predecessor_assertion_id equals target and expected_predecessor_revision equals expected_revision; the new kind/value/validity/evidence are bound. revoke requires target/revision/lineage and binds kind/value/validity/evidence to the current row; predecessor fields are null. delete_lineage requires target=current assertion, revision and lineage; kind/value/evidence/validity fields are all null, predecessor fields null, and the signed capability explicitly authorizes whole-lineage deletion. The stateless verifier authenticates issuer/key/signature, canonical schema, issued/expiry window, epoch and DB instance and does not consume nonce. Under the repository transaction, authoritative rows are reread and all command-specific fields compared. Caller or database-supplied fields cannot create authority. Synthetic capabilities only in tests.

The operation sequence is frozen: first acquire operation_guard and immutable coordinator snapshot (ACTIVE, db_instance_id, restore_epoch, issuer/key state and fence token). Each ordinary operation and read uses a fixed 0.2-second bounded operation_guard timeout; RESTORE_PENDING or an unavailable guard returns a content-free fail-closed error without waiting indefinitely, opening/reading authoritative DB state, or occupying a request ID. While holding the guard, invoke verifier; signature/key validation uses that snapshot and capability db_instance_id, restore_epoch, issuer_id and key_version must exactly match. Pre-guard authenticity/epoch/instance/key verification cannot authorize; format parsing may precede guard, but verification must be performed inside it. Still under guard, open/compare DB meta to the same snapshot, BEGIN IMMEDIATE, reread and compare authoritative row fields, mutate/consume nonce/write receipt, call guard.assert_valid(fence token), then COMMIT or ROLLBACK and release guard last. Snapshot mismatch, invalid guard, RESTORE_PENDING or key change fails closed. Before-BEGIN failures do not occupy request ID; after-BEGIN outcomes follow the fixed receipt/nonce matrix. The verifier and registry are required constructor-injected dependencies; absent verifier or registry causes construction/open to fail closed. There is no production default or default in-memory registry. Restore's exclusive restore_guard waits for active operations using a caller-supplied explicit bounded timeout; timeout restores ACTIVE and leaves DB files untouched. Under the guard it sets RESTORE_PENDING and blocks entrants before replacing/validating/reconciling DB, updating epoch/instance, and returning to ACTIVE. Process crash releases OS/provider locks; committed DB state resolves through receipt, uncommitted work rolls back. Restore crash leaves RESTORE_PENDING; ordinary work fails closed and dedicated restore can idempotently continue or roll back. Tests use a synthetic lock/condition/fence registry in the same test file. Production coordinator is out of scope and requires separate review.

### Exact value-free receipt and request-ID matrix

Receipt columns are exactly: repository-local request_id (receipt key), command_type fixed enum, fixed outcome, opaque result_id or NULL, result_status/revision or NULL, processed_at, processed/deleted sentinel. No event IDs/events, value, evidence ref, tuple, token, nonce, signature, hash/digest, free text or error detail.

Before BEGIN and before authoritative reads, failures do not occupy the request ID: malformed/non-UTC/out-of-range fields, unknown command/schema, DB open failure, synthetic verifier/auth/signature/epoch/key failure, external registry mismatch, and operation-guard timeout. After prevalidation enters BEGIN IMMEDIATE, every fixed outcome occupies the ID with a value-free receipt in the same transaction. `nonce_used` is a generic processed outcome (NULL result_id/status/revision) for every command that enters a transaction with an already-consumed nonce, including create_direct and create_draft. A valid presented nonce is atomically tombstoned for transactional outcomes except nonce_used, whose nonce is already consumed. This is transaction-level co-commit only: request_id exists in request_receipts and never appears in, or links to, nonce_consumptions. Transaction rollback/commit failure commits neither nonce nor receipt nor mutation; caller may retry. After commit, response-loss retry returns generic receipt, never reexecutes. Any payload under an occupied ID returns that stored generic result. Cross-restart changed-payload conflict detection is deliberately abandoned; Phase 2A process-local exact comparison stays unchanged. Live current state requires separate authorized read; delete replay never returns a body.

### External restore registry and controlled restore

DB meta is exactly schema_version=1, db_instance_id, restore_epoch (plus singleton key). External trusted registry stores exactly expected_db_instance_id, current_restore_epoch, current issuer/key state, mode ACTIVE or RESTORE_PENDING. Missing/unavailable registry/key, non-ACTIVE mode, or DB instance/epoch/key mismatch blocks all reads, writes, backups and ordinary restore operations.

Controlled restore: atomically advance external epoch and set RESTORE_PENDING before DB replacement; replace/quarantine backup; validate backup while access remains blocked; in dedicated reconciliation transaction write new epoch and fresh db_instance_id to meta; atomically update external expected instance and set ACTIVE; only then resume normal operations. Old capabilities bind old epoch and fail verification; fresh confirmation is required. A crash at any stage leaves RESTORE_PENDING, so ordinary operations fail closed and a controlled recovery can idempotently continue or roll back. Out-of-band replacement is detected while registry remains intact. Rollback/tampering/loss of registry itself cannot be guaranteed detectable; missing/mismatched external state means inaccessible/fail closed. Tests use only injected synthetic registry; production anti-rollback is a release gate.

### Whole-lineage delete

Receipt result_id, when non-null, may contain only an assertion_revisions.assertion_id (never a lineage ID or other identifier). In delete_lineage transaction first scrub every receipt for the lineage: sentinel=deleted, generic deleted outcome, and result_id/status/revision=NULL; then delete evidence, revisions and lineage, and insert tombstone. The delete command's own receipt is likewise deleted with null result fields. Use deferred constraints only if required by this scrub-before-delete order. Replay returns only the generic receipt; a separate current read of a tombstoned lineage returns fixed DELETED. Receipt tests cover create, confirm, correct, supersede, revoke and delete, response loss for each, and deletion replay after scrubbing.

Delete means entire lineage. Tombstone stores no assertion IDs, links, values, evidence or tuple. Nonce tombstones remain global and content-free; deleting a lineage never deletes or updates them, and no nonce lookup can identify a lineage. Reads/history/traversal return no body, at most fixed DELETED. This is logical deletion; stale backups can contain old data and go through restore epoch gate. secure_delete/checkpoint/VACUUM are best effort, never proof.

### Crash/test freeze and scope

Before-BEGIN verifier success crash: no DB writes/ID occupation; retry re-verifies. Nonce staged, mutation staged or pre-commit crash: all changes roll back. Commit before response loss: mutation, independent nonce tombstone and value-free receipt survive atomically as members of the same transaction, with no cross-table link; retry returns generic result. Ambiguous commit resolves by request ID; unavailable repo/registry fails closed.

Historical implementation test erratum (2026-10-30): an earlier focused synthetic run exposed an omission in the frozen receipt matrix; both create_direct and create_draft were updated to permit `nonce_used` with NULL result fields. That earlier controller run was 22/22 and was not implementation acceptance. The final controller-reported run is 36/36; Module 08's final implementation review accepts the current two-file prototype only within the frozen synthetic scope. Neither run is production or real-user verification.

Module 01 fourth-review architecture ACCEPT and Module 08 security/implementation final ACCEPT are each limited to this synthetic-only prototype. Preserve all earlier Module 01/08 REJECT decisions as audit evidence, along with the Phase 2A audit and closed security findings. MaiBot remains reference-only; no GPL material is copied. Implemented files are exactly `autonomous_ai/relationship_assertion_store.py` and `tests/test_relationship_assertion_store.py`; verifier/coordinator are injected protocols and synthetic implementations are test-only. No production external registry/key/broker, real confirmation, user/chat/desktop/runtime path, at-rest encryption, encrypted backups, retention operations or physical erasure is included. Plaintext real-user persistence remains release-blocked, and the main project runtime is not connected.
## Decision requested

The synthetic prototype is implemented in the two approved source/test files and accepted by Module 08 within the frozen scope. It uses a separate, versioned relationship-assertion SQLite database and does not use, mutate, or migrate autonomous_ai/store.py (currently schema v3). No merge into the main database is implied. No production entry point, real-user data, encryption, or physical-erasure claim is approved.
