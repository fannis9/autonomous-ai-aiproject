# ADR 0002: Bounded Windows UI Automation action

- **Status:** Accepted for P5
- **Date:** 2026-10-28

## Context

P5 requires a real desktop adapter, explicit permission, bounded execution, auditable evidence, and result verification. Enabling arbitrary clicks, keyboard input, or form submission would make the initial permission boundary too broad.

## Decision

Use Windows UI Automation for foreground-window observation and one write operation: set a single-line value on exactly one enabled, non-password `Edit` control selected by exact AutomationId and accessible name. The caller must confirm every operation. The adapter verifies the observed foreground-window fingerprint before selecting the control, persists a `prepared` record before execution, performs one `ValuePattern.SetValue`, and reads the same control value back. The value itself is never stored in SQLite. The model cannot invoke this adapter from a proposal.

Timeout, interruption, adapter failure, or failed verification does not trigger a retry. The operation stays uncertain and blocks additional desktop writes until the caller inspects the UI and records a manual outcome review. A manual review is not treated as machine verification and never triggers replay.

## Consequences

The adapter can safely demonstrate a useful, low-risk computer action without creating a general-purpose click/submit path. Compatibility is limited by each application's accessibility provider. This decision does not authorize actions on every application simply because it exposes an `Edit`; each target and value still require explicit caller confirmation. More operations need separate contracts and acceptance tests.
