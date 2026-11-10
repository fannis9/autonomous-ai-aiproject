# M24B assistant host — Phase 1 independent security review

- Date: 2026-11-03
- Reviewer: Module 08 — safety, tests and integration
- Initial decision: **ACCEPT WITH REQUIRED CHANGES** (handler-drain requirement; see original review below)
- Final re-review decision: **ACCEPT** for Phase 1 host scope, with bounded-drain limitation documented
- Scope: Phase 1 host composition only; no Phase 2 clipboard integration

## Initial decision (superseded by re-review below)

The startup gate, lifecycle ownership, fixed failure reporting, standalone command preservation, and clipboard exclusion are supported by the implementation and focused tests. However, the promised shutdown order is only partially established: Dashboard shutdown stops the HTTP accept/serve loop, but its daemon request-handler threads are not drained or joined before the host signals autonomy to stop. The application therefore cannot claim that Dashboard is fully quiesced before autonomy shutdown. Resolve this before treating the Phase 1 shutdown guarantee as complete or using the host for a later runtime bridge.

This is an integration blocker, not a finding of current clipboard access. Phase 1 has no clipboard route/import/call or scheduler/native handle in the Dashboard. No code change was made in this review.

## Evidence reviewed

- `autonomous_ai/assistant_host.py`: starts the injected autonomy runner on a dedicated thread; waits for readiness before constructing/starting Dashboard; stops and joins autonomy on readiness failure; closes Dashboard before signalling autonomy on normal stop, KeyboardInterrupt, Dashboard failure, and autonomy exit; reports bounded autonomy join timeout as fault. Dashboard start failure closes a partially constructed handle and stops/joins autonomy.
- `autonomous_ai/__main__.py`: integrated mode constructs `PersistentAutonomyService` and its SQLite connection inside the host-owned lifecycle thread. Its readiness probe binds to the expected `service.run_id`, `running`/`paused` run state, matching run/lease owner, fresh lease expiry and current run/pause control. Existing worker construction is factored through one `build_service`; standalone `autonomy-run` continues to call that builder on its existing path. `assistant-run --port` is an additive entry point.
- `autonomous_ai/dashboard.py`: `create_dashboard_handle` returns an unstarted handle; socket binding occurs at construction, while request acceptance starts only in `start()`. `serve_dashboard()` remains present. `DashboardHTTPServer` preserves loopback use at call sites, request-slot cap, request deadlines, existing auth and no-store handling. But `daemon_threads = True` means `server_close()` does not join active request threads; `DashboardServerHandle.close()` closes the listening server and service resources without tracking/draining those handlers.
- `tests/test_assistant_host.py`: covers not-ready means no Dashboard construction/start, Dashboard start failure cleanup, normal and KeyboardInterrupt ordering, unexpected autonomy and Dashboard exits, and bounded autonomy join fault.
- `tests/test_autonomy_cli_injection.py`: covers integrated worker reuse/readiness ordering, Dashboard shutdown before autonomy stop, and Dashboard startup failure releasing the lifecycle lease. Existing standalone `autonomy-run` tests remain present.
- Static search `rg -n -i "clipboard" autonomous_ai/assistant_host.py autonomous_ai/__main__.py autonomous_ai/dashboard.py tests/test_assistant_host.py tests/test_autonomy_cli_injection.py` returned no matches. `assistant_host.py`, `__main__.py`, and `dashboard.py` contain no clipboard import, route, adapter call or capability wiring.

## Original required change (resolved in re-review)

**Boundedly quiesce Dashboard request handlers before stopping autonomy.** `DashboardHTTPServer` sets `daemon_threads = True`; `ThreadingHTTPServer.shutdown()` ends `serve_forever`, and `server_close()` does not wait for daemon handler threads. `AssistantApplication._close_dashboard()` then signals autonomy immediately after `shutdown()` and `close()`. An already accepted handler may still be executing against Dashboard services while autonomy shutdown begins.

Add a bounded active-handler drain/close contract to the Dashboard handle (or another approved mechanism) and make host shutdown wait for that completion before setting `autonomy_stop`. On drain timeout, return a fixed host fault and do not report a clean ordered shutdown. Keep handler joins bounded and preserve existing request deadlines/caps. Add a deterministic test with a deliberately blocked fake/live-local handler: stop the host, assert new requests are no longer admitted, assert autonomy stop is not signalled until the in-flight handler exits or the bounded drain fails, and assert timeout is reported as fault. Do not wait indefinitely for a handler.

## Other checks and limitations

| Gate | Review result |
|---|---|
| Autonomy readiness before Dashboard | Pass by source/tests: authoritative probe checks current run ID and fresh matching lease owner/status/control; Dashboard factory is not called if readiness never passes or autonomy has already completed. A narrow TOCTOU remains between a successful probe and Dashboard `start`; the host watches unexpected lifecycle exit and closes Dashboard, but readiness is a sampled gate rather than an atomic lease lock. Keep the Dashboard capability-free in Phase 1 and recheck before serving if integration changes widen its authority. |
| Dashboard bind/start failure | Pass by source/tests: partially created handle shutdown/close is attempted; autonomy stop is signalled and bounded join performed; injected CLI test observes lifecycle lease release. |
| Normal stop ordering | Partial: call order is Dashboard shutdown/close, then autonomy stop/join; full request-thread quiescence is not guaranteed (required change above). |
| Unexpected component exit | Pass at host-loop level: finished/faulted autonomy or an exited Dashboard handle selects a fault and closes the other side. Existing underlying autonomous worker join can still time out; the host reports that as fault, never clean success. |
| Standalone compatibility | Pass by source: standalone `dashboard` continues through `serve_dashboard`; standalone `autonomy-run` retains its existing service execution path and shared builder. Handoff reports focused tests. |
| Clipboard exclusion | Pass by static search and source inspection: no clipboard import, route, call, adapter construction, or capability leak in Phase 1 host/CLI/Dashboard changes. |
| Independent test execution | Not completed in this environment. The configured `python` executable is inaccessible; `py -0p` reports no installed Python. Controller handoff reports 30/30 host/autonomy tests and 37/37 Dashboard tests passing, but I could not independently reproduce them. The delivered handoff previously recorded three full-Dashboard failures; reconcile that evidence in the next acceptance record rather than treating this review as a rerun. |
| Production/live behavior | Not exercised: no service was started/stopped and no clipboard API was accessed, per scope. |

## Next-phase preconditions

Before Phase 2 clipboard work:

1. Complete the bounded Dashboard handler drain and ordering test, then rerun focused host/autonomy, Dashboard and standalone CLI regression suites in an environment with the approved Python runtime.
2. Confirm the current independent Dashboard suite result, including resolution or explicit disposition of the three failures in the Phase 1 handoff.
3. Keep `assistant-run` the only route that can ever receive a later runtime bridge capability. Standalone `dashboard` must remain clipboard-unavailable; no Dashboard HTTP handler may call the clipboard core or scheduler executor directly.
4. Obtain separate controller approval for Phase 2 confirmation, volatile content, scheduler-owned budget/prepared/no-replay and runtime authority wiring. This Phase 1 review authorizes none of it.

## Initial handoff summary (historical; superseded below)

Goal/scope: independently review the M24B unified assistant-run Phase 1 startup/readiness, Dashboard admission and failure cleanup, stop ordering, component exit handling, standalone compatibility, and absence of clipboard capability. Modified file: `docs/handoffs/m24b-assistant-host-phase1-review.md` only. Interface changes: none. Verification: static source/test review and a clipboard-string search; attempted required test execution was unavailable because no Python installation is accessible in this environment. Known blocker: Dashboard HTTP daemon handlers are not drained before autonomy stop, so complete Dashboard-first shutdown is not proven. Known limitation: production services and clipboard were not accessed; readiness/lease check is sampled, and existing lifecycle join timeout can leave a daemon thread but is reported as fault. Cross-module impact: Phase 1 host/Dashboard only; Phase 2 remains outside scope. Decision needed: resolve handler quiescence before claiming shutdown guarantee/advancing integration, and separately authorize Phase 2. Recommended next step: add and verify bounded handler drain, then reconcile current Dashboard suite evidence.

## Required-change re-review — 2026-11-03

### Final decision

**ACCEPT** for the authorized Phase 1 host composition. The original handler-drain finding is resolved in the reviewed source and tests. This acceptance is limited to host lifecycle composition; it does not authorize Phase 2, clipboard integration, or live clipboard access.

### Re-review evidence

- `DashboardHTTPServer` now maintains an admission gate, a bounded handler semaphore, a condition-protected active socket set, and an idempotent finish path. `process_request` checks admission both before and after acquiring a slot, so a shutdown racing with accept either tracks the request for drain or rejects it and releases the slot. `_handler_finished` removes/releases only if the socket is still tracked, preventing duplicate finish paths from double-releasing capacity.
- `DashboardServerHandle.shutdown()` closes admission before stopping `serve_forever`. `AssistantApplication._close_dashboard()` then drains handlers with a bound; on timeout it aborts active client sockets, waits only for a short grace, closes Dashboard resources, returns fixed `dashboard_drain_timeout`, and only then signals autonomy stop. A timed-out drain remains a host fault even if a handler exits during abort grace; it cannot become a clean shutdown. This is conservative and matches the approved bounded-failure behavior.
- Cleanup order is shutdown/stop admission → drain → abort if necessary → bounded abort grace → `server_close()`/service close → autonomy stop and bounded join. `server_close()` no longer carries the drain responsibility; the explicit active-handler condition does. The standalone `serve_dashboard()` path remains present and its `finally` still closes the server/service; existing standalone behavior is preserved, with no clipboard route or capability.
- New tests cover a blocked handler that drains before autonomy stop and rejects new admission, a timeout that aborts and returns `dashboard_drain_timeout` before autonomy stop, and a real local HTTP server handler counted/rejected/drained. Existing host tests continue to cover startup/readiness, bind/start failure, component exits, KeyboardInterrupt and bounded autonomy join.
- Static search across `assistant_host.py`, `__main__.py`, `dashboard.py`, and host/CLI tests again found no `clipboard` references. No clipboard import, route, call, adapter construction or capability reaches the Phase 1 host.

### Verification and limits

The controller reports these current results: `python -m unittest tests.test_assistant_host tests.test_autonomy_cli_injection tests.test_autonomy -q` — 33/33 passed; `python -m unittest tests.test_dashboard -v` — 37/37 passed. My independent attempts could not run because `python` is unavailable on PATH and `py -0p` reports no installed Python. The previous Phase 1 handoff's three Dashboard failures are therefore superseded by the controller's later 37/37 run, but were not independently reconciled in this environment. No service was started/stopped and no clipboard API was accessed.

Bounded drain cannot forcibly terminate Python code stuck outside socket I/O. On timeout the server closes the tracked client sockets, allows only the configured short grace, closes Dashboard resources and reports a fault before stopping autonomy; a handler stuck in application code may remain as a daemon thread. This is explicitly not a clean shutdown. Future runtime integration must preserve this fault behavior and must not infer that socket abort proves handler cancellation.

The readiness predicate remains a sampled fresh run/lease check immediately before Dashboard construction/start, not a lease held atomically across the transition. The host monitors unexpected autonomy exit and tears Dashboard down. Phase 1 exposes no scheduler/runtime/clipboard authority to Dashboard handlers, so this sampling race does not grant clipboard capability; any later authority-bearing integration needs a fresh controller-approved concurrency design.

### Phase 2 preconditions

1. Keep the bounded admission/drain/abort sequence and fixed timeout fault in future changes; add the same ordering assertions to any new bridge handlers.
2. Treat stale or late handler work after abort as possible until its tracked thread actually finishes; do not persist/replay transient content and do not claim clean shutdown on drain timeout.
3. Preserve standalone `dashboard` as clipboard-unavailable and keep all runtime clipboard authority in a scheduler-owned executor. Do not give handler threads a generic runtime/store/clipboard object.
4. Obtain separate controller authorization for Phase 2 confirmation, volatile content, budget, durable prepared/no-replay state and runtime wiring. This review does not approve those changes or a live clipboard operation.

### Updated handoff summary

Goal/scope: re-review the Phase 1 REQUIRED CHANGE for Dashboard handler admission/draining, race-safe counter/slot release, shutdown order, timeout semantics, standalone compatibility and clipboard exclusion. Modified file: this review handoff only. Interface changes: none. Final decision: ACCEPT for Phase 1 scope. Verification: re-reviewed implementation and added deterministic/fake plus real-local-server tests; controller reports 33/33 host/autonomy/CLI and 37/37 Dashboard tests. Local rerun unavailable because no Python interpreter is installed/accessibly configured. Known limits: native clipboard remains unapproved; readiness is sampled; a handler stuck in application code may survive socket abort but causes fixed fault, never clean success. Cross-module impact: host and Dashboard only; Phase 2 remains gated. Recommended next step: retain the lifecycle/timeout behavior and seek separate Phase 2 approval only after its volatile authority and confirmation design is reviewed.
