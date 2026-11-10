# M23 controller integration — live gate pending

## Goal and scope

Integrate the approved single-file `.txt`/`.md` summary workflow and prepare one meaningful real source for bounded Web acceptance. This handoff does not claim M23 or Stage 2 acceptance.

## Integrated implementation

- Private uploaded-source staging, exact descriptor/revision binding, Windows ACL fail-closed checks and M22 compatibility are implemented in `autonomous_ai/note_workflow_sources.py` and `autonomous_ai/note_workflows.py`.
- Local-only live context preflight is implemented in `autonomous_ai/models.py`.
- Scheduler generation, approval CAS and no-replay handling are integrated in `autonomous_ai/note_workflow_runner.py`, `autonomous_ai/action_approval.py` and `autonomous_ai/__main__.py`.
- The Dashboard import, full-source preview, explicit read authorization and separate candidate/save flow are implemented in `autonomous_ai/dashboard.py` and `autonomous_ai/dashboard_static/`.

## Verification completed

The controller ran the combined focused gate:

```text
python -m unittest tests.test_note_workflows tests.test_note_workflow_runner tests.test_note_workflows_dashboard tests.test_action_approval tests.test_models tests.test_goals tests.test_scheduler -q
Ran 112 tests in 19.732s — OK
```

The controller also observed passing M23 UI checks, JavaScript syntax checks, Python compilation and `git diff --check` apart from expected CRLF warnings. Before any production M23 source was staged, `PrivateWorkflowFiles.guard(create=True)` successfully hardened and verified both `data/note_workflow_drafts` and `data/note_workflow_sources`; `icacls` showed only the current user, SYSTEM and Administrators with full control.

## Real source staged, not authorized

On 2026-11-03 the controller staged this non-sensitive project document through the production data interface and opened its full Dashboard preview:

- workflow: `8994b0da-5b24-432f-950e-8d2d1c2a8fef`
- source: `PRODUCT_STAGES.md`
- original bytes: `5192`
- decoded characters: `5178`
- SHA256: `dbb96113967d3f31c14f932398f16a655760ff301b783159101ca9acd83a5f2f`
- state/version: `source_selected` / `2`
- local model shown by Web: `Qwen3-8B-Q4_K_M.gguf`
- authorization: absent (`source_authorized_at` is null)

The full body and retention notice were visibly rendered in Web. The read-authorization checkbox remained unchecked and the authorization button was not invoked. The source bytes therefore have not been sent to the local model, no candidate exists and no note write has been proposed.

## Runtime state

At this checkpoint the local Qwen server, Dashboard and autonomy runtime were running. The scheduler was idle with zero eligible goals. The historical uncertain desktop action remained blocked and was not replayed.

## Remaining live acceptance

1. Obtain explicit user authorization for the exact source digest and local model above.
2. Reopen a fresh expiring Web preview, bind the authorization and let the scheduler generate one candidate.
3. Display the full candidate and obtain a separate user approval for the exact output note write.
4. Approve only that action, independently re-read the saved note, restart the relevant services and prove no duplicate effect.
5. Update `INTERFACES.md`, `STATUS.md` and `PRODUCT_STAGES.md` only to the scope established by the observed result.

## Cross-module impact and known limits

The M22 verified-note workflow remains backward compatible. M23 is one fixed local uploaded-file workflow, not a directory browser, batch organizer, cloud route or general file agent. Staged source retention has no cleanup policy yet. Even a successful live run advances only Stage 2's first item; it does not complete the whole stage.
