# M36 — modular no-observation assistant profile approval

Date: 2026-11-04. Status: approved and implemented for the unified host.

## Goal

Allow the local Dashboard, scheduler, model-health guardian, reminders and explicitly enabled capabilities to run without constructing the foreground observation source or reading accessibility text. This is an additive assistant-host profile, not a new permission or a replacement for observation-scope policy.

## Contract

- `assistant-run --no-observation` replaces the supervisor worker with a bounded passive worker that remains alive until lifecycle shutdown.
- The disabled worker must not construct `ForegroundUIASource`, `ObservationScopeStore`, `LocalEventInterpreter`, `PersistentSupervisor`, UIA helpers, or a cloud route.
- Default `assistant-run` behavior is unchanged. The flag is not accepted by `autonomy-run` or standalone `dashboard` because it is scoped to the unified host parser.
- Dashboard reports the supervisor as unavailable/inactive; it must not fabricate an active observer lease or checkpoint.
- Parent lifecycle pause/stop, scheduler, model guardian, reminders, Dashboard and optional separately approved capabilities retain their existing contracts.
- `--no-observation` may be combined with `--enable-native-clipboard`; neither flag performs an action at startup.

## Verification requirement

Use an injected observer factory that raises if called, start the real lifecycle/host structure, observe Dashboard readiness, request a bounded stop, and verify no supervisor checkpoint exists. This proves construction exclusion for the exercised host path without reading the screen.

