# Handoff: M13d real-service synthetic soak harness

- Date: 2026-10-29
- Owner/module: 00 controller completing interrupted 02 runtime/persistence task
- Status: implemented; focused and related tests passed; calibration not yet run

## Goal and scope

Implement the approved real-service-class synthetic soak harness without changing production code or starting real desktop, model, network, tool, launcher, script, cloud, or external-service collaborators. The harness supports a reviewed 120–300 second calibration stage and a separately gated formal stage of at least 3600 seconds.

The 02 task was interrupted by an account usage limit after it created the main script. The controller preserved that work, fixed the incomplete child-process argument wiring and duration/resource gates, added the authorized fast test file, and completed verification in the same approved file scope.

## Modified files

- `scripts/soak_autonomy_services.py` (new)
- `tests/test_autonomy_service_soak.py` (new)
- `docs/handoffs/m13d-service-soak-implementation.md` (new)

No production module, existing test, interface, persistence schema, or prior project document was changed.

## Implemented behavior

- Runs the real `PersistentAutonomyService`, `PersistentSupervisor`, `PersistentGoalScheduler`, and `LocalModelGuardian` classes in a child Python process.
- Each worker creates and closes its own `SQLiteStore` inside its worker thread. The lifecycle host and telemetry sampler use separate owned connections.
- Uses a fixed synthetic observation, deterministic fake interpreter, one zero-tool sentinel runner, healthy fake probe, and `launcher=None`.
- Uses the existing durable `pause`, `run`, and `stop` control path; verifies stable-observation deduplication, one scheduler dispatch, healthy fake probes, clean worker return, and parent/supervisor/scheduler lease release.
- Records child `tracemalloc`, Python thread names, and fake counters to bounded JSONL. The parent uses Windows standard-library `ctypes` APIs for process CPU, working set, and OS thread count, closing handles in `finally`.
- Formal mode rejects durations below 3600 seconds, requires a reviewed frozen threshold JSON, records and rechecks its SHA-256, evaluates absolute caps and relative drift windows, and requires independent parent/child monotonic durations.
- Calibration produces candidate thresholds with `frozen=false`; it cannot start formal mode automatically.
- Evidence paths refuse overwrite. Failure writes a partial report and preserves the database/telemetry/samples for diagnosis.

## Interface changes

None. This is an acceptance script and fast test only.

## Verification performed

Interpreter: `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe` (Python 3.12.14 on Windows).

1. `python -m py_compile scripts/soak_autonomy_services.py tests/test_autonomy_service_soak.py` — passed.
2. `python -m unittest tests.test_autonomy_service_soak -v` — **6/6 passed** in 1.703 seconds. The end-to-end fast test instantiated all four real service classes, completed pause/run/stop, observed exactly one interpretation and dispatch, and asserted every forbidden-effect counter remained zero.
3. `python -m unittest tests.test_autonomy tests.test_supervisor tests.test_scheduler tests.test_model_health tests.test_autonomy_service_soak -v` — **39/39 passed** in 4.844 seconds.
4. `git diff --check` — passed; only pre-existing line-ending conversion notices were printed.

No 180-second calibration, 3600-second formal soak, full suite, or P8 evaluation was run in this implementation task.

## Known issues and limits

- The Windows sampler and fast end-to-end test are Windows-specific; non-Windows runs skip those test cases and cannot satisfy this acceptance plan.
- Candidate calibration thresholds are not approved formal thresholds. A calibration report, raw samples, and independent 08/controller review are required before creating a frozen threshold file.
- The harness measures a synthetic no-external-I/O fixture. It does not validate real desktop/UIA, model inference, network/cloud, tools/actions, launcher/scripts, side-effect recovery, complete `autonomy-run` deployment, Windows login startup, power failure, database corruption, or production/GPU resource behavior.
- Passing this harness or its future formal soak does not by itself close M13d.

## Cross-module impact

No production impact. The acceptance spans lifecycle/persistence, supervisor, scheduler, model-health, and safety/integration evidence boundaries.

## Decisions requiring approval

Module 08/controller review of the harness's no-I/O boundary and the 180-second calibration results. Formal execution remains prohibited until a reviewed threshold file is frozen.

## Recommended next step

Have module 08 inspect the new script/test for external-I/O exclusions and stage gates. If approved, run one 180-second calibration into unique evidence paths, review its raw samples and proposed thresholds, then freeze a threshold file for the separate formal run.
