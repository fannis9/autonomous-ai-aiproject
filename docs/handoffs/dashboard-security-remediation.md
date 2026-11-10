# Dashboard Phase 2a security remediation handoff

**Status:** Implemented and focused-tested. Scope is limited to the assigned dashboard blockers; this is not acceptance of the complete Phase 2 control contract.

## Goal and scope

Remediated the three blockers recorded in `docs/handoffs/dashboard-observability-integration-review.md` and required by `docs/project/DASHBOARD_CONTROL_PLAN.md`:

1. Removed the absolute database path from snapshot schema v1, browser-visible footer state, and dashboard startup JSON. Snapshot keeps `project.database` as `null` and exposes only a non-identifying availability boolean.
2. Changed control-token validation to `hmac.compare_digest`; retained the loopback bind, exact origin/host pairing, exact JSON content type, and 16 KiB request-body ceiling.
3. Added an explicit server-side denylist for `autonomy_start`, `model_start`, `reflection_review`, and `supervisor_candidate_review`. Authenticated attempts return HTTP 403 with stable `action_not_allowed` and are rejected before any domain write.

The page no longer offers autonomy/model start or candidate approval. Candidate rows remain read-only metadata. No copy/export feature was added. Pause/resume/stop and goal routes retain their prior implementation and semantics for this bounded remediation.

## Modified files

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/style.css`
- `tests/test_dashboard.py`
- `docs/handoffs/dashboard-security-remediation.md` (this report)

All other pre-existing staged, modified, and untracked work was preserved. `autonomous_ai/dashboard_static/styles.css` was not modified.

## Interface changes

- The existing `GET /api/snapshot` remains schema version 1; `project.database` is now `null`, with `project.database_available` as a non-identifying status field.
- `serve_dashboard()` startup JSON returns `database: null`, plus non-identifying configured/available booleans.
- The four denylisted action names now return `403 {"ok": false, "error": "action_not_allowed"}` even with a valid local token. They do not reach their domain handler.
- No domain/store interface was changed. `docs/project/INTERFACES.md` was not edited.

## Verification performed

- `python -m unittest tests.test_dashboard` — passed, 10 tests. Added coverage asserts database path absence from snapshot, page, and startup output; verifies the constant-time helper invokes `hmac.compare_digest`; POSTs all four denied actions with valid origin/host/token and confirms stable 403 responses plus unchanged event/state counts; checks start/model/candidate controls are absent from the UI; and verifies mismatched Host, non-exact content type, and oversized-body rejection. Existing same-origin pause behavior still passes.
- `node --check autonomous_ai/dashboard_static/app.js` — passed.
- `git diff --check` — passed. Git reported LF-to-CRLF notices for unrelated pre-existing tracked files; no whitespace errors were reported.

The full repository suite was not run.

## Known issues and limits

- This task does not implement the normative checked-control contract from `DASHBOARD_CONTROL_PLAN.md` / `INTERFACES.md`.
- Lifecycle pause/resume/stop and goal create/pause/cancel/wake still use their pre-existing request shapes and semantics. They do not yet consistently require `request_id`, displayed-state preconditions, durable replay receipts, typed target confirmations, or stable result reconciliation.
- The current goal routes still have their pre-existing validation limits; this task intentionally did not add the planned Phase 2 ceilings or deadline semantics.
- Candidate review is blocked at the dashboard service boundary until a separately reviewed safe review flow exists. The owning module review functions remain unchanged.
- Constant-time token comparison is a CSRF boundary for a local browser, not user authentication or defense against local malware.

## Cross-module impact

No changes were made to lifecycle, goal, reflection, supervisor, model-health, runtime, or persistence modules. The denied actions are stopped before those modules are called. Existing pause/resume/stop and goal behavior remains untouched pending the checked-contract task.

## Decisions needing approval

No additional approval is required to complete this bounded remediation. This report does not claim that the pre-existing control routes meet the final Phase 2 contract.

## Recommended next step

Have the controller assign the next bounded task to integrate the reviewed checked-contract seam for lifecycle/goal controls, including request IDs, expected state/version, durable replay semantics, and visible operation outcomes. Keep controls disabled where an owning module cannot provide those guarantees.
