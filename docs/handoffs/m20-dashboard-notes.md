# M20 Dashboard — explicit note tasks and verified note reading

Date: 2026-11-02. Scope: original `aiproject` only, approved by `docs/project/M20_NOTES_APPROVAL.md`.

## Delivered

- Goal form supports `note`. Composer and user messages have an explicit “保存为笔记任务草案” button. It copies the exact user instruction into the existing editable goal form, clears stale confirmation, preserves the edited-form overwrite prompt, and requires the existing signed preview/confirmation. Assistant messages do not offer this action; chat consent is never action approval.
- Pending actions support only the two approved tools via the runtime owner's shared `validate_action_projection`. Existing Dashboard desktop fingerprint restrictions remain. Note cards show filename, fixed `project_notes`/`notes/` location, directory digest, content character count and SHA256; no raw action content.
- Existing typed action confirmation, exact binding checks, idempotent receipts and unknown-request handling are reused. Accepted approval remains distinct from verified execution. Notes have no foreground-window waiting instructions.
- Snapshot adds `notes`: at most 50 repository-verified metadata entries. File bodies do not enter snapshots. Existing goal IDs/statuses and note metadata remain queryable after store reopening.
- `POST /api/notes/read` accepts exactly `{note_id}` with a canonical UUID. It reuses strict Host/Origin/token, bounded header parsing, duplicate-header/framing checks, strict JSON and the five-second body deadline. Repository authorization is a known verified note record plus current confined-file digest/size verification. No create endpoint or direct tool execution was added.
- Explicit note reads return body only in that read response, with no-store headers. The UI uses `textContent`, clears body on close/failure, and ignores stale responses. No browser persistent storage is used. Malformed note request errors return bounded fixed JSON rather than echoing request fragments.

## Files

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/style.css`
- `tests/test_dashboard.py`
- `tests/test_action_confirmation_ui.cjs`
- This handoff.

## Interfaces and dependencies

- Imports `validate_action_projection(tool_name, value)` from runtime owner, and `NotesRepository`, `NoteError`, `NOTE_ERROR_CODES` from notes owner.
- Snapshot additive key `notes`; note outcome rows additionally carry the validated `safe_projection`. Existing desktop outcome shape is preserved.
- New read route success: `{ok:true,result:{note_id,filename,content,content_sha256,verified:true}}`. Fixed note errors map unknown IDs to 404, integrity/path/metadata failures to 409, unexpected unavailability to 503. Auth failures 403; invalid JSON/framing/schema 400; oversize 413; wrong method 405.
- User-authored goal titles still persist normally under the goal contract and can contain note instructions/content. Only note tool raw arguments/content are excluded from action projections/snapshots; the actual note file intentionally stores body.

## Actual verification

Focused Python invocation used these seven `tests.test_dashboard.DashboardTests` methods (all passed together):

1. `test_notes_catalog_reopens_verified_metadata_without_content`
2. `test_notes_read_raw_http_auth_exact_body_known_id_and_file_verification`
3. `test_note_goal_signed_confirmation_and_note_approval_do_not_create_files`
4. `test_snapshot_exposes_only_bounded_safe_pending_action_approval_projection`
5. `test_snapshot_projects_recent_action_outcomes_with_fixed_safe_fields`
6. `test_action_approval_decision_raw_http_security_binding_replay_and_deny`
7. `test_action_approval_ui_is_text_only_and_requires_inline_confirmation`

Command prefix: `python -m unittest tests.test_dashboard.DashboardTests.<method> ...`. Real temporary files/store reopen and temporary HTTP listeners are test fixtures; no project service was started and no real user action was approved.

- `node tests/test_action_confirmation_ui.cjs`: passed existing inline confirmation/binding/double-submit and chat draft cases, plus NOTE draft defaults/user-only actions and explicit authenticated read/literal text/clear-on-close/failure/late-response behavior.
- `node --check autonomous_ai/dashboard_static/app.js`: passed.
- `python -m py_compile autonomous_ai/dashboard.py tests/test_dashboard.py`: passed.
- `git diff --check -- autonomous_ai/dashboard.py autonomous_ai/dashboard_static tests/test_dashboard.py tests/test_action_confirmation_ui.cjs`: passed (these pre-existing untracked files are not represented by the tracked diff, so source review and compilation supplement it).

During focused development, request-tool mismatch initially returned 400 rather than the existing 409; restored the old mismatch/receipt path and regression passed. A malformed oversized-header case exposed an unnecessary disabled-log call accessing an unset request line; removed that no-op call and the malformed-request privacy check passed.

## Limitations, impact and next step

- This delivers only the Dashboard portion of M20. Runtime/tool integration and one explicit local-model/Web acceptance are controller-owned; not claimed complete here.
- No deployment/restart, persistent service changes, actual user note creation, live desktop approval, or historical uncertain action replay was performed.
- No additional architecture approval requested. The controller should record the additive snapshot/read API in its integration documentation, run cross-module creation/reopen acceptance, then arrange a fresh explicit user-confirmed Web note flow.
