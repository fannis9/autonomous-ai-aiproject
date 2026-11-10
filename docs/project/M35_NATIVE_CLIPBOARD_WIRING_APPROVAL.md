# M35 — explicit native clipboard host wiring approval

Date: 2026-11-04. Status: approved for implementation and fake-only verification; no real clipboard write is authorized by this document.

## Functional goal

Make the already implemented M24B one-shot clipboard workflow available to the production unified host without enabling it by default. `assistant-run --enable-native-clipboard` may construct `WindowsClipboardAdapter`, the scheduler-owned `ClipboardCoordinator`, its volatile bridge, and the existing authenticated Dashboard preview/confirm/status surface. `assistant-run` without the flag, standalone `dashboard`, and `autonomy-run` remain clipboard-unavailable.

## Fixed boundaries

- The flag enables a capability, not an action. It must not read or write the clipboard during startup, readiness checks, preview, or status lookup.
- Every write still requires a live tool-budgeted goal, active lifecycle and scheduler leases, full plaintext preview, exact one-shot confirmation, and the explicit non-sensitive-content attestation.
- Only the scheduler actor may construct/use the coordinator and invoke the adapter. Dashboard handlers retain the bounded bridge and never receive the store, adapter, runtime, or plaintext after confirmation.
- The previous clipboard value is not read, stored, restored, logged, or shown. Only the approved new value is read back for exact verification.
- Durable state remains metadata-only. Any effect after the prepared boundary that cannot be independently verified is `uncertain` and is never replayed.
- Injected test dependencies cannot be combined with the native flag. Existing fake-adapter integration remains the deterministic regression route.
- This implementation does not authorize a live clipboard mutation. A real acceptance must name the exact text, goal, preview digest and action, and obtain a separate user decision.

## Acceptance for this implementation slice

1. Parser/default tests prove the native capability is opt-in.
2. Adapter selection tests prove default production selects no adapter and the flag selects the Windows adapter without constructing it.
3. Existing bridge/coordinator/fake HTTP tests continue to pass.
4. Static inspection confirms the production coordinator is actor-owned, uses the host generation, drains around goal dispatch/scheduler waits, and unbinds on exit.
5. Documentation states the exact startup command and the remaining live-acceptance gate.

