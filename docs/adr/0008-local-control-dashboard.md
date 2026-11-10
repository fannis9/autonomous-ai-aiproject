# ADR 0008: Local-Only Operator Control Dashboard

- Status: Accepted; implementation, HTTP security tests, and visual QA complete.
- Date: 2026-10-29

## Context

The persistent runtime has separate CLI commands for lifecycle, monitor, scheduler, reflection, goals, and model health. That is auditable but makes it difficult for an operator to understand the whole system at a glance. A hosted dashboard cannot safely or reliably access a local SQLite database, Windows UI Automation state, or `127.0.0.1` model service.

## Decision

1. Serve a buildless dashboard from the existing Python package and standard-library HTTP server. Bind only to `127.0.0.1`; do not publish it or add a frontend/backend framework.
2. Return a synthesized, bounded snapshot: lifecycle/worker status, live model health, counters, durable goals, review candidates, and recent event type/timestamp metadata. Never return event payloads, raw UIA text, model prompt bodies, or model response bodies.
3. Require three conditions for every state-changing browser request: local same-origin `Origin`, a random in-memory page token in `X-Control-Token`, and JSON content type. Add CSP, frame denial, no-sniff, no-referrer, and no-store headers.
4. Reuse existing managers and control functions for writes. The dashboard has no alternate permission path. Goal and candidate changes produce the same durable events as CLI operations.
5. Start the autonomy process with a fixed argument vector and inherited reviewed environment. Start the model only through the operator-configured existing `.ps1`; browser input cannot select a path, executable, or argument.
6. Keep desktop action approval outside the dashboard. Displaying a goal's tool budget does not grant execution permission.

## Consequences

- Operators can see and control the current prototype without remembering every CLI command.
- The dashboard remains useful offline and has no cloud hosting or account dependency.
- Localhost is not treated as automatically trusted; write requests still need origin and token checks.
- Anyone with local machine access may still inspect the browser or database. This is an operator console, not a multi-user authentication system.
- Remote access, TLS, accounts, roles, and public hosting are deliberately out of scope.
