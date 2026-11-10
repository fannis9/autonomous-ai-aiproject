# Handoff: dashboard control phase 2 safety contract and plan

- Date: 2026-10-30
- Owner/module: 01 — architecture and standards
- Status: proposed contract and bounded task plan; no implementation or service run

## Goal and scope

Review existing dashboard behavior and specify a stable schema-v1 snapshot contract, action risk tiers, HTTP/request/audit/idempotency/error semantics, current implementation classification, a bounded Phase 2 implementation task, and future Phase 3 interfaces. The snapshot contract is recorded for controller approval; the current absolute database-path exposure is called out as a Phase 2 compliance gap.

## Modified files

- `docs/project/INTERFACES.md`
- `docs/project/DASHBOARD_CONTROL_PLAN.md`
- `docs/handoffs/dashboard-control-plan.md`

## Evidence reviewed

Read repository `AGENTS.md`, `git status`, `INTERFACES.md`, `STATUS.md`, `MODULES.md`, `autonomous_ai/dashboard.py`, `autonomous_ai/dashboard_static/index.html`, `app.js`, `tests/test_dashboard.py`, and `docs/handoffs/dashboard-observability-baseline.md`. Existing handoff records eight focused dashboard tests and the implementation boundaries. No tests or dashboard service were run in this task.

The current backend implements lifecycle start/pause/resume/stop, model start, goal create/pause/cancel/wake and two candidate review routes. The UI exposes lifecycle/model starts, lifecycle pause/resume/stop, goal creation and goal transitions, while candidate bodies are hidden. Scheduler/supervisor control functions exist outside dashboard routes. Uncertain action review is CLI/runtime only. The snapshot currently exposes an absolute database path; this plan requires redaction before schema v1 is declared fully compliant.

## Interface changes

No code interface changed. `INTERFACES.md` now contains the proposed formal snapshot-v1 contract and Phase 2 control target contract. Controller approval is required to freeze v1. Any persistence receipt, source-aware component control, or Phase 3 review summary interface requires a separately approved change.

## Safety decisions and non-claims

Phase 2 prioritizes existing lifecycle controls plus bounded goal management, typed confirmation for stop/cancel/wake, strict state preconditions, request correlation, durable audit visibility, and reconciled result display. Lifecycle controls need a narrow approved request-ID/expected-state seam for durable replay; if it cannot be provided, the affected route remains disabled. The implementation may then touch only the additionally approved lifecycle/control helpers and focused tests. It blocks system/model start and candidate review routes server-side. It does not add shell, file, database, configuration, model URL, launcher, direct desktop/tool, history deletion, login, or deployment controls.

Candidate decisions and uncertain-action review remain closed until the UI can show adequate safe summaries and evidence IDs. Scheduler/supervisor component controls are deferred pending source-aware module contract review. Phase 3 lists safe candidate/uncertain review data, B1 status, process/resource telemetry, durable operation receipts, and pagination. No production safety, external effect, or broader deployment claim follows from this plan.

## Cross-module impact

02 owns the future dashboard implementation; 08 independently validates the bounded acceptance criteria. Scheduler/supervisor owner APIs and durable operation correlation may require separate 02/module-owner/controller review before being exposed. No changes were made to those modules.

## Verification

`git diff --check` only; full authorized document diff reviewed and changed paths checked. No tests, evaluator, or dashboard process was run.

## Recommended next step

Controller review and approval of the snapshot schema-v1 contract and the one bounded Phase 2 task, including the database-path redaction gate and server-side denylist.
