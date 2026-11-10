# M15-1a Module Host runtime review

- Date: 2026-11-01
- Reviewer/module: 02 — Runtime and persistence
- Scope: runtime semantics of the implemented M15-1a host core only
- Verdict: **REJECT** for the current implementation pending the blockers below. This is a code review, not authorization to edit implementation. M15-1b remains deferred and is outside this review.

## Reviewed files

- `docs/project/M15_MODULAR_HOST_PLAN.md` (latest lifecycle/transition contract)
- `autonomous_ai/module_host.py`
- `tests/test_module_host.py`
- `docs/handoffs/m15-module-host-implementation.md`
- `AGENTS.md` and workspace status

The working tree contains extensive pre-existing staged, modified, and untracked work. It was preserved. Only this review handoff was added.

## Summary

The implementation follows several important boundaries: fixed in-source single-entry catalogue, exact manifest validation, empty M15-1a service view, no production entrypoint, no `Settings`/`SQLiteStore`/environment access, fixed-field transition results, and daemon callback workers. The focused tests cover many ordinary and timeout paths.

However, the lock and aggregate shutdown behavior contradict the latest plan in ways that can make the host block indefinitely or report a terminal state/cleanup outcome that is not supported by the worker and cleanup facts. The tests do not exercise those critical aggregate cases. These are blocking runtime-semantic issues, so the implementation is not accepted.

## Findings

### Blocker 1 — lifecycle lock wait has no deadline and spans callbacks

`ModuleHost` uses one `threading.RLock` around each complete public operation (`construct`, `start`, `health`, `stop`, and `shutdown`). `_invoke()` waits only the callback's nominal budget, but it is called while that lock is held. A second lifecycle call or `shutdown()` blocks acquiring the lock for as long as the first caller holds it. If an operation caller is descheduled or otherwise delayed after the callback deadline, or a callback wait path does not return, the competing operation has no bounded wait or cancellation result. This is especially problematic for shutdown: it cannot promptly revoke/mark host stopping while another lifecycle callback is in progress.

The current concurrency test checks that the second `start()` eventually returns `INVALID_TRANSITION` after the first call times out; it does not assert that the second caller returns within its own bound, and it does not exercise `shutdown()` racing with a stuck callback. Because the first call itself is holding the lock until timeout, the implementation serializes by blocking caller threads rather than implementing the plan's explicit concurrent-operation transition semantics.

**Required before acceptance:** serialize state transitions without making callers wait unboundedly on a lock held across callback execution. Add deterministic tests proving concurrent lifecycle calls and `shutdown()` receive the documented bounded/invalid transition behavior while each callback is blocked. Preserve the rule that only the host control path writes state and late callback results cannot commit.

### Blocker 2 — module `stop()` marks the host STOPPED outside aggregate shutdown

`ModuleHost.stop()` directly sets `_host_state = STOPPED` as soon as the one module's stop callback returns. The contract says aggregate host shutdown begins with explicit host-level stop (`STOPPING`) and reaches `STOPPED` only after all module states are terminal and every callback worker has actually exited. Direct module stop is not host shutdown; it skips that aggregate gate. The current one-entry catalogue makes the state look harmless in the happy path, but it still bypasses the specified host lifecycle and cleanup criteria and becomes incorrect if any construction/callback worker is outstanding or a later registered entry is considered.

**Required before acceptance:** keep module stop and aggregate shutdown semantics distinct. `stop()` must not independently claim host `STOPPED`; only the aggregate shutdown path may finalize it after checking all workers and module states.

### Blocker 3 — `shutdown()` can label failed cleanup as clean completion

After a start/health callback error followed by failed cleanup, the record is `FAILED` with `last_cleanup_outcome=FAILED`; after cleanup timeout it is `QUARANTINED` with `UNCONFIRMED`. A later `shutdown()` treats any terminal record whose worker is no longer alive as finalizable and sets host state to `STOPPED`. It then returns the prior `FAILED`/`UNCONFIRMED` cleanup outcome, but the host state is indistinguishable from a cleanly stopped host. The plan explicitly says STOPPED is not automatically clean and cleanup failure/unconfirmed must remain a non-clean result. There is no host-level cleanup aggregate field, so consumers of the returned tuple can misread `STOPPED` as successful shutdown despite failed cleanup.

**Required before acceptance:** ensure aggregate `STOPPED` is accompanied by an explicit non-clean aggregate result when any cleanup is failed/unconfirmed, or keep the host in the prescribed degraded/faulted terminal state. Add tests for start error + cleanup error, cleanup timeout then worker exit + shutdown, and stop error then shutdown. The test must assert that later thread exit does not silently turn an unconfirmed cleanup into `COMPLETED` or a clean stop.

### Blocker 4 — timeout state does not consistently retain cleanup evidence

On callback timeout, `_invoke()` records the worker but returns immediately. The relevant record transition generally sets `UNCONFIRMED`, which is correct. However the result bookkeeping helper excludes only `NOT_ATTEMPTED` when storing `last_cleanup_outcome`, and `shutdown()` later reads that field as if it were the cleanup outcome for all terminal states. For factory/start/health/stop timeouts this can retain the default `NOT_REQUIRED` or a previous result rather than the timeout's `UNCONFIRMED`, depending on path and subsequent transitions. Factory timeout returns `UNCONFIRMED` but `_result()` stores it; start/health timeout similarly stores it; stop timeout stores it. The higher risk is that later shutdown's result for a still-live quarantined worker is `INVALID_TRANSITION/NOT_ATTEMPTED`; after worker exit it reuses `last_cleanup_outcome`, which may represent callback cleanup attempt rather than the unresolved timed-out start/health action. The plan's result model has only one cleanup enum, so the implementation must define and test this distinction consistently.

This issue is partly coupled to Blocker 3: thread exit is not evidence that a timed-out start/health/stop achieved cleanup. A callback that returned late is discarded by contract; it cannot retroactively establish success.

**Required before acceptance:** add an explicit path-by-path audit/test of the returned and retained cleanup outcome across timeout, late return, and subsequent host shutdown. Never infer cleanup completion merely from worker exit.

## Required checks requested by the task

| Check | Review result |
|---|---|
| Manifest/spec authority | **Mostly pass.** Fixed catalogue/spec and exact returned-manifest comparison are implemented. `_validate_catalogue()` is intentionally one-entry/special-cased; tests cover duplicate catalogue and manifest tamper. Add coverage for invalid expected manifest/spec fields and any type-confusion cases required by the handoff. |
| Serialized transitions | **Fail.** `RLock` protects state, but is held over callback waits. Competing calls block instead of promptly returning the contract's invalid transition; shutdown can be delayed without its own bound. |
| Generation and late return | **Partial pass.** Callback values are not directly allowed to write host state, and timeout paths quarantine/revoke. Tests cover factory/start/health late return, but there is no explicit assert that a late stop return cannot alter shutdown aggregation or that a stale operation generation cannot publish/revive a binding. |
| Factory/start/health/stop errors/timeouts | **Partial pass.** Most direct exception/timeout cases exist. Missing aggregate follow-up checks expose the incorrect host STOPPED/cleanup report. Factory exception/mismatch and start/health/stop timeout are covered; cleanup exception/timeout is covered for start but health cleanup error/timeout is not. |
| Cleanup and shutdown aggregate | **Fail.** No tests cover `shutdown()` after failed/unconfirmed cleanup or concurrent shutdown during an in-flight callback; direct module stop sets host STOPPED. |
| Binding revocation | **Pass for the empty 1a binding view.** Start/health failures and explicit stop revoke before cleanup/stop. There is no real service binding in 1a, correctly. |
| No Store/Settings/env/CLI/production wiring | **Pass by inspected implementation.** `module_host.py` does not import or reference those APIs; the implementation handoff says no production wiring, and no `__main__` change is part of this implementation. Focused tests only verify empty bindings/no output, so a broader import/side-effect assertion would strengthen this boundary. |
| Test coverage of contract | **Insufficient for acceptance.** Focused tests cover many local paths, but omit the host-level failure/cleanup aggregate, bounded lock contention, shutdown races, and late stop/cleanup aggregation. |

## Verification performed

- Read source, tests, implementation handoff, and latest lifecycle contract.
- Attempted focused command `python -m unittest tests.test_module_host -v`; unavailable because `python` is not installed in this environment.
- Attempted `py -3 -m unittest tests.test_module_host -v`; unavailable: `No installed Python found!`.
- The implementation handoff reports controller-run results of 13/13 focused tests and 298/298 full-suite tests. Those are recorded as reported evidence only; they were not independently rerun in this review environment and do not cover the missing scenarios identified above.
- `git diff --check` run after creating this handoff. Line-ending conversion warnings from pre-existing tracked files may be emitted; no whitespace errors were reported.

## Cross-module impact and decisions

No production or persistence behavior was changed. If implementation fixes are approved, they remain within the M15-1a ceiling: `autonomous_ai/module_host.py`, `tests/test_module_host.py`, and the implementation handoff. No changes to CLI, Dashboard, `Settings`, SQLite/store/schema, leases, or existing service lifecycles are needed to address these findings.

The controller must decide whether to authorize a bounded implementation-fix pass for the identified 1a files. Until those blockers and regression tests are resolved, do not proceed to 1b. 1b remains deferred and must receive its own later review/authorization.

## Saveable summary

M15-1a implementation review: **REJECT pending runtime blockers**. The main issues are lifecycle `RLock` acquisition/wait behavior around callback execution, direct module `stop()` prematurely setting host `STOPPED`, and aggregate shutdown allowing failed/unconfirmed cleanup to coexist with terminal `STOPPED` without a clear non-clean host result. Tests cannot be run here because neither `python` nor an installed `py -3` runtime is available; reported 13/13 and 298/298 results are attributed to the implementation handoff only. Only this review handoff was added. M15-1b remains deferred.

## Round 2 implementation re-review

- Date: 2026-11-01
- Scope: rechecked the revised `autonomous_ai/module_host.py` and `tests/test_module_host.py` against the original runtime blockers. No code changed in this review.
- Verdict: **ACCEPT** for M15-1a runtime semantics, subject to the separately authorized scope and the reported focused verification below. M15-1b remains deferred.

### Original blockers rechecked

- **Lock across callbacks:** resolved. A short-held `threading.Lock` protects state reservation/publication; callback launch/wait runs outside it. An active operation is recorded under lock, so competing module operations return an invalid transition promptly.
- **Concurrent calls and active shutdown:** resolved in implementation and tests. While start/stop callbacks are blocked, competing calls are bounded and rejected; `shutdown()` promptly invalidates the active operation, increments generation, revokes binding, cancels the token, marks quarantine/`STOPPING`, and returns without waiting for the callback. Late caller completion is stale and cannot publish state. Added tests use a `<0.25s` assertion for shutdown/rejected calls while callback budget is two seconds.
- **Direct module stop:** resolved. `stop()` sets module `STOPPED` but leaves host `DEGRADED`; only aggregate `shutdown()` can transition the host to `STOPPED`.
- **Shutdown clean gate:** resolved. `_finalize_shutdown_locked()` requires all workers exited, all module states terminal, and every retained cleanup outcome to be `COMPLETED` or `NOT_REQUIRED` before setting host `STOPPED`. Failed or unconfirmed cleanup leaves host `DEGRADED`; a callback worker still alive leaves it `STOPPING`.
- **Timeout cleanup retained:** resolved. Timeout outcomes are retained as `UNCONFIRMED`; subsequent shutdown snapshots preserve the outcome and do not infer cleanup success from worker exit. Tests now cover factory/start/health/stop and cleanup timeout followed by worker exit and shutdown, plus start/health cleanup failure.

### Coverage and verification evidence

The revised focused tests now exercise lock-free callback waits, prompt shutdown cancellation of blocked start and stop, generation invalidation, late return behavior, direct stop versus aggregate shutdown, cleanup failure/timeout aggregation, and preservation of unconfirmed cleanup after worker exit. This addresses the specific Round 1 blockers. Remaining test-evidence limits are the same-process synthetic callbacks and single-entry catalogue; this is not evidence for production integration or 1b.

The controller reports: focused `tests.test_module_host` **17/17 passed (0.273s)**, `py_compile` passed, and `git diff --check` passed. Per instruction, the full suite was not run. This review environment still has no installed Python runtime, so these results are attributed to the controller and were not independently rerun.

### Round 2 decision

**ACCEPT — M15-1a host core only.** The prior runtime blockers are resolved in the revised code and covered by the added focused cases. Keep M15-1a within its approved three-file ceiling. This does not authorize or review M15-1b, production wiring, Dashboard composition, real service binding, or live browser/deployment behavior; all remain deferred.

Only this original review handoff is extended. `git diff --check` was requested and reported passed by the controller; no implementation changes were made in this review.
