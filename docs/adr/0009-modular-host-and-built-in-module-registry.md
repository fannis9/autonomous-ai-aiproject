# ADR 0009: Modular Host and Fixed Built-in Module Registry

- **Status:** Proposed; controller and Module 01/02/08 plus Dashboard/conversation owner review required.
- **Date:** 2026-11-01

## Context

The Python package has several bounded services explicitly composed by the CLI and Dashboard. A host can make one module's construction and health adapter explicit, but a broad plugin mechanism would introduce unreviewed code-loading, persistence, permission, lifecycle, and Dashboard surfaces. Existing runtime/persistence owners already manage their own CLI composition, threads, leases, checkpoints, events, and SQLite schema. Dashboard owns the local-conversation service reference, routes, and shutdown lifetime.

Audits of runtime/persistence, host security, and Dashboard/conversation boundaries recommend a static same-process registry, a non-authoritative manifest, no ambient service locator, and preservation of current owner lifetimes. M14A conversation implementation review Round 3 is ACCEPT for synthetic implementation evidence only; production deployment is not accepted and live browser smoke remains open.

## Decision proposed

Introduce M15 Modular Host in two separately authorized steps:

1. **M15-1a host core:** private host/registry protocol and tests only; no production CLI, Dashboard, or service wiring.
2. **M15-1b conversation wrapper:** only after 1a review passes, add an explicit composition seam that adapts the existing `LocalConversationService` reference and bounded health. Dashboard composition continues to own the service, routes, and lifetime. The wrapper creates no thread, database, route, or second session.

The fixed catalogue contains exactly one optional module, `conversation`, with no module dependencies. Existing autonomy, scheduler, supervisor, reflection, and other services are not registered as modules in M15-1.

`ModuleManifest` is a frozen exact class, descriptive only. M15-1a accepts no dict/JSON/file manifest input. Its fixed fields are schema version 1, canonical ASCII module ID, strict SemVer core version, ASCII display name, and closed dependency/capability description tuples. ID matches `^[a-z][a-z0-9_]{0,31}$`; display name is printable ASCII 1..64 bytes; SemVer core is `MAJOR.MINOR.PATCH`, no leading zero except `0`, total <=32 bytes. No unknown/extra fields or subclass are accepted. A host-owned, reviewed `BuiltinModuleSpec` is the only authority for factory, dependency edges, criticality, service/capability grants, config source, and lifecycle policy. Validate all catalogue/spec/DAG/grant data before factory. Factory-returned `actual.manifest` must have exact type and field-by-field/type equality to the expected manifest before start/health/stop; no normalization/coercion/serialized comparison. Capability descriptions never equal permission.

The host has no event bus, persistence, state/event/schema/config-env integration in M15-1. Generation/status are process-local. It does not change Dashboard snapshot/routes/CLI or expose external module start/stop/invoke APIs. A read-only Dashboard module list is deferred to M15-2 under a separate CR.

## Lifecycle and failure behavior

Each explicit private `construct/start/health/stop` operation returns a frozen `HostTransitionResult` with only fixed module/host/module enums, nonnegative generation, callback enum, fixed error enum, `binding_revoked`, and cleanup enum. One RAM last result per module; no observer injection/status accessor and no CLI/Dashboard/log/event/DB output. Callback budgets are factory 1s, start 5s, health 1s, stop 5s, each once per generation without retry. Callbacks run in daemon workers and host waits to an absolute monotonic deadline. Factory/start/health timeout quarantines and revokes; no concurrent follow-up/cleanup callback. Start/health synchronous errors revoke then allow one bounded stop cleanup. Stop revokes first. Any late callback return is ignored and cannot mutate state or rebind. Repeated/invalid module operations return fixed `INVALID_TRANSITION` without a callback. Host status is process-local: healthy optional module -> RUNNING; any FAILED/QUARANTINED -> DEGRADED; explicit host-level stop sets STOPPING, then may set STOPPED only after all modules are terminal and all workers have exited. The host-level stop may be repeated to check/finalize aggregate shutdown but never repeats a module callback. Worker exit alone does not mutate host/module state. A stopped result is not clean if cleanup failed or is unconfirmed.

M15-1a has no observer injection or extra status accessor. Its optional `conversation` spec has no module dependencies and empty service/capability grants/config source; it is not production-wired. M15-1b real service binding, revoke, bounded health, and construction-failure behavior remain deferred. The host is an in-process coordinator, not a sandbox. A timed-out daemon thread cannot safely be killed; the host remains degraded/quarantined until an explicit host-level stop observes its exit and finalizes aggregate shutdown. Process memory faults cannot be isolated.

## Prohibited in M15-1

- Arbitrary filesystem/import-string loading, entry-point/dir discovery, third-party installation, remote registry, download/update/hot reload, or self-registration.
- Module-selected dependency edges, factory, grants, criticality, or config/env source.
- Module self-granted permissions/tools, raw global service locator, direct mutation of another module's database, or bypass of the existing owner authorization path.
- In-process event bus/queues/subscriptions/publications, host-persisted state/events/schema/config, Dashboard module list/routes, or module control/invoke API.
- Moving or rewriting M14A core code, transferring its service/route lifetime to the wrapper, or claiming live deployment acceptance from synthetic tests.

## Compatibility and rollback

Existing CLI, SQLite schema v3/event/key/lease semantics, security permission boundaries, Dashboard snapshot/routes, and current tests remain unchanged. M15-1 writes no host/module durable state and has no migration. Rollback of 1a removes an unconnected host core; rollback of 1b removes the wrapper composition seam and restores existing explicit construction. Neither rollback replays work or changes the existing service's persistence/lifecycle owner.

## Review history

The three read-only M15 audits remain separate records; this ADR does not replace their findings. Earlier M15 draft proposals for broader registration, event notification, or status exposure are superseded by the controller-frozen M15-1 scope above. M14A implementation Round 3 ACCEPT is limited to synthetic evidence; live browser smoke/deployment remains open. The Round 2 M15 ACWRC closure proposed here awaits review and is not implementation acceptance.

## References

- Detailed contract and staged authorization plan: `docs/project/M15_MODULAR_HOST_PLAN.md`.
- `docs/handoffs/m15-runtime-persistence-boundary-audit.md`.
- `docs/handoffs/m15-modular-host-security-audit.md`.
- `docs/handoffs/m15-dashboard-conversation-module-audit.md`.
