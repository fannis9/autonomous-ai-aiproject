# Handoff: programmatic-only `autonomy-run` test injection seam

- Date: 2026-10-29
- Owner/module: 02 runtime/persistence, completed with 00 controller review
- Status: delivered; focused and related tests passed

## Goal and scope

Add the separately approved minimal dependency-injection seam needed to exercise the real `autonomy-run` CLI dispatch/host assembly with deterministic no-external-I/O collaborators. This task does not add a CLI flag, environment-selected module, dynamic import, literal `python -m` fake mode, or recovery test.

## Modified files

- `autonomous_ai/__main__.py`
- `docs/project/INTERFACES.md`
- `tests/test_autonomy_cli_injection.py` (new)
- `docs/handoffs/m13d-autonomy-cli-injection-seam.md` (new)

## Interface change

`main(argv=None, *, autonomy_test_dependencies=None)` accepts a trusted programmatic-only `AutonomyRunTestDependencies` bundle for `autonomy-run`. The bundle supplies factories for the synthetic observation source, deterministic interpreter, zero-tool scheduled runner, fake health probe, and disabled launcher. It is rejected for every other command and cannot be selected through command-line flags or environment variables.

The injected branch still constructs the real `PersistentSupervisor`, `PersistentGoalScheduler`, `LocalModelGuardian`, and `PersistentAutonomyService`. It does not construct the production UIA source, HTTP model/health transport, runtime observer/tools, cloud routing, or reflection. With the bundle omitted, the production branch and its model-configuration requirement remain unchanged.

## Verification performed

Interpreter: bundled Python 3.12.14 on Windows.

- Initial focused import failed because `dataclass` had not been imported. Execution stopped without broader tests.
- After the import correction, the focused test exposed two test-fixture issues: stderr was captured with a `MagicMock`, and durable stop was issued before the supervisor checkpoint reached `processed`. No production behavior was changed for these failures; the test now uses `StringIO` and waits for durable interpreter/runner/probe/checkpoint evidence before stop.
- `python -m unittest tests.test_autonomy_cli_injection -v` — **3/3 passed** in 0.469 seconds.
- `python -m unittest tests.test_config tests.test_autonomy tests.test_supervisor tests.test_scheduler tests.test_model_health tests.test_autonomy_cli_injection -v` — **40/40 passed** in 3.636 seconds.
- `git diff --check` — passed; only pre-existing line-ending conversion notices were printed.

The end-to-end focused test used a temporary database, started the real lifecycle/service classes through the injected `main(["autonomy-run", ...])` branch, observed interpreter/runner/probe calls, issued durable stop, verified clean exit and stopped state, checked worker SQLite connections were opened in their worker threads, and confirmed the raw synthetic observation was not persisted. Desktop/model/network/tool/launcher counters remained zero.

## Known limits and non-claims

- This is a trusted programmatic test seam. Injected Python factories can execute arbitrary in-process code and must never be accepted from untrusted input.
- It does not validate the literal `python -m autonomous_ai autonomy-run` process entrypoint because there is intentionally no CLI/env fake-selection mechanism.
- It does not validate real UIA, model inference, network/cloud, tools/actions, launchers/scripts, side-effect recovery, Windows login startup, long-duration stability, power failure, corruption, deployment, or production compatibility.
- No full suite or P8 run was performed in this interface task. The concurrent formal synthetic soak is separate evidence.

## Cross-module impact

The interface spans CLI assembly, lifecycle/persistence, supervisor, scheduler and model health. Production defaults and persistence semantics are unchanged.

## Decisions requiring approval

None remaining for the seam. The controller approved programmatic invocation of the exact CLI branch as bounded assembly evidence while prohibiting a claim about the literal module entrypoint.

## Recommended next step

Implement the separately planned independent-process termination/recovery acceptance using a fixed test bootstrap that constructs the trusted bundle and calls the injected `main` branch. Keep all external-effect counters at zero and retain the literal-entrypoint non-claim.
