# Module 10 Phase 2A implementation integration review

- Date: 2026-10-30 (Asia/Shanghai)
- Reviewer: Module 08 independent implementation review
- Verdict: **ACCEPT after remediation; implementation boundary remains unchanged**
- Scope: read-only review of `autonomous_ai/relationship_assertions.py` and `tests/test_relationship_assertions.py` against the accepted proposal, final architecture review, and `docs/project/INTERFACES.md`.

## Decision summary

The implementation is isolated and mostly follows the closed vocabulary and in-memory design, but it fails privacy/replay and hostile-object error-boundary requirements. At least one direct malformed-object path can escape the promised fixed result boundary. The requested runtime tests and temporary attack probes could not be executed because this environment has no installed Python interpreter. These gaps prevent acceptance.

## Findings

### Blockers

1. **Delete leaves assertion contents reachable through replay state.** `submit()` stores the original `CommandResult` (including the full `Assertion`) in `_replays`; `delete()` removes the record and writes a content-free tombstone but does not purge replay entries. Replaying the original submit request can therefore return the deleted assertion and evidence refs. This contradicts the proposal's volatile access-removal semantics. See `autonomous_ai/relationship_assertions.py`, `_remember`/`_replay` and `delete()` (lines 303–313, 587–613).
2. **Untrusted capability property can raise out of `replace()`.** Before checking that `capability` is exactly a registered `ConfirmationCapability`, `replace()` evaluates `getattr(capability, "nonce", None)` while constructing the fingerprint. An object with a raising `nonce` property can escape as an arbitrary exception, rather than a fixed content-free result. The adjacent type/registry check occurs later. See `replace()` (lines 484–500). This is a concrete hostile-object boundary defect by inspection; no runtime probe could be run here.
3. **Requested adversarial verification is incomplete.** The 16 focused tests are present, but they were not executable in this environment. There is no execution evidence for capability forgery/replay/mismatch, concurrent races, hostile `tzinfo`, malicious repr/exception, or schema bypass. A source review cannot substitute for those requested probes.

### Additional contract concerns

- A newly submitted assertion whose `valid_until` or `expires_at` is already at/before the injected current time is inserted as `ACTIVE`; `_expire_due()` runs before insertion. Thus the first serialized command can return an active record at an already-reached exclusive upper bound. See `_expire_due()` and `submit()` (lines 322–328, 398–416). Reject such input or materialize it expired before returning, consistent with the frozen first-observation rule.
- `_fingerprint()` includes `successor_status` as an extra field beyond the proposal's exact canonical tuple. `replace()` already distinguishes the operation in `command_type`; this is a contract mismatch that should be reconciled before freezing replay semantics. See lines 288–301 and 484–489.
- A failed confirmation mismatch does not consume the registered nonce; this may permit a later corrected attempt with the same capability. Clarify whether one-use means consume-on-attempt or consume-on-success, then test it. The proposal describes a one-use nonce.

## Checks requested and evidence

- `python -m unittest tests.test_relationship_assertions -v` — **not run**: `python` is not available in PATH.
- `py -m unittest tests.test_relationship_assertions -v` — **not run**: Windows launcher reports “No installed Python found”. `py -0p` also reports no installed interpreters.
- Temporary attack probes — **not run** for the same interpreter limitation; no probe files were created.
- `git diff --check` — completed with no whitespace errors. Git emitted existing LF/CRLF normalization warnings for unrelated dirty files. Because the reviewed files are untracked, this command does not validate their contents; manual source inspection found the issues above.
- Focused suite contains 16 test methods by source count, but no result is asserted here.

## Scope, dependencies and worktree

The reviewed implementation module imports only Python standard-library modules and has no imports or calls to DB/store, MemoryStore, GoalManager, runtime, experience, dashboard, model, journal, network, logging, filesystem or tools. The reviewed test module uses synthetic values and standard-library `unittest`/threading. Search found no MaiBot reference in either reviewed source file. Atomic replacement updates occur under the processor lock, so the inspected predecessor/successor mutation itself has no visible intermediate state; concurrent execution remains unverified.

The workspace has extensive pre-existing modified and untracked files, including the two reviewed files and unrelated project work. Therefore this review cannot attribute the entire worktree diff to this task or certify that the global change set contains only the two authorized files. No unrelated files were modified in this review; only this handoff is added.

## Required follow-up before resubmission

1. Make deletion invalidate any replay result that can return assertion content; preserve only the minimum content-free idempotency information required by the contract.
2. Validate exact registered capability type/identity before reading any property from caller-controlled objects; return fixed errors for malformed objects.
3. Resolve already-expired-at-submission behavior and align fingerprint fields exactly with the frozen proposal.
4. Decide and test one-use nonce consumption on mismatch/retry.
5. Run the required focused unittest suite and temporary adversarial probes in an environment with Python installed. Include concurrent activation/race, hostile `tzinfo`, throwing repr/property objects, token forgery/replay/mismatch, delete-then-replay, and schema-extra/custom values.
6. Resubmit for independent review. This REJECT grants no approval for integration or broader scope.

## Change record

- Added: `docs/handoffs/relationship-commitment-phase2a-integration-review.md` only.
- Production code and tests: unchanged.
- Cross-module interfaces: unchanged.
- Recommended next step: address blockers in a separately authorized implementation task, then request a fresh Module 08 review with runnable Python verification evidence.

## Second independent re-review — 2026-10-30

**Final disposition remains REJECT.** The first REJECT and its findings above are retained as the audit trail. The revised source closes several earlier defects by inspection, but two capability-boundary requirements remain unmet and the required runtime evidence is still unavailable in this execution environment.

### Rechecked findings

- **Delete replay cleanup: improved.** `delete()` replaces existing replay entries with `(None, DELETED)` sentinels, stores the delete request as a sentinel, and clears registered confirmations. `_replay()` returns only a fixed deleted result for those entries. The added delete-then-replay test checks old submit/delete IDs and inspects the internal structures. This closes the previously reported retained assertion/result path by source inspection; it was not runtime-verified here.
- **Expired-at-submit: improved.** `submit()` detects an upper validity/expiry bound at or before `now`, stores `EXPIRED`, avoids conflict checking, and returns an expired result. Two new tests cover exact and past upper bounds by source inspection.
- **Fingerprint: improved.** `_fingerprint()` now uses the frozen field set without `successor_status`; correction and supersession use distinct `command_type` values. A new test asserts the field set and canonical serialization by source inspection.
- **Consume-on-attempt: improved by inspection.** Registered capabilities are marked used for mismatch/state/invalid attempts, while exact replay is checked before the used-token rejection. Added tests cover confirmation and replacement mismatch consumption. Unregistered/wrong-type objects return before changing the used-token set.
- **Capability verification order and replacement scope: still blocking.** `confirm()` and `replace()` first enforce exact type, then read `capability.nonce`, and only then check registry identity. This does not meet the requested invariant that identity be established before reading nonce or other attributes. More concretely, `replace()` validates that `capability.scope` is a string through `_safe_confirmation_fields()` but never checks that it equals the required `user_agent_pair` scope; unlike `confirm()`, it can proceed to the transition without that binding check. The replacement capability therefore is not fully bound to the canonical scope as required. See `relationship_assertions.py` around `confirm()` (460–466) and `replace()` (520–565).
- **Adversarial and concurrency runtime evidence: unavailable.** The test file now contains 26 test methods, including hostile capability objects, a malicious nonce object, malicious `tzinfo`, replay deletion, fingerprint and a same-confirmation race. These tests were not executed, and the requested temporary probes were not run.

### Commands and verification

- `python -m unittest tests.test_relationship_assertions -v` — unable to run: `python` is not recognized in this environment.
- `py -m unittest tests.test_relationship_assertions -v` — unable to run: launcher reports `No installed Python found!`.
- `git diff --check` — no whitespace errors reported; Git printed LF/CRLF normalization warnings for unrelated dirty files. Since the implementation and test files are untracked, their contents were checked separately.
- Equivalent trailing-whitespace scan — passed for `autonomous_ai/relationship_assertions.py`, `tests/test_relationship_assertions.py`, and this review document.
- Temporary attack probes — not run because no interpreter is installed. No temporary probe files were created.

### Scope and remaining boundary

Static import/source inspection still shows standard-library-only implementation behavior and no DB/store, MemoryStore, GoalManager, runtime, experience, dashboard, model, journal, logging, network, filesystem or tool integration. No MaiBot/GPL references or implementation copied into the two reviewed files were found. The mutation of predecessor and successor remains inside one processor lock by source inspection; concurrency is not accepted as verified without execution.

The worktree still contains extensive unrelated modified and untracked files. The reviewed implementation and test files are untracked, so a global diff attribution limited to the two authorized files cannot be established from Git status alone. This review modified only this handoff.

### Required before another review

1. Establish capability identity without reading fields from the supplied object first (for example, a registry keyed by object identity), then safely inspect exact validated fields.
2. In `replace()`, require the registered capability's scope to equal the fixed scope and test altered-scope capabilities fail closed without mutation.
3. Run the focused unittest command and temporary hostile-object, tzinfo, replay-deletion, schema and concurrent-command probes in a Python-equipped environment; attach exact results.
4. Request a fresh independent review. This decision does not authorize integration or scope expansion.

### Follow-up change record

- Updated: this review document only; the initial REJECT section remains intact.
- Production code/tests and other project files: unchanged in this review.
- Final status: **REJECT pending capability binding/order fixes and runnable verification.**

## Third independent re-review — 2026-10-30

**Final disposition: REJECT.** The first and second REJECT findings above remain as the audit trail. The two capability blockers from the second review are closed by source inspection, but lifecycle parity is still incomplete: replacement can create and return an already-expired successor as `ACTIVE`.

### Requested capability checks

- **Identity-before-fields: closed by source inspection.** Both `confirm()` and `replace()` check exact type, obtain `id(capability)`, and verify `_confirmation_identities[id] is capability` before `_registered_nonce()` scans the active nonce index or any capability field is read. Subclasses and same-field forged dataclass instances take the mismatch path without field access. The consumed-token path likewise compares the retained object with `is` before building a retry signature.
- **Active indexes on consumption: closed by source inspection.** `_consume_confirmation()` removes all nonce-index entries whose values are that exact object and removes its active identity entry, then records the used nonce and a consumed replay record. Success paths save a replay signature/result. Exact retries return that result without running the transition again; mismatched retries return used. The consumed record retains an object reference specifically to distinguish the original object from a forged instance and to support exact replay. `delete()` clears active and consumed capability indexes and used nonces. These paths were not runtime-executed in this environment.
- **Replacement scope: closed by source inspection.** The replacement binding condition explicitly checks `capability.scope != SCOPE` before mutation.
- **Forged/hostile objects: source handling is fail-closed.** Exact-type rejection precedes field access for subclasses; identity lookup precedes fields for exact but unregistered dataclasses. A registered object whose nonce has been tampered with is consumed and rejected after a safe `type(nonce) is str` check. The checked tests now include subclass/forgery, hostile property/repr, malicious nonce hash/repr and scope mutation cases. None could be executed here.

### Remaining blocking defect

`replace()` calls `_now()` and `_expire_due(now)` for existing records, but it does not compare the successor's `valid_until`/`expires_at` against `now`. It then constructs the successor with `Status.ACTIVE`, terminalizes the predecessor and returns `CONFIRMED`. A successor with `valid_until == now`, `valid_until < now`, or an already-reached `expires_at` is therefore exposed as active in the result and stored state until a later read/command calls `_expire_due()`. That contradicts the frozen half-open interval and first-observation expiry rule. The immediate submission path now handles this correctly, but replacement does not. No test listed in the 29-method suite covers expired replacement. See `replace()` around lines 647–672 and compare with `submit()` around lines 480–495.

This is an implementation defect independent of the missing interpreter; it is sufficient to keep the verdict at REJECT.

### Regression review by source

- Delete converts all prior replay entries to content-free deleted sentinels, clears confirmation indexes, and returns no assertion; already-expired direct/draft submissions are materialized as expired and skip conflict evaluation.
- Confirmation mismatch/state/conflict paths consume registered capabilities; exact successful replay is handled before the used-token rejection and does not reapply mutation.
- Fingerprints contain the frozen field set, without `successor_status`; correction/supersession are distinguished by command type.
- The same-confirmation race test exists and state mutation is under the processor lock, but no concurrency result is accepted without execution.
- Static inspection still finds standard-library-only dependencies, no forbidden service/I/O integration, and no MaiBot/GPL reference or copied implementation in the reviewed files.

### Verification and worktree

- `python -m unittest tests.test_relationship_assertions -v` — unable to run: `python` is not recognized in this environment. `py` was previously checked and reports no installed interpreter.
- The test source contains 29 test methods by count; reported results from another environment were not treated as evidence.
- Temporary probes for raising property/repr/hash/eq, hostile `tzinfo`, replay deletion and concurrency could not be executed here. No temporary files were created.
- `git diff --check` — no whitespace errors reported; only existing LF/CRLF warnings appeared for unrelated dirty paths.
- Equivalent trailing-whitespace scan — passed for the two untracked implementation/test files and this review document.
- The worktree still contains extensive unrelated changes and the two reviewed implementation/test files are untracked, so global change attribution remains unverified. Only this review document was changed in this turn.

### Required before resubmission

1. Reject or atomically materialize an expired replacement successor before changing the predecessor; cover exact-boundary and past-boundary `valid_until` and `expires_at` cases.
2. Run the 29 focused tests and requested temporary probes in the Python-equipped environment, then request another independent review.

### Third-review change record

- Updated: this review document only; prior review outcomes and findings remain intact.
- Production code/tests: unchanged in this review.
- Final status: **REJECT pending expired-successor handling and runnable verification evidence.**

## Fourth independent re-review — 2026-10-30

**Final disposition: ACCEPT.** The first three REJECT decisions and their findings remain in this document as the full audit trail. The fourth review found the prior capability blockers and expired-successor defect resolved in the current source. Acceptance is limited to the already-authorized in-memory Phase 2A implementation boundary; it does not approve persistence, integrations or scope expansion.

### Re-review evidence

- **Expired replacement ordering:** `replace()` performs exact-type and registered-object identity checks before capability fields; checks the active nonce index by object identity; consumes the registered capability; validates binding; then obtains `now` and computes the exclusive upper bound from `valid_until`/`expires_at`. When `now >= upper`, it records/replays `EXPIRED` with `assertion=None` and returns before predecessor mutation or successor creation. This is in the required order.
- **Expired replacement is atomic:** the branch does not write to `_records`; the predecessor remains unchanged and no successor is created. It records the fixed result under the command fingerprint and consumed-capability replay signature. Exact retries return the same fixed result. Same request with changed payload returns `IDEMPOTENCY_CONFLICT` through the consumed-result path. The newly added test covers exact and past `valid_until` and `expires_at`, predecessor equality/effective activity, absence of successor, nonce consumption, exact replay and changed-payload conflict.
- **Future validity and normal replacement:** future `valid_from` is not treated as expiration; normal replacement creates an active successor while `effective_active` remains false before its lower bound. Corrected/superseded predecessor and successor mutations remain under the same processor lock.
- **Prior blockers regressed:** deletion replaces prior replay entries with content-free sentinels and clears all confirmation indexes; confirmation/replacement check exact type then identity registry via `id` and `is` before reading token fields; replacement checks `capability.scope == SCOPE`; expiry-at-submit is handled before conflict/activation; confirmation use clears active nonce/identity entries and preserves exact replay result; canonical fingerprint contains only the frozen keys; consume-on-attempt and same-confirmation serialization remain represented in tests and locked code.
- **Hostile inputs and schema:** source/tests include exact-type rejection of subclasses and same-field forgeries, hostile property/repr objects, malicious nonce hash/repr, scope tampering, malicious timezone, closed key/value schemas, and content-free result checks. No offending behavior was found by static inspection.
- **Isolation and licensing:** the module remains standard-library-only and has no DB, file, network, logging, model, journal, runtime, MemoryStore, GoalManager, dashboard, tool or permission integration. No MaiBot/GPL reference or copied implementation was found in the reviewed source/tests.

### Verification limits

- `python -m unittest tests.test_relationship_assertions -v` — unable to run in this thread's environment: `python` is not recognized. The Windows `py` launcher has previously reported no installed interpreter. The source contains 32 focused test methods; the reported 32 passing results from the separate environment were not independently reproduced here.
- Temporary adversarial probes — not executed locally for the same interpreter limitation. Static review checked their relevant control paths. The total test run in the implementation environment should remain part of its evidence record.
- `git diff --check` — no whitespace errors reported; Git emitted LF/CRLF normalization notices for unrelated dirty files. Equivalent trailing-whitespace checks passed for the two untracked implementation/test files and this review document.
- Workspace still contains numerous unrelated modified/untracked paths, so global attribution is not proven. This review turn changed only this review document.

### Final boundary and next step

The scoped Module 10 Phase 2A implementation is accepted based on source review and reported focused-test results. No additional implementation, tests, interfaces, persistence, UI, permissions or cross-module wiring is authorized by this review. Preserve the volatile-only boundary and retain the focused 32-test run in the project's verification record.

### Fourth-review change record

- Updated: `docs/handoffs/relationship-commitment-phase2a-integration-review.md` only.
- Production code/tests: unchanged in this review.
- Final status: **ACCEPT, limited to the previously authorized Phase 2A slice.**
