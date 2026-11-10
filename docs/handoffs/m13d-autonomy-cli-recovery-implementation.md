# Handoff: `autonomy-run` CLI host termination and recovery

- Date: 2026-10-29
- Owner/module: 02 runtime/persistence
- Status: implemented and focused acceptance passed; M13d remains open

## Scope

Added an independent-process recovery acceptance for the reviewed programmatic injection seam. A fixed test bootstrap starts two separate Python processes. Each constructs only deterministic synthetic collaborators and calls the production `main(["autonomy-run", ...], autonomy_test_dependencies=...)` dispatch. No production code or existing test was changed for this recovery task.

## Files added

- `tests/test_autonomy_cli_process_recovery.py`
- `tests/fixtures/autonomy_cli_recovery_host.py`
- `docs/handoffs/m13d-autonomy-cli-recovery-implementation.md`

## Scenario and evidence

The first host uses a temporary SQLite database, a fixed synthetic observation, an in-memory interpreter, a zero-tool sentinel runner, a healthy in-memory probe, and a disabled launcher. After the real lifecycle, supervisor, scheduler and guardian persist their running state, the sentinel dispatch, healthy probe state, and a supervisor pending checkpoint, the interpreter blocks. The test terminates that process and requires a nonzero exit.

The test does not edit database timestamps. It waits until the captured parent lease expiry is actually in the past, under a monotonic 75-second deadline. The parent lifecycle lease uses its production default of 60 seconds. At second-host startup, the first supervisor lease (120 seconds) and scheduler lease (600 seconds) are still live. The second host enters the same CLI dispatch, obtains new parent and child run identities through the normal parent-aware takeover path, abandons the first pending observation, processes a fresh observation with a distinct event identity, and leaves the completed sentinel undispatched. The fake health probe runs again and healthy state remains recent.

The test then sends `request_autonomy_control(store, "stop")` from an independent controller connection. The second CLI process exits cleanly, all three worker results are returned, lifecycle/supervisor/scheduler states are stopped, and their applicable leases are released with the second run identities. A reopened database confirms one scheduler dispatch total, two distinct observation identities, the abandoned pending ID, ordered durable event cursors, healthy model state, and no raw synthetic text. Launcher, cloud, model, network, tool, and desktop counters remain zero in both hosts.

Subprocess startup, readiness, expiry, stop, and exit use bounded deadlines. Failure paths preserve the temporary database, marker files, and a JSON failure report; child processes are terminated/reaped and pipes are closed in cleanup.

## Verification

Interpreter: bundled Python 3.12.14 on Windows.

- `python -m unittest tests.test_autonomy_cli_process_recovery -v` — **1/1 passed** in **60.917 seconds**, including the natural parent-lease expiry window.
- `python -m unittest tests.test_autonomy_cli_injection tests.test_autonomy_cli_process_recovery tests.test_autonomy tests.test_supervisor tests.test_scheduler tests.test_model_health -v` — **37/37 passed** in **64.524 seconds**.
- `git diff --check` — passed. Git printed existing LF-to-CRLF working-copy notices for unrelated pre-existing files.

An earlier combined attempt found a Windows race between the synthetic sensor and fake probe writing the shared counter marker. The fixed test bootstrap now serializes marker writes. The focused recovery test and combined set both passed after that correction.

No full test discovery or P8 evaluation was run. The separate service soak and its `work` data were not used or modified.

## Limits and non-claims

- The child processes run the fixed test bootstrap, which calls the injected `main(["autonomy-run", ...])` branch. This is not the literal `python -m autonomous_ai autonomy-run` entrypoint; no environment-selected test mode or dynamic import was added.
- This validates deterministic CLI host assembly and SQLite lifecycle recovery on the recorded Windows/Python environment. It does not validate real desktop observation/action, local or cloud inference, network access, tools, approval, launchers, Windows logon startup, long-duration stability, power failure, database corruption, or deployment readiness.
- This evidence does not close M13d by itself.
