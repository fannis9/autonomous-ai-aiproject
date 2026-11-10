# Handoff: M22 Note Workflow Data Review

- Date: 2026-11-03 (Asia/Shanghai)
- Owner/module: 03 — Notes/data workflow repository
- Status: delivered; focused data and approved runner acceptance tests pass

## Goal and scope

Review the M22 note-summary repository and focused tests for scheduler lease/CAS boundaries, draft uncertainty, save execution freeze, lost-approval recovery, and draft retention. Make only data-module/test repairs and this handoff. No production database, service, model, or external note workspace was used.

## Modified files

- `autonomous_ai/note_workflows.py` — pause, cancel, and continue now all reject while save execution is `executing` or `uncertain`. This prevents a control-state write from invalidating the atomic execution snapshot or terminating a workflow before a possibly completed effect can be reconciled.
- `tests/test_note_workflows.py` — extends the execution-freeze test to cover pause/cancel while executing and while uncertain; adds a final-publish race where scheduler ownership changes after the private draft file lands.
- `docs/handoffs/m22-note-workflows-data.md` — this handoff.

All other existing staged, unstaged, and untracked work was preserved.

## Interface changes

No method signature, database schema, event payload contract, or cross-module API changed. The existing workflow control transition contract is tightened to reject pause/cancel as well as continue while a save action is executing or uncertain. This implements the M22 freeze/reconciliation boundary.

## CAS and safety review

- **Generation claim:** `claim_generation` checks parent autonomy run/control/lease and scheduler run/control/lease snapshots. `_commit` submits those snapshots as `expected_states` and passes both parent and scheduler leases as `fresh_leases`, so versions, owner/run IDs, and expiry are checked inside the same SQLite transaction that commits the claim and increments the attempt count.
- **Draft preparation:** `write_candidate_checked` commits `draft_prepared` with the current workflow snapshot, parent/scheduler state snapshots, the draft-attempt receipt, and fresh lease checks. It then writes the exclusive private draft and reads it back. Final candidate publication performs another workflow/scheduler snapshot CAS and fresh parent/scheduler lease check. If lease ownership changes after the file is on disk but before final publish, the CAS fails; the workflow becomes `needs_attention` with `draft_status=uncertain`, the file remains private, and retry is rejected. The new regression test forces this exact takeover window.
- **Save execution freeze:** `execution_guard_update` returns the current workflow snapshot and `executing` update for the runtime's atomic approval-claim/begin-execution transaction. Candidate edits are rejected by `write_candidate_checked` while execution is `executing` or `uncertain`. Pause, cancel, and continue now also reject in those states, avoiding a control transition that would invalidate the execution snapshot or make verified completion impossible.
- **Approval denial:** `denial_guard_update(workflow_id, action_id)` is a pure data-side guard. It verifies the current source/candidate binding, exact pending action binding, `awaiting_save_approval` state, unpaused state, and idle execution status, then returns `(workflow_snapshot, cancelled_workflow_record)` without writing state. The approval decision transaction can include the workflow record and `_goal_update(cancelled_workflow_record)` alongside its existing goal/proposal/receipt changes. The snapshot ensures concurrent edits or status changes make that transaction fail; the retained action and private draft remain available for audit, while `save_requested` is cleared and no note is created. A stale or mismatched action fails the guard before a decision commit.
- **Verification after execution:** `saved_verified_checked` uses `current_save_binding` to verify the still-bound approval state, action ID, source, candidate and independent note readback. It does not require `save_execution_status == idle`; requiring idle here would block the legitimate `executing → verified` path. The specified runner acceptance test passed and asserts `workflow_saved_verified` and a completed goal after execution.
- **Uncertain and lost approval:** uncertain save/draft states cannot be edited or requeued. A lost approval returns to candidate review with the old action and save request cleared; the goal remains `awaiting_confirmation`. A new confirmed `prepare_save_checked` call creates a fresh save request and wakes the goal. The focused test verifies that continue alone does not wake the save action and the old action cannot be rebound.

## Draft retention and cleanup limitations

Candidate bodies are stored as UTF-8 files in the fixed sibling directory `note_workflow_drafts`, not in SQLite state/events or the verified note catalog. Tests verify drafts survive repository/database reopen and are retained after cancellation or uncertain writes. There is no automatic retention policy or repository cleanup API. Manual filesystem deletion can leave metadata pointing at a missing candidate; do not remove drafts for executing or uncertain actions. Cleanup must be an operator decision after the action is independently reconciled and the workflow state is no longer relying on that draft. File deletion does not claim secure erasure.

## Verification performed

The default Windows temporary directory was rejected by the note path guard during an initial focused-test attempt (`notes_unavailable` in fixture setup). The same disposable tests then passed with Python's temporary root pointed to the repository's existing `work` directory; no application or production data was touched.

- Focused data tests, using the bundled Python 3.12 interpreter with the temp-root override: **20 tests passed** in 1.656 seconds, including both denial-guard cases.
- Exact approved runner path `test_generate_preview_approve_write_and_verify_without_generic_context`, using the same temp-root override: **1 test passed** in 0.190 seconds. It exercises model preview, approval, note write/readback, `saved_verified_checked`, and goal completion.
- `git diff --check`: completed with exit code 0 and no whitespace errors. Git emitted line-ending conversion warnings for pre-existing tracked files.
- No full suite was run.

## Known issues and limitations

- The final draft is a filesystem effect and cannot share a physical transaction with SQLite. The implementation uses a durable `prepared` record and final CAS; a race leaves a retained private file in `uncertain` rather than publishing a candidate or retrying.
- Manual reconciliation/cleanup of uncertain filesystem effects is intentionally outside this data slice; no automated deletion or replay is available.
- Tests use disposable SQLite/filesystem fixtures and a focused fake/model runner. They do not prove a production workflow, real local-model behavior, or Dashboard deployment.

## Cross-module impact

The repository remains within the M22 data-module ownership boundary. The runner acceptance test was run read-only with respect to production; no runtime, scheduler, approval, Dashboard, or notes implementation file was edited. The data module supplies both the execution guard snapshot used by the existing approval/runtime transaction and the pure denial update for inclusion in the approved decision CAS.

## Decisions requiring approval

None for this bounded task. Any automated draft retention or uncertain-effect reconciliation policy requires a separate controller-approved task.

## Recommended next step

Review the two-file safety repair and the lease-takeover regression. Continue with the independently authorized M22 runtime or Dashboard work only after the data contract review is accepted.
