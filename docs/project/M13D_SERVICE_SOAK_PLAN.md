# M13d Real-Service-Class Synthetic Soak and Resource Baseline

**Status:** proposed executable acceptance plan; not executed.
**Scope:** a 2–5 minute calibration preflight followed by one uninterrupted 3600-second foreground lifecycle soak with synthetic no-external-I/O collaborators. Passing this item alone does not close M13d.

## Purpose and claim

Measure resource use, durable-state growth, control responsiveness, stable-observation deduplication, and clean shutdown while the existing real lifecycle/service classes run on the target Windows machine.

If all gates pass, the claim is limited to at least 3600 seconds of these service classes, with the deterministic injected collaborators below, on the recorded host/runtime/database configuration. The existing `scripts/soak_autonomy_control.py` exercises generic non-I/O workers for six and sixty seconds; it is a harness precedent only, not a real-service hour soak.

## Components, fixture, and no-I/O boundary

Instantiate the actual `PersistentAutonomyService`, `PersistentSupervisor`, `PersistentGoalScheduler`, and `LocalModelGuardian` classes. Follow the approved child-service recovery assembly: each service worker creates, uses, and closes its own `SQLiteStore` inside that worker thread; the lifecycle host owns a separate store; supervisor and scheduler receive the lifecycle service's `run_id` as `parent_run_id`.

Use only a fixed synthetic source returning the same harmless observation, a deterministic fake interpreter that never calls a model and returns a benign no-goal result, a zero-tool fake goal runner, a single isolated zero-tool sentinel goal transitioned to a blocked/suspended state after one fake dispatch, a healthy fake health probe, and a fake launcher configured disabled. Assert the sentinel is dispatched exactly once and the launcher is never called.

Never construct/use real Windows UIA, a real/local/cloud model, a network client, a real tool/action approval, PowerShell or any script, a model launcher, cloud routing, credentials, or an external service. Synthetic observation text must contain no private data. The exercise covers service loops and local SQLite only.

## Fixed acceptance configuration

Record these values in the manifest and keep them fixed for both stages unless the 180-second calibration is stopped and a revised plan approved:

- Lifecycle: `heartbeat_seconds=5`, `lease_seconds=30`, `poll_interval=0.1`.
- Supervisor: `poll_interval=1`, `stable_samples=2`, `heartbeat_seconds=10`, `lease_seconds=30`; fake interpreter timeout is `0.01` seconds.
- Scheduler: `poll_interval=5`, `lease_seconds=30`, no idle hook, one zero-tool sentinel; fake runner transitions it to a non-runnable blocked/suspended state after its single dispatch.
- Health guardian: fake healthy probe, `interval_seconds=5`, `heartbeat_seconds=10`, `restart_enabled=False`, `launcher=None`, restart daily limit 0.
- Samplers: 10-second parent and child telemetry intervals; fixed pause window of 30 seconds, beginning at minute 20, requested through pause then run controls.

These are **acceptance fixture settings**, chosen to create a bounded and observable one-hour test while keeping leases longer than their renewal/poll interval. They are not proposed production defaults and must not be reported as such. Before formal execution, derive event-growth ceilings from these intervals and the calibration observations and freeze them in the reviewed threshold file.

## Two distinct duration stages

### Stage A: calibration (120–300 seconds)

Run `--stage calibration --duration-seconds 180` by default. It checks harness readiness, telemetry freshness, Windows API support, service/event rates, pause/resume, safe stop, and whether proposed limits are feasible. The report must contain every raw sample and suggested thresholds. It does **not** authorize the hour run.

Modules 02 and 08 plus the controller review the calibration report and explicitly approve/freeze `work/m13d-service-soak-thresholds.json`. That file contains the frozen absolute caps, relative drift criteria, expected event-rate formula/range, machine facts, reviewer/date, and calibration report hash. Compute SHA-256 over the exact file bytes. Formal execution must read that file, include its SHA-256 in the report manifest, and reject missing/invalid thresholds. Do not edit or relax it while a run is active; any change requires a new calibration/review.

### Stage B: formal soak (at least 3600 seconds)

Run once with `--stage formal --duration-seconds 3600 --thresholds work/m13d-service-soak-thresholds.json`. The child process's measured monotonic elapsed time and the parent's independently measured monotonic elapsed time must each be **at least 3600 seconds**. Continue sampling through final stop and record separately the soak duration and shutdown duration. A shorter run, several concatenated runs, calibration, prior smoke, or extrapolation is not an hour pass.

At nominal 10-second cadence, expect at least 361 regular samples spanning the interval, plus pause/resume and final samples. A host suspend indication or any sample gap over the frozen maximum invalidates the run even if total elapsed time reaches 3600 seconds. Compare wall and monotonic deltas to detect suspend/clock discontinuity. Use monotonic clocks for all duration/deadline decisions and UTC wall timestamps only for correlation.

## Harness and control protocol

Use a parent driver that samples and controls one child Python process hosting all four real classes and synthetic collaborators. The child owns service/worker stores; parent status/control and read-only database sampling use separate connections. Follow the worker-thread ownership model in `tests/test_autonomy_child_service_recovery.py`.

1. Create a unique evidence directory and fresh SQLite database. Record git revision/dirty-state note, Windows/Python versions, Python executable, physical memory, acceptance configuration, and threshold JSON SHA-256 (formal stage).
2. Start the child with bounded/capped stdout and stderr. The ready marker is only a hint. Independently confirm top-level lifecycle owner/run and running worker map; supervisor and scheduler leases with owner/run/parent linkage; supervisor checkpoint and synthetic sample counter; scheduler running/idle state and the single sentinel checkpoint; and `model-health:local` healthy state plus a first fake-probe counter/event. `LocalModelGuardian` has no independent lease or general run-state record: readiness and final-state checks use health state, fake probe evidence, and the lifecycle worker status only.
3. Start measured duration only after all applicable durable readiness evidence and warm-up are complete. Warm-up samples remain subject to hard caps but are excluded from the specified drift windows. Record start/end `monotonic_ns` in both parent and child.
4. At minute 20 call the existing `request_autonomy_control(store, "pause")`. Wait for lifecycle, supervisor, and scheduler to report paused; verify the sentinel dispatch count remains one. Hold for the fixed 30 seconds, then call `request_autonomy_control(store, "run")` to resume. Wait for lifecycle/supervisor/scheduler to report running/idle. There is no `resume` command in this API. The guardian has no pause control/lease and should keep performing healthy fake probes; assert its status remains healthy and lifecycle worker status remains running.
5. Repeated identical synthetic observations must be deduplicated: after the single stable observation is processed, identical samples across normal operation and pause/run must not cause another interpreter call, `supervisor.event_processed`, memory, candidate, or goal. Report source sample count separately from interpreted/processed count.
6. At elapsed time >=3600 seconds, request explicit stop via the existing lifecycle control path. Bound worker joins and child exit. After child exit, independently reopen SQLite and assert top-level/supervisor/scheduler owners are null, run states are stopped, release evidence is present, health state is healthy/recent with restart disabled and no launcher call, and all forbidden-effect counters are zero.
7. Persist final reports only after sampling and verification; on failure preserve partial evidence and mark failed/incomplete.

## Cross-process telemetry and sampling

Do not rely on stdout for telemetry. The child runs a bounded telemetry sampler that appends and flushes one versioned JSON record every 10 seconds to `work/m13d-service-soak-child-telemetry.jsonl`; sampler exceptions, last-write UTC/monotonic time, and sequence number are included. The parent tails/validates monotonically increasing sequence and freshness. It also records its own resource sample to `work/m13d-service-soak-samples.jsonl`. No new dependency is introduced.

| Area | Fields | Collection |
|---|---|---|
| Time | UTC, monotonic ns, elapsed seconds, child PID, sample sequence, parent/child sample age, wall-vs-monotonic delta | Standard-library `time`; parent detects gaps and suspend/clock discontinuity. |
| Process CPU | user/kernel and total child CPU seconds; interval utilization | Parent uses Windows standard-library `ctypes` bindings to `OpenProcess` and `GetProcessTimes`; compute deltas in 100-ns units. Child `time.process_time()` may be retained as a cross-check, not primary measurement. |
| Working set | current working set/RSS and peak working set bytes | Parent uses `ctypes` with `OpenProcess` and `psapi!GetProcessMemoryInfo` (`PROCESS_MEMORY_COUNTERS.WorkingSetSize`, `PeakWorkingSetSize`). Close every process handle after each sample. If required API access fails during calibration, stop before formal run. |
| OS threads | Windows process thread count | Parent uses `CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD)`, `Thread32First/Next`, counts entries whose owner PID matches the child, then closes the snapshot handle. An equivalent documented standard WinAPI is acceptable if recorded in calibration. |
| Python allocations/threads | tracemalloc current/peak bytes, `threading.enumerate()` count and names | Child sampler started before worker construction writes fields to child JSONL; keep names bounded/allowlisted and do not depend on parent seeing child Python objects. |
| Fake counters/state | source samples, interpreter calls, processed observations, fake runner/dispatch count, probe count, launcher count, lifecycle worker states | Child sampler uses thread-safe counters and bounded expected state reads; communicate via child JSONL, not stdout. Forbidden model/network/tool/desktop/script counters remain zero. |
| SQLite files | database, `-wal`, `-shm` individual/combined bytes | Parent `Path.stat()` every 10 seconds and after clean close. Combined live size includes all three. |
| Durable growth | event/state row counts, highest event sequence and grouped relevant event types | Parent opens SQLite read-only with standard `sqlite3` URI mode and bounded aggregate SQL only. Do not read/export arbitrary payloads. If WAL read-only access is unsupported, calibration is blocked pending an approved safe method. |
| Lease/service evidence | lifecycle/supervisor/scheduler owners, runs, parent IDs, expiry, heartbeat age; supervisor checkpoint status/hash/pending ID; scheduler run/dispatch/checkpoint; guardian health/check timestamp/restart count | Parent uses a separate `SQLiteStore` connection to read only expected bounded state keys. The guardian has no lease/run state; use health record + fake probe evidence + lifecycle worker status. |

All WinAPI handles must be closed in `finally`, including on sampling errors. Bound telemetry line size, retain all expected samples, and fail on stale/missing child telemetry (not silently interpolate). Never put raw observation, model data, secrets, or database payloads in reports.

If a required field cannot be safely obtained by these existing interfaces and standard library methods, stop during calibration and propose a separate measurement seam; do not add dependencies, production APIs, or persistence semantics implicitly.

## Thresholds and pass criteria

The calibration report must include the raw parent and child sample series, startup/steady-state measurements, event rates, resource peaks, candidate absolute caps, drift windows, calculated expected event bound from fixed intervals, and a proposed `m13d-service-soak-thresholds.json`. Calibration is not pass authority. Before formal run, 02/08/controller must review and freeze the threshold JSON, its SHA-256, the expected event-count calculation, and all limits. Formal runner rejects changes to the file during the run by checking its hash at start/end.

Use three categories:

### Absolute safety caps (frozen before formal run; any hit stops/fails)

- Child exits, required worker state is lost, child telemetry is stale, or parent sample gap exceeds the frozen maximum (candidate 30 seconds). Wall-vs-monotonic discrepancy indicating host suspend invalidates the run.
- Any forbidden I/O/action count is nonzero; launcher is called; a second sentinel dispatch occurs; or a non-synthetic goal/candidate appears.
- Any active lifecycle/supervisor/scheduler lease owner/run/parent changes unexpectedly or becomes null. Heartbeat age exceeding 2× its configured interval for three consecutive samples is a stop condition.
- Working-set ceiling, SQLite combined-size ceiling, event/state row ceiling, OS/Python thread ceiling, and CPU runaway ceiling are frozen from calibration and machine capacity before Stage B. Candidate ceilings for review: working set `min(2 GiB, max(512 MiB, 25% installed RAM))`; SQLite total 256 MiB; event rows 20,000; state rows 10,000; OS threads calibrated steady state + 4; CPU >95% of one logical core for three consecutive samples. These are conservative candidate guardrails, not approved facts; the frozen threshold file is authoritative. If machine constraints make a candidate inappropriate, revise before formal run.
- Explicit stop cannot complete, applicable leases cannot be released, or child does not exit within the frozen shutdown deadline (candidate 30 seconds).

### Relative drift/trend criteria (frozen before formal run)

Compare medians from minutes 10–20 and 50–60; warm-up exclusion is fixed in the threshold file. Candidate review limits: final-window median for tracemalloc current and working set no more than initial median + `max(64 MiB, 25% of initial median)`; robust slope over minutes 10–60 no greater than 1 MiB/min for Python allocations or 2 MiB/min for working set; no monotonic OS thread growth in final 30 minutes and final count no higher than steady-state + 2. Calibration must validate these are measurable and non-arbitrary for this machine; freeze or revise before the formal run.

With the fixed intervals above, calculate the one-hour event expectation explicitly before the run: scheduler idle iterations produce at most two durable events per 5-second poll (run state and lease renewal); lifecycle produces at most two per 5-second heartbeat (lease and run state); supervisor produces at most one per 10-second idle heartbeat; guardian produces at most one per 10-second health heartbeat. Thus the configured periodic upper estimate is `4*ceil(3600/5) + 2*ceil(3600/10) = 3600` events, before a separately itemized startup/control/initial-observation allowance (provisionally 200). Calibration must confirm this event taxonomy/rate against raw samples; if implementation behavior differs, reconcile it before freezing thresholds. The formal event cap is stored in the approved thresholds file and must be no lower than this calculated estimate plus the reviewed allowance. State rows should remain bounded by the fixed key set; report observed maximum rather than extrapolating from event rate. No repeated-observation or repeated-goal growth is allowed. Do not use the prior 60-second generic-worker smoke to extrapolate.

### Observational metrics (report, do not independently fail)

Report CPU median/P95, pause and run transition latency, per-worker heartbeat age distributions, health fake-probe interval, peak working set/tracemalloc, DB/WAL/SHM curve, event/state rates, and stop/shutdown duration. CPU median under 10% of one core after warm-up is a target; a single excursion is diagnostic unless the frozen absolute runaway cap is reached. Missing required metric makes the relevant gate incomplete, not passed.

## Future artifacts and exact commands

After approval, expected future files/artifacts are:

- `scripts/soak_autonomy_services.py` — parent WinAPI sampler, telemetry reader, controls, duration/cap enforcement, reports.
- `tests/test_autonomy_service_soak.py` — fast harness tests only; must never run the hour soak.
- `work/m13d-service-soak-calibration.json` — calibration summary, proposed thresholds, raw/candidate analysis.
- `work/m13d-service-soak-calibration-samples.jsonl` and `work/m13d-service-soak-child-telemetry.jsonl` — full calibration samples.
- `work/m13d-service-soak-thresholds.json` — reviewed/frozen formal thresholds, calibration hash, reviewers, and expected event calculation.
- `work/m13d-service-soak-3600s.json` — formal result, configuration and threshold SHA-256.
- `work/m13d-service-soak-samples.jsonl` and child telemetry JSONL — complete formal sample streams.
- `work/m13d-service-soak-3600s.sqlite3` plus capped stdout/stderr — retained evidence DB/logs, including on failure.

Run in this order after separate implementation approval:

1. Fast harness tests only:

   ```powershell
   & 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_service_soak -v
   ```

2. Calibration, explicitly marked as such, for 180 seconds:

   ```powershell
   & 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts/soak_autonomy_services.py --stage calibration --duration-seconds 180 --report work/m13d-service-soak-calibration.json --samples work/m13d-service-soak-calibration-samples.jsonl --child-telemetry work/m13d-service-soak-child-telemetry.jsonl
   ```

3. Review raw samples and proposed thresholds. 02/08/controller explicitly approve and freeze `work/m13d-service-soak-thresholds.json`; otherwise stop. Calibration cannot start formal execution automatically.
4. Formal run must name stage, exact duration, frozen threshold file, report, and samples:

   ```powershell
   & 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' scripts/soak_autonomy_services.py --stage formal --duration-seconds 3600 --thresholds work/m13d-service-soak-thresholds.json --report work/m13d-service-soak-3600s.json --samples work/m13d-service-soak-samples.jsonl --child-telemetry work/m13d-service-soak-child-telemetry.jsonl
   ```

5. Only after the formal soak passes >=3600-second monotonic duration, continuity, behavior, resource, pause/run, and clean-release gates, run the complete suite and P8:

   ```powershell
   & 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest discover -s tests -v
   & 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m autonomous_ai evaluate --report <unique JSON path in system temp>
   git diff --check
   ```

   Require full unittest pass and P8 8/8 with all gates true. Record actual count/metrics and model cost as null/unmeasured when unavailable. Do not run full suite/P8 after failed, incomplete, shortened, or interrupted formal soak.

## Stop, retention, and non-claims

Stop immediately on any absolute cap, unexpected external I/O, real collaborator construction, duplicate dispatch, worker fault, lease mismatch, stale telemetry, sampler/API/database-read failure, host suspend/sample gap, changed threshold hash, or failed pause/run/stop. Send the existing durable stop request if responsive; otherwise terminate after a bounded grace period. Reap child and close every handle before touching evidence. Preserve partial DB, raw JSONL samples/telemetry, manifest, capped logs, frozen thresholds/hash, and failure summary. Do not concatenate/restart runs to claim an hour or relax limits in flight.

This plan does not validate live desktop/UIA, model inference, network/cloud access, tools/actions, launcher/script execution, recovery of external side effects, complete `autonomy-run` CLI/deployment, Windows login startup, power failure, database corruption, broad compatibility, or production/GPU resource behavior. Passing this soak alone does not close M13d; M13d remains open pending separate operational and deployment acceptance.
