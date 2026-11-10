# M24B integration architecture decision review

- Date: 2026-11-03 (Asia/Shanghai)
- Scope: compare (A) two processes with scheduler-owned authenticated named pipe and (B) a unified assistant-run composition host, in light of M24B, M15, current process ownership, and the stated product direction toward a modular harness.
- Modified file: this handoff only.

## Decision

**Recommend B as the long-term product/deployment architecture:** add an explicit `assistant-run` composition host that owns startup and shutdown of the autonomy lifecycle/workers, Dashboard HTTP server, and fixed built-in module composition in one Python process. Keep the Dashboard and autonomy commands as supported diagnostic/compatibility entry points with clearly narrower semantics.

This is a product composition decision, not a decision to turn every service into an M15 module. Preserve `PersistentAutonomyService` as owner of the lifecycle lease, run state, worker supervision and scheduler worker. The new top-level composition object coordinates these independently owned services and injects a narrow, typed volatile clipboard-request interface from the Dashboard request handler to the scheduler-owned clipboard coordinator. Browser request threads must never call `WindowsClipboardAdapter` or own clipboard authority.

Route A remains a sound fallback if the product must preserve hard process isolation or cannot safely host both services in one process. It should be selected only with a trusted launcher that pairs the exact Dashboard process with the autonomy instance; a same-user pipe ACL alone does not authenticate the intended peer. Do not build both IPC and in-process paths as simultaneous M24B mechanisms.

This recommendation does **not** authorize implementation, shared-interface changes, clipboard runtime integration, or live clipboard access. Those require a coordinated, separately approved slice.

## Evidence and current boundaries

- `AGENTS.md` requires preservation of service ownership, narrow approved interfaces and explicit cross-module approval.
- `docs/handoffs/m24b-volatile-bridge-design.md` correctly assigns clipboard authority to the scheduler-owning runtime, rejects a Dashboard-only executor, and identifies the trusted Dashboard process pairing gap for a named pipe.
- `docs/project/M15_MODULAR_HOST_PLAN.md` explicitly limits M15-1 to one optional `conversation` module. It says autonomy, scheduler, supervisor, reflection and persistence remain separately owned, and the module host may not assume their lease/state/lifecycle. The M15 host is not a general application composition host or service locator.
- `autonomous_ai/__main__.py` currently dispatches `dashboard` and `autonomy-run` as separate CLI commands. `autonomy-run` explicitly constructs the worker functions and `PersistentAutonomyService`; `dashboard` separately invokes `serve_dashboard`.
- `autonomous_ai/autonomy.py` gives `PersistentAutonomyService` responsibility for acquiring/renewing/releasing the lifecycle lease, publishing run state and supervising workers. It is constructed around a caller-owned SQLite store.
- `autonomous_ai/dashboard.py` owns `DashboardService`, the threaded HTTP server and its close path. When configured, it constructs and closes `LocalConversationService` and the current `ModuleHost` for the Dashboard conversation composition.
- `autonomous_ai/module_host.py` is a fixed lifecycle host/registry, currently constrained to the conversation module. Its module context and grants are intentionally narrow; it has no general-purpose IPC, HTTP, arbitrary service dispatch or authority to own autonomy lifecycle.

## Option comparison

| Concern | A: two processes + authenticated pipe | B: unified assistant-run composition host |
|---|---|---|
| Lifecycle ownership | Autonomy remains the authority owner. Pipe listener must start only after lease acquisition and stop admission before lease release. Dashboard can outlive autonomy; each disconnect/restart invalidates transient review state. | One process owns deployment startup/shutdown and can order autonomy lease acquisition before opening clipboard admission. `PersistentAutonomyService` still owns its lease and worker semantics; composition coordinates the Dashboard server and service shutdown. |
| M24B volatile body | Must cross a process boundary. Requires strict framing, size cap, peer PID/token/session validation, trusted instance pairing, challenge nonce, replay prevention, timeout handling, and no spool/reconnect replay. | Can move through a typed in-process call into scheduler-owned volatile state without serializing through IPC. Still crosses the browser/HTTP boundary and must not be stored in browser persistence, logs, DB, events or snapshots. |
| Module boundaries | Preserves process isolation but requires a broker outside Dashboard and outside the generic ModuleHost. More deployment/authentication components. | Fits a fixed composition root and explicit narrow service references. Must keep ModuleHost a module lifecycle tool, not elevate it into a general service locator or let modules acquire arbitrary host authority. |
| Fault isolation | Better isolation: Dashboard crash/restart does not directly terminate autonomy; pipe loss is an explicit failure mode. OS process boundaries also limit shared memory and thread interference. | Weaker isolation: an uncaught fatal process failure or resource exhaustion can stop both Dashboard and autonomy. Use existing worker supervision, isolate request failures, avoid blocking HTTP threads, and make shutdown/order explicit. A Python thread is not a hard OS security boundary. |
| Permission model | Strong separation is possible, but same-user ACL alone is insufficient. Trusted launcher/registration must identify the specific Dashboard process; otherwise another same-user process may claim the pipe. | Removes peer authentication but increases the importance of an explicit call graph and typed capability object. Only the scheduler-owned coordinator can consume bound confirmation/budget and call the core. Dashboard code remains untrusted input handling, not an authority owner. |
| Startup and services | Two commands/services need an orchestrator/launcher, pairing protocol and independent health/readiness behavior. Starting autonomy alone must not silently imply a Dashboard peer; starting Dashboard alone has no bridge. | One command can start the runtime, wait for lifecycle readiness, then bind HTTP. Shutdown first closes HTTP admission and invalidates pending reviews, then asks runtime workers to stop and awaits lease release. Need define degraded behavior if optional HTTP startup fails after autonomy starts. |
| Testing | Requires protocol parser/security tests plus Windows pipe peer-token/PID/session tests, launcher pairing tests, process crash/restart/disconnect and no-replay acceptance. Fake in-memory IPC alone cannot prove OS peer identity. | Easier deterministic testing of request binding and narrow service seam in one process, plus existing component tests. Still needs concurrency, concurrent HTTP request, shutdown race and full host acceptance tests. Cannot claim process isolation. |
| Migration cost | Lower change to current CLI and deployment separation, but substantial security/deployment work for trusted peer pairing, pipe protocol, launcher and replay-safe status. | Higher composition/lifecycle work: new CLI host, server start/stop hooks, store/resource coordination and compatibility tests. Avoid rewriting internal services; wrap their existing owners. Long-term simpler request path and one cohesive product entry point. |
| Harness direction | Modular across OS processes, but adds protocol and orchestration complexity before there is a stable trusted launcher. | Better fit for a Python modular harness with fixed built-in components, while preserving component ownership behind explicit composition seams. |

## Why B is preferred

The main unresolved blocker for A is not pipe framing: the current two commands start independently and there is no trusted launcher relationship that identifies which same-user Dashboard process the autonomy host should trust. The bridge handoff already establishes that same-user ACL or loopback is not sufficient. Implementing the pipe first would either leave the endpoint unavailable or create an authority gap.

B removes that specific peer-pairing problem and lets volatile clipboard content travel directly from a validated Dashboard service request to a scheduler-owned coordinator. It also aligns the deployment story with the requested modular assistant harness: one entry point composes services while each service retains its own state, policy, and lifecycle responsibilities.

B is not automatically safer in all dimensions. It combines failure domains and shares process memory. Therefore the architecture must enforce a narrow call path, bounded HTTP request handling, independent worker supervision, fail-closed lifecycle gates and explicit shutdown sequencing. The browser remains a separate untrusted boundary, and local same-user software can still interact with the browser/UI. A single process does not make confirmation implicit or turn Dashboard into an authority.

## Required composition boundaries

1. **Composition root:** a new top-level `AssistantApplication` (name illustrative) owns construction and ordered startup/shutdown of existing services. It may construct the store/config and pass explicit dependencies, but does not absorb domain policy or copy service state.
2. **Autonomy ownership:** `PersistentAutonomyService` remains sole owner of its existing lease, run-state transitions, worker supervision and scheduler thread. The composition host observes a bounded readiness/result channel; it does not mutate lease rows or bypass scheduler lifecycle checks.
3. **Clipboard authority:** create a dedicated scheduler-owned clipboard coordinator that owns volatile request bodies, confirmation binding, lifecycle snapshots, one-shot claim, goal tool budget and durable prepared/verified/uncertain receipt. It invokes the approved low-level adapter in-process only after these checks. This is a new separately approved integration interface.
4. **Dashboard adapter:** Dashboard validates bounded request shape and renders the full exact preview. On confirmation it sends an opaque request identifier and binding evidence to the coordinator through a typed narrow interface. It cannot access the clipboard adapter, goal budget, raw scheduler, store write methods, or generic service locator.
5. **ModuleHost boundary:** keep M15 `ModuleHost` limited to fixed built-in module lifecycle as currently specified. `conversation` remains a Dashboard composition concern until its approved wrapper seam says otherwise. Do not register autonomy, Dashboard HTTP, scheduler or clipboard as arbitrary modules merely to make the application look modular.
6. **Compatibility commands:** retain `dashboard` as Dashboard-only diagnostic mode with no clipboard bridge or claim of runtime authority. Retain `autonomy-run` as autonomy-only mode with no Dashboard review surface. `assistant-run` is the sole supported integrated deployment mode for the M24B UI/runtime bridge.
7. **Privacy and no-replay:** plaintext stays only in short-lived in-process request/approval objects and the clipboard core's working memory. Confirmation binds IDs, digest/counts, operation, lifecycle/scheduler snapshot, attestation and expiry; it is consumed once. One goal tool-call budget unit covers the external write and readback. A durable prepared marker precedes the native mutation boundary. After that, any ambiguity is terminal uncertain with no retry/replay across HTTP, worker, process or host restart.

## Phased implementation boundaries

### Phase 0 — architecture and interface approval

Approve B as target deployment and the boundaries above. Reconcile M15's explicit non-ownership rule by treating the new composition root as a layer above ModuleHost. Specify the typed volatile coordinator request/result protocol, startup readiness semantics, rollback if Dashboard bind fails, and shutdown order. Update `INTERFACES.md` only in that separately approved contract task. Do not change code in this phase.

### Phase 1 — composition host without M24B

Add the unified CLI composition around existing autonomy and Dashboard owners, retaining their existing individual command paths. Implement deterministic startup/shutdown and readiness/failure behavior, preserving worker lease ownership, routes, settings semantics, database schema and existing service lifetime. Add host-level tests for startup order, partial startup failure, shutdown, and legacy command compatibility. No clipboard route or live clipboard call.

### Phase 2 — scheduler-owned volatile clipboard coordinator

In a separately approved coordinated 01/02/05/08 slice, define and implement the typed request seam. Add the volatile exact-body map and binding/expiry/one-shot claim in the scheduler authority; bind lifecycle/scheduler owner snapshots and non-sensitive attestation; couple one goal budget unit and durable prepared marker; restrict Dashboard to preview/confirmation/status presentation. Keep the core adapter low-level. Test persistence exclusion, concurrency races, cancellation at every boundary, process restart reconciliation and no replay using fakes only.

### Phase 3 — integrated local acceptance

After security review and explicit acceptance authorization, test the integrated HTTP-to-runtime flow using fake clipboard API first, including confirmation mismatch, duplicate/expired submit, pause/stop/lease loss, Dashboard close/restart, autonomy restart, lost response, timeout and uncertain terminal behavior. Separately obtain explicit live clipboard authorization for any Windows acceptance that reads/writes the OS clipboard. Do not infer it from approval of architecture or code.

### Alternative if process isolation is retained

If the controller selects A, keep the same scheduler-owned coordinator and state machine but place a dedicated pipe client/server around the typed contract. First create a trusted launcher/instance-registration model and prove server-side client PID, token SID, logon session and instance pairing on the target Windows host. Then specify fixed versioned framing, bounded request bytes, nonce/connection binding, one in-flight request, and disconnect/restart terminal semantics. Do not offer same-user ACL-only authorization or a Dashboard-local executor. The remainder of Phases 0, 2 and 3 still applies.

## Decisions and limitations

- **Recommendation:** B, unified `assistant-run` composition host, as the long-term deployment target.
- **M15 interpretation:** composition root is not a module and does not change the fixed module catalogue or grant model.
- **Compatibility:** separate Dashboard and autonomy commands remain useful but do not expose integrated M24B authority.
- **No implementation authorization:** no code, tests, `INTERFACES.md`, runtime route, or clipboard operation is changed or approved by this review.
- **Known trade-off:** B gives up OS process fault isolation between Dashboard and autonomy. If hard isolation becomes a requirement, choose A and fund trusted launcher pairing and Windows IPC security acceptance.
- **Decision requiring controller approval:** accept B as target and authorize a bounded Phase 0 interface/specification task. Subsequent code phases require separate approval.

## Verification and handoff

- Read root `AGENTS.md`, M24B volatile bridge handoff, M15 modular host plan and current `__main__.py`, `autonomy.py`, `dashboard.py`, and `module_host.py`.
- No tests run; no services started; no clipboard access performed.
- Interface changes: none. No code or `docs/project/INTERFACES.md` changes.
- Required documentation check: `git diff --check -- docs/handoffs/m24b-integration-architecture-decision.md` — pending at authoring time.
- Modified file: `docs/handoffs/m24b-integration-architecture-decision.md` only.
- Recommended next step: controller approves or rejects B and, if accepted, authorizes Phase 0 to define typed in-process contracts and lifecycle acceptance before implementation.

## Saveable summary

Module 01 recommends a unified `assistant-run` composition host for the final modular assistant, with autonomy, Dashboard and built-in modules running in one Python process. Keep `PersistentAutonomyService` as lease/worker authority and keep M15 `ModuleHost` limited to fixed module lifecycle; the composition root coordinates them without absorbing their policies. M24B plaintext should pass through a narrow typed in-process seam to a scheduler-owned approval/budget coordinator, never directly from Dashboard to the clipboard adapter. Preserve separate `dashboard` and `autonomy-run` commands as non-integrated diagnostic modes. This is an architecture recommendation only; implementation, interface changes and live clipboard access remain unapproved.
