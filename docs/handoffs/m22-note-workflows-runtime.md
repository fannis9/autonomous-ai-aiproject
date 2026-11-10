# M22 runtime and approval bridge review handoff

Date: 2026-11-03

## Goal and scope

Review and complete the bounded 02 runtime/approval integration for the controller-approved M22 fixed note-summary workflow. Scope covered `autonomous_ai/note_workflow_runner.py`, `action_approval.py`, `runtime.py`, `goals.py`, `__main__.py`, and the runtime/approval/workflow focused tests. No production service or database was started. `note_workflows.py`, Dashboard files, and model transport code were not modified.

## Review conclusions and changes

- **Decision CAS:** `ActionApprovalService.decide()` now validates and includes the current NOTE_WORKFLOW snapshot in the same `expected_states` transaction for both approve and deny. The existing approve race test and new deny race test pause the workflow after the guard read but before the transaction and prove the action proposal remains pending when the snapshot changed.
- **Claim and file-effect boundary:** The existing claim transaction includes the workflow snapshot. `begin_execution()` re-reads the source/candidate/action binding, checks it against the current workflow snapshot, and atomically changes `save_execution_status` to `executing` with the proposal's `executing` transition. The note tool is called only after this transaction. Candidate edits are rejected while execution is `executing` or `uncertain`.
- **Lost volatile approval after restart:** A fresh scheduler-process approval service cannot restore exact note arguments. The old proposal becomes `unexecutable` and the workflow moves to `workflow_approval_lost` attention. Continue returns the verified draft to `candidate_ready`, clears the old workflow action/save request and keeps the goal non-runnable. Continue alone creates no proposal. A separate fresh save request produces a new action ID and requires a new approval. `test_lost_approval_requires_new_preview_request_and_new_action` exercises this path. A previously claimed action remains uncertain/manual reconciliation and is never reproposed.
- **Frozen execution to `saved_verified`:** The concern that execution freeze blocks the verified readback was not reproduced and required no code change. `execution_guard_update()` changes only `save_execution_status` to `executing`; it leaves workflow state `awaiting_save_approval` and `save_requested` true. `current_save_binding()` requires those state/request fields but has no `save_execution_status == idle` condition. `saved_verified_checked()` therefore revalidates source/candidate, independently reads the newly created note, then commits `saved_verified` and `save_execution_status="verified"`. `test_generate_preview_approve_write_and_verify_without_generic_context` verifies the whole path. A new `test_saved_verified_survives_runner_reconstruction_after_execution_freeze` confirms the terminal state survives reconstructed workflow repository/runtime/approval/runner objects without a second write or model call.
- **Model input adjacent to lease:** Production `_local_model(..., cancel_check=...)` places `WorkflowGuardedModel` inside `SerializedModel`. `SerializedModel.generate()` acquires its model lease before calling the guard; the guard immediately checks lifecycle, scheduler owner/lease/control, generation claim and source hash by re-reading the authorized note before forwarding the request. The runner supplies only the fixed instruction and that one authorized source body. `test_changed_source_while_waiting_for_model_lease_is_not_sent` verifies a changed source is not sent.
- **Existing scheduler dispatch:** The production `autonomy-run` scheduler worker routes `GoalKind.NOTE_WORKFLOW` to `workflow_runner.run()` and all other goals to the existing `AgentRuntime`. No second workflow worker was added. Generic `AgentRuntime` returns `workflow_dispatch_required` for a workflow goal as a fail-closed guard. `GoalManager.build_note_workflow_state()` supplies the fixed deterministic goal record used by the repository's atomic workflow/goal creation.

## DENY atomic cancellation

The controller approved valid save DENY to cancel the fixed workflow and associated goal together, retain the private draft, and create no note. `NoteWorkflowRepository.denial_guard_update(workflow_id, action_id)` returns the current workflow snapshot and a cancelled raw record without committing it. `ActionApprovalService.decide("deny")` includes that snapshot in the same `expected_states` transaction as the proposal, goal, and decision receipt, and includes the raw workflow cancellation record in `state_updates`. It verifies the DENY helper returned the same snapshot observed by the workflow binding guard. A stale workflow/action, changed snapshot, or non-idle execution status fails before state changes; no separate write or approval replay is introduced. `test_valid_denial_atomically_cancels_workflow_and_goal_without_note_effect` covers the successful path, while the deny snapshot race test confirms a stale decision leaves the pending proposal and workflow unchanged.

The private draft is retained for inspection by the data repository contract; cleanup remains manual and outside this task. This is distinct from the 08 execution-freeze concern above: the saved note verification/readback path succeeds while the freeze is active and after runner reconstruction.

## Modified files and interface impact

- `autonomous_ai/action_approval.py`: NOTE_WORKFLOW DENY now includes the data-owned workflow cancellation update and snapshot in the same decision CAS; approve retains the workflow snapshot guard.
- `tests/test_note_workflow_runner.py`: deny decision CAS race, atomic denial cancellation/no-effect, and verified terminal recovery after runner reconstruction.
- This handoff.

Runtime now depends on the data-owned `denial_guard_update(workflow_id, action_id) -> (snapshot, cancelled_record)` helper. No goal schema, SQLite schema, Dashboard contract, or model interface changed. The M22 workflow action remains restricted to the existing `workspace_create_note` tool and the existing scheduler-process volatile argument vault.

## Verification

Compilation passed:

`python -m py_compile autonomous_ai/note_workflow_runner.py autonomous_ai/action_approval.py autonomous_ai/runtime.py autonomous_ai/goals.py autonomous_ai/__main__.py tests/test_note_workflow_runner.py tests/test_action_approval.py tests/test_runtime.py tests/test_goals.py`

Focused tests passed 93/93 in 6.257s:

`python -m unittest tests.test_note_workflow_runner tests.test_note_workflows tests.test_action_approval tests.test_runtime tests.test_scheduler tests.test_goals -q`

Both commands used `TEMP` and `TMP` pointed at the repository root because the default Windows user Temp ancestor could not be opened by the notes repository's safe-path checker in this managed environment. The first unmodified-temp attempt failed in test setup before reaching M22 assertions; the bounded single-test rerun and final focused suite passed with the repository-local temporary root. `git diff --check` passed (Git emitted existing LF-to-CRLF normalization warnings). No full suite was run.

## Known issues and decisions

- The private candidate draft remains retained after DENY; deletion/retention policy is not implemented by this runtime task.
- No real local model/Web execution or actual note write was performed. The tests use temporary directories and fixture collaborators only.
- M22 still requires the controller's cross-module interface review and fresh real-Web acceptance with a separately confirmed new-note action.

## Recommended next step

Have 08 review the valid and stale DENY paths against the now-shared data helper. Preserve uncertain action IDs and never replay them.

## Follow-up: authorized workflow goal listing

The controller's M22 integration review found that `GoalManager.list()` excluded `goal:note-workflow:<uuid>` because it counted colons and accepted only single-segment goal keys. `get()` could still load the record, so the persisted source-authorized workflow stayed pending while the persistent scheduler reported no runnable goals.

`GoalManager.list()` now admits the extra namespace segment only when the suffix is a canonical UUID, the stored kind is `note_workflow`, and the stored `goal_id` exactly matches `note-workflow:<uuid>`. Ordinary single-segment goals retain existing behavior; arbitrary nested keys and dashboard receipt keys remain excluded. The goal-list test covers canonical inclusion plus malformed UUID, uppercase UUID, mismatched ID, extra nested segment, and receipt namespace exclusions. The scheduler test creates and authorizes a workflow through `NoteWorkflowRepository`, then runs the real `PersistentGoalScheduler` and confirms it dispatches that workflow goal.

Follow-up files changed: `autonomous_ai/goals.py`, `tests/test_goals.py`, and `tests/test_scheduler.py`; no public interface or persistence schema changed. Verification used the bundled Python with `TEMP` and `TMP` set to the repository root:

`python -m py_compile autonomous_ai/goals.py tests/test_goals.py tests/test_scheduler.py` — passed.

`python -m unittest tests.test_goals tests.test_scheduler -q` — **23 tests passed** in 1.063s.

`git diff --check` — passed (Git emitted existing LF-to-CRLF normalization warnings). No production database or service was accessed.

Recommended next step: controller reruns its authorized M22 workflow against the intended service after review; this task did not start, stop, or restart it.
