# M21 Dashboard — explicit reminders and todos

Date: 2026-11-03. Approved scope: `docs/project/M21_REMINDERS_APPROVAL.md`. Original `aiproject` only. No services restarted and no live workflow/action changed.

## Delivered

- Explicit title and optional local datetime form. Blank time means an undated todo. Browser converts a supplied local time into an aware UTC instant; signed preview displays literal title, local time with numeric UTC offset, UTC instant, request ID and 60-second expiry. Form edits clear confirmation. Creation requires the checkbox and explicit confirm button.
- POST-only `/api/reminders/preview`, `/create`, `/cancel`, `/acknowledge`. All use existing strict Host/Origin/token validation, bounded request/header parsing, duplicate/framing checks, strict JSON, bounded body/deadline and fixed JSON errors. Preview performs no storage mutation, including no database creation.
- Create is bound to signed purpose `reminder_create`, canonical request ID and normalized exact reminder fields. The existing signer/TTL verifier is reused with explicit purpose separation from `goal_create`. Changed title/ID/request/token or expiry fails. An existing durable receipt delegates to repository exact-payload reconciliation, preserving a successful retry after due/TTL expiry or server restart; it cannot create a new record or accept changed payload.
- Cancel/ack controls capture reminder ID/version/status from the rendered row and submit fresh canonical request IDs. Terminal rows expose no mutation. Dated scheduled reminders cannot be acknowledged before firing; undated scheduled todos can be completed. Durable receipt feedback distinguishes local inbox delivery from user acknowledgement.
- Network/server uncertainty retains the identical payload/request ID for retry and blocks new mutations, rather than making a duplicate reminder. Double submission is blocked. Browser storage is not used.
- Bounded snapshot list, at most 50 records. Reminder titles render using textContent. Page polling never calls `fire_due`, the model, desktop APIs or OS notifications.
- Reminder worker projection contains only whitelisted state/parent/check/count metadata. Historical `running` rows are shown unavailable unless the current matching running parent, owner/lease/control and recent check support availability. UI also checks freshness and explicitly explains stopped/paused/offline delays and that closing the browser alone does not stop a running worker.

## HTTP contracts

- Preview exact fields: `{request_id, reminder_id, title, due_at}`.
- Preview result: `{request_id, summary:{reminder_id,title,due_at}, due_local, issued_at, expires_at, confirmation_token}`. Dates are normalized UTC plus server-local aware display metadata; browser preview additionally shows its own local numeric offset.
- Create adds exact `{confirmed:true, confirmation_token}` to the preview input fields.
- Cancel/acknowledge exact fields: `{request_id, reminder_id, expected_version, expected_status}`.
- Mutation result uses backend contract `{operation,request_id,reminder:<versioned public view>}` in `{ok:true,result:...}`. Errors are closed fixed codes; no raw titles/exception strings/paths in errors or worker state.
- Snapshot adds `reminders` and `reminder_worker`. With controller approval, the existing public snapshot keeps its old fields but strips the new `reminders` list unless strict Host/token and optional same-origin Origin checks pass. Front-end refresh now sends the control token. Counts/status-only worker metadata remains public. Invalid/duplicate auth headers never reveal titles; old unauthenticated status clients still receive 200.

## Modified files and dependency impact

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/app.js`, `index.html`, `style.css`
- `tests/test_reminders_dashboard.py`, `tests/test_reminders_ui.cjs`
- This handoff.

Uses backend `ReminderRepository`, `ReminderError`, `REMINDER_ERROR_CODES`, `validate_reminder_creation`. No backend/lifecycle/interface files edited. Existing M20 note and desktop action behavior preserved; lifecycle worker whitelist additionally permits the approved `reminders` worker. User reminder titles intentionally persist under this approved record contract, unlike raw event/worker diagnostics.

## Actual checks

- `python -m unittest tests.test_reminders_dashboard`: 3 tests passed. Covers pure preview, aware normalization/signature binding/TTL, exact retry after reopening/expiry, undated todo CAS acknowledgement, receipts/conflicts, no titles in events, raw HTTP auth/framing/strict JSON/exact fields/bounds, private/public snapshot split, polling without firing, cancellation, and bounded live/stale worker projection.
- Additional selected regressions passed: `tests.test_dashboard.DashboardTests.test_note_goal_signed_confirmation_and_note_approval_do_not_create_files`, `test_notes_read_raw_http_auth_exact_body_known_id_and_file_verification`, `test_action_approval_decision_raw_http_security_binding_replay_and_deny`, `test_goal_create_requires_summary_confirmation_and_rejects_stale_token_without_writes`, `test_server_confirmation_token_ttl_binding_forgery_and_safe_replay`.
- `node tests/test_reminders_ui.cjs`: passed explicit preview/confirmation, local offset/UTC labels, literal title rendering, todo/inbox control eligibility, captured CAS binding, unknown exact retry, double-submit, and stale/paused worker behavior.
- `node tests/test_action_confirmation_ui.cjs`: prior inline approvals, chat/NOTE drafts and explicit note reader behavior passed.
- `node --check autonomous_ai/dashboard_static/app.js`, `python -m py_compile autonomous_ai/dashboard.py tests/test_reminders_dashboard.py`, and scoped `git diff --check`: passed. Most affected files were already untracked, so tracked diff checks are supplemented by source review/compilation/behavior tests.

Initial test-only assumptions about sqlite Row serialization and JSON key order were corrected to compare stored payload strings and parsed receipt values; no production failure remained in focused checks.

## Remaining work

The controller owns service assembly/restart and real reminder acceptance after the current M20 note acceptance. No real user reminder was created, no OS/cloud notifications sent, no actual action approved and no historical uncertain action replayed by this task. Web production acceptance is not claimed. No further architecture decision requested; record additive API details during controller integration.

## Live integration correction

Controller live acceptance found that successful creation committed its durable receipt but the UI then called nonexistent `refresh(true)`, caught that ReferenceError and incorrectly labelled known success unknown. Corrected the call to the actual `loadSnapshot(true)` entrypoint and separated post-commit refresh from mutation-result handling. Once a matching receipt is confirmed, refresh failures preserve success and only report stale-list feedback. No production record, acknowledgement, cancellation or service process was touched by this fix.

The Node fixture now uses/checks the real `loadSnapshot` entrypoint name, rather than masking the problem with a nonexistent `refresh` stub. Added a behavior case where a matching successful receipt is followed by a failing status refresh: success stays visible, no unknown-result wording or retry is introduced. `node tests/test_reminders_ui.cjs`, `node tests/test_action_confirmation_ui.cjs`, and JS syntax checks passed after the correction. Controller owns live acceptance records, including the one real reminder already committed; do not create a duplicate for this UI defect.
