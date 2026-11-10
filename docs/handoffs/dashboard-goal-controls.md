# Dashboard Goal Controls Handoff

> **Status update (Phase 2c):** lifecycle pause/resume/stop are now integrated through the ACCEPTed checked seam; see [dashboard-lifecycle-controls.md](dashboard-lifecycle-controls.md). The lifecycle-denied statements below describe the Phase 2b handoff state and are superseded for those three actions only.

## Scope and status

Dashboard Phase 2b implements the accepted GoalManager checked seam only. Goal creation, pause, cancellation, and due wake are available through the local dashboard control route. Goal creation requires a server-signed, 60-second confirmation bound to a canonical request UUID and a SHA-256 digest of all normalized create fields, plus explicit browser confirmation. A read-only action can look up a canonical request UUID in the fixed durable dashboard-goal receipt namespace and report the current goal status/version. Lifecycle/autonomy controls remain denied server-side; the lifecycle seam is not integrated by this handoff.

No goal store, autonomy, lifecycle, interface contract, project plan, or other domain implementation was changed as part of this dashboard work.

## Files in scope

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/style.css`
- `autonomous_ai/dashboard_static/styles.css`
- `tests/test_dashboard.py`
- `docs/handoffs/dashboard-goal-controls.md`

The worktree already contained unrelated staged, modified, and untracked files. They were preserved. `docs/project/INTERFACES.md` was consulted but not edited.

## Goal control interface

The POST `/api/action` route accepts only the checked goal actions:

- `goal_create`: requires a canonical request UUID and the complete create payload. The dashboard enforces goal ID syntax/length, title length, fixed goal kinds, priority 0–100, cycle budget 1–10, tool-call budget 0–5, and an optional timezone-aware deadline between 5 minutes and 30 days. It calls `GoalManager.create_checked`.
- `goal_pause`: requires request UUID plus exact expected goal version and status. It calls `pause_checked`.
- `goal_cancel`: requires the same preconditions and exact typed text `CANCEL goal <goal_id>`. It calls `cancel_checked`.
- `goal_wake`: requires the same preconditions and exact typed text `WAKE goal <goal_id>`. UI offers it only for a waiting goal with a due wake time; the domain checked method remains authoritative and rejects an early or unscheduled wake.

`goal_create_preview` accepts exactly the create fields plus `action` and canonical `request_id`. It validates and normalizes the fields and returns the complete normalized summary, `issued_at`, `expires_at`, and a signed confirmation token. The token is HMAC-SHA256 signed with a random per-dashboard-service key that is never returned. Its claims bind the goal-create purpose, canonical request UUID, SHA-256 digest of the full normalized summary, issue/expiry timestamps, and a random nonce. The validity interval is exactly 60 seconds. The UI creates a canonical UUID by default and shows it; operators can enter a prior ID to re-preview the same payload for safe durable replay.

`goal_create` submits those same create fields and request UUID, plus `confirmed: true` and `confirmation_token`. The server normalizes again, verifies the token signature and request/payload binding, and rejects expired tokens at or after `expires_at` before opening the store or calling `GoalManager`. The browser displays every normalized field, requires a separate confirmation checkbox/button, shows the server expiry and a countdown, and invalidates the preview when any form field changes. It may retry the same request UUID, payload, and token during the TTL. Re-previewing an unchanged payload can issue a fresh token for the same request UUID after expiration or a dashboard-service restart; the durable domain receipt then preserves replay semantics. After a lost response, receipt lookup remains the reconciliation path. Metadata is not accepted by the route's exact field allowlist, so there is no hidden metadata outside the displayed summary.

`goal_receipt_lookup` accepts exactly `{action, request_id}` through the same protected POST `/api/action` boundary. The dashboard validates the lowercase canonical UUID and constructs only `goal:dashboard-control-receipt:<request_id>` for the store read. It does not accept a state key or path. Found responses contain only the allowlisted action, target, result/status, event ID, and current goal status/version. Missing receipts return explicit null fields; a deleted/missing target returns `current_goal: null`.

Each accepted or replayed operation returns the request/action/status/target, safe goal state and budget counters, and durable event and receipt IDs. Domain failures map to stable HTTP error codes. The browser records recent results for the page session; network ambiguity is marked `outcome_unknown`, refreshes the snapshot, and does not automatically retry.

## Denied controls and safety boundary

The server rejects autonomy lifecycle, model start, candidate review, scheduler/supervisor start, tool/shell execution, filesystem browsing, config mutation, and legacy B1/B2 actions with `403 action_not_allowed`. These paths are not wired to unchecked semantics. The UI has no lifecycle or model start controls. HTTP writes and receipt reads remain loopback-only and require same-origin, matching Host, JSON content type, and the per-server random control token; request bodies are capped at 16 KiB. Canonical UUID syntax is checked at the dashboard boundary for both goal controls and receipt lookup.

## Verification

- `python -m unittest tests.test_dashboard` — 16 tests passed, including valid in-TTL create/replay, expiry, request/payload binding, forged-token rejection without writes, and receipt reconciliation/redaction.
- `node --check autonomous_ai/dashboard_static/app.js` — passed.
- `git diff --check` — passed for tracked changes; Git printed line-ending normalization notices for pre-existing worktree files.
- Route/source inspection confirmed checked GoalManager calls for dashboard writes and server-side denials for lifecycle and other non-goal write actions.

## Cross-module effects and limits

Goal operations use the existing accepted checked domain seam and its durable idempotency receipts; there are no changes to goal persistence or transition semantics. Dashboard create budgets intentionally stay within the existing Phase 2 limits. Candidate review, uncertain-action review, model launch, and all lifecycle writes remain unavailable here. Dashboard operation history is in-memory and limited to the current page session; users can paste a request UUID or invoke receipt lookup from a recent operation to reconcile after a response loss. Lookup exposes no title, request payload, event payload, filesystem path, stack trace, or HMAC signing key. The dashboard route adds `goal_create_preview`, requires `confirmation_token` for create, and supports the `goal_receipt_lookup` read action; the project interface contract document was not modified in this bounded fix. The confirmation token is an intentionally client-held, short-lived capability scoped to one request UUID and payload, not the server signing secret.

## Known issues and decisions

Recent request IDs/results are retained only for the current page session, so after a reload the operator must paste or otherwise retain the request UUID. Receipt lookup is limited to dashboard goal-control receipts and does not infer an outcome for requests without a durable receipt. A service restart rotates the in-memory signing key and invalidates any outstanding preview token; a fresh preview for the same request UUID/payload can be issued and a durable receipt can still be queried. No additional approval decision is requested for this bounded repair; lifecycle control remains outside scope. A later contract-document update for the dashboard-only preview, confirmation, and lookup request shapes must stay within an explicitly authorized interface-doc task.

## Next step

Treat the goal-control slice, explicit create confirmation, and receipt reconciliation as ready for integration review. Lifecycle controls require their own separately accepted dashboard integration task and must remain denied until then.
