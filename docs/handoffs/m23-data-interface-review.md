# M23 Data Interface Review — 03 Source Store

Date: 2026-11-03 (Asia/Shanghai)
Reviewer: 01, read-only architecture review
Verdict (final re-review, 2026-11-03): **The prior Windows ACL blockers are cleared for the M23 production-staging gate, with the operational verification below still required on the actual service identity and target directory before first production staging.** Interface/receipt design remains accepted. This does not approve live source/model/write use or complete M23 integration.

## Scope and evidence

Reviewed `docs/project/M23_FILE_SUMMARY_APPROVAL.md`, `docs/handoffs/m23-security-precheck.md`, `docs/handoffs/m23-file-source-data.md`, `autonomous_ai/note_workflows.py`, `autonomous_ai/note_workflow_sources.py`, `autonomous_ai/notes.py`, and focused portions of `tests/test_note_workflows.py`. Also checked `AGENTS.md` and `git status` before review. The inherited worktree is broadly dirty/untracked; no existing file was changed. No service or production source was read. No test was run; the data handoff reports 26 focused data tests and one M22 runner fixture passing, but this review found static issues requiring correction before production use.

## Interface and backward compatibility — ACCEPT (with test-fixture caveat)

- Upload API is narrowly typed: `stage_uploaded_source_checked(workflow_id, request_id, filename, raw: bytes)` accepts bytes, not a path. The uploaded state adds exactly five discriminator fields: `source_kind`, `source_id`, `source_revision`, `source_stage_status`, `source_bom`; the source record sets `source_note_id=None`. `read_staged_source` exposes the descriptor plus body only to its caller; authorization requires the exact uploaded descriptor fields, hash, version, model and confirmation. See [note_workflows.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflows.py:313), [note_workflows.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflows.py:453), and [m23-file-source-data.md](/E:/codexworkspace/aiproject/docs/handoffs/m23-file-source-data.md:34).
- Legacy note records are accepted in the exact old `_FIELDS` shape and projected in memory as `source_kind=note`, source ID equal to `source_note_id`, revision 1, staged, and no BOM. `_persisted_snapshot` preserves the original value/version for CAS; `_commit` strips synthetic descriptor fields when writing a legacy row. M22 authorization omitting all new descriptor arguments retains the original idempotency payload shape. This is a sound no-migration/no-rewrite strategy. See [note_workflows.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflows.py:105), [note_workflows.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflows.py:241), and [note_workflows.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflows.py:453).
- The focused test at `tests/test_note_workflows.py:256` asserts stable field set and legacy receipt binding/replay. It creates a note workflow using the current repository constructor, rather than loading a serialized pre-M23 fixture. Before calling compatibility fully proven, add a literal fixture matching the M22 schema-v1 persisted record and assert get/read/authorize/replay/commit do not rewrite or drop its state. The handoff's claim is plausible from code, but this test's setup is not an independent legacy fixture.

## Stage-intent / file / complete transaction — ACCEPT

The two-event design is appropriate because SQLite and filesystem cannot commit atomically. First, `note_workflow.source_stage_intent` atomically CAS-writes the workflow `staging` record, content-free intent and immutable initial receipt. Next, the source file is created exclusively, flushed/fsynced and reopened/read back; the second event CASes workflow plus intent to `staged` and creates a separate completion receipt. Separate receipt keys correctly preserve the store invariant that a receipt row's `last_event_id` stays tied to its creating event. See [note_workflows.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflows.py:358) and [note_workflows.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflows.py:381).

Failure-window assessment:

- Crash after intent but before file: same request/binding can create the absent opaque file and finish.
- Crash after full file creation but before completion event: replay reads the exact existing bytes, verifies against the intent, then completes; a different/partial existing file is not truncated or overwritten.
- Commit succeeds but response is lost: replay sees `staged`, rehashes source and returns the separate completion receipt.
- Any source/file mismatch fails closed and leaves visible staging/uncertain metadata; there is no automatic overwrite. The completion transaction CAS uses the exact persisted workflow snapshot and intent row.

The approval document should continue to govern the cross-module caller: no model authorization is implied by upload, and 02/04 must bind/re-read the descriptor at the model lease boundary. Data code alone cannot establish that downstream integration.

## BOM and raw-byte hash — ACCEPT

`validate_uploaded_text` accepts the approved initial UTF-8 BOM, removes exactly three BOM bytes only for decoded display/model content, preserves the original raw byte count and hashes the complete original byte string. It otherwise uses strict UTF-8, rejects NUL/empty/oversized input and does no normalization. Revalidation recomputes all metadata and BOM state from stored bytes and compares them to the workflow record. This matches the approved M23 contract. See [note_workflow_sources.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflow_sources.py:216) and [note_workflows.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflows.py:282).

## Historical finding 1 — ACL tree walk was not fail-closed (resolved in re-review)

`PrivateWorkflowFiles._windows_harden` uses `os.walk(path, followlinks=False)` without an `onerror` callback. Python's `os.walk` suppresses traversal errors by default, so an unreadable/inaccessible child subtree can be silently omitted from `paths`. ACLs and DACL verification then run only on collected paths. That does not establish the M23 approval's requirement to harden and verify all existing draft descendants and fail closed if effective access cannot be checked. See [note_workflow_sources.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflow_sources.py:25) and especially line 37.

This finding is resolved by the current implementation: Windows traversal is explicit and retains directory handles; enumeration/stat errors propagate. The new `test_windows_acl_enumeration_error_fails_before_upload_intent` covers failure before any upload intent/file write. See `note_workflow_sources.py` and the updated `m23-file-source-data.md` handoff.

## Historical finding 2 — path-based ACL operations retained a check/use race (resolved in re-review)

The hardener `lstat`s each child, then invokes `icacls.exe` later by its string path; the path is not pinned to that checked object between the two calls. A child under the existing, previously broad-ACL draft tree may be swapped/replaced after the reparse-point check and before `icacls` operates. The same string-path model means an inaccessible or replaced descendant can make the verifier apply/check a different object than the one enumerated. The main `guard()` pins directory handles and compares file identity around open, but `_windows_harden`'s descendant ACL set/verify loop does not hold equivalent child handles. See [note_workflow_sources.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflow_sources.py:37), [note_workflow_sources.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflow_sources.py:47), and [note_workflow_sources.py](/E:/codexworkspace/aiproject/autonomous_ai/note_workflow_sources.py:127).

This finding is resolved by the current implementation: `SetSecurityInfo` and `GetSecurityInfo` operate on handles to the exact checked objects; handles deny write/delete sharing, all directories remain pinned during the walk, and identity/reparse snapshots are checked around open and ACL updates. The new `test_windows_acl_replacement_race_fails_closed_before_upload_intent` covers the staged replacement race and proves fail-closed behavior before intent. The reported disposable Windows run also exercised ACL hardening; this review did not rerun it.

## Historical ACL verifier limitation (resolved in re-review)

The current verifier reads the descriptor from the same pinned handle and checks protected status, owner SID, exact allowed principal set, exact full-control masks, exact inheritance/file flags, and only basic allow ACEs. `test_windows_acl_validator_requires_exact_principals_masks_and_flags` rejects mismatches. This review accepts the code-level closure and reported focused evidence.

## M22 draft ACL hardening coverage and remaining operational check

The repository routes existing candidate-draft reads/writes through `PrivateWorkflowFiles` and hardens the existing draft tree before M23 import. The updated handoff reports disposable Windows tests covering a pre-existing draft, actual ACE verification, injected enumeration failure and replacement-race failure. Production `data/note_workflow_drafts` ACL was not changed or checked in this review; the precheck reports its earlier broad ACL finding. Before its first production staging, the implementation will recursively harden and verify that actual tree and fail closed if any object cannot be verified. That actual deployment-time check remains required; it is not a code/interface blocker.

## Decision, cross-module impact, and next step

- **Accepted:** exact discriminated API shape, old M22-row projection/serialization strategy as implemented, optional authorization binding compatibility, immutable source revision, two-event receipt recovery, exclusive no-overwrite stage file behavior, raw-byte/BOM semantics.
- **Cleared:** Windows ACL walk completeness, effective-permission verification, and descendant path-race closure are cleared at code-review level by the current handle-based implementation and focused test evidence reported by 03. The **production staging gate is cleared conditionally**: first production access must run ACL hardening/verification successfully on the real service identity and the existing source/draft trees. No production ACL or data was touched in this review.
- **Cross-module:** 02 must bind `source_kind/source_id/source_revision/source_sha256` inside the same read authorization and action-approval snapshots, then re-open and verify immediately before local model use. 08 should wait for a frozen approved signature; its route must pass raw decoded bytes, not paths/base64 metadata into persistence, and keep bodies out of generic status.
- **Verification:** read-only source review plus 03's updated handoff reporting 30 focused data tests and one M22 runner fixture passing, including Windows ACL hardening/failure cases and literal M22 schema fixture. No test or service was run by this reviewer; no production ACL/data was accessed. `git diff --check -- docs/handoffs/m23-data-interface-review.md` passed.
- **Recommended next step:** 02/04 and 08 may proceed against the accepted data interface after reviewing the handoff; controller/08 must observe a successful ACL hardening pass on the actual service identity and deployed draft/source directories before any production upload. Keep real model use and output write behind their separate confirmations and final integration acceptance.
