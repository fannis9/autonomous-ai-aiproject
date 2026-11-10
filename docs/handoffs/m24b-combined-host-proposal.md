# Handoff: M24B combined assistant host implementation proposal

- Date: 2026-11-03 (Asia/Shanghai)
- Owner/module: Module 02 — runtime and persistence
- Status: proposal delivered; implementation not authorized by this document

## Goal and scope

Propose a concrete composition for a final desktop assistant host that owns the lifecycle/scheduler approval authority, Dashboard HTTP surface, and a volatile M24B clipboard request coordinator in one process. The Dashboard remains an operator surface. It cannot call the native clipboard adapter or write directly; confirmation, budget consumption, durable prepared transition, one-shot native operation, verification, and no-replay remain runtime-owned.

This is documentation only. No code, interface, database, service, or clipboard was changed or accessed.

## Current architecture evidence

- `autonomy-run` in `autonomous_ai/__main__.py` composes `PersistentAutonomyService`; that service owns the parent lifecycle lease and starts supervisor, scheduler, model guardian, and reminder workers as threads. The scheduler worker builds `AgentRuntime`, `ActionApprovalService`, `PersistentGoalScheduler`, and workflow runner using its own `SQLiteStore` connection. This worker is the current authority owner for goal dispatch and in-memory action arguments.
- `dashboard` currently takes a separate CLI path in `__main__.py`, builds `DashboardService`, then `serve_dashboard()` starts a loopback `DashboardHTTPServer`. `ThreadingHTTPServer` has bounded handler slots and gives each request a thread. `DashboardService` independently opens SQLite contexts and may construct a local conversation service.
- `ModuleHost` in `autonomous_ai/module_host.py` is a private in-process host for a fixed built-in conversation module only. It has revocable service bindings, callback timeouts and quarantine behavior. Its module docstring says Dashboard composition remains outside it, and no current production composition places the autonomy lifecycle or scheduler inside it. It is not currently the assistant process host requested here.
- `ActionApprovalService` allows `desktop_set_value` and `workspace_create_note` only; its `_pending` map deliberately retains exact arguments in the scheduler process. It cannot be casually extended to clipboard. M24B needs a dedicated authority path with its own confirmation binding, exact one-call budget semantics, prepared marker, and restart reconciliation under separately approved contracts.
- The approved clipboard core implementation is a Python module with an injectable native API boundary. Keep the plaintext and native call in the autonomy process; do not adopt the preflight's separate .NET helper without controller resolution of that conflict.

## Recommendation

Add an explicit `assistant-run` composition root as the supported integrated command. It owns one process and constructs:

1. A `PersistentAutonomyService` for lifecycle lease/control and worker supervision.
2. Its scheduler worker, which owns one `SQLiteStore` connection, `GoalManager`, `PersistentGoalScheduler`, `AgentRuntime`, current approval service, and a new dedicated `ClipboardRequestCoordinator`.
3. A Dashboard HTTP server and `DashboardService` in the same process, with dependency-injected narrow handles to the coordinator and metadata-only status reader.
4. One shared host stop signal that coordinates HTTP admission, runtime work, module shutdown, and lifecycle shutdown.

Do not try to add the Dashboard as a generic dynamic `ModuleHost` plugin in this slice. The existing host supports a single fixed conversation module and runs module callbacks on managed worker threads with timeout/quarantine semantics; it does not own the runtime's lifecycle/scheduler. Either keep a small explicit `AssistantHost` composition root separate from `ModuleHost`, or make a future reviewed expansion to a fixed catalogue whose declared services and shutdown order are sufficient. Do not imply current `ModuleHost` already provides this architecture.

`assistant-run` should preserve the existing command contract and behavior for `autonomy-run`, `dashboard`, `scheduler-run`, and related operator commands. The old commands remain supported and retain their existing modes. In particular, `dashboard` alone does not gain a local clipboard executor and must return a fixed unavailable response for M24B unless connected to the approved integrated host in a future mode; `autonomy-run` remains runtime-only until launched through the new integrated composition.

## Dependency injection and service handles

### Host-level services

The composition root creates shared immutable/configuration services and explicit lifecycle objects, but does not hand one mutable store connection to concurrent worker threads:

- `PersistentAutonomyService` remains the owner of the lifecycle run/lease/control contract. Its supervisor and scheduler workers continue opening their own `SQLiteStore` connections as today.
- `DashboardService` receives settings and read-only/status dependencies as today, plus a narrow `ClipboardDashboardPort` interface. This port exposes only `create_review(request)`, `confirm(request_id, binding, attestation)`, `cancel_pending(request_id)`, and `status(request_id)` with closed request/response records; it exposes no `ClipboardAdapter`, runtime object, store, GoalManager, model, or arbitrary callback.
- The concrete `ClipboardRequestCoordinator` is created inside the scheduler worker after the current scheduler identity can be queried. It owns volatile canonical bodies, review expiry/nonces, action/goal binding, and the only reference to a future approved clipboard core adapter. It uses the scheduler worker's store/goals and a narrow lifecycle/scheduler identity provider. It must never return its adapter or mutable internal request object to Dashboard.
- The coordinator's `status()` returns only a safe fixed projection (opaque IDs, digest/counts, status/error, timestamps); only the specific review call returns the canonical body to the authenticated Dashboard for one transient display. Do not add body or attestation free text to generic Dashboard snapshots or action projections.

### Cross-thread rendezvous in one process

Dashboard HTTP handler threads must not execute the clipboard action synchronously or call the adapter. They submit a bounded command to a scheduler-owned coordinator and wait for a bounded response. The coordinator serializes state-changing commands through one lock/queue or scheduler command executor and checks the live lifecycle/scheduler binding at execution time. Keep pending request count at one per active runtime and reject overload with a fixed busy error; queue item bounds and wait deadlines are explicit. The queue is in-memory only and never survives restart.

For review requests, the body is validated and canonicalized before retention; it is transferred to the scheduler coordinator, which calculates/verifies its binding and returns the exact canonical review data for `textContent` display. For confirm, Dashboard sends only opaque request/action IDs, digest/counts, attestation boolean, confirmation, and request-scoped challenge. Runtime obtains the body from its own volatile record, compares all bindings, rechecks leases/expiry/budget, atomically consumes approval and prepares the operation, and then calls the injected native adapter exactly once. Dashboard cannot supply a different body at confirm time.

If a shared queue is used, never expose raw queued command objects through generic future/result registries that can be enumerated or logged. Each response future must be one-shot and scoped to its originating handler; exceptions are converted to fixed codes before crossing back to the handler. Configure HTTP request body caps below the contract envelope maximum and reject transfer-encoding/duplicate JSON keys according to the Dashboard's strict parser contract.

## Thread ownership and blocking behavior

- Lifecycle supervision/control remains in the main host thread plus existing named worker threads.
- The HTTP server retains a bounded request-thread pool/slot semaphore. Those threads handle validation, CSRF/origin/token checks, transient preview serialization, and submission/wait only.
- The scheduler coordinator serializes M24B lifecycle and claim decisions. It does not share the Dashboard's `SQLiteStore` object; database transactions use the scheduler-owned connection in its owning thread or a deliberately created per-command connection under the existing store semantics.
- The approved clipboard core's native operation runs on its dedicated adapter worker thread according to the core implementation contract, with a narrow callback/result path to the coordinator. Dashboard threads never call native APIs. Do not hold database transactions or coordinator global locks during native clipboard calls; first commit the durable prepared/one-shot state, release locks, execute once, then commit the metadata result. A commit failure after possible mutation is uncertain.
- The host must avoid deadlock on shutdown: signal admission closed, stop accepting new HTTP requests, invalidate volatile previews, signal runtime cancellation, wait only within documented bounds, stop worker services, then release lifecycle lease/store resources. Do not wait for a Dashboard handler while holding coordinator locks it needs to unwind.

## Startup, health and stop order

Startup should be fail closed and ordered:

1. Validate CLI/config and bind the loopback HTTP socket before claiming to serve. Generate a fresh per-process Dashboard control token without printing or persisting it.
2. Open lifecycle composition and acquire the normal active autonomy lifecycle lease before advertising M24B availability. Build scheduler-owned runtime services and wait until the scheduler worker reports its fresh run/owner/parent identity and accepting state.
3. Create the in-memory coordinator bound to that scheduler identity; only then inject its narrow port into `DashboardService` and begin HTTP serving. If lifecycle/scheduler startup fails, close the listener and expose no M24B route as available. The host may optionally serve read-only Dashboard pages in a degraded state only if the UI clearly reports M24B unavailable and every action route fails closed.
4. On pause, stop, lease renewal failure, scheduler exit/fault, or host stop, mark the coordinator unavailable synchronously, expire unprepared volatile requests, and prevent any new confirmation/prepare transition. A prepared action is never retried; reconcile according to its durable state.
5. On process shutdown, stop HTTP admission and close the listener first; then invalidate pending UI review records and reject outstanding waiters with fixed unavailable/outcome-unknown responses. Request cancellation for work proven pre-write; if write may have begun, persist/retain uncertain state and do not replay. Stop scheduler/supervisor workers using existing bounded behavior, close local conversation module if present, then release the lifecycle lease and store handles.

`DashboardService.close()` currently handles only its conversation `ModuleHost` and service. The combined host must explicitly own both Dashboard server closure and service close; it must not assume that a successful `ModuleHost.shutdown()` stops autonomy workers or the HTTP server.

## Crash isolation and recovery

Single-process composition removes pipe transport but does not make the browser trusted. The same-origin/token controls and explicit user confirmation remain mandatory. A handler crash or browser disconnect drops the transient display/response but cannot roll back a consumed action. The coordinator catches bounded failures and converts them to closed statuses without echoing exception text.

On host crash/restart:

- All unprepared request bodies, confirmation state, nonces, and preview receipts are lost. They are not reconstructed from hashes, state rows, browser data, or event history. The user must start a new request and confirm it again.
- Any durable `prepared`/`executing` operation without a durable exact verified receipt is terminal `uncertain`. New host startup must reconcile it before offering another request and must never call the adapter for that old action again.
- A persisted verified receipt contains metadata only. Dashboard can retrieve only closed safe fields by opaque ID; receipt retrieval cannot execute or resume.
- A crash between OS success and durable result commit remains uncertain even if the clipboard happens to contain the submitted text. No automatic recovery read/write is allowed.
- A supervisor/HTTP worker fault must not be mistaken for a successful runtime stop or for permission to start a duplicate host. Preserve the existing lifecycle lease and fault status behavior.

## Compatibility and migration

- Keep `autonomy-run` as the existing headless/runtime mode, `dashboard` as the existing standalone Dashboard mode, and scheduler/control/status commands unchanged. They remain useful for tests, operations and phased migration.
- Add `assistant-run` as the integrated composition root; it may accept the current monitor/scheduler timing flags plus Dashboard port, with strict validation. Do not make `assistant-run` an alias that starts a dashboard-owned clipboard path.
- Keep old standalone `dashboard` behavior for existing non-M24B routes. M24B-specific review/confirm should report a fixed `runtime_unavailable`/feature-unavailable status if no in-process runtime port was injected. It must not create goals, consume budget, instantiate its own coordinator, or call the native core.
- Keep the old `autonomy-run` behavior intact. M24B routes are not offered in a separate dashboard process merely because both processes use the same SQLite database.
- The launcher/runbook migration can later recommend `assistant-run` as the normal final-assistant command after the new host's lifecycle, shutdown, dashboard security, and recovery acceptance passes. Do not remove old commands until separately approved and operationally migrated.
- The `ModuleHost` conversation module may remain optional and separately constructed within the same process. If retained, it receives no clipboard binding and cannot own clipboard state. A future fixed `AssistantHost` may supervise it, but M24B approval authority stays in the scheduler coordinator.

## Minimum implementation sequence — no shortcut

This is the smallest credible sequence that reaches actual runtime integration without a Dashboard-only executor:

1. **Freeze contracts and ownership (01/02/05/08/controller).** Resolve exact request/confirmation fields, sensitive-content attestation, safe metadata projection, budget transaction point, prepared marker/recovery semantics, adapter call contract, and error allowlist. Confirm Python in-process core implementation. Approve an `assistant-run` composition and narrow service-port interface. This proposal does not itself approve any interface/code change.
2. **Implement/test the runtime authority seam (02).** Add a dedicated clipboard coordinator inside scheduler worker composition, bound to live lifecycle/scheduler identity. Implement exact body binding, volatile request lifetime, one-shot confirmation consumption, budget decrement, atomic prepared/executing marker, metadata-only result persistence, and restart reconciliation. Use a fake clipboard port. Do not add Dashboard routes yet; prove all zero-call/uncertain/no-replay boundaries first.
3. **Implement/test the native core (05).** In its separately approved files, add the narrow Python module behind an injectable native API and fake API tests only. No live clipboard. Verify that result/error structures never contain plaintext and that the native call is exactly once with independent readback.
4. **Build integrated host composition (02).** Add `assistant-run`, explicit startup readiness and bounded shutdown ordering, then inject only the narrow Dashboard port into the server composition. Keep standalone commands unchanged. Add tests proving there is one lifecycle/scheduler owner and Dashboard never receives the adapter/store/runtime authority objects.
5. **Wire the Dashboard transient UI/routes (08).** Add strict authenticated POST paths for request/review/confirm/status, `textContent` display, explicit non-sensitive attestation, overwrite warning, no-store responses, expiry/clear behavior, late-response suppression, and fixed errors. Handler threads only call the narrow port. Test malformed requests, duplicate confirms, unload/reload, stale binding, overload/backpressure and no plaintext in snapshots/logs.
6. **Integrated synthetic acceptance (02/08/05).** Run all-fake end-to-end tests through `assistant-run` composition without starting model, service, or native clipboard calls. Cover stale/stopped lifecycle, budget exhaustion, concurrent confirms, runtime crash at every mutation boundary, status recovery, no replay and metadata-only durable state. Review ownership-specific focused suites.
7. **Independent security review and live gate.** 01/08/controller review the integrated diff and synthetic evidence. Only a later explicit live acceptance authorization can permit one non-sensitive test value to reach the OS clipboard, with exact fresh confirmation and manual containment. No live operation is part of the implementation sequence by default.

There is no shortcut where Dashboard itself creates the goal, calls the native adapter, or records a local “success” receipt. Without steps 1–6, the feature remains unavailable in the integrated host.

## Proposed file ownership for a future authorized implementation

This proposal edits none of these paths. A later approval should assign disjoint ownership explicitly:

- **02 runtime/host:** `autonomous_ai/__main__.py` (or a new `autonomous_ai/assistant_host.py` composition root), `autonomous_ai/autonomy.py` only if lifecycle host APIs need a narrow addition, `autonomous_ai/dashboard.py` only for dependency injection wiring (route behavior owned by 08), new `autonomous_ai/clipboard_runtime.py` or equivalent coordinator, focused runtime/host tests, and one implementation handoff. Avoid editing `action_approval.py`/`action_projections.py` until the controller approves the dedicated clipboard approval contract; prefer a distinct typed seam rather than making clipboard look like a generic desktop action.
- **05 core:** only `autonomous_ai/clipboard.py`, `tests/test_clipboard.py`, and its assigned handoff, as currently authorized.
- **08 Dashboard:** `dashboard.py` route/UI changes only if the controller explicitly partitions route ownership, `dashboard_static/index.html`, `app.js`, style and Dashboard tests. Coordinate the shared `dashboard.py` file owner before changes.
- **01/controller:** contract, shared interface and lifecycle/budget state semantics, including any additions to `docs/project/INTERFACES.md`.
- No database schema migration is assumed. If existing state/event types cannot atomically record prepared/verified/uncertain metadata with the approved safe fields, stop and propose the smallest persistence extension for explicit controller review.

## Modified files

- `docs/handoffs/m24b-combined-host-proposal.md` only.

## Interface changes

None. The command, dependency-injection ports, coordinator methods, and persistence behavior in this proposal are design recommendations, not implemented or approved interfaces.

## Verification performed

- Read root `AGENTS.md` and `docs/handoffs/m24b-volatile-bridge-design.md`.
- Inspected the `autonomy-run` worker construction, `PersistentAutonomyService`, `serve_dashboard()`, `DashboardHTTPServer`, `DashboardService`, `ModuleHost` lifecycle/binding behavior, and current action approval ownership.
- No tests run; no code, interface, database or service changed; no clipboard API accessed.
- `git diff --check -- docs/handoffs/m24b-combined-host-proposal.md`: passed. Reviewed the complete new handoff and confirmed the only changed path is this authorized file.

## Known issues and limitations

- Current `ModuleHost` does not own the autonomy lifecycle or Dashboard and must not be described as a ready-made combined host.
- Current Dashboard standalone command has no runtime-owned clipboard request coordinator, and current approval service does not admit clipboard.
- The prepared marker and budget path need a controller-approved, transactionally sound contract before implementation. A separate clipboard core preflight's .NET helper idea conflicts with the approved Python core decision and must be resolved upstream.
- Multi-threaded HTTP behavior, main-host shutdown, and browser lifecycle have not been exercised with this proposed composition.

## Cross-module impact

Future implementation affects 01 contract/interfaces, 02 runtime/host, 05 clipboard core, 08 Dashboard/security, and deployment/runbook ownership. This proposal itself changes no other module.

## Decisions requiring approval

- Approve or revise `assistant-run` as the integrated composition and define whether it becomes the recommended final-assistant entry point after acceptance.
- Approve the coordinator/port boundary, lifecycle and worker ownership, safe receipt/status contract, and implementation file partition before coding.
- Resolve exact confirmation/budget/prepared/recovery semantics and Python core alignment before implementation.
- Live clipboard access/write remains separately gated and is not authorized here.

## Recommended next step

Have 01 and 08 review the service-port, browser confirmation and safe result boundary. Have the controller freeze the clipboard authority/persistence contract and approve a bounded multi-module implementation sequence beginning with the fake-backed runtime coordinator, then the native core and integrated host, then Dashboard routes/UI.
