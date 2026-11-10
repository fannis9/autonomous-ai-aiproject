# M22 Dashboard — selected-note summary workflow

Date: 2026-11-03. Scope: approved fixed note-summary workflow in the original `aiproject`, including controller runtime/approval addendum. No production database or service process was touched.

## Delivered

- A dedicated Web section selects one verified catalog note by ID, creates `source_selected`, then previews filename, character count, source SHA256 and the server-derived loopback local model. The unchecked authorization checkbox grants only that source body to this local summary workflow. No chat inference, general file picker, model call or desktop action is performed by Dashboard.
- Source preview uses a purpose-separated 60-second signed token binding request/workflow/source/hash/version/model. Source content never enters the preview. Authorize delegates to the data repository's fresh source verification and atomic NOTE_WORKFLOW goal creation.
- Explicit authenticated candidate reading returns independently verified private draft bytes. The complete candidate and filename are editable as literal textarea/input values. Body or filename changes invalidate the saving preview; even DOM changes without input events are detected. Editing commits a new candidate revision, then reads it back before enabling another save proposal.
- A separate unchecked save checkbox and purpose-separated signed candidate preview bind workflow/version/revision/hash/filename. Save requests queue metadata only; the existing scheduler produces the action asynchronously. The Web layer never creates an action ID, calls a tool or approves its own proposal. A link sends the user to the existing typed action confirmation surface.
- Controls display stages, fixed error explanations, queued versus verified state, source/candidate hashes, action IDs and verified note IDs. Pause/continue/cancel use CAS and durable receipts. Lost approvals return to explicit review; non-paused attention states offer Continue. Executing/uncertain writes and uncertain/pending drafts are read-only, with no edit/save/continue shortcut. Backend owns the corresponding authoritative rejection.
- Mutation feedback retains the accepted receipt for audit. When a later snapshot for that workflow has a higher version or a different terminal state, the feedback labels the receipt as historical and shows the current stage/version and verified note ID when present. A save-proposal response does not append a stale unconditional “waiting for scheduler” instruction.
- Unknown mutation responses retain the original operation/payload/request ID for exact retry. A confirmed receipt stays successful even if the subsequent real `loadSnapshot` call fails. Automatic refresh neither starts a model nor reads candidate bodies. It preserves unsaved editor contents while invalidating stale approval bindings.
- Closing the candidate clears its body; late read responses cannot reopen it. Reload starts with no restored private body or approval token. No browser persistent storage or HTML insertion is used.

## APIs and privacy

All routes are strict POST under `/api/note-workflows/`, with the existing exact Host/Origin/token validation, bounded headers and framing, strict JSON, five-second body deadline, fixed JSON errors and no-store responses. Candidate edit bodies are limited to 131072 wire bytes; other operations to 8192 bytes. No namespace/path selector is accepted.

| Operation | Exact input fields |
| --- | --- |
| `select` | workflow_id, source_note_id, request_id |
| `source-preview` | workflow_id, expected_version, request_id |
| `authorize` | workflow_id, expected_version, request_id, source_sha256, local_model, confirmed, confirmation_token |
| `candidate/read` | workflow_id, candidate_revision, request_id |
| `candidate/edit` | workflow_id, expected_version, request_id, filename, content |
| `save-proposal` | workflow_id, expected_version, request_id, candidate_revision, candidate_sha256, confirmed, confirmation_token |
| `pause` / `continue` / `cancel` | workflow_id, expected_version, request_id |

Mutation responses preserve `{operation,request_id,workflow}` from the repository. Read previews add signed summary/request/expiry fields. Candidate responses additionally include verified filename/content/hash and bounded workflow state/paused/error/execution metadata for read-only controls. No body appears in generic status or mutation receipts.

Snapshot adds `note_workflows`, a maximum of 50 metadata-only entries, stripped from unauthenticated HTTP responses in the same manner as private reminders. Existing public status clients retain their original route and 200 response. Neither source nor candidate bodies enter authenticated snapshots either.

Exact durable retries can reconcile their original receipt after signing TTL or Dashboard restart. The Web checks only the fixed `note-workflow-control:receipt:<request UUID>` namespace to allow repository reconciliation; the repository still verifies the canonical operation/payload and rejects changed requests.

Existing `/api/actions/decision` request fields and typed phrase remain unchanged. Dashboard permits only the existing generic safe goal IDs plus the exact `note-workflow:<canonical UUID>` form for approval/outcome projection, and supplies `workflow_repository` to `ActionApprovalService` for workflow-aware approval CAS. Generic goal form does not offer NOTE_WORKFLOW. Ordinary NOTE and desktop behavior are retained.

Private draft storage and retention are data-owner behavior: drafts reside outside the verified note catalog, remain content-bearing local files, and are not automatically deleted by closing the UI or cancelling a workflow. Dashboard has no draft deletion/rollback authority. Cleanup and uncertain-write reconciliation require a separate explicit task; closing/cancelling never claims to undo a file effect.

## Files and coordination

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/app.js`, `index.html`, `style.css`
- `tests/test_note_workflows_dashboard.py`, `tests/test_note_workflows_ui.cjs`
- This handoff.

Uses the data owner's `NoteWorkflowRepository`, `WorkflowError`, `WORKFLOW_ERROR_CODES`; runtime's `local_workflow_model_descriptor`; and existing notes/approval APIs. No changes were made to data/runtime/service/interface owners' files. Data owner's late scheduler-lease gate was reflected in disposable test fixtures, and `save_execution_status` is reflected in authenticated UI read-only behavior.

## Actual validation

- `python -m unittest tests.test_note_workflows_dashboard`: 3 tests passed. Real temporary verified source and private draft files exercise signed source grant, source/candidate body privacy, source authorization goal bridge, exact replay after restart/TTL, candidate read/edit/revision binding, asynchronous queue without note write, tampered draft rejection, strict raw HTTP auth/duplicate headers/framing/JSON/exact fields/body bounds, snapshot auth isolation and narrow workflow goal IDs.
- Three additional selected regressions passed together with those tests: old action decision binding/security/replay, explicit notes read security, and reminder route/private snapshot/no-poll-firing behavior (6 tests total in that invocation).
- `node tests/test_note_workflows_ui.cjs`: passed source selection versus explicit grant, complete literal candidate rendering, edit invalidation including DOM-only changes, readback of new revisions, async queue without action approval, CAS request retention, exact retry, known-success refresh isolation, preserved user edits, late-body clearing, and manual-only uncertain state handling.
- `node tests/test_reminders_ui.cjs` and `node tests/test_action_confirmation_ui.cjs`: passed prior reminder, desktop approval, chat/NOTE draft and note-reader behavior.
- `node --check autonomous_ai/dashboard_static/app.js`, `python -m py_compile autonomous_ai/dashboard.py tests/test_note_workflows_dashboard.py`, and scoped `git diff --check`: passed. Existing untracked-file status means tracked diff checks are supplemented by source review and behavioral checks.

## Remaining integration

Controller must review the complete runtime/data/approval bridge and run one real selected-note/local-summary workflow with an explicitly confirmed final new-note action, independent readback and restart. This module's disposable tests do not claim live workflow acceptance or completion of Stage 2. No fresh production summary, save approval, service restart or historical uncertain-action replay was performed here.

## Controller UI receipt correction — 2026-11-03

- Scope: corrected stale Dashboard feedback when a persisted save-proposal receipt says `awaiting_save_approval` but a later snapshot reports a newer or terminal workflow state. The original receipt remains visible and is explicitly labeled historical; current state/version and verified note ID are shown. No backend contract, approval behavior, or workflow data changed.
- Modified files: `autonomous_ai/dashboard_static/app.js`, `tests/test_note_workflows_ui.cjs`, this handoff only.
- Interface and cross-module impact: none; presentation-only projection of the existing mutation receipt and workflow snapshot.
- Verification actually run: `node tests/test_note_workflows_ui.cjs` passed; `node --check autonomous_ai/dashboard_static/app.js` passed.
- Known issues: this focused UI harness verifies receipt wording/state projection only; it does not exercise a live browser session or service. Real Web acceptance remains the separate controller step above.
- Decisions needing approval: none within this bounded UI task.
- Recommended next step: controller may proceed with the already planned real Web M22 workflow and verify this historical/current feedback against the live workflow.
