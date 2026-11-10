# Handoff: M13d literal CLI recovery integration review

- Date: 2026-10-29
- Owner/module: 08 — Safety, testing and integration
- Status: final independent rerun passed; Track A accepted as bounded synthetic evidence

## Goal and scope

Independently review Track A's literal `autonomy-run` synthetic acceptance interface, implementation, and test, then run the authorized focused test, full unittest suite, P8 evaluator, and whitespace check. Existing worktree changes were preserved. No implementation, test, status, project-plan, or M13 acceptance file was modified. No Track B work was started.

## Modified files

- Created only `docs/handoffs/m13d-literal-cli-recovery-integration-review.md` for this review.
- The explicitly requested P8 report was created at `work/m13d-literal-cli-p8-latest.json`; that target was absent before the run.

## Interface and safety review

The test's `_start_host` launches both children with the literal command shape `[sys.executable, "-m", "autonomous_ai", "autonomy-run", "--synthetic-acceptance-id", acceptance_id, "--synthetic-acceptance-phase", phase]`; it does not use the former fixture bootstrap or direct `main()` dispatch. The selector pair is restricted by argparse to the `autonomy-run` command and `first|second` phases. A missing pair member is rejected. The UUID is parsed and normalized before a fixed in-package helper is imported. There is no CLI argument for a database path, module, class, or factory.

The selector branch precedes `Settings.from_env()` and production collaborator construction. It supplies a hard-coded `Settings`, fixed in-package synthetic source/interpreter/probe/runner, and a disabled launcher. The synthetic scheduler runner permits only the fixed one-cycle, zero-tool sentinel; it rejects an unexpected dispatch and preflight rejects other runnable goals. Phase `second` validates durable first-phase state, naturally expired parent lease, live child leases, pending observation, completed sentinel, and healthy probe before entering the lifecycle. No-selector production behavior retains `Settings.from_env()` and the model URL/name gate. The added tests exercise selector pairing/command restriction, environment-only nonactivation, an `AUTONOMOUS_AI_DB` redirect attempt, missing first-phase state, non-sentinel goal rejection, and successful two-process recovery.

The literal subprocess acceptance passed its exercised scenario: first-process forced termination after pending state, actual parent-lease expiry under a monotonic deadline, child leases still live at recovery, new parent-linked child run IDs, pending-event abandonment and fresh observation identity, one total sentinel dispatch, zero launcher/cloud/model/network/tool/desktop counters, durable stop, returned workers, released leases, independent SQLite reopen, ordered events, and absence of raw synthetic observation text in durable state/events.

### Initial review findings and disposition

The initial review identified that `tempfile.gettempdir()` follows Python/OS `TEMP`, `TMP`, or `TMPDIR` semantics and that UUID comparison allowed uppercase strings. 02 tightened both UUID validators to require exact lowercase canonical text and added a CLI-level uppercase rejection case. The controller accepted the effective tempfile base as a disclosed test-infrastructure boundary: `AUTONOMOUS_AI_*` values cannot enable or redirect the synthetic mode, while OS tempfile variables may determine its effective base. The final review below independently verifies these changes and their stated limits.

The project plan's proposed/unapproved status still conflicts with the implementation handoff's approval record. This review does not modify the plan; a separately authorized documentation sync should reconcile the status before citing it as current.

## Verification performed

Interpreter: `C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe` (Python 3.12.14, Windows).

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_cli_literal_recovery -v` — **passed**, exit code 0; **4/4 tests**, 61.158 seconds unittest time / 61.336 seconds wall time.
2. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest discover -s tests -v` — **passed**, exit code 0; **147/147 tests**, 135.330 seconds unittest time / 135.578 seconds wall time. Output included both the literal module-entrypoint recovery test and the earlier CLI process-recovery test.
3. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m autonomous_ai evaluate --report work/m13d-literal-cli-p8-latest.json` — **passed**, exit code 0; 0.616 seconds. P8 passed **8/8**; task success 1.0; P95 latency 0.0592434 seconds; recall 1.0; precision 0.5; source accuracy 1.0; recovery accuracy 1.0; duplicate actions 0; all seven gates true. `model_cost_usd` is `null` (unmeasured).
4. `git diff --check` — exit code 0 for tracked changes; no whitespace errors. Git emitted line-ending conversion notices for pre-existing modified tracked files. Because the new handoff is untracked, it is not included by `git diff --check`; I separately checked the handoff text and found no trailing whitespace, with a final newline present.

## Gate conclusion and limits

**Accept the observed test run as bounded synthetic literal-entrypoint recovery evidence on this Windows/Python/SQLite host, with the temporary-directory environment influence recorded as an unresolved interface-boundary caveat.** The run exercised generated lowercase UUIDs and the host's existing temp configuration. Do not claim the broader property that `TEMP`/`TMP`/`TMPDIR` cannot influence the path until the boundary is explicitly resolved and reviewed. The uppercase UUID form is also accepted by code although not exercised by this run.

This evidence does not validate real desktop/UIA, model inference, network/cloud, tools, launcher/script effects or recovery of their side effects. It does not validate Windows logon startup, scheduled tasks, deployment, power-loss or database-corruption recovery, broad Windows compatibility, or production readiness. P8 is deterministic and does not measure model cost. **M13d remains open**; Track B was not started.

## Cross-module impact and decisions

Track A adds a public CLI selector documented in `INTERFACES.md`; this review introduces no interface changes. The temp-directory and UUID canonicalization observations should be sent to 02/controller for disposition. No additional implementation was authorized or performed.

## Recommended next step

Retain Track A as bounded synthetic literal-entrypoint evidence under the documented effective-temp-base contract. Reconcile the project-plan status in a separately authorized documentation task. Keep real-effect, deployment, and logon-startup claims separate; do not infer Track B completion.

## Controller disposition and final rerun

02's follow-up makes the selector reject non-lowercase UUID strings in both `__main__.py` and `synthetic_acceptance.py`, and adds an uppercase UUID CLI negative case. This resolves the canonical UUID finding; the focused selector test below exercises the new case. The controller explicitly accepts the Python/OS `tempfile.gettempdir()` behavior: `AUTONOMOUS_AI_*` cannot enable or redirect the mode, while `TEMP`/`TMP`/`TMPDIR` may influence Python's effective temporary base as a disclosed test-infrastructure boundary. This resolves the earlier environment-path finding under that stated contract; it does not establish a production data-path guarantee. The interface record and 02 implementation handoff now state this boundary.

Final verification using bundled Python 3.12.14 on Windows:

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_cli_literal_recovery.AutonomyCliLiteralRecoveryTests.test_selector_validation_and_environment_cannot_enable_or_redirect_mode -v` — **passed**, exit code 0; **1/1 test**, 0.100 seconds unittest time / 0.275 seconds wall time.
2. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest discover -s tests -v` — **passed**, exit code 0; **147/147 tests**, 135.947 seconds unittest time / 136.193 seconds wall time. The suite included the full literal two-process recovery test and the earlier CLI process-recovery test. No separate long literal module run was repeated.
3. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m autonomous_ai evaluate --report work/m13d-literal-cli-p8-final-rerun.json` — **passed**, exit code 0; 0.706 seconds. P8 passed **8/8**, all seven gates true; task success 1.0; P95 latency 0.0650085 seconds; recall 1.0; precision 0.5; source accuracy 1.0; recovery accuracy 1.0; duplicate actions 0. `model_cost_usd` is `null` (unmeasured).
4. `git diff --check` — passed for tracked changes, with only pre-existing LF-to-CRLF notices. The handoff remains untracked and was separately checked for trailing whitespace and a final newline.

**Final disposition:** accept Track A as bounded synthetic literal-entrypoint recovery evidence for the tested Windows/Python/SQLite host and the explicitly stated effective-temp-base contract. The selector, lease takeover, recovery, deduplication, no-I/O fixture behavior, and stop/release claims remain limited to this synthetic acceptance. This does not validate real desktop/model/network/tool/launcher side-effect recovery, Windows logon startup or deployment, and does not close M13d. Track B was not started.
