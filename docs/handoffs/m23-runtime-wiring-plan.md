# M23 runtime/approval wiring plan

- Date: 2026-11-03 (Asia/Shanghai)
- Owner/module: 02 — runtime and approval bridge
- Status: pre-wiring review complete; 04 preflight interface confirmed, implementation deferred until 03 publishes stable data interfaces

## Goal and scope

Read the M23 controller approval, M23 security precheck, current dirty-tree status, and the M22 workflow runner, repository source guards, model adapter/preflight helper, and action approval CAS paths. This is a plan only. No shared code, database, service, local source file, ACL, or model was changed/read by this task. No tests were run.

M23 extends the fixed summary workflow to a separately staged, browser-selected local text snapshot. It does not change M22 behavior for existing verified-note sources, and source upload is not authorization to send bytes to the model.

## Current code facts

- `NoteWorkflowRunner._generate()` claims generation, reads `read_authorized_source()`, builds the fixed summary `ModelRequest`, and supplies `before_call` to `WorkflowGuardedModel` inside `SerializedModel`. `before_call` runs after model lease acquisition and re-reads the source, but currently does not compare a captured source-kind/ID/revision/hash descriptor.
- `NoteWorkflowRepository.claim_generation()` verifies the source, then `_commit()` CASes the workflow record together with scheduler/lifecycle snapshots and fresh lease predicates. The workflow row already stores M23 `source_kind`, `source_id`, `source_revision`, and `source_sha256`; those fields therefore need to be explicitly captured/compared by the runtime guard rather than inferred from source_note_id.
- `current_save_binding()` re-verifies the source and candidate and returns source descriptor fields plus `_workflow_snapshot`. The current `ActionApprovalService._workflow_guard()` only copies `workflow_id`, `goal_id`, `source_note_id`, and `source_sha256` into its approval binding. It omits M23 source kind, opaque source ID, and revision.
- The action decision, claim, and `begin_execution()` transactions already include the workflow snapshot in `expected_states`. `begin_execution()` atomically publishes the execution freeze with the proposal's `executing` state. M23 should extend that existing binding/snapshot contract, not add a second transaction or a preflight boolean as authority.
- `WorkflowGuardedModel` is wrapped inside `SerializedModel`, so its callback is the correct post-lease/pre-completion insertion point. `models.preflight_local_model_request(*, base_url, model_name, request, runtime_context_tokens=None, max_output_tokens=2048, safety_margin_tokens=512) -> int` is confirmed by 04 handoff. With `runtime_context_tokens=None`, it resolves the unique configured model entry and uses its live positive `n_ctx`; the optional argument is only a strict equality assertion. It performs loopback-only `/v1/models`, `/apply-template`, and `/tokenize` requests, disables proxies and redirects, uses `add_special:false`, and returns only the token count. Fixed errors are `LocalModelContextExceeded.code == "workflow_context_exceeded"` and `LocalModelPreflightUnavailable.code == "workflow_context_preflight_unavailable"`.

## Minimum implementation after interface freeze

### Runtime and local preflight

1. In `NoteWorkflowRunner._generate()`, capture a validated immutable source binding from the claim/current authorized workflow: `(source_kind, source_id, source_revision, source_sha256)` (and workflow ID). Use the data-owned API and do not reconstruct it from nullable `source_note_id`.
2. Continue reading the authorized source before building the request. For `source_kind == "note"`, preserve the existing M22 prompt, limits, and model path unchanged. For `uploaded_file`, use only the exact staged snapshot body returned by 03.
3. In the existing `before_call` callback, which runs after `SerializedModel` acquires its lease: recheck cancellation/lifecycle/scheduler/claim; re-read and verify the authorized source; require its full descriptor to equal the captured claim descriptor; then run the 04 local preflight on the exact same `ModelRequest` that will be completed. Run preflight only for `uploaded_file`; do not impose M23 preflight on M22 note workflows unless separately approved.
4. Inject the preflight callable into the M23 workflow runner from production assembly (`__main__`) using the configured local endpoint/model name; pass `runtime_context_tokens=None` unless a separately trusted strict assertion is intentionally configured. Do not substitute a training context or a hard-coded unverified context limit. The helper reads the current serving context from the uniquely matching loopback model entry.
5. Map `LocalModelContextExceeded.code` to `workflow_context_exceeded` and all uncertain identity, endpoint, tokenizer, redirect, proxy, or malformed-count conditions to `workflow_context_preflight_unavailable`. In both cases, publish fixed attention through the existing workflow CAS, with no completion call. Do not log prompt/rendered prompt/token IDs, truncate, or fall back to cloud. 04 documents that the helper and completion are separate requests and provides no immutable server generation fingerprint; runtime must keep the configured local service/model/template stable across the held model lease and preserve the bounded TOCTOU limitation rather than claim an atomic preflight/completion.

### Save approval and write effect binding

1. Extend `_workflow_guard()` to revalidate through the 03 save-binding API and include the discriminated source tuple `(source_kind, source_id, source_revision, source_sha256)` in the expected workflow binding context. Keep the existing candidate revision/hash, destination filename, action ID, and arguments hash checks.
2. The action proposal transaction must retain the data-returned workflow snapshot in `expected_states`; its durable `workflow_binding` must include the exact source tuple. `decide()` (approve and deny), `claim()`, and `begin_execution()` must compare the live descriptor/binding to the proposal's saved tuple and include the current workflow snapshot in that same transaction. `begin_execution()` continues to atomically freeze source/candidate/action metadata with proposal execution status immediately before the tool call.
3. Before approval claim and again before execution, a changed source kind, source ID, revision, or raw-byte hash must fail closed. An uploaded source is not a note-catalog item; never fabricate `source_note_id` or let its absence bypass validation. Save remains the one approved `workspace_create_note` operation. Existing M22 `note` records must retain backward-compatible semantics (legacy note descriptor defaults only as defined by 03) and existing note approvals must continue unchanged.
4. DENY remains the existing controller-approved atomic workflow+goal cancellation. No model call or note effect is authorized by this preflight plan.

## Exact data-layer API needed from 03 before implementation

The following are required semantics; exact method names/return shapes must be copied from 03's handoff before editing runtime. The current shared worktree contains M23 data changes, but they remain provisional until 03 publishes its final interface handoff. The 04 preflight API is confirmed as described in Current code facts.

- Stage one upload through a durable intent/exclusive private snapshot operation; return only workflow/source metadata and snapshot/version evidence, never source body in events/receipts.
- Read/preview staged source with verified full decoded text and metadata, but without setting source authorization or a generation claim.
- Confirm source authorization with request ID, expected workflow version, exact kind/ID/revision/raw-byte hash, local model, purpose and explicit confirmation; atomically publish authorized workflow + goal.
- Read authorized source immediately before model request and return verified body plus exact `(kind, id, revision, raw hash)` binding and a versioned workflow snapshot suitable for guard equality/CAS. This call must retain M22 note behavior.
- Claim generation with CAS/receipt and scheduler/lifecycle lease guard bound to the exact source descriptor; return the claimed descriptor/snapshot needed by the runner.
- Publish candidate under the existing generation claim and CAS, refusing changed source revision/hash.
- Return current save binding with candidate/action fields plus discriminated source descriptor and workflow snapshot. It must reverify the staged source and candidate.
- If not already provided by the data seam, expose a pure source-binding guard/update for approval decisions/claim/execution that can be included in the existing transaction without a separate commit. `current_save_binding()` currently provides source metadata and `_workflow_snapshot`; 03 must confirm that this is the intended stable API and that uploaded source is re-read during each guard.
- Preserve/define the existing `denial_guard_update(workflow_id, action_id)` contract for NOTE_WORKFLOW cancellation; M23 source extension must not weaken its valid/stale behavior.

## Failure, restart, and no-replay behavior

- Upload/stage failure, source mismatch, missing/uncertain staged file, changed revision/hash, or failed post-lease reread yields a fixed attention result and no model request.
- Preflight over-budget and preflight uncertainty are distinct fixed codes. Neither sends a completion request; neither silently truncates nor retries through a cloud model.
- Process restart does not restore a lost source authorization confirmation or action argument. Staged bytes remain private per M23 retention policy; UI must request fresh review/authorization where required. Do not make an implicit new source revision or stage attempt.
- A claimed generation interrupted before a verified candidate follows the data-owned recovery path; do not repeat uncertain file writes. An accepted but unclaimed save whose volatile exact arguments are lost requires candidate review, a fresh save request, and a new action ID. A claimed/executing/uncertain save remains manual reconciliation with original action ID, never reproposed.
- A valid DENY cancels workflow and goal atomically, retains the staged source/candidate per M23 policy, and creates no note. Stale DENY changes nothing.
- M22 persisted note workflows and their terminal/uncertain evidence remain readable and behaviorally unchanged; no migration or rewriting of historical records is assumed.

## Files/functions expected in the eventual implementation task

Expected 02-owned runtime changes, pending controller's later implementation task:

- `autonomous_ai/note_workflow_runner.py`: `_generate()` source-kind dispatch, captured descriptor equality, post-lease source recheck/preflight, fixed error mapping.
- `autonomous_ai/action_approval.py`: `_workflow_guard()` binding fields; existing `propose()`, `decide()`, `claim()`, and `begin_execution()` CAS composition, with no independent preflight write.
- `autonomous_ai/__main__.py`: production injection of the approved 04 preflight seam with configured endpoint/model name; leave live context discovery to the helper unless the caller intentionally supplies a strict equality assertion.
- Focused `tests/test_note_workflow_runner.py` and `tests/test_action_approval.py`: M22 regression unchanged; uploaded source descriptor binding on generation guard, decision, claim, and execution; source mutation after preview/authorization/lease wait blocks completion; preflight pass/exceeded/unavailable behavior; no model request on failure; stale transaction leaves proposal pending and performs no write; process reconstruction/no replay.
- `docs/handoffs/m23-runtime-wiring-plan.md` updated with actual implementation evidence when a separate implementation task is authorized.

Not expected in 02 task: `note_workflows.py`, `note_workflow_sources.py`, dashboard/upload routes, `models.py` helper implementation/tests, schema/persistence migration, ACL changes, production service or database.

## Modified files and interface impact

- Added this plan only: `docs/handoffs/m23-runtime-wiring-plan.md`.
- No code, API, persistence schema, configuration, service, database, or source-file changes. The helper/API list above is a required contract, not a new interface declaration.

## Verification and known limits

- Read-only inspection of the approved M23 contract, precheck, M22 runner/action/data guards, production model assembly, current preflight helper, handoff inventory, and `git status`.
- No tests or model calls run; this is a documentation-only wiring plan.
- No ACL/effective-access claim was independently tested in this task. M23 security precheck's ACL, staging/reconciliation, route/privacy, and source-store evidence gates remain release blockers owned by their responsible modules.
- 04 preflight signature and error codes are confirmed in `docs/handoffs/m23-model-capacity.md`; according to the controller update, the focused model tests passed 16/16 and the current Qwen loopback synthetic probe succeeded. This agent did not rerun those tests or contact the service. 03 source/staging/read/guard signatures remain unconfirmed in its final handoff. The helper has no immutable model/template generation fingerprint, so its separate preflight/completion requests retain the documented bounded TOCTOU limitation.

## Decisions requiring approval and recommended next step

No new decision is requested by this plan. The M23 controller approval is the authority; the later implementation task should begin only after 03 publishes exact source/staging/read/guard signatures. The 04 helper contract is confirmed; its documented separate-request TOCTOU limitation must remain explicit. Then the controller can authorize the bounded runtime wiring task and 08/01 can review the final route, privacy and CAS behavior before any live source is uploaded.

## M23 runtime wiring implementation — delivered

- Status: runtime/approval integration complete for the assigned synthetic/focused scope; no live acceptance performed.
- Scope touched: `autonomous_ai/note_workflow_runner.py`, `autonomous_ai/action_approval.py`, `autonomous_ai/__main__.py`, `tests/test_note_workflow_runner.py`, and `tests/test_action_approval.py`. No 03/04/08 file, database, service, source file, or model was touched.
- Uploaded-file generation now captures `(source_kind, source_id, source_revision, source_sha256)` from the claimed workflow and compares it to `read_authorized_source()` both before request construction and inside the post-lease guard. Uploaded requests call the approved local preflight on the same `ModelRequest` before completion; uploaded completion is configured with `enable_thinking:false`. M22 note requests retain the old model factory call/template settings and legacy approval context keys.
- `_workflow_guard()` now persists the uploaded source descriptor in the action proposal's workflow binding. Existing proposal, decision, claim and begin-execution code continues to include the current data snapshot in the corresponding same CAS transaction; the action approval tests verify the uploaded descriptor and snapshot path. Note workflow approval-binding shape stays compatible with the existing M22 note form.
- After 03 added the two approved codes to `WORKFLOW_ERROR_CODES`, ran both uploaded preflight failure tests directly: **2 passed** in 0.569s. They verify exact durable attention codes, zero model completion calls, and no candidate publication.
- Reran the full runtime/approval focus selection with the bundled Python 3.12 runtime and repository-local `TEMP`/`TMP`: `python -m unittest tests.test_note_workflow_runner tests.test_action_approval -q` — **37 tests passed** in 8.492s. This includes M22 note behavior, uploaded descriptor proposal/decision/claim/execution snapshot binding, source mutation while waiting for the model lease, preflight success/failure, and no model completion when preflight fails.
- The intermediate `workflow_source_stage_uncertain` result occurred while 03 was replacing ACL/private-file handling; it did not reach runtime preflight. It was resolved by 03's final data delivery. 03's handoff reports its Windows ACL/data-focused checks and M22 fixture pass; this runtime task relies on that separate module evidence and did not edit or retest 03-owned files.
- Runtime-owned syntax, whitespace, and scoped diff checks passed. No new controller decision is requested. No production DB/service, real selected file, or real model was used.
- Recommended next step: 01/08 review the integrated code and synthetic test evidence; controller may then plan the approved end-to-end Web acceptance separately, retaining the required per-workflow source and save confirmations.
