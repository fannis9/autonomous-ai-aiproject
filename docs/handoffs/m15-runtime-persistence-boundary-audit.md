# Handoff: M15 runtime and persistence boundary audit

- Date: 2026-11-01
- Owner/module: 02 — Runtime and persistence (input to M15)
- Status: read-only audit complete; implementation and contract changes not authorized

## Scope

Audited the current working-tree runtime assembly and persistence behavior that a proposed module host would need to preserve. This handoff records observed behavior separately from recommendations. It adds no implementation, public interface, database schema, migration, or test changes. M15-1 is treated as a proposed first step; no general module registry or `ModuleContext` currently exists.

## Files reviewed

`autonomous_ai/__main__.py`, `autonomous_ai/config.py`, `autonomous_ai/autonomy.py`, `autonomous_ai/supervisor.py`, `autonomous_ai/scheduler.py`, `autonomous_ai/reflection.py`, `autonomous_ai/model_health.py`, `autonomous_ai/models.py`, `autonomous_ai/store.py`, `docs/project/CONTINUOUS_COGNITION_DESIGN.md`, `docs/project/MODULES.md`, and `docs/handoffs/runtime-persistence-baseline.md`.

The working tree contained substantial pre-existing staged, unstaged, and untracked work. It was preserved. Only this handoff was added for the audit.

## Current construction and lifecycle (observed)

- `Settings` is a frozen dataclass loaded and validated from environment variables, but it contains API keys, model endpoints, database path, runtime policy, reflection/autorestart settings, and mutable `model_chat_template_kwargs`. Passing the whole object into arbitrary modules would expose more configuration and authority than a module needs (`config.py`).
- `autonomy-run` is explicitly assembled in `__main__.py`. `PersistentAutonomyService` owns the top-level `autonomy:lease`, `autonomy:control`, and `autonomy:run` lifecycle. Its supervisor, scheduler, and optional model guardian workers are closures; each constructs its service inside a daemon thread and opens a separate `SQLiteStore` connection to the same configured database. Supervisor and scheduler receive the parent `service.run_id` for parent-aware lease recovery.
- The scheduler worker constructs GoalManager, MemoryStore, SkillStore, a serialized local model, AgentRuntime, Windows observer/tool, and—when enabled—PersistentReflectionEngine as its idle hook. Reflection is therefore currently subordinate to scheduler execution, not an independent top-level lifecycle. The model guardian is an optional third worker; autorestart remains explicitly opt-in and depends on a configured script.
- The service acquires its top lease, starts worker threads, writes the initial run state, then enters its `try/finally`. Therefore thread startup or initial run-state persistence can fail after partial startup without reaching the cleanup block. During normal cleanup it signals workers, requests child stop unless paused, joins with a bounded timeout, and persists final worker states. If a worker remains alive after timeout, the run is marked faulted but the top-level lease is still released. These are existing failure-path gaps; M15 must not claim stronger rollback or exclusive ownership than the code provides.
- Supervisor and scheduler each own their durable leases, control/run/checkpoint state, and worker-specific recovery. Supervisor can record a pending observation as interrupted/abandoned and reobserve without replaying uncertain work. Scheduler owns dispatch checkpoints and cancellation polling. Both include parent-run-aware takeover logic. Preserve their current ownership and distinct semantics rather than moving leases into a generic host.
- Supervisor may create its own sensor thread. `SQLiteStore` uses a thread-bound SQLite connection by default; current autonomy workers open their own store in their own thread. A host must preserve this connection ownership pattern and must not hand a live connection across threads.
- `LocalModelGuardian` persists health/restart budget state at `model-health:local` but has no independent lease; it is scoped under the autonomy lifecycle. `SerializedModel` serializes local model calls using a hashed `model-lease:*` key with expiry based on request timeout plus 30 seconds; it does not renew during a call. Reflection uses `reflection:cursor` and `reflection:lease`; its lease duration is at least 120 seconds or planner timeout plus 60 seconds, and it is not a separately hosted worker.

## Persistence and recovery invariants to preserve

`SQLiteStore` has schema version 3 and stores append-only events plus versioned state snapshots. State/event writes use transactions and optimistic versions; idempotent event IDs and CAS conflicts are part of the persistence contract. Store construction creates the parent directory, opens SQLite in WAL mode, and runs migrations. Module registration must not casually add tables, bump the shared schema version, or rename existing state keys.

Existing key families—including `autonomy:*`, `supervisor:*`, `scheduler:*`, `reflection:*`, `model-health:local`, `model-lease:*`, runtime and goal lease/checkpoint keys—are durable compatibility names. Their values, event IDs, versions, lease owner/run IDs, expiry/heartbeat rules, and parent-child relationships are domain-owned. A host should not clear state on startup, release another owner's lease, reset checkpoints, replay uncertain external actions, or treat a control request as completed work. `pause`, `run`, and `stop` are durable requests; worker exit and final persisted status are separate events.

The store is a local SQLite persistence mechanism, not a remote distributed lock. Existing deterministic tests and the baseline handoff cover close/reopen, seeded-expired lease takeover, checkpoint recovery, idempotency, migration fixtures, and backup. They do not establish abrupt OS-process crash/relaunch at arbitrary instruction boundaries, production multi-process contention, power-loss behavior, or service-manager supervision. Do not broaden those claims in M15 documentation.

## Module host / context boundary recommendation

### M15-1 recommendation

Keep a **same-process, fixed in-code registry** for M15-1. Register a small, explicit set of known module IDs and factories in source code, with a fixed dependency order. Reject duplicate IDs, unknown dependencies, and cycles before starting workers. Do not add entry-point discovery, import-by-string, configuration-selected Python modules, self-registration, a generic service locator, or separate module processes in this step. A registry should describe construction; it should not absorb domain lifecycle or persistence ownership.

The safer initial assembly may continue using the explicit constructors in `__main__.py`; if a registry wrapper is introduced, it should be a thin static description over that same graph. `ModuleContext` is not an existing public contract. M15-1 should avoid making it public or passing a universal context with ambient capabilities.

If a private context is needed, limit it to module ID, immutable per-module validated config, read-only parent run identity, cooperative cancellation signal, and explicitly typed/narrow dependencies selected for that module. Use capability-specific facades rather than `get_service(name)`. Do not expose raw SQLite connections or unrestricted `SQLiteStore`, all of `Settings`, environment/process access, arbitrary network/model clients, cloud model, UI Automation, runtime tools, or another module's lease/control helpers by default. Existing domain constructors currently require stores and concrete dependencies, so replacing those with repositories/facades is a separate interface and persistence proposal, not an implicit part of introducing the registry.

### Module state policy

M15-1 should persist no new generic host/module state unless an approved host lifecycle requirement needs it. Existing modules continue owning their current namespaced keys and schemas. If a future module needs durable state, use a stable module-owned key family such as `module:<stable_module_id>:<state_name>`, keep the module ID stable across code releases, version the value envelope, and define module-owned compatibility/migration behavior before writing it. Do not encode a changing software version into the state namespace, add generic module tables, persist secrets/prompts/raw observations by default, or let a host manage module payloads. Event plus snapshot atomicity and idempotent event ID behavior must remain intact.

## Startup failure and rollback requirements for any later implementation

Treat startup as staged and track exactly what the host itself acquired or started:

1. Validate the fixed registry, dependency graph, and narrow config before starting any worker. Be explicit that opening `SQLiteStore` itself has filesystem/WAL/migration side effects.
2. Construct objects without starting threads, external processes, UI access, model calls, or autonomous work. If constructors cannot meet this constraint, document and test their side effects before host integration.
3. Start only in a deterministic dependency order, recording each successful start and resource/lease owned by this run.
4. On a later start/readiness error, signal started workers in reverse dependency order, join them, then close their thread-owned resources. Release only leases proven to belong to this run, and only after the corresponding worker has stopped. Persist a failure outcome without erasing domain checkpoints or claiming rollback of external side effects.
5. If a worker does not stop, keep the host unavailable/faulted and do not advertise a clean rollback. The current autonomy service releases its top lease after a join timeout; changing that semantic requires a separate explicit review and acceptance plan.

## Testable acceptance conditions for M15-1

- Registry contents, IDs, factories, and dependency order are fixed and reviewable in code. Duplicate IDs, unknown dependencies, cycles, and invalid module config fail before thread start or durable module-state changes. No dynamic import or environment-controlled factory loading occurs.
- Inject a failure at every construction/start position. Verify only successfully started workers receive stop, in reverse order; all cooperative workers join; resources are closed by their owning thread; no new lease remains held by a failed run; and unresolved workers remain visibly faulted/unavailable.
- Verify constructors do not start background work or perform network/UI/process actions. Verify no disabled reflection, cloud model, desktop access, tool, or autorestart capability becomes enabled merely because the host registers a module.
- Verify module dependencies are individually granted and typed; there is no generic service lookup or ambient access to ungranted capabilities. A raw-store or broad-context refactor needs its own review and boundary tests.
- Preserve per-thread SQLite connections, WAL-compatible concurrent access, schema version 3, existing key names, event ordering/idempotency, CAS behavior, backup/reopen behavior, and current module-owned lease/control/checkpoint recovery.
- Verify pause/run/stop remain distinct durable requests, cancellation is delivered cooperatively, and a request acknowledgment is not reported as worker completion. Verify stale owner CAS writes/releases fail and parent-child leases are not taken over before their existing expiry/parent rules permit it.
- Restart from persisted checkpoints/cursors and verify no uncertain supervisor/runtime action is replayed, no existing state is reset or renamed, and event/state writes remain atomic. Keep crash/relaunch claims within the actual test setup.

These are proposed acceptance conditions, not test results. No tests were run for this documentation-only audit, consistent with the repository guidance.

## Migration risks and cross-module impact

- A central constructor may change startup timing or activate reflection, health restart, cloud calls, desktop/UIA, or tools that are currently gated by CLI/configuration.
- Dynamic registration or a broad context creates hidden authority and makes the effective capability set depend on imports/config rather than reviewed code.
- Changing thread/process topology can break SQLite connection affinity, parent run IDs, worker cancellation, or the current lease recovery model.
- Renaming/re-enveloping state keys or event IDs can strand durable state; the shared `PRAGMA user_version` makes a seemingly local table addition a cross-module schema migration.
- Adding host-level leases on top of domain leases can create duplicate ownership, lock-order problems, early release, or orphaned leases. Preserve domain owners and do not unify lease formats in M15-1.
- Reflection and model guardian are subordinate/optional under current construction. Promoting them to independently scheduled modules changes lifecycle and authority and needs a separate decision.

## Suggested implementation file ceiling (for a separately approved M15-1)

Initial ceiling candidate: one new private host/registry module, additive wiring in `autonomous_ai/__main__.py`, one focused new host test module, and a follow-up handoff. Do not modify `autonomy.py`, `supervisor.py`, `scheduler.py`, `reflection.py`, `model_health.py`, `models.py`, `store.py`, `config.py`, shared contracts, or their persistence tests under that ceiling. If a required behavior cannot fit, stop at a proposal naming the additional owner files and the exact contract/persistence change for review; do not widen scope silently.

## Decisions and next step

No public API, schema, persistence semantic, capability, or lifecycle decision is being requested or made by this audit. Recommend M15-1 proceed, if authorized, with the static same-process registry and explicit dependency wiring only. Keep `ModuleContext` private or defer it until a capability contract is approved. First implementation should preserve existing constructors, state keys, leases, and worker topology, and should report the startup/lease cleanup gaps above as existing limitations rather than silently changing them.

## Verification and changed paths

- Read-only source/config/docs inspection; no tests run.
- `git diff --check` is required for documentation-only work; final audit should also inspect this untracked file directly because ordinary `git diff` does not include it.
- Task-created path: `docs/handoffs/m15-runtime-persistence-boundary-audit.md` only.

## Round 2 review: revised modular-host plan, ADR 0009, proposal

- Review date: 2026-11-01
- Reviewed: `docs/project/M15_MODULAR_HOST_PLAN.md`, `docs/adr/0009-modular-host-and-built-in-module-registry.md`, `docs/handoffs/m15-modular-host-proposal.md`.
- Scope: read-only review of the revised proposal against the runtime/persistence boundary. No proposal or code edits were made.
- Verdict: **ACCEPT WITH REQUIRED CONDITIONS (ACWRC)** for the *proposed architecture and staged review boundary only*. This is not implementation authorization, does not accept an implementation, and does not waive the separate 1a and 1b approvals.

### Findings against requested review points

| Topic | Finding |
|---|---|
| `BuiltinModuleSpec` vs descriptive manifest | **Pass.** The plan makes the source-owned fixed spec/catalogue authoritative for factory, graph edges, criticality, service/capability grants, config source, and lifecycle policy. `ModuleManifest` is descriptive/untrusted and exact-match validated; its declarations cannot create graph edges or grants. Unknown fields/schema and mismatches fail closed before callbacks. |
| M15-1a production/persistence boundary | **Pass.** 1a is test-harness-only and explicitly disconnected from CLI, Dashboard, routes, and existing service lifecycles. It must not read environment/config/store or write DB/events/state/schema. Host status/generation remain in RAM. |
| Event bus | **Pass.** The earlier event-bus idea is removed. No event fields, queue, publish/subscribe contract, or journal forwarding is proposed. |
| Raw `Settings` / `SQLiteStore` | **Pass.** The proposed context excludes both, along with env, filesystem root and generic service lookup. This addresses the prior overbroad-context concern. 1a should test this structurally (e.g. context/spec surface and injected test doubles), not only by asserting no writes after the fact. |
| Optional conversation failure and rollback | **Condition.** The plan correctly makes conversation optional, marks a failed/unhealthy wrapper and host degraded, revokes its binding, invokes bounded idempotent wrapper cleanup, and leaves Dashboard non-conversation routes usable. It also preserves Dashboard ownership of the `LocalConversationService`. The 1b seam must define binding publication/revocation timing and prevent a stale health/start completion from re-publishing a binding after stop or a newer lifecycle generation. Failure cleanup must never close the Dashboard-owned service. |
| Generation and stop | **Condition.** Process-only generation/status, reverse-order bounded idempotent stop, and no claim that a blocked Python callback can be killed are correctly stated. Before implementation, freeze the token semantics: generation should invalidate stale callback results/bindings; stop should prevent new admissions/references before cleanup; concurrent/repeated stop and start-vs-stop ordering should have explicit deterministic outcomes. A timeout cannot be represented as clean stop. |
| CLI, SQLite, lease and recovery compatibility | **Pass.** The plan/ADR preserve CLI args/exit/output, SQLite schema v3 and existing event/key/version/lease semantics, and do not transfer existing owner lifecycles. 1a is disconnected, so it should not affect lease/recovery behavior. 1b reuses the existing service reference and does not create a second service/session/store/thread. Existing M14A live smoke remains separate. |
| 1a / 1b split | **Pass.** Separate authorizations and an explicit acceptance gate are clear. 1a cannot be used as implicit approval for 1b. The proposal also correctly keeps M15-2 status exposure behind another CR. |

### Implementation blockers and required conditions

No architecture-level blocker remains for accepting the narrowed proposal. The following items must be resolved before the relevant implementation begins:

1. **Before M15-1a authorization:** finalize canonical manifest equality/tamper test cases; freeze host/spec API and the exact fixed one-item catalogue; settle private test-only status access; and decide start/health/stop cooperative budgets and exact state transitions on timeout. The plan already marks these as open. Tests must prove invalid catalogue/manifest/graph inputs invoke zero module callbacks, and M15-1a performs no env/config/store/DB/event access.
2. **Before M15-1b authorization:** obtain Dashboard/conversation owner approval for the exact narrow service binding and bounded health source/cadence; specify publish/revoke ordering and generation checks for start/health completion racing with stop; prove wrapper cleanup cannot close or duplicate-close the Dashboard-owned service; define how existing routes remain usable after optional module failure. No 1b code should be included in 1a.
3. **For both steps:** retain the explicit no-production-wiring boundary for 1a and preserve CLI/SQLite/lease/recovery compatibility. Any need for a persistence change, raw store access, new permission, event bus, Dashboard projection, or expanded file list is a new proposal/review, not an implementation-time adjustment.

These are **pre-implementation conditions**, not requests to change the current proposal or code during this review. The lifecycle concurrency items are particularly important because process-local generation alone is only useful if every callback result is checked against the active generation before it mutates status or publishes a binding.

### M15-1a file ceiling

Keep the 1a ceiling to exactly:

- `autonomous_ai/module_host.py` — private host types, fixed one-item catalogue/spec, validation, lifecycle state/generation, and cooperative bounded callbacks; no production wiring.
- `tests/test_module_host.py` — fixed catalogue and fail-closed validation, lifecycle ordering/idempotency, optional failure/revocation, generation/stop races, timeout/degraded behavior, and zero env/store/DB/event side effects.
- `docs/handoffs/m15-modular-host-implementation.md` — implementation evidence, tests actually run, limitations, and changed paths.

No `__main__.py`, `dashboard.py`, `builtin_modules/`, `config.py`, `store.py`, shared contract, route, or existing service file belongs in 1a. Those are outside the frozen ceiling; any claimed need for them returns for review. M15-1b has its own later ceiling and authorization.

### Round 2 decision

**ACWRC.** Accept the revised plan/ADR/proposal as a safe, bounded *proposal* subject to the pre-implementation conditions above. No code or proposal edits are authorized by this verdict. Proceed only to the separately requested review/authorization process for 1a; after 1a implementation, require its acceptance before seeking 1b authorization. Existing M14A live browser smoke and deployment acceptance remain open and independent.

### Round 2 verification and path scope

- Read-only review of the three named documents and the prior runtime/persistence audit.
- No tests run; no implementation or proposal changed.
- `git diff --check` run after appending this Round 2 section.
- Only this audit handoff is extended in Round 2; all pre-existing workspace changes are preserved.

## Round 3 final review: M15-1a host core

- Review date: 2026-11-01
- Reviewed latest versions of: `docs/project/M15_MODULAR_HOST_PLAN.md`, `docs/adr/0009-modular-host-and-built-in-module-registry.md`, `docs/handoffs/m15-modular-host-proposal.md`.
- Scope: final review of **M15-1a host core only**. M15-1b remains deferred and is not accepted by this decision.
- Verdict: **ACCEPT** for the narrowed M15-1a host-core proposal and its stated file ceiling. This accepts the design boundary for the next separately authorized step; it does not itself grant implementation authorization or accept unimplemented code.

### Round 2 conditions checked

| Check | Result |
|---|---|
| Strict manifest equality | **Pass.** Plan §3 now specifies an exact frozen `ModuleManifest` class and fixed fields; rejects dict/JSON/file input, subclasses, extra/unknown fields, noncanonical strings, and bool/int confusion; fixes schema version to exact `int(1)`; and requires factory-returned manifests to match the spec by exact type and field/type equality without normalization, coercion, or serialization comparison. The catalogue/spec/DAG/grant validation order is before every factory; returned-object mismatch is before any lifecycle callback. |
| Factory/start/health/stop budgets | **Pass.** Plan §5 and ADR 0009 specify absolute `time.monotonic()` deadlines and single-call budgets of 1s/5s/1s/5s respectively, callbacks on daemon workers, once per callback/generation, with no retries. |
| Timeout, late return, generation, revoke, cleanup matrix | **Pass for the proposed host core.** Plan §5 provides fixed host/module/callback/error/cleanup enums and an operation/state/outcome table. Factory/start/health timeout quarantines and revokes; late results are discarded; start/health synchronous failures revoke and allow one bounded stop cleanup; stop revokes before callback; invalid/repeated/concurrent transitions call nothing; host aggregate stop cannot report STOPPED while callback workers remain alive and cannot call module callbacks twice. Generation is fixed in the returned result and callback output cannot mutate host state. Implementation tests must cover each row and the documented races as table-driven cases. |
| `HostTransitionResult` observation boundary | **Pass.** It is frozen and limited to fixed IDs/enums/generation/revocation/cleanup fields. The only result surfaces are the explicit internal lifecycle operation return and one RAM-held last result per module; there is no observer injection, accessor, CLI/Dashboard output, log/event/DB exposure, or production caller in 1a. |
| M15-1a isolation | **Pass.** The plan and ADR keep 1a in test harness only: no production CLI/Dashboard/service wiring; no environment/config/store access; no DB/event/state/schema writes; no external module control API. The sole catalogue entry is optional `conversation`, with no module dependencies and empty service/capability grants/config source in 1a. Existing CLI, SQLite schema/key/event/lease/recovery semantics remain outside the host. |
| 1a/1b boundary | **Pass.** 1b real service binding, revoke, bounded health and composition seam remain explicitly deferred to separate authorization after 1a acceptance. No 1b work is included in this verdict. |

### Remaining implementation gate

No blocking design ambiguity remains for M15-1a in the reviewed documents. Before code is written, the controller must still issue the separately required M15-1a implementation authorization. Implementation must stay within this exact ceiling:

- `autonomous_ai/module_host.py`
- `tests/test_module_host.py`
- `docs/handoffs/m15-modular-host-implementation.md`

No production entrypoint, Dashboard, built-in wrapper package, config, store, schema, event, shared contract, or existing service file is authorized. Add tests for strict manifest type/value tampering; pre-factory fail-closed validation; every transition/error/cleanup row; start/health/stop concurrency; timeout and late return; generation invalidation; no rebind after revoke; host STOPPING/STOPPED versus actual worker liveness; no external observation surface; and proof that 1a has no env/config/store/DB/event side effects. Run the tests and compatibility checks required by the eventual implementation authorization and report only their actual results.

The document-level state machine is sufficiently explicit for 1a. A callback that does not cooperate can still pin a daemon worker indefinitely; the proposal correctly leaves the host degraded/quarantined and does not claim that it can kill the thread or safely release its object. This is a known same-process limitation, not a reason to widen 1a or bring in 1b.

### Round 3 decision and deferred scope

**ACCEPT — M15-1a host core proposal only.** The accepted proposal has the fixed source-owned spec/catalogue, strict descriptive manifest equality, fixed callback deadlines, explicit timeout/late-return/generation/revoke/cleanup behavior, private `HostTransitionResult` boundary, and test-only nonpersistent/nonproduction scope described above. Implementation still requires separate authorization.

**M15-1b remains deferred.** No approval here covers `LocalConversationService` binding, wrapper construction, health sampling, Dashboard composition changes, route behavior changes, or service lifecycle integration. Those require the separate owner review and authorization already specified in the plan.

### Round 3 verification and changed paths

- Read-only review of the latest three named documents plus the existing runtime/persistence audit.
- No tests run and no proposal or implementation files changed.
- `git diff --check` run after this append.
- Only this audit handoff is extended for Round 3; existing workspace changes are preserved.
