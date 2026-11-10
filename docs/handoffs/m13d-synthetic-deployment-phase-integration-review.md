# Handoff: M13d synthetic deployment phase integration review

- Date: 2026-10-29
- Owner/module: 08 — Safety, testing and integration
- Status: B1a synthetic deployment phase accepted; B1b controller example rejected

## Goal and scope

Independently review B1a's `deployment` phase, its focused lifecycle test and implementation handoff; run the authorized focused and module tests; check whitespace. Existing worktree changes were preserved. No implementation, test, plan, or status file was modified. No Scheduled Task was registered or started. No full suite or P8 run was requested or performed.

## Modified files

- Created only `docs/handoffs/m13d-synthetic-deployment-phase-integration-review.md` for this review.

## B1a interface and safety review

The existing paired `--synthetic-acceptance-id <lowercase canonical UUID>` and `--synthetic-acceptance-phase` selector now admits `first`, `second`, and `deployment`, only on `autonomy-run`. The deployment branch derives its root from `acceptance_root(UUID)`, rejects an existing UUID directory before touching it, then uses exclusive directory creation and initializes a fresh SQLite database. A same-UUID second deployment invocation fails without changing the active host's durable run/lease state; the separate pre-existing-directory test confirms the marker remains unchanged. First/second flow remains distinct and the full module test continues to cover those recovery phases.

Deployment uses the existing fixed in-package synthetic collaborators and hard-coded settings; production environment settings do not select its collaborators or database. Its runner permits only the fixed one-cycle, zero-tool sentinel and checks for unexpected runnable goals. The deployment test verifies one interpretation and runner call, one scheduler dispatch, zero tool calls, and that the host remains alive after the sentinel completes. It then sends durable stop through a separate `SQLiteStore` connection. The host exits normally, workers return, parent/supervisor/scheduler states stop, applicable leases are released, and an independent reopen verifies ordered events, final state, and no persisted raw synthetic observation text. The counters for launcher, cloud, model, network, tool, and desktop effects remain zero.

This is B1a synthetic lifecycle evidence only. No Scheduled Task was created or exercised, and it proves neither task registration/configuration nor manual task launch under a configured identity. It does not establish Windows logon behavior or production deployment.

## B1b controller recommendation: do not adopt

The B1a handoff suggests setting `AUTONOMOUS_AI_DB` to the UUID-scoped database and invoking ordinary `autonomy-status`/`autonomy-stop`. **That recommendation is not acceptable for B1b and must not be used.** The B1 plan explicitly says not to redirect control through `AUTONOMOUS_AI_DB`; it requires the controller to identify and open the synthetic database through the approved UUID/temp-base fixture contract. Environment routing also re-enters the normal production CLI configuration path, which is exactly the indirection the synthetic boundary avoids.

Before B1b, 02 should provide a fixed, reviewed controller helper that accepts only a strict lowercase canonical acceptance UUID, derives the database directly through `acceptance_root(UUID)` under the already accepted effective-temp-base contract, opens `SQLiteStore` on that derived database, and calls the existing `autonomy_status(store)` or `request_autonomy_control(store, "stop", ...)` APIs. It must accept no database path, environment-selected route, module, or command fragment. 08 should review the helper and verify it targets only the matching UUID-scoped database before any task registration or start is authorized.

## Verification performed

Interpreter: bundled Python 3.12.14 on Windows.

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_cli_literal_recovery.AutonomyCliLiteralRecoveryTests.test_deployment_phase_waits_for_durable_stop_and_rejects_uuid_reuse -v` — **passed**, exit code 0; **1/1 test**, 0.954 seconds unittest time / 1.126 seconds wall time.
2. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_autonomy_cli_literal_recovery -v` — **passed**, exit code 0; **6/6 tests**, 62.326 seconds unittest time / 62.500 seconds wall time. This includes the existing literal first/second recovery path.
3. `git diff --check` — passed for tracked changes; Git emitted line-ending conversion notices for pre-existing modified tracked files. The new handoff was separately checked for trailing whitespace and final newline.

## Known issues and limits

- The B1a implementation handoff's B1b `AUTONOMOUS_AI_DB` example conflicts with the B1 plan and must be replaced by the UUID-only controller helper described above.
- The effective temporary base retains the already accepted Python/OS `TEMP`, `TMP`, or `TMPDIR` behavior. B1b's controller and task must resolve the same accepted base and UUID.
- No Scheduled Task, task identity, `RunLevel=Limited`, action, `IgnoreNew` behavior, registration rollback, or post-removal behavior was exercised here.
- This acceptance does not validate real desktop/model/network/tool/launcher effects, actual logon triggering, deployment reliability, production readiness, or M13d completion.

## Cross-module impact and decisions

B1a extends the existing synthetic CLI phase selector; this review adds no implementation interface. The B1b controller-helper contract needs 02 implementation and 08 review before B1b registration/start work. The existing handoff's environment-routed control suggestion should be corrected in a separately authorized update. This task does not authorize Scheduled Task operations.

## Recommended next step

Have 02 replace the B1b environment-variable instructions with the reviewed UUID-only controller helper, then have 08 inspect that helper and its focused safety tests. Only after that separate review should a B1b task authorize the current-user least-privilege Scheduled Task validation. Keep actual logon-trigger validation in B2 behind its separate approval gate.
