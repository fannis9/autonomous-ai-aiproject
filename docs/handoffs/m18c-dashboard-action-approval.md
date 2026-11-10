# Handoff: M18C Dashboard action approval integration

- Date: 2026-11-02
- Owner/module: 09 — Dashboard
- Status: delivered

## Goal and scope

Connect the M18B durable action approval seam to the local Dashboard and provide a safe human review surface for pending `desktop_set_value` proposals. The Dashboard exposes a bounded safe snapshot projection and one strict same-origin decision route. Approval records a durable decision and makes the goal eligible for later scheduler checks; the Dashboard never invokes the tool. Runtime, scheduler, core approval, desktop, and persistence semantics were not changed in this task.

## Modified files

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/index.html`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/style.css`
- `tests/test_dashboard.py`
- `docs/project/INTERFACES.md`
- `docs/handoffs/m18c-dashboard-action-approval.md`

## Interface changes

- `GET /api/snapshot` now includes `pending_action_approvals`, capped at 50. It includes only pending records with a valid fixed binding and exact validated safe projection. Rows expose action/goal/version/status/tool/hash/time plus the seven-field desktop safe projection. They exclude owner and run binding fields, goal title, raw arguments/value, and observation text. Existing `metrics.pending_action_reviews` remains limited to `prepared|uncertain` runtime reviews.
- `POST /api/actions/decision` accepts only the exact documented JSON body, canonical UUIDs, exact typed confirmation, one exact loopback Host/Origin/token, one JSON Content-Type, and canonical bounded Content-Length. It rejects duplicate JSON keys, extra fields, Transfer-Encoding, and unsupported methods/paths. The server reloads and validates the durable proposal, compares the public binding fields, reconstructs the complete server-owned `ApprovalBinding`, and calls `ActionApprovalService.decide`.
- The bounded success response includes request/action/goal IDs, decision, durable status, receipt ID, and event ID. Errors are fixed generic codes. Exact replays use the same receipt; changed payload reuse conflicts.
- The new “动作审批” UI displays only the safe projection and hash prefixes, says the original content is hidden and approval does not execute the action, and prompts for the exact action-specific confirmation. If the network/server outcome is unknown, it preserves the same request ID for retry and blocks a new decision for that action while unresolved.

## Verification performed

- `python -m unittest tests.test_dashboard tests.test_action_approval -v` — **PASS**, 40 tests in 28.390s.
- `python -m py_compile autonomous_ai/dashboard.py tests/test_dashboard.py` — **PASS**.
- `node --check autonomous_ai/dashboard_static/app.js` — **PASS**.
- `git diff --check -- autonomous_ai/dashboard.py autonomous_ai/dashboard_static/index.html autonomous_ai/dashboard_static/app.js autonomous_ai/dashboard_static/style.css tests/test_dashboard.py docs/project/INTERFACES.md` — **PASS**.

The focused Dashboard tests cover snapshot privacy/bounds, raw loopback route framing/authentication/schema/binding checks, approve/deny/idempotency, and static UI constraints. Core approval tests cover domain decision and continuation behavior. The full repository suite was not run.

## Known issues and limitations

- The UI does not show raw action content by design; a reviewer must inspect the target window/current state before entering the decision phrase.
- An unknown HTTP outcome remains in-memory in the current page session so the same request ID can be retried. Reloading the page drops that local retry affordance; the durable proposal remains governed by the core receipt/state, and a fresh snapshot reflects whether it is still pending.
- This surface supports only the reviewed `desktop_set_value` safe projection. Other tools or malformed durable rows fail closed and are omitted.

## Cross-module impact

The Dashboard depends on the existing M18B `ActionApprovalService`, `ApprovalBinding`, and `GoalManager` contracts, plus the M18C-05 desktop safe projection. No changes were made to those modules. Scheduler execution and its one-shot final binding checks remain the only path that can execute an approved tool action.

## Decisions needing approval

None for the already-authorized M18C integration. Any additional tool projection, alternative review content, new route, or change to approval/runtime persistence semantics needs a separate interface decision.

## Recommended next step

Review the action approval card against a real pending proposal on the local loopback Dashboard, then separately assess any desired browser-session recovery behavior for unknown outcomes without weakening same-request replay semantics.

## Saveable summary

M18C connects the Dashboard to the durable M18B action approval seam. Snapshot publishes at most 50 strictly validated, redacted pending desktop action projections. A dedicated same-origin POST route reloads the proposal, checks client-visible binding fields, reconstructs server-owned scheduler/lifecycle identity, and records approve/deny through the core service. The UI displays only safe hashes/metadata and requires typed confirmation. Approval never executes in Dashboard; later scheduler continuation still performs core checks. Focused Dashboard plus approval tests passed (40 total), along with Python/JavaScript syntax and diff whitespace checks. Full suite not run.
