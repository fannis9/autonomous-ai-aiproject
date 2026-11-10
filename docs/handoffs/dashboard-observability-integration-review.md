# Handoff: dashboard observability integration review

- Date: 2026-10-30
- Owner/module: 08 — Safety, testing and integration
- Status: **bounded acceptance with blockers**

## Goal and scope

Independently reviewed the dashboard observability baseline, its stated contract and Phase 2 plan, implementation, static UI, and focused tests. No dashboard implementation was changed and no dashboard service was started. This review performed no application writes; the required dashboard tests used their own temporary databases and their explicitly scoped local HTTP fixture. Only this handoff is authorized for creation.

## Reviewed files

- `AGENTS.md`
- `docs/handoffs/dashboard-observability-baseline.md`
- `docs/project/DASHBOARD_CONTROL_PLAN.md`
- `docs/project/INTERFACES.md` — snapshot schema-v1 section and dashboard control contract
- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/style.css`
- `tests/test_dashboard.py`

## Findings

### Snapshot shape and read behavior

The implementation returns `schema_version: 1` and the documented stable top-level key set. Goals are capped at 200; events are capped at 100 newest-first; each candidate list is capped at 100; derived alerts have eight possible categories and therefore cap at 8. Whole-store totals and status/category counts are computed separately from the truncated lists. The implementation does not claim transactional consistency: snapshot construction spans multiple SQLite reads and includes the model health probe. The probe timeout is capped at two seconds, but this is not an end-to-end endpoint deadline.

Missing, redacted, malformed, or unallowlisted run, lease, candidate, model-health, and checkpoint fields are generally represented as `null` or the documented `unknown` display sentinel. Zero, false and empty collections represent measured empty/disabled values. The UI renders unavailable values distinctly as “未知” or an em dash in its relevant fields. The schema contract says clients must ignore future unknown keys and treat missing stable keys as incompatible; this is a consumer rule, not behavior enforced by the server.

### Privacy and leakage

The principal blocking leak is confirmed in code: `DashboardService.snapshot()` places `str(self.settings.database_path.resolve())` in `project.database` (`autonomous_ai/dashboard.py:268`), and the browser writes it into the visible footer (`app.js:226`, `index.html:153`). `serve_dashboard()` also prints the absolute database path to its startup JSON (`dashboard.py:554`). This violates the schema-v1/Phase 2 path-redaction contract. **Do not accept schema v1 as fully compliant until the path is replaced with `null` or a non-identifying status and removed from visible and startup output.**

For the inspected snapshot path, event queries select only sequence, event ID, event type and timestamp; event payloads are omitted. Goal title and completed-step content are set to `null`. Candidate content is set to `null`, evidence is reduced to a count, and candidate UI cards display metadata without body text or approve/reject buttons. Checkpoints use an allowlist of identifiers, statuses, timestamps, counters and safe termination reasons; runtime action arguments/values and exception detail are not copied into the snapshot. Model health exposes only status and allowlisted error codes; model URL and credentials are not serialized. Project model name and configuration booleans/budgets are exposed as metadata, consistent with the current contract. The focused tests exercise event payload, candidate body, goal title, action value and traceback redaction, but do not comprehensively assert model URL/credential/path absence.

### Candidate controls and write routes

The candidate UI is read-only: `renderCandidates()` creates cards and metadata only. The backend is not read-only. `DashboardService.action()` still accepts `reflection_review` and calls `review_reflection_candidate()` (`dashboard.py:452–456`), and accepts `supervisor_candidate_review` and calls `review_supervisor_candidate()` (`dashboard.py:457–461`). A caller possessing the dashboard token can invoke either action directly even though the browser provides no candidate decision buttons. This permits candidate state changes without the safe summary/evidence IDs/typed confirmation required by the contract. Phase 2 must reject both action names in the server action allowlist until the reviewed candidate UI and server preconditions are implemented. Hiding controls in HTML is not a server-side gate.

The handoff reports no new write action was added for the observability baseline. Existing dashboard POST controls remain available (including lifecycle and goal mutations), so “read-focused” describes the new observability surface and candidate cards, not a read-only dashboard process. This review itself made no writes. The control contract additionally specifies constant-time token comparison; current handler uses ordinary string inequality (`dashboard.py:527`), while the regression verifies rejection of a foreign origin and acceptance of a matching origin/token but not constant-time comparison. Carry this discrepancy into Phase 2 control hardening.

## Focused regression review

`tests/test_dashboard.py` covers an empty database baseline and null/zero fields, derived alerts for a faulted lifecycle/expired lease/pending action review, goal cap with untruncated totals, event and candidate list caps, event payload/candidate content/goal title/action value redaction, existing goal persistence behavior, and same-origin/token enforcement. The HTTP fixture uses an ephemeral loopback server inside the test and shuts it down in `finally`; this review did not start the actual dashboard service. The test set does not assert the complete schema-v1 top-level key set, path redaction, server denial of either candidate-review action, strict rejection of extra action fields, constant-time token comparison, or all listed secret/model URL cases.

## Verification performed

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_dashboard -v` — **passed**, 8 tests.
2. `node --check autonomous_ai/dashboard_static/app.js` — **passed**, exit code 0.
3. `git diff --check` — **passed**, exit code 0. Git emitted existing LF-to-CRLF conversion notices for unrelated pre-existing tracked files; no whitespace errors were reported.
4. The new handoff was separately checked for trailing whitespace and a final newline.

## Files, interface changes, and cross-module impact

Created only `docs/handoffs/dashboard-observability-integration-review.md`. No public interface or implementation was changed. The current snapshot remains a proposed schema contract pending controller approval and the path remediation. Dashboard reads existing stores and status APIs. Candidate decisions still cross into reflection and supervisor review APIs through the existing action dispatcher.

## Decision and required remediation

**Bounded acceptance with blockers.** The baseline's bounded-list behavior, synthesized status summaries, payload/content redaction, derived alerts, and focused empty/fault/cap/CSRF regressions are accepted as evidence for those narrow behaviors. Schema v1 is **not fully compliant** due to the absolute database path in the API response and visible footer/startup output. Candidate cards are read-only, but the existing candidate-review backend remains callable and must be server-denied in Phase 2 until a safe review flow is available.

Before promoting schema v1 to fully compliant, redact the absolute path from snapshot, UI, and startup output. Before Phase 2 release, deny both candidate-review actions at the server and test direct API attempts with a valid token; align token comparison with the documented constant-time contract. Do not alter implementation in this review. No status document was changed. The next step is a separately authorized remediation task and an updated acceptance review; controller approval remains required for the formal snapshot contract.
