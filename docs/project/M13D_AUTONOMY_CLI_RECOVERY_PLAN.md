# M13d: `autonomy-run` CLI Host Termination and Recovery

**Status:** proposed plan with an injection-seam blocker; not executed or approved for implementation.
**Goal:** validate complete `python -m autonomous_ai autonomy-run` host assembly recovery after forced process termination, using only synthetic no-external-I/O components.

## Why this differs from existing evidence

The approved child-service recovery test runs the real `PersistentAutonomyService`, `PersistentSupervisor`, `PersistentGoalScheduler`, and `LocalModelGuardian` classes in subprocesses, but the test itself assembles those classes and injects fakes. It does not start the production `autonomous_ai.__main__` CLI branch.

In `autonomous_ai/__main__.py`, the `autonomy-run` branch currently constructs `ForegroundUIASource`, obtains models through `_local_model(settings, ...)`, constructs `WindowsRuntimeObserver` and the runtime tool registry, and creates `HTTPModelHealthProbe`. `Settings.from_env()` offers configuration values but no object injection for source, interpreter/model, scheduled goal runner, or health probe. `AUTONOMOUS_AI_MODEL_URL` pointing at a fake/dummy URL would still permit a real HTTP request; it is not a safe fake injection seam. The CLI also rejects startup unless model URL/name are configured. Therefore, a literal `python -m autonomous_ai autonomy-run` recovery test with all requested fakes is **blocked by the absence of a safe, existing CLI injection seam**.

Do not start the current CLI with a dummy endpoint, monkeypatch production code at import time, dynamically import a fixture named in an environment variable, or use `sitecustomize`/`PYTHONPATH` interception. Those approaches either can perform real I/O or introduce an unreviewed authority path.

## Minimal proposal required before implementation

Submit a separate cross-module proposal for a test-only dependency injection seam. The preferred minimal shape is an optional keyword-only dependency bundle accepted by the CLI `main` dispatch, supplying only the collaborators the `autonomy-run` branch needs to construct its real service classes: synthetic observation source, fake model/interpreter, zero-tool fake goal runner, fake health probe, and a launcher fixed to disabled. Production invocation without the bundle must preserve current defaults exactly; no environment-variable-selected module loading and no new runtime permission path.

There is an important acceptance distinction:

- Calling the same `main(["autonomy-run"], injected_bundle=...)` branch from a child bootstrap can validate the CLI command dispatch and host assembly in an independent process after the seam is approved.
- It is not literally the `python -m autonomous_ai autonomy-run` entrypoint. If the controller requires that exact invocation form, the proposal must include an explicit, reviewable test-only entrypoint mechanism and its safety constraints. Until such a seam is approved and implemented, stop; do not claim CLI recovery.

No implementation or test may assume this proposal is accepted. Cross-module owners 02/04/05/06/08 and controller review the seam before the separate test task is assigned.

## Safe environment isolation (necessary, not sufficient)

After an approved injection seam exists, the child process must receive a minimal environment and a unique temporary database path. At minimum:

- `AUTONOMOUS_AI_DB=<unique temporary database>`
- `AUTONOMOUS_AI_CLOUD_ENABLED=false`; cloud URL/name/key absent
- `AUTONOMOUS_AI_MODEL_AUTORESTART=false`; restart-script variable absent
- `AUTONOMOUS_AI_REFLECTION_ENABLED=false` unless the approved fixture explicitly injects an inert reflection hook
- `AUTONOMOUS_AI_AUTONOMOUS_READONLY_GOALS=false`
- `AUTONOMOUS_AI_PERSIST_OBSERVATIONS=false`

Do **not** set a dummy model URL/name and treat that as injection. The existing CLI would construct real HTTP-capable model and health-probe objects. The test dependency bundle must provide synthetic source, fake model/interpreter, fake zero-tool runner, fake healthy probe, and disabled launcher directly as objects; all network/model/tool/desktop call counters must remain zero.

## Proposed recovery scenario after the blocker is resolved

Run two independent child processes, each entering the approved `autonomy-run` CLI dispatch/host assembly and using the same fresh temporary SQLite database. The child CLI host owns the lifecycle store; each real worker opens and closes its own store inside its thread, matching current production assembly. The first host uses short valid test leases/heartbeats and synthetic dependencies.

1. Wait for a ready marker, then independently inspect durable state. Require top-level lifecycle owner/run and `running`; supervisor and scheduler owner/run with `parent_run_id` equal to the first lifecycle run; supervisor checkpoint with a durable pending observation; scheduler run/checkpoint with exactly one isolated zero-tool sentinel dispatch; `model-health:local` healthy state and a fake-probe record; and lifecycle worker map containing supervisor, scheduler, and model guardian. The guardian has no independent lease or general run state.
2. Fake interpreter blocks after pending state is committed. Parent captures actual parent/supervisor/scheduler expiries and IDs, then forcibly terminates the first process using `Popen.terminate()`. Require bounded exit with nonzero code. Do not alter SQLite timestamps.
3. Wait for the real parent expiry using UTC expiry comparison and a monotonic bounded deadline. Verify child leases are still unexpired at the moment the second CLI host starts.
4. Start the second independent child through the same approved CLI dispatch. Verify distinct parent owner/run IDs and parent-aware takeover of still-live supervisor/scheduler child leases. The supervisor must abandon the stale pending event, sample the fixed synthetic observation again, produce a distinct event identity, and finish processed without persisting raw text. The scheduler must enter its run loop, preserve the no-tool checkpoint, and not dispatch a second goal. The fake health probe must run and persist healthy status; restart remains disabled and launcher count stays zero.
5. Use the existing durable stop control path (`request_autonomy_control(store, "stop")`) from the parent. Require every actual worker thread to return, CLI host exit within a bound, final lifecycle/supervisor/scheduler statuses stopped, applicable lease owners null, release events attributed to second-run IDs, and healthy/recent health state. Reopen the database independently and verify ordered event sequence and final state.

Ready markers are hints only. All durable predicates must be polled independently with bounded intervals/deadlines. Capture bounded stdout/stderr for diagnostics, never as the sole source of readiness or worker health.

## Side-effect and recovery boundaries

Allowed effects are temporary SQLite reads/writes, ready/telemetry markers, and in-process counters. Forbidden effects are real UIA observation/action, real/local/cloud model inference, HTTP/DNS/network, tool execution or approval, real runtime goal dispatch, PowerShell/script launch, model restart, cloud routing, credentials, and external services. Use a deterministic fake interpreter rather than invoking a fake `Model.generate` unless the accepted seam requires a model protocol object; if supplied, its implementation must be an inert in-memory fake with a call counter and no transport.

This acceptance would prove only the exact CLI host assembly with injected deterministic no-I/O collaborators on the recorded Windows/Python/SQLite environment. It does not prove real desktop/model/network/tool/launcher side-effect recovery, actual model quality, Windows logon startup, long-duration stability, power-failure/database-corruption recovery, or deployment readiness. It does not close M13d by itself.

## Future authorized files and verification order

Only after approval of the injection-seam proposal, anticipated scope is:

- Production seam proposal/implementation: separately approved file list, likely `autonomous_ai/__main__.py` and possibly a small collaborator bundle module. Do not edit these files under this plan task.
- `tests/test_autonomy_cli_process_recovery.py` — independent-process host termination/restart acceptance.
- Optional `tests/fixtures/autonomy_cli_recovery_host.py` — child bootstrap only if approved seam requires a test module; it must not be selected by a production environment variable.
- `docs/handoffs/m13d-autonomy-cli-recovery-implementation.md` — actual evidence after execution.

Exact future test command (only after seam approval and implementation):

```powershell
& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_cli_process_recovery -v
```

After focused pass, run the full suite and P8 gate in a separate approved verification task:

```powershell
& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest discover -s tests -v
& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m autonomous_ai evaluate --report <unique JSON path in system temp>
git diff --check
```

Record exact count, interpreter, report path, P8 metrics, model cost availability, and all limitations. Do not update the regression baseline absent independent review.

## Timeouts, cleanup, and stop rules

Each phase needs its own explicit timeout: first host ready, durable evidence ready, forced exit, actual parent expiry, second host ready/completion, stop propagation, and final process exit. Use monotonic deadlines for timeouts and actual timestamps only for lease-expiry comparison. In `finally`, terminate then kill any surviving child, wait/reap, close pipes, close parent SQLite handles, and only then clean a successful temporary directory. On failure, retain the DB, bounded logs, state/event summary, and failure report.

Stop immediately if the injection seam cannot guarantee fake dependencies; any real model, network, UIA, tool, script, launcher or external service is constructed/called; ready IDs/checkpoints/parent links are inconsistent; lease expiry/takeover fails; second-process service behavior is absent; any duplicate dispatch/action appears; a lease is not released; or cleanup fails. Do not weaken assertions, mutate stored expiry, skip workers, or proceed to full regression/P8 after the focused test fails. Report the seam or scenario as blocked and request a reviewed proposal.

## Explicit non-claims

This plan is not evidence that the current CLI is safely injectable today. It does not validate real external dependencies/effects, real tool actions, service installation/logon startup, long-duration soak/resource ceilings, power failure, database corruption, or full production deployment. M13d remains open.
