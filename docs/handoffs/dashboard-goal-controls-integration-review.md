# Handoff: dashboard goal-control integration review

- Date: 2026-10-30
- Owner/module: 08 — Safety, testing and integration review
- Status: **ACCEPT — bounded goal controls and create-confirmation TTL verified**

## Goal and scope

Final short re-review of the goal-create confirmation TTL blocker. Verified the server-issued confirmation token, canonical payload/request binding, expiry enforcement, pre-write rejection, safe retry/re-preview behavior, and the existing restricted receipt lookup. Review only; no production or test changes and no lifecycle integration. Existing worktree changes were preserved.

## Findings

- The dashboard issues a per-service HMAC-SHA256 token using a 256-bit random secret. Signed claims include purpose, canonical `request_id`, digest of the complete normalized summary, UTC `issued_at`/`expires_at`, and nonce. Summary fields include goal ID, title, kind, priority, cycle/tool budgets, and normalized deadline. The secret is not returned.
- Create submission independently validates and normalizes its fields, recomputes the request-ID-plus-summary digest, requires explicit `confirmed is True`, and validates the HMAC, claims schema, timezone, exact 60-second duration, not-before time, and expiry. Expiry uses `now >= expires_at`, so the exact expiry instant is rejected. Field or request-ID changes and forged tokens fail with `400 invalid_request`.
- All confirmation validation completes before `SQLiteStore` construction and `GoalManager.create_checked`; rejected missing/stale/forged/altered/expired attempts therefore do not enter the domain write path. The form clears the preview on field changes and disables submit when its displayed expiry passes; server time remains authoritative.
- Same canonical request and payload can be retried while the token is valid; the checked goal seam returns its durable replay receipt without a second transition/event. A new preview using the same request ID/payload also replays the durable receipt.
- The receipt lookup remains constrained to the fixed `goal:dashboard-control-receipt:<request_id>` key, exact request schema, canonical UUID, common protected POST boundary, and safe fields only. It returns current goal status/version without receipt payload or arbitrary state-key access.

## Verification actually run

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_dashboard -v` — **16 tests passed**.
- `node --check autonomous_ai/dashboard_static/app.js` — passed.
- Focused fixed-clock temporary-DB probe: verified same-ID re-preview after creation returns `replayed`; at exactly `expires_at`, create returns 400 and a patched `SQLiteStore` constructor is not called.
- The focused unit test additionally verifies the 60-second token lifetime, accepted use immediately before expiry, exact payload/ID binding failures, forged-token rejection, expiry after the boundary, and unchanged event/state counts for rejection cases.

## Cross-module impact and known limits

- No production code, tests, or project interfaces were modified. The checked GoalManager persistence seam is unchanged.
- Goal create/pause/cancel/due-wake remain the only enabled dashboard writes. Lifecycle controls and other out-of-scope routes remain denied; no lifecycle integration is authorized or implied here.
- The token is a short-lived local confirmation binding protected by the existing loopback control token; it does not establish a separate user identity. The test suite verifies the deterministic fixtures and boundary behavior, not multi-user authorization or long-running browser compatibility.

## Decision and next step

Accept the Phase 2b goal-controls integration slice for this reviewed scope. No further change is required for the prior TTL blocker. Continue to keep lifecycle controls separate and server-disabled until their independent integration gate is accepted.
