# M23 file-summary security and integration precheck

Date: 2026-11-03
Scope: read-only precheck for approved M23 file-summary work in `E:\codexworkspace\aiproject`. This handoff is the only file created by this review. No code, interface, database, staged file, ACL, or service was changed; no tests or model calls were run.

## Decision

M23 is not ready for real source upload/model-read acceptance. The approved workflow boundary is coherent, but the current M22 implementation has no upload/source-store path, assumes verified note IDs throughout its strict persisted schema and approval binding, and currently stores private drafts in directories whose observed Windows ACLs grant broad read/write access. The M23 implementation must close the concrete gates below before a real browser upload is attempted.

## Concrete blockers and required validation

### 1. Browser upload and source-read authorization must remain separate

Current `DashboardService.workflow_request` in `autonomous_ai/dashboard.py` accepts only M22 operations (`select`, source preview/authorize, candidate operations, and controls). `select` requires an existing `source_note_id`; `_workflow_route` has no import operation. The data repository's `select_source_checked`, `_source`, and `read_authorized_source` in `autonomous_ai/note_workflows.py` require `source_note_id` and call `NotesRepository.read_note`. The runner also obtains only that verified-note source. This is a real integration boundary, not a small UI-only addition.

Implement an explicit uploaded-file source kind with opaque source ID/revision and a private staged-file verifier. The upload operation may create/select and stage a snapshot, but must not set `source_authorized_at`, create a runnable model-read authorization, invoke the model, or implicitly accept a prior confirmation. Render the verified full staged snapshot first. A separate source authorization confirmation must bind workflow/version, source kind, opaque ID/revision, original basename, raw byte size/hash, local model, purpose and request/expiry. Re-read and verify the exact staged snapshot at authorization and again inside the existing serialized model lease immediately before outbound request. A changed source revision/hash must invalidate all prior previews, generation claims and approval bindings.

**Minimum focused tests:** import alone makes zero model calls and leaves source unauthorized; preview contains the full decoded text and exact metadata; confirm is required and is hash/revision/model/purpose-bound; a changed or swapped source after preview, authorization, or while waiting for the model lease is not sent; duplicate identical request replays without another file, while the same request ID with changed bytes conflicts.

### 2. Request cap, raw-byte hash, BOM and text limits need exact implementation

The existing `_workflow_route` in `autonomous_ai/dashboard.py` caps ordinary workflow JSON at 8 KiB and candidate edit at 131,072 bytes. It already rejects duplicate `Content-Length`, `Transfer-Encoding`, wrong media type and uses strict JSON parsing plus a bounded read, but a proposed 96 KiB upload cannot pass the route today. The existing note/model limits in `autonomous_ai/notes.py` and `note_workflow_runner.py` are 64,000 UTF-8 bytes and 16,000 decoded characters.

The approved M23 contract prevails over the proposal where they conflict: raw input is 1–64,000 bytes, decoded text is at most 16,000 Unicode scalar values, and one initial UTF-8 BOM is accepted, explicitly identified, and stripped only from preview/model text. SHA-256 remains over the original raw bytes. The proposal's BOM-rejected language is stale and must not be implemented. Do not normalize line endings or Unicode, trim, or truncate. The limits are jointly meaningful: UTF-8 content can reach 64,000 bytes at 16,000 four-byte scalar values, so both bounds must be checked independently.

For the approved JSON/base64 route, enforce a 96 KiB request limit before parsing/decoding, canonical strict base64, a 64,000-byte decoded maximum, and a 16,000-scalar text maximum. The 64,000-byte base64 payload is 85,336 characters, leaving bounded space for fixed metadata under 96 KiB. Reject malformed JSON/base64, invalid UTF-8, NUL, empty/over-limit data, unsupported extension and invalid basename without partial staging. Return fixed errors only.

**Minimum focused tests:** exact boundary and one-over tests for raw bytes, scalar count and JSON wire size; a multibyte fixture exercising byte/character divergence; BOM preview flag + stripped text + raw hash preservation; malformed/noncanonical base64 and invalid UTF-8; NUL and filename/extension rejection; duplicate headers, transfer encoding, wrong origin/token and oversized request never create source files.

### 3. Windows ACL is an observed release gate; harden old drafts as well as new source storage

Read-only `Get-Acl` inspection on this host confirmed the current `data/note_workflow_drafts` directory and its existing M22 candidate file inherit `NT AUTHORITY\Authenticated Users` with `Modify` and `BUILTIN\Users` with `ReadAndExecute`. The current `data/notes` directory has the same broad inherited entries. This is a direct body confidentiality and integrity concern: a different authenticated local account can read existing candidate bodies and may alter them. M23 approval explicitly requires hardening both the existing draft directory/files and new `note_workflow_sources` before production source staging.

03 must use a Windows-appropriate ACL operation, protect the fixed directories and every existing content file, and fail closed unless effective access is verified as limited to the service/current user plus SYSTEM/Administrators. Verify inherited ACEs and effective access on the directory, old draft file(s), newly created staged source, and candidate file; testing only the directory's owner or POSIX mode is insufficient. Do not infer that `chmod(0600)` establishes Windows privacy. Keep platform-specific behavior explicit and do not weaken existing Windows reparse-point/regular-file checks. This review did not modify ACLs. The observed ACL is specific to this checkout/host, not a universal Windows default.

**Minimum focused tests/evidence:** on Windows, inspect effective/explicit+inherited ACLs for old and new directories/files and prove `Authenticated Users`/`Users` no longer have read/modify; verify failure to set or verify ACL blocks staging before bytes are accepted. On non-Windows, assert the documented private mode/behavior without claiming Windows ACL equivalence. A disposable ACL fixture is enough; do not run a broad suite as a substitute for access-control evidence.

### 4. Stage intent, filesystem write and metadata/goal receipt need recoverable same-intent semantics

M22's `_commit` and note workflow state use SQLite CAS/idempotent event receipts; source files are necessarily outside that transaction. A direct “write file then mark staged” path can leave an orphan after crash, while “mark staged then write” can leave a false verified source. M23 approval requires a durable stage intent and exclusive private file create/readback, followed by a same-intent/hash state transition. Stage-intent receipt, workflow descriptor and any goal state transition must be CAS-bound in SQLite; no body may enter a row, event, log, goal, or generic snapshot.

Use a server-generated opaque filename unrelated to the submitted basename. Persist only source ID/revision, kind, basename, raw size/hash, stage status, timestamps and request receipt. Create exclusively with no-follow/reparse protection; fsync; re-open via the safe fixed source store; verify regular-file identity, exact bytes/hash and decoded bounds; then mark staged. If restart finds the same pending intent and exact matching file, it may reconcile that same intent; missing, mismatched, extra, or uncertain data must enter a visible fixed attention state and must never overwrite/re-stage under the same authorization. Ensure an uploaded retry cannot choose a new source implicitly.

**Minimum focused tests:** crash/failure injection before intent commit, after intent, during write, after fsync/readback and before final SQLite commit; same-intent exact recovery; mismatched or pre-existing destination non-overwrite; concurrent duplicate imports; no bodies in states/events/receipts/log projections; no source body in generic/unauthenticated snapshot; post-restart preview/authorization uses the same verified bytes.

### 5. Existing M22 persisted records must remain valid as note sources

`NoteWorkflowRepository._get` currently requires exact `_FIELDS`, `schema_version == 1`, UUID `source_note_id`, and note filename/hash/size fields. `_source()` always reads through the verified notes catalog. `ActionApprovalService._workflow_guard` binds `source_note_id` and `source_sha256` into the workflow approval context. Naively adding `source_kind`, source revision, nullable note IDs, or new required keys will make every existing M22 state fail strict decode; rewriting terminal states risks losing saved/uncertain evidence.

Use an explicit discriminated descriptor (`note` versus `uploaded_file`) and a compatibility rule that treats existing exact schema-v1 records as `note` without rewriting them or changing their terminal/uncertain status. New records can use a versioned schema or explicit optional migration, but validation must stay strict per variant: note records still require the canonical verified note ID; uploaded records require their opaque source identity/revision and never fabricate/overload a note ID. Keep original source kind/hash/revision in preview, claim, action proposal, decision, claim and begin-execution guards. M22 note workflows must retain their existing behavior.

**Minimum focused tests:** decode/use pre-M23 fixtures for source-selected, source-authorized, candidate-ready, saved-verified, cancelled and uncertain M22 states without rewriting state/version; new uploaded variant roundtrip; reject malformed/mixed discriminator fields; existing M22 approve/save/verify path unchanged; source-kind/revision/hash mismatch fails approval transaction and claim.

### 6. Retention and restart must be explicit without body snapshots

The approved contract says staged sources persist across restart and after completion/cancellation pending separately approved cleanup. Do not silently delete on close/cancel and do not claim cancellation erases bytes. The Web must state that this is a private local snapshot and later changes to the original local file do not affect it. A standard browser picker only supplies bytes and basename; the server cannot attest the original full path or symlink provenance, and must accept no path, URL, UNC, folder, or directory field.

Keep source/candidate bodies out of SQLite state/events/receipts, logs, generic Dashboard snapshots and unauthenticated output. Full body responses must remain authenticated, bounded, `Cache-Control: no-store`, and scoped to the exact workflow/source revision. On restart, a fresh preview must re-read and re-hash the staged file; restart must not itself grant source authorization or reissue a lost model-read/save confirmation. Retention metadata may be content-free.

**Minimum focused tests:** restart before authorization and after authorization; body available only through authenticated exact-source read; generic/public projection and captured logs/events contain no body or base64; changed/missing file becomes fixed attention with no model call; cancel/close retains source and UI text accurately says it is retained.

## Cross-module integration contracts to coordinate

- 03 owns source descriptor/store, ACL hardening, staging intent/reconciliation, metadata/CAS and focused data tests. Publish exact signatures and schema-v1 compatibility before 02/04 or 08 wire code.
- 02/04 dispatches by the discriminated source kind and re-verifies the correct source after the existing model lease is acquired. Keep local-only transport, lifecycle/scheduler gates, timeout/budget, late-output discard and no-replay semantics.
- 08 adds only fixed upload/preview/authorization UI and route after data signatures stabilize. Exact host/origin/token, strict single JSON object, body cap, no-store response, full preview, explicit authorization and no browser persistent body storage remain required. Upload is not model authorization.
- 01 checks exact contracts and race boundaries; 08 separately reviews privacy/security before controller's one real workflow. A broad test run cannot substitute for Windows ACL, fault-window and live end-to-end evidence.

## Verification actually performed

- Read `AGENTS.md`, M23 approval and proposal, M22 approval, `autonomous_ai/dashboard.py`, `note_workflows.py`, `note_workflow_runner.py`, `notes.py`, and `action_approval.py`.
- Read-only inspected the workflow route/body limits, strict M22 source schema, source verifier, runtime source read, approval source binding and approved M23 requirements.
- Ran PowerShell `Get-Acl` on `data/note_workflow_drafts`, one existing draft, and `data/notes`; observed the broad inherited ACEs listed above. No ACL was changed.
- Inspected `git status` before work. The repository already had extensive dirty and untracked work; no pre-existing file was edited by this review.
- No tests/services were run and no production workflow/file was read or sent to a model.

## Modified files, compatibility, open decisions, next step

- Modified files: `docs/handoffs/m23-security-precheck.md` only.
- Interface changes: none. This review recommends a discriminated source descriptor required by the already approved M23 contract; exact names/signatures remain with 03 and require controller coordination before cross-module wiring.
- Known issues: all implementation/acceptance blockers above remain open pending 03/02/08 delivery. No live M23 upload/model-read/write is supported or authorized by this precheck.
- Decisions needing approval: none beyond the existing M23 approval. If implementation needs to deviate from its 64,000-byte/16,000-scalar limit, initial-BOM handling, retention, source boundary, schema compatibility or ACL requirement, bring a concrete proposal to the controller first.
- Recommended next step: give the ACL, stage-intent and compatibility gates to 03 before data-layer completion; have 01 review the final exact descriptor and injected failure windows before 02/08 integration.
