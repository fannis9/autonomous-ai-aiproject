# Handoff: Dashboard Phase 2c lifecycle-controls integration review

- Date: 2026-10-30
- Owner/module: 08 — Safety, testing and integration
- Status: **ACCEPT — lifecycle route integration for pause/resume/stop**

## Goal and scope

Independently reviewed the Dashboard Phase 2c lifecycle routes and UI, their checked-domain seam, durable transaction behavior, denylist, and Phase 2b goal-control regression. Ran the requested focused checks, then the repository-standard complete unit suite and deterministic P8 evaluation after the focused gate passed. No production code, tests, or project interfaces were changed. The pre-existing dirty worktree was preserved.

## Files reviewed

- `AGENTS.md`
- `README.md` — standard unittest discover and P8 commands
- `docs/project/INTERFACES.md` — lifecycle pause/resume/stop contract
- `docs/project/DASHBOARD_CONTROL_PLAN.md`
- `docs/handoffs/dashboard-lifecycle-control-seam.md` and its prior integration review
- `docs/handoffs/dashboard-goal-controls-integration-review.md`
- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/autonomy.py`
- `autonomous_ai/store.py`
- `tests/test_dashboard.py`, `tests/test_autonomy.py`, `tests/test_store.py`

## Review findings

### Lifecycle route and transaction

- The adapter accepts only `autonomy_pause`, `autonomy_resume`, and `autonomy_stop` for lifecycle mutations. Each maps to the single `request_autonomy_control_checked` seam. No legacy unchecked lifecycle helper is called from these routes.
- Request bodies use exact field sets; request IDs must be lowercase canonical UUIDs; expected run IDs and statuses are type- and allowlist-checked. Stop requires the exact string `STOP <expected_run_id>` at the UI and adapter boundary.
- The browser sends expected run ID/status from the displayed snapshot. The checked helper re-reads durable run, lease, and control state, compares the run ID/status, validates active lease ownership/run ID/freshness, checks pending-control rules, and passes exact snapshots into the SQLite transaction. The store transaction rechecks versions/values and fresh lease validity before atomically recording control state, correlated event, and durable receipt.
- New accepted stop requests produce `stop_requested`; the HTTP handler returns 202 for accepted lifecycle requests. It does not claim workers have stopped. A fresh lifecycle snapshot is needed to establish completion. No-op/replayed outcomes use the domain result and HTTP 200.
- A pending stop blocks new pause/resume requests without writes; exact replay remains available. Tests cover stop dominance, replay, stale state, missing lease, exact stop confirmation, no-write rejection, and durable receipt behavior.
- `autonomy_receipt_lookup` accepts only action plus canonical request ID and reads only `autonomy:dashboard-control-receipt:<request_id>`. It exposes allowlisted receipt fields plus sanitized current run status/ID, control command/run/request metadata, and lease active/owner-present/run/expiry metadata. It cannot accept an arbitrary state key and enables reconciliation after a lost response.
- Unsupported autonomy start/kill, scheduler/supervisor, model, candidate, tool, shell, and other non-goal actions remain outside the accepted action set and are rejected with 403. The existing HTTP test verifies the named denylist before/after event and state counts; an additional temporary database probe checked 14 explicit variants, including `autonomy_kill`, `force_kill`, component pause/stop, model stop, and candidate approval, all rejected with unchanged event/state counts.
- The same Dashboard HTTP boundary continues to require loopback listener, exact same-origin/Host, per-process control token, JSON content type, bounded body, and object request. Phase 2b goal create/pause/cancel/due-wake routes remain connected only through checked goal methods and their tests pass in the focused suite.

## Verification performed

Using the configured Python 3.12.14 bundled runtime:

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_dashboard -v` — **18 tests passed**.
2. `node --check autonomous_ai/dashboard_static/app.js` — passed.
3. Focused temporary database denylist probe — **14/14** unsupported lifecycle/kill/component/model/candidate/tool actions returned `403 action_not_allowed`; event and state counts were unchanged.
4. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest discover -s tests -v` — **178 tests ran, all passed**, exit code 0, 140.920 seconds.
5. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m autonomous_ai evaluate --report C:\Users\Cypress\AppData\Local\Temp\aiproject-dashboard-lifecycle-p8-fe929fe24a704c08a1318476cacd17b4.json` — passed, **8/8 P8 tasks**, all seven gates true. Task success 1.0; P95 0.0554164 seconds; recovery accuracy 1.0; memory recall 1.0; precision 0.5; source accuracy 1.0; duplicate actions 0. Model cost is `null`/unmeasured.
6. `git diff --check -- docs/handoffs/dashboard-lifecycle-controls-integration-review.md` — passed.

The Dashboard HTTP test directly verifies 202 and `stop_requested` for accepted pause/stop, 200 for receipt lookup, receipt state still showing run `running` with pending stop control, and typed-stop rejection without state/event writes. The route/unit test also verifies current run/control/lease receipt reconciliation and goal controls together.

## Modified files and interface impact

Only `docs/handoffs/dashboard-lifecycle-controls-integration-review.md` was created. No production interface, persistence semantics, tests, or module code changed in this review.

## Known limits and cross-module impact

- The 178-test suite and P8 are deterministic fixture evidence; P8 does not meter model cost (`null`) or establish long-duration/deployment behavior.
- Stop is an asynchronous request. This review verifies request acceptance and safe reconciliation, not live worker completion.
- Existing dashboard controls remain local-only and do not create a separate user identity or multi-user authorization system.
- Existing lifecycle service, goal domain, scheduler/supervisor, model, and store behavior were not changed. No additional decisions or approvals are required for this narrowly reviewed route integration.

## Decision and recommended next step

**Accept** the Dashboard Phase 2c lifecycle pause/resume/stop route integration for the reviewed contract, with lifecycle start and all unsupported controls remaining denied. Keep the 178-test and 8/8 P8 result as this review's executed baseline; repeat the focused integration gate after any change to the checked helper, SQLite lease transaction, dashboard route schema, or response mapping.
