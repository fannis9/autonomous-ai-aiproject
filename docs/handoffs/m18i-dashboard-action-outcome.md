# Handoff: M18I Dashboard action outcome visibility

- Date: 2026-11-02
- Owner/module: 09 — Dashboard
- Status: delivered

## Goal and scope

Show current/recent runtime action outcomes after approval, including the bounded foreground wait, verified completion, uncertainty/manual review, and proven pre-execution unexecutable state. Keep approval receipt separate from execution result. Preserve the page-inline M18G typed confirmation flow. No service was started and no desktop action was approved or performed.

## Modified files

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/style.css`
- `tests/test_dashboard.py`
- `docs/handoffs/m18i-dashboard-action-outcome.md`

`tests/test_action_confirmation_ui.cjs` was run but not modified; its existing inline-confirmation behavior remains intact.

## Interface changes

`GET /api/snapshot` adds `recent_action_outcomes`, capped at 50. A row is emitted only when the `runtime:<goal_id>` checkpoint and its durable `action-approval:<action_id>` proposal agree on goal/action/tool/argument digest and the proposal has an exactly validated desktop safe projection. The fixed row fields are:

- IDs and fixed tool/status/decision status: `goal_id`, `action_id`, `tool`, `status`, `decision_status`.
- Digests and approved target identity: `arguments_sha256`, optional `result_sha256`, and the approved `window_fingerprint`.
- Fixed allowlisted `error_code` and optional timestamps: `wait_started_at`, `wait_deadline_at`, `occurred_at`.

The projector accepts the runtime's `waiting_started_at` and `waiting_deadline_at` fields and emits the stable names above. It reads no selector, value, observation, exception message, or runtime response body. The foreground-wait error allowlist includes `foreground_wait_failed` and `foreground_wait_unavailable` alongside the fixed helper and pre-execution codes.

The action approvals page now has a separate “current/recent action status” panel. It prompts the user to return the approved target window within 20 seconds, states that the Dashboard will not focus it, and says final foreground revalidation still occurs before execution. `uncertain` explicitly requires manual review and says not to retry. `approval_unexecutable` says the action did not enter execution and requires a fresh proposal/approval. Verified success is shown only for `verified` / `verified_recovered`. An accepted approval receipt is labelled as approval recorded with execution status shown separately; it is never presented as action success.

The existing inline confirmation form, exact phrase check, cancel behavior, and single-submit guard were retained. No control route or approval semantics changed.

## Privacy and safety boundary

The snapshot exposes only closed statuses, canonical IDs, fixed tool name, lowercase SHA-256 hashes, approved window fingerprint, fixed error codes, and validated UTC timestamps. Raw action arguments/value, Automation ID/name/selector, observation text, error/exception prose, and model response text remain omitted. Rendering uses text nodes. Uncertain results remain non-retryable and are presented for human review.

## Verification performed

- `python -m unittest tests.test_dashboard.DashboardTests.test_snapshot_projects_recent_action_outcomes_with_fixed_safe_fields tests.test_dashboard.DashboardTests.test_action_approval_ui_is_text_only_and_requires_inline_confirmation tests.test_dashboard.DashboardTests.test_action_approval_decision_raw_http_security_binding_replay_and_deny tests.test_dashboard.DashboardTests.test_snapshot_exposes_only_bounded_safe_pending_action_approval_projection -v` — **PASS**, 4 tests in 1.075s.
- `node tests/test_action_confirmation_ui.cjs` — **PASS**, inline approval open/mismatch/cancel/deny/exact binding/double-submit checks.
- `node --check autonomous_ai/dashboard_static/app.js` — **PASS**.
- `python -m py_compile autonomous_ai/dashboard.py tests/test_dashboard.py` — **PASS**.
- `git diff --check` and trailing-whitespace check on authorized paths — **PASS**.

No full suite was run. No live service, browser, or desktop interaction was used.

## Known issues and limitations

- Waiting fields are optional in the projection to remain compatible with older runtime checkpoints; when absent, the UI omits those times.
- The status view is a snapshot of the latest persisted `last_action` for each goal, capped at 50 rows. It does not create a separate action history.
- A durable `verified` status is the runtime's independent verification result. The Dashboard does not independently inspect or verify the desktop.

## Cross-module impact

This Dashboard consumes the existing M18I runtime checkpoint and M18B proposal projection. No runtime, action approval, desktop, interface document, or persistence behavior was changed. Current runtime field names `waiting_started_at` and `waiting_deadline_at` were verified read-only in `autonomous_ai/runtime.py`.

## Decisions needing approval

None for the approved safe Dashboard projection. Any expanded statuses, new error codes, or raw control/action detail requires a separate review.

## Recommended next step

Review the page against a later separately authorized M18I run after the target-window wait implementation has passed its module/runtime acceptance checks. Keep any real desktop action under fresh explicit confirmation.

## Saveable summary

M18I Dashboard integration adds a bounded `recent_action_outcomes` safe projection and a distinct UI panel for action execution status. It distinguishes waiting for foreground, verified, uncertain/manual-review, and pre-execution unexecutable outcomes; approved receipts no longer look like execution success. It shows only IDs, hashes, approved fingerprint, allowlisted codes, and safe timestamps, including the runtime's 20-second wait times. The existing M18G inline confirmation flow is preserved. Four focused Dashboard tests, the existing CJS confirmation behavior test, Python compilation, JavaScript syntax, and diff/whitespace checks passed. No service or desktop was operated.
