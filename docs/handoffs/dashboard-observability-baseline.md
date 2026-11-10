# Dashboard observability baseline handoff

**Status:** Implemented and focused-tested; this is a dashboard module handoff, not a project completion claim.

## Goal and scope

Delivered the first read-focused observability baseline on the existing local dashboard. The snapshot now has `schema_version: 1`, bounded lists, explicit unknown/null state, safe status summaries, diagnostics and event metadata. Existing dashboard action routes and their local same-origin random-token guard remain in place; no new write action was added.

The UI now shows lifecycle and component state, leases and heartbeats, goal queue and budget/deadline metadata, model health and restart policy, memory/reflection/skill counts, database/event metrics, recent event metadata, derived alerts, refresh controls and request errors. Candidate bodies and goal titles are redacted. Candidate cards are read-only because their body is not displayed.

## Modified files

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/style.css` (new, small additions stylesheet; the pre-existing `styles.css` was left untouched)
- `tests/test_dashboard.py`
- `docs/handoffs/dashboard-observability-baseline.md` (this report)

Other pre-existing staged, modified, and untracked work in the repository was preserved.

## Interface changes

- `GET /api/snapshot` keeps its route and adds `schema_version: 1`, lifecycle component summaries, storage and domain statistics, bounded event/candidate/goal lists, candidate and goal totals, and derived alerts.
- The snapshot omits event payloads, candidate text, goal titles and completed step values. Existing goal/candidate text properties are represented as `null` where applicable. Consumers should rely on IDs and safe summaries.
- `GET /style.css` serves the new dashboard stylesheet through the existing fixed static-file map.
- `POST /api/action` action names, body handling, same-origin validation, random token requirement, loopback binding, and existing control implementations were not changed. The UI does not expose candidate approval buttons while candidate text is hidden.
- `docs/project/INTERFACES.md` was not edited. Controller review is requested on whether the response schema version and redaction behavior should be recorded there as the formal dashboard snapshot shape.

## Verification performed

- `python -m unittest tests.test_dashboard` — passed, 8 tests. Coverage includes empty database, normal snapshot, payload redaction, fault and expired lease alerts, event and candidate caps, goal cap with full totals, persistent goal control behavior, and same-origin/token enforcement for an existing control action.
- `node --check autonomous_ai/dashboard_static/app.js` — passed.
- `git diff --check` — passed. Git emitted existing working-tree LF-to-CRLF notices for unrelated files; no whitespace errors were reported.

The full repository suite was not run for this bounded task.

## Known issues and limits

- Lists cap at 200 goals and 100 events or candidates per category; total counts remain available and `goal_list_truncated` marks a capped goal list.
- The local model probe is bounded to at most two seconds but still contributes to snapshot request latency.
- The snapshot reads current persisted values across several queries and does not claim a transactionally consistent point-in-time view while workers are writing.
- The database size metric counts the main SQLite file and WAL file when present; it excludes shared-memory and filesystem allocation overhead.
- Safe status values not recognized by the current allowlists appear as `null`/unknown until the dashboard summary is intentionally updated.
- Candidate review remains available through the existing API action path; this UI intentionally shows candidate metadata only and does not provide blind approve/reject controls.

## Cross-module impact

No changes were made to persistence semantics or public interfaces in runtime, supervisor, scheduler, model health, memory, reflection, skills, or goals. The dashboard reads their existing persisted state and manager/status functions, and limits output to safe summaries. No new module endpoint is required for the requested baseline.

## Decisions for the controller

1. Review and approve the `/api/snapshot` schema-v1 summary shape for documentation in `docs/project/INTERFACES.md` if this response is to be treated as a stable consumer contract.
2. Confirm the candidate-body redaction and read-only candidate UI are acceptable for the first observability stage.

## Recommended next step

Review this focused handoff and allocate the separately scoped “安全控制扩展” second phase. This task intentionally adds no new controls.
