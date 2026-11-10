# Handoff: M24B unified assistant host — Phase 1

- Date: 2026-11-03 (Asia/Shanghai)
- Owner/module: Module 02 — runtime and persistence
- Status: delivered for approved Phase 1 scope

## Goal and scope

Add `assistant-run`, a single-process composition that starts the existing autonomy lifecycle first, waits for an authoritative current-run/fresh-lease readiness probe, then opens the existing local Dashboard. The Dashboard receives no runtime/store/approval/native adapter authority. Standalone `autonomy-run` and `dashboard` remain supported. No clipboard route/import/call, clipboard coordinator, persistence change, or live clipboard access was added.

## Modified files

- `autonomous_ai/assistant_host.py` — injected host supervision, readiness gate, failure propagation, bounded handler drain/abort before autonomy signalling, bounded autonomy join and safe fixed host result.
- `autonomous_ai/__main__.py` — `assistant-run --port` and shared autonomy worker construction. The integrated lifecycle creates its SQLite store inside its lifecycle thread; standalone `autonomy-run` retains its existing caller-thread construction/run path.
- `autonomous_ai/dashboard.py` — server admission gate, active-handler tracking and bounded drain/abort methods; Dashboard handle exposes `drain()`/`abort_handlers()` and keeps existing `serve_dashboard()` entry point and request behavior.
- `tests/test_assistant_host.py` — fake lifecycle/Dashboard tests for readiness, startup failure, handler drain ordering, timeout/abort, KeyboardInterrupt, unexpected component exits and join timeout; a real local fake HTTP handler test verifies admission closure and active-count drain.
- `tests/test_autonomy_cli_injection.py` — injected `assistant-run` composition test and Dashboard startup-failure lease-release test.
- `docs/handoffs/m24b-assistant-host-phase1.md` — this handoff.

The files were authorized by `docs/project/M24B_ASSISTANT_HOST_IMPLEMENTATION_APPROVAL.md`. Existing dirty/untracked work in those paths was preserved; no other path was changed for this task.

## Interface changes

Added the `assistant-run --port` CLI entry point and an internal `AssistantApplication`/`DashboardServerHandle` composition seam. No shared public interface document or persistence schema changed. This phase exposes no clipboard capability.

## Behavior and architecture

- The current `PersistentAutonomyService` and its worker construction are reused once; no second copy of the production worker assembly was added.
- Integrated mode constructs the lifecycle service and its SQLite connection in the autonomy host thread, preserving SQLite thread affinity. The readiness probe verifies current run ID, running/paused state, matching run/lease owner, fresh lease expiry, and run/pause control before constructing/starting Dashboard.
- Dashboard construction/bind/start failure closes any partially created Dashboard resources, signals and joins autonomy, and returns a fixed fault. The integration test confirms the lifecycle lease is released.
- External stop and KeyboardInterrupt close Dashboard admission, stop the serving loop, and wait for accepted handler threads before closing Dashboard resources and signalling/joining autonomy. Unexpected exit/failure on either side closes the other side. A bounded join timeout returns a fault.
- If handler drain times out, the host closes active client sockets and performs a short bounded grace drain, then closes Dashboard resources and signals autonomy with fixed `dashboard_drain_timeout`. It never reports this path as clean. A handler stuck beyond socket abort can remain a daemon thread; Phase 1 Dashboard receives no in-process autonomy service/runner/store handle, and this timeout path is faulted for operator review.
- Existing standalone command paths remain separate and unchanged in behavior. `assistant-run` performs no clipboard imports, routes, calls, or runtime clipboard authority.

## Verification performed

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_assistant_host tests.test_autonomy tests.test_autonomy_cli_injection -q` — **33 tests passed**.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_cli_literal_recovery -v` — **6 tests passed** in 62.674s (includes its designed 60-second lease-expiry recovery wait).
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_cli_process_recovery -q` — **1 test passed** in 60.975s (includes its designed lease-expiry recovery wait).
- PowerShell `$env:PYTHONUTF8='1'; & 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_dashboard -q` — 37 tests run; **35 passed, 2 failed**. The remaining failures are the existing note catalog fixture not being returned and note read endpoint returning 409 instead of 200; neither note route/repository nor `tests/test_dashboard.py` was changed here. UTF-8 mode avoids the earlier Windows-default-codepage error in the test's static JavaScript read.
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m py_compile autonomous_ai/assistant_host.py autonomous_ai/__main__.py autonomous_ai/dashboard.py tests/test_assistant_host.py tests/test_autonomy_cli_injection.py` — passed.
- `git diff --check -- autonomous_ai/__main__.py autonomous_ai/dashboard.py` and scoped trailing-whitespace check — passed.
- Static search for `clipboard` across the host/CLI/Dashboard implementation and host/CLI tests returned no matches.
- No live service, production database, model or clipboard was used.

## Known issues and limitations

- Phase 1 is only the unified process shape; there is no M24B runtime approval/coordinator or Dashboard route.
- Dashboard HTTP handler threads remain independent, bounded Dashboard threads. This phase gives them no scheduler or native adapter handle.
- The full Dashboard suite has two note-related failures recorded above; they need owner review outside this bounded host task.
- On the drain-timeout fault path, Python cannot forcibly terminate a handler stuck in application code. The server closes its client socket, stops admission, waits the bounded grace interval, closes Dashboard-owned resources, and signals autonomy only after that bounded failure boundary. The fault result is never a clean-stop claim. Phase 1 has no Dashboard-to-autonomy object handle; request-local work may still be unwinding when the host reports the fault.
- Worker join behavior remains governed by existing `PersistentAutonomyService`; the host treats a faulted lifecycle result or host-thread join timeout as failure and does not claim a clean stop.

## Cross-module impact

This host establishes a composition point for later 08 Dashboard wiring and 05 clipboard core integration, but neither is implemented here. M24B Phase 2 still requires a separately approved runtime confirmation/budget/prepared/no-replay seam and independent Module 08 review. Existing lifecycle and Dashboard domain contracts were not changed.

## Decisions requiring approval

- No additional decision is requested for the delivered Phase 1 code. Phase 2 runtime clipboard authority and route/UI wiring remain outside this approval and require separate controller authorization.
- Module 08 should independently review the integrated host lifecycle and failure behavior before Phase 2.

## Recommended next step

Request independent Module 08 review of startup readiness, shutdown ordering, Dashboard admission and standalone compatibility. Keep clipboard unavailable until a later approval defines and implements the runtime authority seam.
