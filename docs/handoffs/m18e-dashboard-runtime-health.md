# Handoff: M18E-09 Dashboard runtime health monitoring

- Date: 2026-11-02
- Owner/module: 09 — Dashboard
- Status: delivered

## Goal and scope

Make persisted model health, lifecycle/component freshness, recent runtime work, approval backlog, and event update position visible in the local Dashboard. The Dashboard performs no model endpoint health request. No approval behavior, runtime/scheduler behavior, persistence format, or control POST route was changed.

## Modified files

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/style.css`
- `tests/test_dashboard.py`
- `docs/handoffs/m18e-dashboard-runtime-health.md`

## Interface changes

`GET /api/snapshot` adds `runtime_health` and enriches `model_live` with safe metadata:

- `model_live` now projects only the most recent persisted model guardian check. It reports `status`, safe `error_code`, whether an endpoint is configured, endpoint scope (`loopback|remote|unknown`), scheme (`http|https|null`), check time/age, stale flag, and health source. It never includes the URL, hostname, query, credentials, model response, or API key. Configured endpoints without a persisted guardian result report unknown/stale.
- `runtime_health.snapshot_at`, `data_updated_at`, and `latest_event_sequence` identify snapshot generation and the newest durable event cursor. `pending_action_approvals` is the total count of canonical pending proposal records; the existing approval list remains capped at 50.
- `runtime_health.components` reports autonomy, supervisor, scheduler, reflection, model guardian, and goal runtime status/activity, update/heartbeat time, and heartbeat age. Activity is derived from durable run state, active lease, heartbeat age, and lease duration. Staleness uses at least 60 seconds and 80% of the inferred lease duration, capped at 15 minutes.
- `current_target` and `last_target` contain only goal ID/status and used, budget, and remaining cycle/tool-call counts. `last_dispatch` exposes the existing fixed safe dispatch summary. `last_error` contains only component, a validated exception type or fixed failure category, and timestamp when a safe persisted error marker exists.
- The page adds a runtime-health section and safe endpoint metadata line. Existing POST controls and action approvals keep their existing security and decision semantics.

## Privacy and safety boundary

The new projection reads existing SQLite status/checkpoint state and event metadata only. It does not read event payloads for the health summary, perform a network probe, write state, or invoke an action. Endpoint hostnames and full addresses are reduced to scope and scheme. Runtime summaries omit lease owners, checkpoint bodies, observations, action values, API keys, and model response text. UI output uses the existing text-node rendering pattern.

The existing model guardian may independently probe its configured model as part of its runtime behavior; this task changes only what the Dashboard reads and displays.

## Verification performed

- `python -m unittest tests.test_dashboard -v` — **PASS**, 33 tests in 27.878s.
- `python -m unittest tests.test_dashboard.DashboardTests.test_action_approval_ui_is_text_only_and_requires_decision_prompt tests.test_dashboard.DashboardTests.test_runtime_health_uses_persisted_model_probe_without_dashboard_network_call tests.test_dashboard.DashboardTests.test_runtime_health_projects_activity_errors_budgets_approvals_and_event_cursor tests.test_dashboard.DashboardTests.test_snapshot_module_catalog_is_fixed_safe_and_uses_existing_lifecycle_view -v` — **PASS**, 4 tests.
- `python -m py_compile autonomous_ai/dashboard.py tests/test_dashboard.py` — **PASS**.
- `node --check autonomous_ai/dashboard_static/app.js` — **PASS**.
- `git diff --check` on authorized Dashboard and test paths — **PASS**.

The tests cover no Dashboard network probe, configured/unknown model-health projection, component active/stale state, error type/time, current/last goal budgets, approval count beyond the bounded display list, event cursor, and privacy exclusions. The full repository suite was not run.

## Known issues and limitations

- Freshness is an operational heuristic derived from durable heartbeat and lease data. It is not a direct process/thread liveness check; a long scheduler dispatch may legitimately have a longer heartbeat interval than a short-lived component.
- Some existing persisted failures store only a generic reason or result status. In those cases the view reports a fixed generic failure category; it does not invent an exception subtype. If no safe durable failure marker exists, `last_error` is `null`.
- Health age and staleness represent the most recent durable guardian result, not an instantaneous endpoint check.

## Cross-module impact

No files outside the Dashboard, its tests, static assets, and this handoff changed. The snapshot reads existing `autonomy_status`, `GoalManager`, and model guardian state. It does not change those modules' public APIs or persisted data.

## Decisions needing approval

None for this Dashboard-only projection. Any requirement to persist more precise runtime exception timing or expose additional endpoint metadata would require a separate module/interface decision.

## Recommended next step

Review a live dashboard snapshot after starting the autonomy services and compare component freshness labels against the configured heartbeat and lease intervals. If operators need exact exception timestamps that are not already durable, propose that as a separate persistence change.

## Saveable summary

M18E-09 adds persisted runtime-health visibility to Dashboard snapshots and the page. It replaces Dashboard's direct endpoint health probe with the last persisted guardian result, adds safe endpoint configuration metadata, component activity/staleness, recent runtime target budgets, last safe dispatch/error summaries, total pending approvals, event cursor, and snapshot/data update times. It adds no database writes and does not change POST controls or approval semantics. All 33 Dashboard tests passed, along with Python compilation, JavaScript syntax, and diff checks. Full repository suite not run.
