# M23 File Source Data Handoff

- Date: 2026-11-03 (Asia/Shanghai)
- Owner/module: 03 — note workflow data and private source storage
- Status: data slice implemented; focused data tests and the approved M22 runner fixture pass

## Goal and scope

Implement the M23 data-owned source descriptor, bounded upload staging, source revalidation, durable stage intent/recovery, private draft/source file handling, and strict compatibility with persisted M22 schema-v1 note workflows. No Dashboard route, browser UI, runner/model, approval service, production database, or production source/draft directory was changed or exercised. The M23 security precheck at `docs/handoffs/m23-security-precheck.md` was used as an implementation checklist; M23 approval takes precedence over its stale proposal notes, including initial UTF-8 BOM acceptance.

## Modified files

- `autonomous_ai/note_workflows.py` — accepts and validates the legacy note descriptor and the new uploaded-file descriptor; implements staged upload, preview, same-intent recovery, raw-byte hash revalidation, and serialization that leaves legacy records in their original exact field set.
- `autonomous_ai/note_workflow_sources.py` — new fixed-root private file store for staged sources and candidate drafts, strict UTF-8 upload validation, path/reparse checks, exclusive creation, fsync, readback, and platform-specific privacy enforcement.
- `tests/test_note_workflows.py` — focused tests for source privacy, BOM/hash, size and scalar limits, invalid input, exact recovery, mismatched-file non-overwrite, existing-draft ACL hardening, ACL failure closure, strict ACL principal/mask/flag verification, and literal M22 schema compatibility.
- `docs/handoffs/m23-file-source-data.md` — this handoff.

All other pre-existing staged, unstaged, and untracked work remains untouched.

## Exact data API for 02 and 08

```python
stage_uploaded_source_checked(
    workflow_id: str, *, request_id: str, filename: str, raw: bytes
) -> {"operation": "stage_uploaded_source", "request_id": str, "workflow": dict}

read_staged_source(workflow_id: str) -> {
    "workflow_id": str, "version": int,
    "source_kind": "note" | "uploaded_file",
    "source_id": str, "source_revision": int, "filename": str,
    "source_sha256": str, "source_utf8_bytes": int, "source_chars": int,
    "source_bom": bool, "content": str, "verified": True
}

authorize_source_checked(
    workflow_id: str, *, request_id: str, expected_version: int,
    source_sha256: str, local_model: str, confirmed: bool,
    source_kind: str | None = None, source_id: str | None = None,
    source_revision: int | None = None, source_filename: str | None = None,
    source_utf8_bytes: int | None = None, source_bom: bool | None = None
) -> dict

read_authorized_source(workflow_id: str) -> {
    "workflow_id": str, "source_kind": str, "source_id": str,
    "source_revision": int, "source_sha256": str, "filename": str,
    "content": str, "verified": True,
    # source_note_id is included only for source_kind == "note".
}
```

`stage_uploaded_source_checked` accepts original bytes, not a path. It rejects invalid names/extensions, empty or over-limit input, NUL, malformed UTF-8, and more than 16,000 decoded Unicode scalars with fixed `WorkflowError` codes. An initial UTF-8 BOM is accepted; only that three-byte prefix is removed from preview/model text, while `source_sha256` and `source_utf8_bytes` describe the original bytes. It performs no Unicode or line-ending normalization. The upload operation does not authorize model access and does not create a goal. `read_staged_source` returns the workflow version with the full preview and does not grant authorization. For an uploaded file, `authorize_source_checked` requires the preview's exact `source_kind`, `source_id`, `source_revision`, `source_filename`, `source_utf8_bytes`, and `source_bom`, plus `expected_version`, raw `source_sha256`, selected `local_model`, and `confirmed=True`; all are included in its receipt binding and compared to current workflow metadata before raw-file verification and the atomic goal/authorization commit. For M22 note workflows, the extra descriptor parameters remain optional and an all-omitted call preserves the prior idempotency binding shape.

The uploaded-file record has `source_kind="uploaded_file"`, a server-generated opaque UUID `source_id`, immutable initial `source_revision=1`, `source_stage_status`, and `source_bom`; its `source_note_id` is explicitly `None`. Its private filename is `{source_id}.source`, unrelated to the submitted basename. Re-import/revision mutation is not exposed by this slice: selecting different bytes requires a new workflow ID; the existing staged revision cannot be overwritten.

## Persistence, recovery, and privacy

- Exact old M22 schema-v1 records are accepted without migration. Data access presents an in-memory `note` descriptor (`source_id=source_note_id`, revision 1, staged, no BOM); `_commit` compares against the original persisted snapshot and writes only the original `_FIELDS`. A schema-v1 record is never rewritten merely to add M23 fields. New uploaded records require the exact M22 field set plus the five discriminator fields.
- Staging uses two SQLite events because the filesystem cannot join SQLite's transaction. The first `note_workflow.source_stage_intent` transaction CAS-writes the workflow's `staging` descriptor, a content-free intent row, and an immutable idempotency receipt. The source body is not written to SQLite, events, goals, or receipt. After exclusive create, fsync, bounded reopen, exact-byte readback, UTF-8/count/hash/BOM verification, a second CAS event marks the descriptor and intent `staged`, with a separate completion receipt. The original receipt is never mutated because the store requires its `last_event_id` to remain the event that created it.
- Repeating the same request ID and canonical binding validates the durable intent. If its opaque file is missing, it may be exclusively created; if the exact file already exists, it is read and compared byte for byte, then the same intent may complete. A different request payload conflicts. A mismatched or partial existing file is never truncated or replaced; the workflow remains visibly in the staging/uncertain state with a fixed error. A lost response after completion returns the original durable completion receipt after rereading and rehashing the staged source.
- Source revalidation is performed for preview, authorization, authorized reads, generation claim, and existing save checks through `_source`. Missing and changed source bytes map to fixed workflow errors. No source cleanup/deletion is implemented; bytes remain retained across restart and terminal states.
- Candidate drafts and source files use the same private store and remain outside the verified note catalog. Windows traversal explicitly propagates every enumeration/stat error and rejects reparse/unsupported objects; it never trusts `os.walk`'s default error suppression. ACL mutation uses `SetSecurityInfo` on pinned object handles, and verification uses `GetSecurityInfo` on those same handles. Open handles deny write/delete sharing during the walk, snapshots are checked against opened object identity, and all opened directory handles remain pinned through completion to prevent path replacement during recursive processing. The DACL verifier checks owner, protected status, exact principal set (current process identity, SYSTEM, builtin Administrators), exact full-control mask, and exact directory inheritance/file flags; unknown/extra principals or ACE types fail closed. This covers pre-existing M22 draft files as well as newly created files. On non-Windows systems, the directory tree is tightened to `0700` and files to `0600`; this is not represented as Windows ACL verification.
- The hardening is invoked before any upload intent is committed and on each later draft/source file access. This task did not mutate the checkout's production `data/note_workflow_drafts` ACL or stage a production source; the first production staging attempt will enforce and verify that directory tree before accepting bytes.

## M22 and cross-module impact

The existing `select_source_checked` path and M22 note catalog verification remain supported. `read_authorized_source` preserves `source_note_id` for note workflows and omits it for uploaded files, so callers must branch on `source_kind`. `current_save_binding` now returns `source_kind`, opaque `source_id`, and `source_revision`, and its workflow snapshot is the exact persisted raw record needed for the M22 CAS. The M22 runtime's note-only projection remains unchanged and was exercised by the approved runner fixture.

02 owns dispatching by `source_kind`, binding kind/ID/revision/hash into source-read approval and existing claim/action guards, and re-reading the uploaded source after the model lease is acquired immediately before the local model call. 08 owns the fixed authenticated JSON/base64 import and preview route, strict canonical base64/request-size checks (96 KiB wire limit), `no-store` behavior, full-body UI preview and separate source-read confirmation. Neither integration should pass client paths or treat upload as model authorization. Source revision is immutable in this data slice; the existing source hash/revision must be bound by downstream approvals. UI text must state this is a retained private snapshot and cancellation does not erase it.

## Verification performed

Using the bundled Python 3.12 executable and Python's temp root redirected to the repository's existing `work` directory:

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m py_compile autonomous_ai/note_workflows.py autonomous_ai/note_workflow_sources.py tests/test_note_workflows.py` — passed.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -c "import tempfile,unittest; tempfile.tempdir=r'E:\\codexworkspace\\aiproject\\work'; unittest.main(module='tests.test_note_workflows',verbosity=1)"` — **30 tests passed** in 4.944 seconds. It ran on Windows and exercised ACL setting/actual ACE verification on disposable test directories/files, including a pre-existing draft file; no production directory ACL was touched. It also asserts the legacy M22 authorization receipt binding contains no M23 descriptor keys and replays unchanged. New Windows-only cases verify enumeration errors and a replacement race fail closed before staging intent; the cross-platform validator test checks exact masks, inheritance flags, and principals.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -c "import tempfile,unittest; tempfile.tempdir=r'E:\\codexworkspace\\aiproject\\work'; suite=unittest.defaultTestLoader.loadTestsFromName('tests.test_note_workflow_runner.NoteWorkflowRunnerTests.test_generate_preview_approve_write_and_verify_without_generic_context'); result=unittest.TextTestRunner(verbosity=1).run(suite); raise SystemExit(not result.wasSuccessful())"` — **1 test passed** in 0.972 seconds. This retained M22 note source, runner approval, note write/readback, and verified completion behavior.
- `git diff --check` passed (with line-ending warnings from unrelated inherited files); no full suite was run.

## Known limits and decisions needing approval

- This slice does not implement the Dashboard route, request/body parser, canonical base64 validation, authenticated full-body HTTP response, UI confirmation, model call, or runtime source dispatch. No source body was transmitted to a model.
- A true production ACL change has not been run. Code fails closed if the process cannot set and verify ACLs when a production stage/read/write is attempted; controller/08 must verify actual ACLs on the selected service account and existing deployed candidate directory before the live acceptance case.
- Staged source revision is immutable and there is no source replacement or cleanup API. A new selection must use a fresh workflow ID. Retention policy/cleanup remains separately approved work.
- The stage-completion receipt is separate from the immutable intent receipt to preserve `SQLiteStore`'s receipt-to-event invariant. The controller should review this exact two-event recovery shape before integration.

## Recommended next step

Have 01 review the exact source descriptor, two-event receipt recovery and ACL implementation. Then 02 can bind and revalidate the uploaded descriptor under the existing model lease, followed by 08 wiring the approved route and full source preview. Keep live source/model/write acceptance for the controller's later authorized end-to-end check.
