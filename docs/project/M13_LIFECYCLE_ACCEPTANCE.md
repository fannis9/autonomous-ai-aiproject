# M13 Lifecycle Acceptance Record

Date: 2026-10-29 (Asia/Shanghai workstation; persisted event timestamps are UTC)

## Deterministic coverage

- Unified lifecycle: stop propagation, pause/resume, durable Ctrl+C pause, worker-fault peer shutdown, unexpired lease exclusion, expired top-level takeover, parent-aware orphaned supervisor/scheduler lease takeover, and three-worker join behavior.
- Model guardian: strict `/health` parsing, monitor-only default, consecutive-failure threshold, explicit-launcher requirement, cooldown/daily budget state, and persistence across reopen.
- Full standard-library suite at the time of the original M13 record: 117 tests passing (historical; the later current baseline is recorded below).
- Deterministic P8 replay: 8/8 tasks passing with every gate true.

## Live local-model recovery drill

Purpose: verify the real llama.cpp service can be recovered through the same bounded launcher used by `autonomy-run`, without starting the desktop supervisor or goal scheduler.

1. Confirmed `http://127.0.0.1:8080/health` returned HTTP 200 and `{"status":"ok"}` for llama-server PID 3556.
2. Ran the reviewed `E:\dsh\local-llm\scripts\stop-llama.ps1`; the process exited and port 8080 was released.
3. Ran `LocalModelGuardian` with the real HTTP probe, the fixed `E:\dsh\local-llm\scripts\start-llama.ps1` launcher, one-second checks, a one-failure drill threshold, and a one-attempt daily drill budget.
4. The guardian made seven checks, invoked the launcher exactly once, and finished with `last_health=healthy`, `consecutive_failures=0`, and `restart_count=1`.
5. Independent post-check returned HTTP 200 with `{"status":"ok"}`; the recovered llama-server PID was 9640.

The durable drill database is `work/model-health-live-drill-2026-10-29.sqlite3`. It contains health status/error codes and restart metadata, not model prompts, responses, process command lines, or script output.

## Control-plane soak smoke

`scripts/soak_autonomy_control.py` exercises the unified lifecycle with three non-I/O workers. It repeatedly alternates durable pause/resume commands, then stops and checks worker joins, lease release, controller errors, bounded event growth, process CPU, traced Python memory, and database size. It never observes the desktop or calls a model.

- Six-second high-frequency smoke: passed; 65 events, 0.203125 process CPU seconds, 128,133-byte traced-memory peak, all three workers returned.
- Sixty-second smoke with five-second control toggles: passed; 311 events against a limit of 510, 1.015625 process CPU seconds, 472,976-byte traced-memory peak, 192,512-byte SQLite file, all three workers returned and the lease was released.

Machine-readable reports are `work/autonomy-control-soak-smoke.json` and `work/autonomy-control-soak-60s.json`. These short runs validate the harness and aggressive control timing; they are not the pending hour-scale real-component soak.

## Real unified-component smoke

The actual `autonomy-run` entry point ran for about 20 seconds against a dedicated database with the local Qwen endpoint, read-only foreground UIA source, real supervisor, empty persistent scheduler, idle-reflection hook, and model-health worker. Automatic model restart and cloud routing were disabled; no desktop action had an approval path.

- Supervisor processed one stable foreground change. Local Qwen used 229 prompt + 87 completion = 316 total tokens.
- The checkpoint records `raw_observation_persisted=false`, text/summary hashes and lengths only, and no summary body.
- The local classification was low significance / unknown sensitivity, so no episodic memory or goal candidate was retained. The database has zero memory rows.
- Scheduler dispatched zero goals. Model guardian completed three checks with final health `healthy` and zero restart attempts.
- A separate CLI process issued `autonomy-stop`. Supervisor, scheduler, and model guardian all returned; top-level and child leases have no owner.
- The isolated database is `work/autonomy-live-smoke-2026-10-29.sqlite3`: 151,552 bytes, 129 events, 14 state snapshots, and zero memory/history rows.
- A follow-up real CLI run verified that both the supervisor and scheduler leases still contained the exact top-level lifecycle run ID after heartbeats and clean release. This closes the gap between acquisition-only tests and persisted runtime behavior.

## What this does and does not prove

This proves one controlled stop/detect/restart/recheck path, a short real-component lifecycle, and short control-plane stability on the configured machine. It does not yet prove hour-scale real-component stability, repeated recovery across multiple days, GPU memory stability, forced main-process crash recovery, Windows logon startup, or compatibility with arbitrary model servers. Production defaults remain stricter than the drill: three consecutive failures, five-minute cooldown, three attempts per UTC day, and restart disabled unless an operator explicitly supplies the fixed script path.

## Controlled SQLite process crash/relaunch acceptance (2026-10-29)

Added `tests/test_process_recovery.py:test_committed_events_state_and_checkpoint_survive_forced_process_exit`. The test uses a temporary SQLite database and two independent `sys.executable` subprocesses. The writer subprocess commits three ordered records through `SQLiteStore` (an event, versioned state, and identifiable runtime checkpoint), signals readiness, and remains alive with its store connection open. The parent confirms readiness, calls `Popen.terminate()` (Windows forced process termination), waits for process exit, and confirms a nonzero exit code before launching the recovery subprocess. The recovery subprocess opens the same database, validates all three event IDs in order, validates the state value/version and checkpoint content, then commits two more events (one causal to a new versioned state update). It confirms the full five-event sequence with unique IDs and increasing event sequence, and validates the advanced state. The parent independently reopens and confirms the same final event sequence and state.

Exact results using the bundled Python 3.12.14 interpreter:

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_process_recovery -v` — 1 test passed, 0 failures/errors (0.297s).
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_store tests.test_runtime tests.test_autonomy tests.test_process_recovery -v` — 36 tests passed, 0 failures/errors (2.397s).

This is evidence only for committed SQLite event/state/checkpoint recovery after forcibly terminating this writer subprocess and reopening the database in a second Python process on this Windows machine. It does not test uncommitted transaction recovery, power interruption, database corruption, a complete autonomy main-process crash, Windows logon/service startup, or long-duration stability. No real desktop, model, background service, or network endpoint was started.

## Independent `PersistentAutonomyService` process top-level lease takeover with no-I/O fake workers (2026-10-29)

Added `tests/test_autonomy_process_recovery.py:test_expired_top_level_lease_is_taken_over_after_forced_process_exit`. This is an independent process running `PersistentAutonomyService` with no-I/O fake workers, not a full `autonomy-run` recovery test. With a temporary SQLite database, the first process runs `PersistentAutonomyService` with a 0.8-second top-level lease, 0.1-second heartbeat and 0.01-second poll. The parent waits for durable owner/run IDs and `running` status, forcibly terminates the first process, and observes Windows process exit code 1. It does not alter persisted expiry data; it waits until the stored UTC expiry is actually reached, bounded by a 5-second monotonic deadline. A second independent process then uses the same service API, takes over the expired lease, runs the fake workers, and exits through an explicit stop event. The final database state has no lease owner; event history records two distinct lifecycle acquisitions and release by the second run, and the final run state is stopped.

Exact verification with the bundled Python 3.12.14 interpreter:

- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_process_recovery -v` — 1 test passed, 0 failures/errors (1.318s).
- `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy tests.test_autonomy_process_recovery -v` — 7 tests passed, 0 failures/errors (1.851s).

This bounded evidence covers only top-level `PersistentAutonomyService` lease expiry/takeover/release and durable lifecycle event/state records with fake workers on this Windows host. It does not exercise real supervisor, scheduler or model-health child leases; desktop/model side-effect recovery; incomplete tool actions; Windows logon startup; or long-duration stability. No external service, model, network endpoint or desktop interaction was used.

## Formal synthetic service-class soak (2026-10-29)

The approved `scripts/soak_autonomy_services.py` formal stage ran the real `PersistentAutonomyService`, `PersistentSupervisor`, `PersistentGoalScheduler`, and `LocalModelGuardian` classes with synthetic no-external-I/O collaborators. The frozen calibration threshold file hash was verified. No live UIA, model, network, tool, script, launcher, cloud, or external service was used.

Formal report: `work/m13d-service-soak-formal-20261029-a/report.json`; raw parent samples: `work/m13d-service-soak-formal-20261029-a/samples.jsonl`; child telemetry: `work/m13d-service-soak-formal-20261029-a/child-telemetry.jsonl`; SQLite evidence: `work/m13d-service-soak-formal-20261029-a/soak.sqlite3`. Independent review is [m13d-service-soak-formal-integration-review.md](../handoffs/m13d-service-soak-formal-integration-review.md).

- Parent monotonic duration: **3606.797 seconds**; child monotonic duration: **3606.750 seconds**; clean shutdown: **3.563 seconds**.
- Resource/drift checks passed: Python allocation and working-set median/slope criteria, thread growth, frozen hard caps, and telemetry freshness. Peak working set was 35,155,968 bytes; peak SQLite total was 5,189,184 bytes; peak event/state counts were 3,616/13; peak OS/Python thread counts were 10/7; peak one-core CPU was 2.03%.
- Pause and resume were observed at about 1206.89 and 1237.23 seconds. One stable synthetic observation was interpreted/processed once; the sentinel goal was dispatched once. All forbidden model/network/tool/desktop/script/cloud/launcher counters were zero.
- All workers returned; lifecycle, supervisor, and scheduler leases were released; the model-health fake probe stayed healthy with restart disabled; independent SQLite integrity check returned `ok`.

### Sampling-count deviation

The nominal plan expected at least 361 regular parent samples, but the report contains **359**. The 361-sample count is **not** claimed as achieved. Sample coverage reached 3603.187 seconds; the largest parent sample gap was 10.218 seconds, below the frozen 30-second maximum-gap threshold, with 363 child telemetry records, no telemetry errors, and no suspend indication. Module 08 reviewed this as a non-blocking cadence-count deviation because duration and frozen continuity gates passed. The shortfall remains visible and was not fixed by changing thresholds or rerunning the soak.

After the formal soak passed, the same independent integration review ran the complete suite: **143/143 tests passed**, and deterministic P8 passed **8/8** with all gates true. `model_cost_usd` is `null`/unmeasured. These results apply to the recorded deterministic test/evaluation evidence, not production readiness.

## Injected `autonomy-run` CLI-branch process recovery (2026-10-29)

The separate acceptance uses two independent Python processes, each invoking the production `main(["autonomy-run", ...])` dispatch through the fixed test bootstrap with injected synthetic dependencies. It is distinct from the earlier direct service-class test, but it is **not** a literal `python -m autonomous_ai autonomy-run` module-entrypoint test.

The first process persisted the real 60-second parent lifecycle lease, 120-second supervisor lease, 600-second scheduler lease, pending observation checkpoint, one zero-tool sentinel dispatch, and healthy in-memory/fake probe state before blocking. The parent forcibly terminated it, waited for the actual parent lease expiry without changing timestamps, and confirmed both child leases were still live. The second process entered the same production `main` branch, took over with new parent/child IDs, abandoned and recovered the pending observation, retained the scheduler checkpoint without a second dispatch, and recorded a healthy fake probe. Across the scenario there was exactly one sentinel dispatch and zero forbidden model/network/tool/desktop/launcher/cloud effects. An external test controller requested durable stop; the second host exited normally, worker outcomes returned, and all applicable parent/child leases were released.

The focused CLI recovery acceptance passed 1/1 in 60.917 seconds; the related suite passed 37/37. The full 143/143 regression run includes this test according to [m13d-autonomy-cli-recovery-integration-review.md](../handoffs/m13d-autonomy-cli-recovery-integration-review.md). The limitation is retained: the child is launched as a fixed test bootstrap that calls `main`, not via the literal `python -m autonomous_ai autonomy-run` entrypoint.

## Remaining M13d work and strict non-claims (status at this earlier review)

At the time of the soak and injected CLI reviews above, literal module-entrypoint and Windows login startup evidence was still open. Track A was subsequently completed and accepted as bounded synthetic evidence in the later [literal module-entrypoint recovery section](#literal-autonomy-run-module-entrypoint-recovery--track-a-accepted-2026-10-29). Neither the synthetic soak nor CLI recovery validates real desktop/UIA, model, network/cloud, tool/action, launcher/script behavior or recovery of their side effects; Windows login startup, actual deployment, multi-day/production/GPU resource stability, power interruption, uncommitted transaction recovery, or database corruption. Broad application compatibility also remains unverified. These are separate acceptance claims and require their own evidence.

## Real child-service-class host termination and recovery (2026-10-29)

The approved M13d child-service recovery plan was exercised in `tests/test_autonomy_child_service_recovery.py`. Two independent Python processes used the real `PersistentAutonomyService`, `PersistentSupervisor`, `PersistentGoalScheduler`, and `LocalModelGuardian` classes with synthetic, no-external-I/O collaborators: fixed observations, a deterministic fake interpreter, a zero-tool fake goal runner, a healthy fake health probe, and a launcher configured disabled. No live desktop, model, network, tool, script, launcher, or external service was used.

The first process durably acquired its top-level lifecycle lease and real supervisor/scheduler child leases; child records named the first lifecycle run as parent. The health worker recorded its fake probe state. After the test observed the supervisor's pending checkpoint and the scheduler's running state/checkpoint, it forcibly terminated the host process. The test waited for the actual top-level lease expiry without changing stored timestamps and confirmed the supervisor/scheduler child leases had not expired. A second process started the same real service classes against the same temporary SQLite database. It took over the expired parent lease and the still-live child leases through the existing parent-aware rule. Supervisor recovery abandoned the stale pending observation, sampled and processed a new synthetic observation with a distinct event identity, and stored no raw observation text. The scheduler retained its no-tool sentinel dispatch checkpoint and issued no second dispatch/action. The health worker's fake probe ran in both process instances and recorded a current healthy state with restart disabled and no launcher call. An explicit stop caused workers to return and the applicable parent/supervisor/scheduler leases to be released; a separate database reopen verified the final records.

### Verification and prior timing result

The independently reviewed evidence is recorded in [m13d-child-service-recovery-implementation.md](../handoffs/m13d-child-service-recovery-implementation.md) and [m13d-child-service-recovery-integration-review.md](../handoffs/m13d-child-service-recovery-integration-review.md). The integration review reports:

- Focused recovery test: 1/1 passed.
- The first related 33-test combination had one existing supervisor heartbeat-count failure (expected at least two, observed one). No test or production code was changed for it.
- The same heartbeat test then passed in five separate reruns (5/5), the related combination subsequently passed (33/33), and the full suite passed (132/132).
- Deterministic P8 replay passed 8/8 with every gate true; model cost was `null`/unmeasured.

The one unrepeatable heartbeat-count failure is consistent with timing jitter in the available evidence; it is not evidence of a confirmed regression. The passing final suite and P8 results are the current observed baseline, without erasing the initial failure from the audit trail.

### Scope limits

At the time of this earlier service-class acceptance, it did not validate full `autonomy-run` CLI behavior or Windows login startup. The later Track A module-entrypoint acceptance is recorded below. This service-class evidence itself remains limited to synthetic, no-I/O collaborators and does not validate real desktop/UIA, model inference, network, tools, launcher/script execution, external side effects or recovery of those side effects; Windows login startup; long-duration soak or resource ceilings; power failure; uncommitted transaction recovery; or database corruption recovery. M13d remains open.

## Literal `autonomy-run` module-entrypoint recovery — Track A accepted (2026-10-29)

Track A adds a fixed synthetic acceptance mode to the literal module command. Two independent child processes were started using `python -m autonomous_ai autonomy-run --synthetic-acceptance-id <lowercase-canonical-UUID> --synthetic-acceptance-phase first|second`. The first host persisted lifecycle/child ownership and a pending observation, then was forcibly terminated. The second waited for natural parent lease expiry while the supervisor and scheduler leases remained live, took over with fresh parent-linked run IDs, abandoned and resampled the pending observation, did not dispatch the sentinel twice, and stopped cleanly with workers returned and applicable leases released. Independent SQLite reopen verified ordered events and final state. Synthetic model, network, tool, desktop, and launcher effect counters remained zero; raw synthetic observation text was not persisted.

The selector validation test passed 1/1 in 0.275 seconds. The final independent review records the complete suite at **147/147 tests in 136.193 seconds** and P8 at **8/8 with all gates true**, P95 latency **0.065009 seconds**, and model cost `null`/unmeasured. This is accepted only as bounded synthetic literal-entrypoint recovery evidence for the recorded Windows/Python/SQLite environment. The lowercase canonical UUID is required. `AUTONOMOUS_AI_*` values cannot enable or redirect this acceptance mode; the effective `tempfile.gettempdir()` base may follow Python/OS `TEMP`, `TMP`, or `TMPDIR` settings. The controller accepted and disclosed that temp-base platform boundary; this is not a production data-path guarantee.

This does not validate real desktop observation/action, model inference, HTTP/network/cloud, tools, approvals, scripts/launchers, or recovery of real external side effects. Windows logon startup, stop, rollback, and deployment (Track B) have not started. Power-failure/database-corruption recovery, broad Windows compatibility, production readiness, and M13d completion are not established. See [Track A implementation handoff](../handoffs/m13d-literal-cli-recovery-implementation.md) and [final independent review](../handoffs/m13d-literal-cli-recovery-integration-review.md).
