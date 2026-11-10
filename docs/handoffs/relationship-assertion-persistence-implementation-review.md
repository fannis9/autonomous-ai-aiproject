# Phase 2B synthetic persistence implementation review

- Date: 2026-10-30 (Asia/Shanghai)
- Reviewer: Module 08 — independent safety and integration review
- Initial review verdict (2026-10-30): **REJECT**. Final re-review decision is recorded below.
- Reviewed files: `autonomous_ai/relationship_assertion_store.py`, `tests/test_relationship_assertion_store.py`.
- Design references: Phase 2B plan/proposal, architecture review, Phase 2B security review and Phase 2A accepted contract/review trail.

## Decision

The implementation has useful isolation, schema validation, parameterized SQL, guarded writes, value-free receipts and transactional deletion. Static review nevertheless found security and contract defects that the reported 22 passing focused tests do not cover. In particular, the signed capability is shallow-copied and remains mutable across verification and persistence; conflict rules are not enforced at activation; time validity is ignored on reads and for `valid_until`; and restore reconciliation permits the same epoch and instance, leaving old capabilities valid. These are implementation defects, not merely missing local test execution.

## Blocking findings

### 1. Signed capability can change after verification

`_safe_mapping()` returns `dict(value)`, a shallow copy. Nested `value` dictionaries and `evidence_refs` lists remain shared with the caller. `execute()` canonicalizes and validates the copy, then passes it to the verifier inside the guard, and later reads those same nested mutable objects in `_apply()` (e.g. lines 73–76, 162–180, 208–235). A caller holding the original mapping can mutate a nested value or evidence list after signature verification but before `_apply()` inserts it. The DB can then persist data different from the signed capability while the request still succeeds. This defeats the exact capability binding and is a direct authority-integrity blocker.

Freeze a deep, schema-validated immutable capability snapshot before verification and use that exact snapshot for canonicalization, verifier input, row comparisons and writes. Add a concurrent mutation probe that signs value A, mutates the caller-owned nested value/list while execution is in flight, and proves only A is ever committed or the command fails closed.

### 2. Conflict matrix is absent from activation paths

The Phase 2A contract requires a conflict check against same-family/same-code assertions with overlapping validity intervals: identical values are duplicates and opposing settings/owners conflict. The persistent repository instead checks exact `setting IS ? AND owner IS ?` only on create (`_apply()`, around line 245). That allows the opposite value for the same kind/code. More seriously, `confirm()` activates a pending row without any conflict check, and `correct()`/`supersede()` replace the predecessor and insert an active successor without checking other active lineages (around lines 250–270). The partial unique index only limits active rows within one lineage, so contradictory assertions across lineages can coexist.

Implement the frozen conflict matrix transactionally for direct create, confirmation and successor replacement, including interval overlap/future intervals, and test duplicate, opposing value, non-overlap and cross-lineage cases. On conflict neither predecessor nor successor may change.

### 3. Validity bounds are not honored by reads or all mutations

`_apply()` checks only `expires_at` (around lines 237–239); it does not treat `valid_until` as the exclusive lifecycle upper bound. `get_current()` selects any `status='active'` row and `read_assertion()` returns active/pending rows without checking `valid_from`, `valid_until` or `expires_at` (around lines 298–327). This can expose an assertion before its `valid_from`, and continues returning it after its exclusive upper bound. Confirmation/revoke/correct/supersede can also proceed against an already-due row because there is no common expiry observation before transition.

Apply the accepted effective-active rule to read and mutation paths, materialize or reject expiry consistently for both `valid_until` and `expires_at`, and preserve future `valid_from` as not effective. Add exact-boundary and past-boundary tests for create, confirm, replacement, `get_current()` and `read_assertion()`.

### 4. Restore can resume without invalidating old capabilities

`reconcile_restore()` only rejects `new_epoch < guard.snapshot['restore_epoch']`; it accepts the same epoch and same DB instance ID (around lines 329–345). The synthetic coordinator enters RESTORE_PENDING and increments a fence token but does not advance the restore epoch at that point (test fixture lines 55–72). Therefore a restore can replace/rebind the DB and return ACTIVE with the prior instance/epoch, leaving a previously valid signed capability usable. Require a strictly advanced epoch and a fresh instance identity, and ensure the coordinator advances/invalidates the epoch before any replacement. Add same-instance/same-epoch rejection and stale capability tests for each restore crash/reconciliation point.

In addition, `restore(timeout=None)` allows an unbounded wait by default (around line 329), despite the frozen restore protocol requiring an explicit bounded timeout. Require a finite timeout or a documented safe default and test that timeout leaves the database untouched and the coordinator fail-closed/recoverable.

### 5. Read-side SQLite failures are not consistently sanitized

`execute()` converts unexpected exceptions to a fixed `operation_failed`, but `get_current()` and `read_assertion()` have no equivalent catch around connection/query failures (around lines 298–327). SQLite errors can escape with paths or SQL details. Normalize read failures to fixed content-free errors while preserving `ContractError` outcomes. Add read-only failure probes for open, schema validation, and query errors.

## Boundary and design compliance

- The implementation module imports only standard-library modules. Static search found no imports/calls of the main `store.py`, Phase 2A processor, MemoryStore, GoalManager, timeline, runtime, Dashboard, model/reflection, desktop/chat, network or logging. SQL values are parameterized; DDL is static.
- Constructor requires `synthetic_only is True` plus injected verifier and coordinator; there is no default provider. This is a caller-supplied gate, not a production security boundary. The module has no real issuer/key service or production registry, and must remain unreachable from real-user entry points.
- The separate database, FK-on connection, exact schema-object checks, user_version gate, `BEGIN IMMEDIATE`, request replay, nonce tombstone, receipt matrix, savepoint rollback structure, and scrub-before-delete FK ordering are directionally consistent with the proposal. No direct SQL injection path was found.
- `uuid.uuid4()` collision does not appear to overwrite records: unique constraints cause the transaction to fail and outer handling returns a generic error. Retry/recovery is an availability improvement, not an integrity bypass.
- Delete removes evidence/revisions/lineage and scrubs receipts before revision deletion; nonce rows are unlinked and retained; tombstone blocks generated lineage ID reuse. Physical erasure, encryption, encrypted backup, production restore and real-user persistence remain explicitly unclaimed and unapproved.
- The code’s `read_assertion()` intentionally bypasses the signed command verifier but does use the coordinator read guard and DB instance/epoch comparison. That matches the proposal’s separate repository-read path only for a synthetic isolated prototype; no application/user authorization layer exists, so it must not be wired into a product entry point.
- No MaiBot/GPL reference or copied implementation was found in the reviewed module or test file.

## Focused test evidence and gaps

The test source contains 22 test methods. The controlling thread reports `python -m unittest tests.test_relationship_assertion_store -v` passed 22/22 under Python 3.15.0. This review environment has no `python` command, so I could not reproduce the run or execute temporary probes. No tests or probes were added or run here.

Coverage present includes exact schema/object checks, basic constraints, canonical key set, create/replay, confirmation binding, correction/supersession/revoke, capability/expiry/fence failure, pending/restore guards, restore reconciliation, duplicate nonce race, `nonce_used` create receipts, delete scrub and unlinked nonce, hostile outer mapping, constructor gate and forbidden-import substring checks.

Material gaps in the 22 tests:

- No caller-owned nested mapping/list mutation race between verification and `_apply()`.
- No Phase 2A conflict matrix tests; no activation/correction conflict check exists in implementation.
- No `valid_until` expiration tests and no future/expired-effective read tests.
- Restore success tests use a changed instance and epoch; no same-epoch/same-instance rollback probe, restore crash-point matrix, or default-timeout behavior.
- The duplicate nonce concurrency test normally detects the committed nonce on the second `BEGIN IMMEDIATE`; it does not force the `INSERT nonce` integrity-error/savepoint rollback branch.
- Delete test covers create/correct receipts but not every receipt-producing command and does not prove no concurrent read can return a body after delete commit.
- The corrupt DB tests primarily exercise missing/unknown schema objects; they do not demonstrate every low-level corruption/read-query exception path.
- No deterministic UUID collision test, malformed nested value/repr/equality probe, or read-side SQLite exception sanitization test.

## Worktree and change record

The workspace contains many unrelated modified and untracked files. The two implementation/test paths are untracked, and global Git status cannot establish their attribution or prove the full worktree contains only the two authorized implementation additions. No unrelated file was changed in this review; only this review handoff is added. The production/test files were not modified.

`git diff --check` was run; it reported no whitespace errors (Git emitted line-ending normalization notices for unrelated dirty files). A separate trailing-whitespace scan passed for the two reviewed untracked files and this handoff.

## Required next steps

1. Deep-freeze the verified capability data and use the frozen snapshot for all subsequent checks and writes.
2. Enforce the Phase 2A conflict matrix for create, confirmation and correction/supersession, with interval-aware atomic tests.
3. Apply valid-time semantics consistently to reads and all transitions.
4. Require restore epoch advancement and a fresh DB instance; bound restore waits by default.
5. Sanitize read-side SQLite failures and add targeted adversarial tests for the gaps above.
6. Request a fresh independent review after fixes. Do not integrate, add production providers, or expose real-user entry points under this synthetic prototype authorization.

**Initial verdict: REJECT.** The original defects could bypass signed authority, expose invalid assertions, or preserve stale capabilities after restore. No implementation fixes were made in that review.

## Final re-review after Phase 2B fixes

- Re-review scope: the current `autonomous_ai/relationship_assertion_store.py` and `tests/test_relationship_assertion_store.py`; no implementation or test edits made by this reviewer.
- The 36 focused test methods are present in the test source. The controlling thread reports `python -m unittest tests.test_relationship_assertion_store -v` passed 36/36 with Python 3.15.0. This review environment has only the Windows `py` launcher and no installed Python runtimes, so that result could not be reproduced locally. Static review covered each production path below; the test count is 36 (not the prior 22).

### Previously blocking findings: closed in the current code

1. **Capability immutability and signature binding:** `_freeze_capability()` strictly copies the external built-in dict, its nested value dict, and evidence list into mapping proxies/tuples before canonicalization. The same frozen object is validated, passed to the verifier and read by `_apply()`. Unsupported nested shapes are rejected with fixed `ContractError`s. The blocking-verifier test mutates the caller's nested fields while verification is paused and asserts the original signed values are what reach SQLite; malformed custom nested objects are also tested for content-free failure. No post-verification mutable reference to caller data was found.
2. **Interval conflict enforcement:** `_has_interval_conflict()` compares same-kind/same-code active rows using half-open validity intervals, taking the earlier of `valid_until` and `expires_at` as the upper bound. It is called under the write transaction for direct create, pending confirmation, correction and supersession, before successor/predecessor mutation. Tests cover duplicate and opposing settings, future overlap, adjacent non-overlap, a different code, cross-lineage confirmation and replacement conflicts, and verify rejected transitions leave rows unchanged.
3. **Validity windows and lifecycle:** `_is_due()` treats both `valid_until` and `expires_at` as exclusive upper bounds; create and replacement reject already-due windows. Confirmation/revoke/correct/supersede materialize an expired target before transition, while an expired replacement is rejected before predecessor terminalization. Both reads hide rows before `valid_from` and at/after either upper bound. The added tests cover exact and past boundaries, future reads, due transitions, and delete after expiry.
4. **Restore fencing:** `restore()` uses a finite bounded default and rejects absent, negative, non-finite and otherwise invalid bounds. The coordinator's restore guard enters `RESTORE_PENDING` and advances epoch and fence before yielding; timeout restores prior in-memory state without changing the DB, while interruption leaves the coordinator pending. Reconciliation requires an epoch strictly above the saved prior epoch, exactly equal to the pending epoch, and a fresh DB instance; metadata commit precedes coordinator activation. Tests cover stale capability invalidation, timeout rollback, same-epoch/same-instance rejection, crash-pending recovery and fail-closed behavior.
5. **Read-side errors:** `_read_guard()` normalizes unexpected exceptions raised through guarded reads to fixed `operation_failed`, preserving explicit `ContractError`. Tests inject secret-bearing SQLite open failures into both read APIs and check that content does not escape; restore/reconcile injected errors are similarly checked.

### Additional requested path checks

- The nonce `IntegrityError` test injects failure specifically at `INSERT INTO nonce_consumptions` through a connection proxy while `_apply()` has already staged a revision. It asserts the savepoint rollback removes that revision and that the outer transaction can commit a `nonce_used` receipt with null result fields and no nonce row.
- Delete coverage spans direct create, draft, confirm, correct, supersede, revoke and delete receipts across the two deletion tests. Receipt bodies are scrubbed, nonces remain unlinked, and a read after delete commit returns only `{"outcome":"deleted"}` or no assertion body.
- Deterministic lineage and assertion UUID collision tests verify fixed conflict responses and that existing rows are not overwritten and the attempted lineage is rolled back.
- Tests use the real `RelationshipAssertionStore` and temporary SQLite databases for the command/read paths. `SyntheticVerifier`, `SyntheticCoordinator`, a blocking verifier, a connection proxy and patched clock/UUID values are deliberately test-only controlled dependencies; they do not replace or bypass the repository transaction logic. Their limits are that they do not prove a production verifier, persistent coordinator, OS crash durability, or an external concurrent backup/restore implementation.
- The implementation still imports only standard-library modules and remains a separate SQLite file. No application entry point or production provider was added in the reviewed implementation file. The `synthetic_only=True` constructor flag is still only a caller-supplied gate; approval is strictly for this isolated synthetic prototype and does not establish production authorization, encryption, physical erasure, backup safety, or real-user readiness.

### Final decision

**ACCEPT — limited to the isolated synthetic Phase 2B repository prototype and the reviewed implementation/test pair.** The prior blocking implementation defects are corrected in the inspected paths, and the requested adversarial cases now have repository-path test coverage. The reported focused run is 36/36 passing; local execution was unavailable because no Python runtime is installed in this review environment. This acceptance does not approve integration into production entry points, real-user data, or a production persistence authority.

The previous “Required next steps” list records the original REJECT decision and is superseded for this review by the closure findings and scoped final decision above. No implementation or test files were changed by this reviewer.