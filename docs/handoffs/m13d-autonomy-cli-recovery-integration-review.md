# Handoff: M13d autonomy CLI recovery integration review

- Date: 2026-10-29
- Owner/module: 08 — Safety, testing and integration
- Status: reviewed; bounded synthetic CLI recovery evidence accepted

## Goal and scope

Independently review the CLI subprocess recovery acceptance and its implementation handoff, and check that the already completed full regression run included this recovery test. This was a read-only review of `tests/test_autonomy_cli_process_recovery.py`, `tests/fixtures/autonomy_cli_recovery_host.py`, and `docs/handoffs/m13d-autonomy-cli-recovery-implementation.md`. No test was rerun, and no implementation or test file was changed.

## Evidence reviewed

The implementation handoff records a focused run of `test_cli_branch_recovers_after_host_termination_and_durable_stop` passing 1/1 in 60.917 seconds, plus a related 37/37 test combination. The subsequent full suite in this integration task passed **143/143 tests**, and its output included this 60-second recovery test. No additional focused run was performed for this review.

## Review findings

- **Real parent lease expiry:** the first independent host runs the injected `autonomy-run` CLI branch, persists a parent lease, and remains blocked in its fake interpreter after persisting a pending checkpoint. The test captures the actual lease `expires_at`, terminates the host, then waits against UTC wall time while bounding the wait with `time.monotonic()` for 75 seconds. It does not mutate database timestamps. The lifecycle parent lease uses its 60-second production default. The test verifies that the supervisor and scheduler child lease expiries are later than the parent expiry and, after the wait, later than the current time: the configured child lease durations are 120 and 600 seconds respectively. Thus the takeover starts after real parent expiry while both captured child leases remain live.
- **Parent-aware takeover and pending recovery:** the second host enters the same CLI dispatch. Assertions require a fresh parent owner/run ID, fresh supervisor and scheduler run IDs linked to the new parent run, and a running parent lifecycle. It processes a fresh observation, marks the checkpoint processed, clears its pending event ID, and records the original pending ID as abandoned. The final database check confirms two distinct observation event IDs and ordered event sequences.
- **No duplicate dispatch / no forbidden effects:** the first host dispatches the zero-tool sentinel once; the second host's scheduler dispatch count remains zero and its runner count remains zero. The durable event history contains exactly one `scheduler.goal_dispatched`. Both hosts check launcher, cloud, model, network, tool, and desktop effect counters as zero; the fixture injects synthetic source/interpreter, a zero-tool runner, and an in-memory healthy probe. The persisted sentinel result has zero tool calls.
- **Clean stop and release:** a separate controller connection requests durable stop. The test waits for parent, supervisor, and scheduler states to become stopped and child leases to be released, then requires normal exit code 0 and all lifecycle worker outcomes returned. Final state checks require the parent lease owner, supervisor lease owner, and scheduler lease owner ID to be null, and verify release/acquisition event identities. Cleanup terminates and reaps any remaining subprocesses and closes pipes.
- **Entry-point claim boundary:** this exercises the production `main([...])` dispatch through the fixed fixture bootstrap with injected dependencies. The child is launched as `python -m tests.fixtures.autonomy_cli_recovery_host`; it is **not** a literal `python -m autonomous_ai autonomy-run` entrypoint test. The implementation handoff states this limitation, and this review preserves it.

## Gate conclusion and limits

Accept this evidence for the bounded synthetic, two-process `autonomy-run` CLI assembly and SQLite parent-lease recovery scenario represented by the reviewed test. The complete 143/143 suite confirms the test passed as part of that run; it does not replace a new focused timing run. This does not establish real desktop or model behavior, general process or power-loss recovery, production entrypoint recovery, deployment readiness, or completion of M13d. No test, P8 evaluator, or soak was rerun for this review.

## Recommended next step

Keep the result scoped to this injected synthetic recovery scenario. Any claim about the literal production module entrypoint or real collaborators requires a separately reviewed acceptance case.
