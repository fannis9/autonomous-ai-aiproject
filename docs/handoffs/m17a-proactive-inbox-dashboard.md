# M17A proactive inbox Dashboard handoff

## Goal and scope

Implemented the approved read-only Dashboard projection at exactly `POST /api/candidates/suggestion`. The handler accepts only a fixed `candidate_id` JSON object, checks exact loopback Host/Origin/token, rejects ambiguous framing, and delegates eligible candidate lookup to `ProactiveInbox`. The UI adds a `查看建议` button to each candidate card and renders only the returned fixed display text plus a non-actionable label.

No snapshot candidate content was added. The route performs no action, mutation, event append, scheduling, model/tool call, or review decision.

## Modified files

- `autonomous_ai/dashboard.py`
- `autonomous_ai/dashboard_static/app.js`
- `autonomous_ai/dashboard_static/style.css`
- `tests/test_dashboard.py`
- `docs/handoffs/m17a-proactive-inbox-dashboard.md`

`index.html` and `docs/project/INTERFACES.md` were not changed; the approved route and contract already exist there.

## Interface changes

Added one read-only POST route with exact path and no query, JSON body `{"candidate_id":"..."}`, and the approved seven-field success projection. Success is compact UTF-8 JSON capped at 1024 bytes and carries `Cache-Control: no-store`. Authentication failures return fixed 403 `control_request_rejected`; malformed, unknown, expired, ineligible, wrong-method, wrong-path, or framing/body-shape failures return the same fixed 404 `not_found` body. The listener remains loopback-only.

## Verification

- `python -m py_compile autonomous_ai/dashboard.py tests/test_dashboard.py` — passed.
- `python -m unittest tests.test_proactive_inbox tests.test_dashboard` — 35 tests passed.
- `node --check autonomous_ai/dashboard_static/app.js` — passed.
- `git diff --check` — passed; Git printed line-ending conversion warnings for pre-existing workspace files, with no whitespace errors.

No full suite will be run.

## Parser behavior and known limits

The current `BaseHTTPRequestHandler` integration preserves duplicate headers through `headers.get_all`; the raw loopback test verifies duplicate Host, Origin, token, Content-Type, and Content-Length handling. The custom request-line/header reader rejects folded headers before the standard parser. For the suggestion endpoint, Content-Length must be exactly one canonical positive decimal value; zero, missing, repeated, comma-combined, noncanonical, oversized values and every Transfer-Encoding are rejected before body consumption. The body uses the existing strict JSON parser, which rejects duplicate object keys. Invalid lookup requests share one fixed 404 response.

## Cross-module impact

The route calls only `DashboardService.get_proactive_suggestion`, which opens the existing SQLite store for the duration of one lookup and delegates to `ProactiveInbox`. It does not call the dashboard action handler. The focused real-HTTP test compares the candidate state and latest event sequence before/after and fetches `/api/snapshot` after lookup to check that private candidate fields remain absent.

## Decisions needing approval

None within the authorized implementation scope. Any candidate decision/accept/approve/dismiss control requires a separate contract and approval.

## Recommended next step

Review the route/parser diff and focused loopback evidence; keep any decision UI outside this M17A projection.

## Saveable summary

Dashboard exposes the approved fixed proactive-suggestion text through one authenticated, loopback-only POST lookup. Raw duplicate-header/body tests cover parser behavior, generic failures, exact response fields and size, immutable candidate/event state, and post-lookup snapshot redaction. UI display is text-only and explicitly non-actionable.
