# M15 Dashboard / Conversation Module Seam Audit

## Goal and scope

Audit the current Dashboard, static UI, local conversation service, and CLI startup wiring as a design input for M15. The goal is to make M14A local conversation the first fixed built-in module in a Dashboard module catalog while preserving its transport, process-local session, lifecycle gate, no-persistent-body rule, and same-origin/token checks.

This task is read-only apart from this handoff. It does not implement a module registry, route mount, plugin loader, or third-party module support.

## Current seam

- `autonomous_ai/dashboard.py:61-80`: `DashboardService` is both the snapshot/action facade and the owner of an optional `local_conversation` service. It constructs `LocalConversationService` when the caller injects an adapter and closes it from `DashboardService.close()`.
- `autonomous_ai/dashboard.py:165-365`: `snapshot()` manually composes a fixed `schema_version: 1` response and allowlists/redacts fields. The current stable-key candidate is in `docs/project/INTERFACES.md`; it has no module catalog. Its `capabilities` object is descriptive and already states that autonomy/model start are unavailable.
- `autonomous_ai/dashboard.py:1073-1136`: `_conversation_route()` is an explicit path/method allowlist for `/api/conversation`, `/turn`, `/cancel`, `/reset`, and `/status`. It calls the service directly; it rejects query/fragment, applies Host/token/Origin checks, and uses fixed request/response schemas. No route discovery or module-controlled handler exists.
- `autonomous_ai/dashboard.py:1155-1224`: `do_GET` and `do_POST` first delegate to the explicitly coded conversation route helper, then handle existing snapshot/action/static routes. `POST /api/action` remains a separate allowlisted control surface.
- `autonomous_ai/dashboard.py:1229-1245`: `serve_dashboard()` accepts an optional conversation adapter, creates one `DashboardService`, and closes it at process shutdown.
- `autonomous_ai/__main__.py:273-283`: the `dashboard` command constructs `LiteralLoopbackAdapter` with literal `127.0.0.1:8080`, selector/public ID `local-model`, and injects it into `serve_dashboard()`. This is explicit startup wiring, not dynamic module loading.
- `autonomous_ai/local_conversation.py:360-405, 499-588, 590-855`: `LocalConversationService` owns the RAM session, receipts, lifecycle polling/admission, generation single-flight gate, publication, cancel/reset, and shutdown. `status()` returns a wider conversation-specific projection (counts, latency, model ID, stable error code); `messages()` returns session ID and transcript. These are currently reached only through the guarded conversation routes.
- `autonomous_ai/dashboard_static/index.html:107-117` and `app.js:804-930`: the UI has a hard-coded local-conversation panel and calls the conversation routes directly. It refreshes transcript/status every five seconds while the autonomy snapshot says the lifecycle run is running. It has no general module list, version field, or module start/stop controls. Text is rendered through `textContent`.
- `GET /api/snapshot` is currently a read-only loopback route without the conversation token check; `GET /api/conversation*` uses the exact conversation Host/token/Origin boundary. The snapshot contains sanitized runtime metadata; it must not become a path for returning transcript or conversation internals.

The current coupling is simple and explicit, but a new built-in module will otherwise require another `DashboardService` field, another route branch, another static UI section, and more hand-coded status. The safe seam is a fixed presentation catalog over explicitly wired services, not a general module-owned router.

## Recommended minimal adapter

Add a Dashboard-owned immutable descriptor/read-model boundary, with a fixed in-code catalog built during `DashboardService` construction:

```text
BuiltInModuleDescriptor
  module_id          fixed enum, initially "local_conversation"
  display_name       fixed safe label
  contract_version   public adapter/UI contract version, not git/build metadata
  enabled            startup wiring fact
  health             coarse allowlisted enum
  lifecycle_owner    fixed enum, e.g. dashboard_process / autonomy_run
  controls           descriptive fixed enum list; never executable callbacks
```

The first record is produced by a `LocalConversationDashboardAdapter` (or equivalent narrow projector) around the already-created `LocalConversationService`. It reports only a safe summary and delegates no HTTP or routing behavior. Keep `DashboardService.local_conversation` as the service used by the existing routes during the first migration; the catalog must not become a second owner of its lifecycle or session.

The catalog should be a tuple/immutable mapping of compiled-in entries in a fixed order. The constructor should accept the already-approved service/adapter explicitly, as it does today. Do not accept module names, import strings, filesystem paths, Python entry points, route prefixes, or arbitrary handler factories from config, HTTP input, or model output.

### Safe module summary

The dashboard list should need only:

- fixed ID and display label;
- public contract version;
- registered/enabled state (`enabled` versus `not_configured`);
- one coarse health/readiness state (`ready`, `busy`, `waiting_for_lifecycle`, `degraded`, `disabled`);
- lifecycle ownership text (Dashboard process start/stop; conversation admission requires a valid autonomy run and lease);
- descriptive operations such as `send`, `cancel`, and `reset`.

Do not serialize transcript, prompt/response, session/request IDs, receipt maps, active-call/thread details, cancellation events, generation counters, permit/lease owner, adapter selector, endpoint/port, error exception text, filesystem paths, or raw model response. Do not copy the full `LocalConversationService.status()` or `messages()` object into a module record. In particular, its counters/model ID/error code are conversation status fields, not module-catalog fields; `messages()` is private conversation content and must remain on its existing guarded path.

If a safe health projection uses service state, define a coarse allowlist and stale/unknown semantics. Avoid adding a new frequent lifecycle database poll from catalog rendering: `LocalConversationService.status()` refreshes lifecycle state under the service lock and a SQLite `BEGIN IMMEDIATE` transaction. The existing conversation status endpoint can retain its current detail and cadence; the catalog needs only a sampled coarse summary and must fail closed to `unknown`/`degraded` if that summary is unavailable.

### Read model placement and compatibility

Prefer adding a sanitized `modules` list to the existing snapshot/read model so the UI can render it with its existing snapshot refresh and no new endpoint or write action. The current `INTERFACES.md` snapshot stable-key set is a formal contract candidate and controller approval is still required: record the field shape, caps, enum values, version semantics, and privacy rules there before treating it as an external contract. If the current schema is frozen before M15, use the approved schema-version migration rather than silently changing required keys. Do not add a `GET /api/modules` route as a shortcut.

The module list is descriptive only. It does not authorize any operation. Preserve the current conversation routes and their exact path/method/body/error allowlists and Host/token/Origin checks. Keep mutations on existing independently validated controls; do not add module IDs or arbitrary operation names to `POST /api/action`. The catalog's `controls` field may describe existing fixed UI operations, but must not contain callables, route names, or permissions that the client can submit.

## Displaying lifecycle and start/stop capability

Keep these states separate in both API and UI:

1. **Registration/configuration:** the built-in is compiled in and whether startup supplied its approved adapter.
2. **Module process lifecycle:** this module is created with the Dashboard service and closed when the Dashboard process exits. It has no independent user-facing start/stop route today.
3. **Conversation readiness:** `ready`, `busy`, `waiting_for_lifecycle`, `degraded`, or `disabled`, derived from its coarse allowlist and the existing autonomy run/lease conditions.

Show “由 Dashboard 管理启停；运行时需有效 autonomy run/lease” for this module. Do not add start/stop buttons or imply that a health/capability value grants permission. If M15 later proposes independently starting/stopping modules, that requires a separately reviewed owner contract and explicit action authorization; it is outside this seam audit.

The module list should be rendered using DOM text nodes/`textContent`, just like the current transcript. It must remain useful if a module is not configured, degraded, or unknown to an older frontend; it must not reveal internal diagnostics to explain those states.

## Existing route compatibility

Keep these M14A paths and their semantics unchanged:

- `GET /api/conversation` — guarded RAM transcript/session view;
- `GET /api/conversation/status` — guarded conversation-specific status;
- `POST /api/conversation/turn`, `/cancel`, `/reset` — exact existing schemas and lifecycle/publication behavior.

The module catalog is a parallel read-only projection, not a replacement for those paths. The existing UI can continue using them for the conversation panel while it gains a catalog card/row from the snapshot. This makes the migration additive and allows older consumers to keep working under the approved snapshot compatibility policy.

## M15 test matrix

1. **Fixed catalog:** no user/config/module data can add or reorder entries; first built-in ID/name/version are fixed; unknown module IDs are rejected/ignored and never imported or routed.
2. **Configured and absent adapter:** Dashboard startup with the approved adapter reports enabled; tests without injection report a safe disabled/not-configured summary while existing conversation routes remain unavailable as today.
3. **Health projection:** cover ready, generating/cancelling, paused/missing or expired lifecycle lease, unavailable adapter, stopped, exhausted, and malformed/unknown status; verify coarse enums only and no extra DB polling beyond the agreed cadence.
4. **No authorization by metadata:** changing `enabled`, health, version, or controls in a client request cannot invoke anything; capability fields never authorize writes. No module start/stop routes or dynamic action names appear.
5. **Conversation compatibility:** preserve exact route allowlists, body schemas, status/error mappings, duplicate header handling, token/Host/Origin checks, query/OPTIONS rejection, and lifecycle gate. Existing service tests still prove single-flight, RAM-only transcript/receipt, cancellation, and publish ordering.
6. **Privacy scan:** serialized snapshot/module list excludes prompt/response, transcript, session/request IDs, internal receipt/call state, endpoint/selector, token, DB path, exception text, and arbitrary module metadata. Existing conversation routes remain separately token-protected.
7. **Frontend:** render fixed descriptors and health labels through `textContent`; handle disabled/unknown/stale states; no `innerHTML`, browser storage, or module-provided HTML. Existing conversation actions still use the same routes.
8. **Snapshot compatibility:** exact old top-level fields remain; new module field obeys approved versioning, response-size limits, null/unknown semantics, and unknown-key behavior.
9. **Lifecycle ownership:** Dashboard close invokes the existing conversation service close once; catalog reads do not duplicate ownership or clear/rotate the RAM session. Lifecycle pause/stop still gates chat through `LocalConversationService`.

## Proposed M15 file ceiling

Initial implementation should be limited to:

- `autonomous_ai/dashboard.py` — fixed catalog and safe module summary projection;
- `autonomous_ai/dashboard_static/index.html`, `app.js`, and the verified active stylesheet (`style.css` or `styles.css`) — module list presentation;
- `tests/test_dashboard.py` — catalog/read-model/compatibility/UI contract tests;
- one M15 implementation handoff.

`docs/project/INTERFACES.md` may be added only for an explicitly approved snapshot schema update. `autonomous_ai/local_conversation.py` is not needed if its current public status is projected by the Dashboard adapter; include it only if a separately reviewed safe-summary seam proves necessary. `autonomous_ai/__main__.py` is not needed while the existing explicit `conversation_adapter` injection remains. No changes to `autonomous_ai/dashboard.py` route behavior should be inferred from this audit.

## Cross-module impact and decisions

- **Conversation owner:** retain sole ownership of RAM transcript, receipts, adapter invocation, lifecycle validation, cancellation and publish gate.
- **Dashboard owner:** own fixed module catalog, safe public descriptor projection, rendering and process-level module lifetime.
- **Controller decision before implementation:** approve whether the module list is an additive field in snapshot schema v1 or requires a schema version increment; approve exact safe fields/enums and the file ceiling.
- **No third-party routing:** any later extension discovery, route mounting, package import, or module-specific start/stop surface needs a separate proposal/review. It is not part of M15's first built-in adapter.

## Verification and status

- Read `AGENTS.md`, current Dashboard/Conversation/startup/UI sources, `INTERFACES.md`, Dashboard plan/handoffs, and current M14A implementation handoff.
- No tests were run; this is a read-only seam audit.
- `git diff --check` exited 0; Git printed only existing LF-to-CRLF working-copy notices.
- A trailing-whitespace scan of this 124-line handoff found no whitespace errors; the final scope check shows only this new file was changed by this task. Other pre-existing/concurrent workspace changes were preserved.

## Saveable summary

Dashboard currently owns one optional `LocalConversationService`, the request handler explicitly dispatches fixed conversation paths, `__main__` injects a literal loopback adapter, and the UI is hard-coded to the M14A endpoints. M15 should add a fixed compiled-in catalog and a safe coarse descriptor/read model, keep current routes and service ownership unchanged, and display module lifecycle/capabilities as descriptive metadata only. A snapshot schema decision and a narrow file ceiling are required before implementation. No general third-party route mounting or new start/stop authorization is proposed.

## Round 2: revised M15-1 Dashboard / Conversation seam review

### Decision

**ACWRC — ACCEPT WITH REQUIRED CLARIFICATIONS** for the overall two-step seam. The phase split is sound: M15-1a is independent of Dashboard and can be reviewed as host-core-only; M15-1b preserves Dashboard ownership of `LocalConversationService` and its existing routes. Before authorizing 1b, freeze the wrapper-binding/revocation semantics and handle failure while constructing the optional conversation service so it cannot prevent non-conversation Dashboard startup. This decision does not authorize implementation.

### Findings against the revised plan and proposal

| Boundary | Review | Evidence / condition |
|---|---|---|
| M15-1a does not connect Dashboard | **ACCEPT** | Plan §2, §8, §10–11 says test-harness-only; no production CLI, Dashboard, conversation route, snapshot, UI or existing service lifecycle. Its file ceiling is only `module_host.py`, `test_module_host.py`, and the 1a handoff. Keep it that way. |
| M15-1b wraps the composition-owned service | **ACCEPT with seam detail pending** | Plan §2/§5/§6/§8/§11 says the wrapper receives the already-created `LocalConversationService` reference and bounded health projection; it creates no new thread, SQLite connection/DB, route, model adapter or session and owns no service lifetime. Dashboard composition still creates and closes that service. The narrow service-binding type and revoke semantics remain explicit 1b decisions (§14). |
| M14A transport/session/lifecycle/auth boundaries | **PRESERVED by the proposed file ceiling** | The plan excludes `local_conversation.py` core/transport changes and prohibits route/snapshot/UI changes. Current raw-socket adapter (`local_conversation.py:46,143,214`) and RAM-only service remain owned by M14A; lifecycle admission/publication remains inside `LocalConversationService`. Existing fixed conversation paths and Host/token/Origin checks remain in `dashboard.py:1023-1136`. The wrapper must not inspect transcript/session data or turn its health into an alternate lifecycle/auth decision. Add regression assertions for these invariants in 1b. |
| Optional wrapper failure and other Dashboard routes | **ACWRC** | Plan §5/§10/§12 correctly requires optional wrapper start/health failure to degrade/revoke only its host binding, without closing or blocking non-conversation routes. Define that “revoke binding” means the host's wrapper reference only; it does not mutate `DashboardService.local_conversation`, the M14A route table, or the owning service. Since the existing routes do not dispatch through the host, wrapper failure must not silently change their semantics. Separately cover failure before wrapper startup: `DashboardService.__init__()` currently constructs `LocalConversationService` inline when an adapter is injected (`dashboard.py:61-80`); a constructor error propagates before `serve_dashboard()` creates the HTTP server, and `:memory:` explicitly raises `ValueError` in the service constructor. The current `__main__` handler only catches `OSError`. Thus the present composition does not yet prove that every optional conversation initialization failure leaves non-conversation Dashboard routes available. 1b must define a narrow fail-soft boundary around optional conversation construction/wiring, preserve generic Dashboard startup errors, and test that `/`, `/api/snapshot`, and existing action handling still work when conversation construction or wrapper startup fails. |
| Dashboard module list/status | **Correctly deferred** | Revised plan §8/§10/§11 defers any module status/catalog API, snapshot field, UI, or module control endpoint to M15-2 and a separate CR. This supersedes the earlier Round 1 audit's optional suggestion to add a snapshot list for M15. No status/API or authorization entry belongs in 1a/1b. |

### Required 1b clarifications before implementation

1. The wrapper's `start()`/`stop()` operate only on wrapper-local state/reference. They never call `LocalConversationService.close()`, cancel a live M14A call, clear/rotate its RAM session, add/remove an HTTP route, or bypass the service lifecycle gate. Dashboard composition remains the single owner that closes the service exactly once.
2. Define host binding revocation as withdrawal of the wrapper's health/presentation binding only. Existing `/api/conversation*` routes still point to the same composition-owned service and keep their existing behavior. If the intended behavior is to disable those routes when the wrapper fails, that would require a route dispatch/gating change and is outside this review's preserved-route boundary; submit a separate CR.
3. Treat failure to create the optional conversation service as an optional-module failure at the Dashboard composition boundary: continue starting the existing non-conversation Dashboard, leave conversation unavailable using a fixed safe outcome, and do not expose the constructor exception. Do not catch unrelated errors from core Dashboard setup as optional failures.
4. Freeze the bounded-health source and cadence. `LocalConversationService.status()` is not a pure in-memory getter: it refreshes lifecycle state under the service lock and opens a `BEGIN IMMEDIATE` SQLite transaction. The wrapper must not create its own DB/connection or add a high-frequency poll. If it delegates to the existing status method, document/cap that sampling and return only the fixed coarse health enum in the plan's allowlist.
5. Wrapper lifecycle callbacks must remain synchronous, cooperative, and trivial; failure/timeout must not hold Dashboard startup or a request handler. The plan already recognizes that Python cannot kill a non-cooperative callback. Do not add a worker thread to “isolate” it, since that would violate the wrapper boundary and risk duplicate ownership.

### M15-1 file ceilings

**M15-1a — host core only; independently authorizable after its own review:**

- Add `autonomous_ai/module_host.py` only.
- Add `tests/test_module_host.py` only.
- Add `docs/handoffs/m15-modular-host-implementation.md` only.
- Do not touch `dashboard.py`, `__main__.py`, `local_conversation.py`, `dashboard_static`, Dashboard tests, production routes, CLI wiring, or service lifetime.

**M15-1b — conversation wrapper/composition only; separate authorization after 1a is accepted:**

- Add the fixed conversation wrapper in one frozen form: either `autonomous_ai/builtin_modules/__init__.py` plus `conversation.py`, or one explicitly named private wrapper file. Choose before implementation; do not expand both variants opportunistically.
- Modify only the specifically approved composition seam in `autonomous_ai/dashboard.py` and/or `autonomous_ai/__main__.py`; preserve the existing conversation route methods and service owner.
- Add `tests/test_module_conversation_adapter.py`, plus narrowly scoped compatibility cases in `tests/test_dashboard.py` if the composition behavior requires them.
- Add `docs/handoffs/m15-modular-host-conversation-wrapper.md`.
- Exclude `local_conversation.py`, raw transport, request/auth routes, snapshot schema, static UI, `INTERFACES.md`, persistence, dependencies and other modules unless a new CR explicitly expands the ceiling.

### Compatibility test matrix for 1a/1b

1. **1a separation:** construct host only from its test harness; prove no Dashboard/CLI/service imports or startup wiring, no filesystem/env/config/SQLite access, no routes, and unchanged CLI/snapshot behavior.
2. **Wrapper identity/ownership:** inject the one composition-owned service reference; prove no second service/session/thread/DB/adapter is created; Dashboard close closes the service exactly once; wrapper stop/revoke never closes it.
3. **Optional failure isolation:** inject failures at optional service construction, wrapper `start()`, bounded `health()`, and wrapper `stop()`; the Dashboard still serves `/`, `/api/snapshot`, and existing non-conversation action requests. Conversation failure returns only the already-defined safe unavailable/404 behavior, not exception details. The failure must not stall host startup or create a replacement worker.
4. **M14A route/auth parity:** test the unchanged exact paths and methods; GET Host/token checks and allowed Origin behavior; POST exact Host/token/Origin; wrong or duplicate auth headers, query/fragment, OPTIONS, wrong method, fixed body schemas, fixed errors, and no CORS. No host/module route or generic invoke API exists.
5. **Raw transport and privacy regression:** run existing literal raw-socket tests unchanged (fixed loopback peer, no proxy/DNS/retry/cloud/API key, strict framing/deadline/EOF). Assert transcript, prompt/response, session/request IDs and receipts remain RAM-only and absent from SQLite/events/logs/host health. Wrapper must not call `messages()` to build status.
6. **Lifecycle gate parity:** valid run/lease admits; pause/stop/expired or mismatched lease blocks/cancels according to existing M14A behavior. Host status, module manifest, health enum, wrapper generation, and binding availability cannot authorize a turn or replace `LocalConversationService` admission/publication checks.
7. **Health bound:** verify only `ready|busy|waiting_for_lifecycle|degraded|disabled|unknown` is exposed internally, no sensitive fields leak, and sample cadence does not create an extra high-frequency lifecycle transaction. M15-1 health remains process-local and absent from network/browser output.
8. **Non-impacting shutdown/failure:** wrapper stop/failure leaves other Dashboard handlers alive; Dashboard composition then closes the existing conversation service once. Repeated wrapper stop is idempotent and cannot rotate session or release an active call gate.

### Verification record and next step

- Reviewed `M15_MODULAR_HOST_PLAN.md`, `m15-modular-host-proposal.md`, the earlier Dashboard/Conversation seam audit, current `dashboard.py`, `local_conversation.py`, `__main__.py`, and the conversation auth/routes.
- This is a read-only review; no tests were run.
- No plan or code was changed. On the next implementation task, authorize 1a and 1b separately; 1a acceptance is a hard prerequisite for 1b.
- `git diff --check` exited 0; Git printed only existing LF-to-CRLF working-copy notices. A trailing-whitespace scan of the 188-line audit found no errors.
- The task changed only this audit handoff; existing workspace modifications were preserved.

### Saveable Round 2 summary

The revised plan clearly isolates M15-1a from Dashboard and correctly makes M15-1b a non-owning wrapper over Dashboard's existing `LocalConversationService`. Excluding the M14A core and route files preserves raw-socket transport, RAM-only session, lifecycle gate and Host/Origin/token behavior; module catalog/status is correctly deferred to M15-2. Overall seam disposition is **ACWRC** because optional service construction can currently abort Dashboard startup, and 1b still must define host-only binding revocation plus bounded health source/cadence. Freeze those points and add the listed compatibility tests before authorizing 1b.
