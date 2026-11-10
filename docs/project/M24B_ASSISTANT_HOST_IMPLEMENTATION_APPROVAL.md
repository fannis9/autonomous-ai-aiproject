# M24B unified assistant host — Phase 1 implementation approval

Date: 2026-11-03
Controller decision: **implement the unified composition host without clipboard integration or live clipboard access**

## Architecture decision

Adopt the reviewed route B: a new `assistant-run` product entry point composes the existing autonomy lifecycle/workers, local Dashboard HTTP server and fixed built-in module wiring in one Python process. `PersistentAutonomyService` remains the only lifecycle lease/worker authority. The M15 `ModuleHost` remains a fixed module lifecycle component and is not promoted into a service locator or autonomy owner.

The existing standalone `autonomy-run` and `dashboard` commands remain supported compatibility/diagnostic modes. They do not expose integrated clipboard capability. No named-pipe bridge will be implemented in parallel with the in-process route.

## Authorized Phase 1 behavior

1. Add a small composition root (`AssistantApplication` or equivalent) with explicit injected autonomy runner/readiness probe and Dashboard server handle/factory.
2. Start autonomy first. Open Dashboard admission only after authoritative current-run readiness proves the expected autonomy run owns a fresh lease and is running or paused according to the existing lifecycle contract.
3. If autonomy fails or exits before readiness, never start Dashboard and return a fixed safe host result.
4. If Dashboard construction/bind/start fails after autonomy is ready, revoke Dashboard admission, request the injected autonomy stop event, wait boundedly for lifecycle cleanup/lease release, and report a fixed fault. Do not leave a background lifecycle thread.
5. On normal external stop or KeyboardInterrupt: stop accepting Dashboard requests, close Dashboard/service resources, signal autonomy stop, join boundedly, and report actual final status. If either component exits/faults unexpectedly, shut down the other.
6. Dashboard HTTP request threads remain ordinary Dashboard threads. This phase provides no scheduler, goal manager, action approval, store writer, clipboard adapter or generic application reference to them.
7. Preserve loopback binding, control-token/Origin/Host/no-store behavior, handler caps, current routes, database semantics and existing standalone commands.
8. Add `assistant-run --port` as an integrated CLI entry point. It uses the same model/settings requirements and existing worker construction as `autonomy-run`; common construction must be factored rather than copied into a second divergent runtime.
9. No clipboard route, coordinator, confirmation, action projection, budget path, persistence change or native clipboard call is permitted in Phase 1.

## Authorized files for Module 02

- `autonomous_ai/assistant_host.py` (new)
- `autonomous_ai/__main__.py`
- `autonomous_ai/dashboard.py` only for a narrow start/stop server handle or factory that preserves `serve_dashboard`
- `tests/test_assistant_host.py` (new)
- `tests/test_dashboard.py` only if required for server-handle compatibility
- `tests/test_autonomy.py` or a new focused CLI fixture only if common worker construction needs coverage
- `docs/handoffs/m24b-assistant-host-phase1.md` (new)

Do not edit clipboard core, action approval/projections, runtime domain logic, autonomy lifecycle semantics, store/schema, Dashboard static files, launcher scripts, module registry or shared interface documents in this slice. If clean reuse requires a file outside the list, stop and propose it.

## Required verification

- Autonomy not ready/faulted means zero Dashboard start.
- Dashboard bind/start failure stops and joins autonomy; no live lease remains in the fixture.
- Normal integrated startup exposes Dashboard only after readiness and stops in the required order.
- Unexpected Dashboard exit stops autonomy; unexpected autonomy exit stops Dashboard.
- Bounded join timeout is visible as fault/uncertain host state, never clean success.
- Existing standalone `dashboard` and `autonomy-run` behavior and relevant tests remain unchanged.
- No clipboard import/call/route exists in the host slice.
- Focused host/lifecycle/Dashboard tests, Python compilation and diff checks pass.

## Acceptance limits

This phase establishes the final modular process shape only. It does not implement M24B runtime authority, volatile request storage, Web confirmation or any live clipboard behavior. The integrated host must pass an independent Module 08 review before Phase 2 is authorized.
