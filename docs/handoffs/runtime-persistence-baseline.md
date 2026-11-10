# Handoff: Runtime and persistence baseline verification

- Date: 2026-10-29
- Owner/module: 02 — Runtime and persistence
- Status: delivered (all four targeted test modules passed)

## Goal and scope

Assess the current working-tree implementation against the first-phase baseline gate: after process restart, persistent state can be recovered and events remain traceable. Review covered event append/idempotency, transactional versioned state, runtime checkpoints, schema migration, online backup/restore, goal and unified lifecycle leases, stop/pause controls, and restart boundaries. No implementation or public contract changes were made.

## Files inspected

`AGENTS.md`; `docs/project/PROJECT_CHARTER.md`; `docs/project/INTERFACES.md`; `docs/project/MODULES.md`; `docs/project/STATUS.md`; `docs/handoffs/README.md`; `autonomous_ai/store.py`; `autonomous_ai/runtime.py`; `autonomous_ai/autonomy.py`; `autonomous_ai/config.py`; `autonomous_ai/__main__.py`; `tests/test_store.py`; `tests/test_runtime.py`; `tests/test_autonomy.py`; `tests/test_config.py`.

The working tree already contained extensive staged/unstaged and untracked work before this task. It was preserved; `git status` was inspected at task start. Store currently declares `SCHEMA_VERSION = 3`; the schema-v2 project summary inherited from earlier context is stale for this checkout.

## Modified files

Only `docs/handoffs/runtime-persistence-baseline.md` was created for this task. No pre-existing file was edited.

## Interface changes

None. No public interfaces, shared contracts, or persistence semantics were changed.

## Evidence and verification performed

Code inspection found:

- `SQLiteStore.append_event` assigns ordered sequence numbers, handles identical `event_id` retries idempotently and rejects conflicting reuse. `update_state` uses `BEGIN IMMEDIATE` and commits event plus state snapshot together, checks expected versions, and makes retry with the same event ID idempotent. Event cursor APIs expose durable sequence numbers.
- Schema migration is versioned through `PRAGMA user_version`, supports legacy unversioned event/state tables and upgrades schema v2 to v3. The v3 skill tables are created in the latest migration. Tests contain fixtures for legacy adoption and v2-to-v3 record preservation.
- `backup_to` uses SQLite's online backup API. A test reopens the backup and checks state and event history.
- Runtime checkpoints are stored as versioned state with a causal event and deterministic event ID. Action checkpoints record hashes/IDs/status, not raw observation text or action arguments. A prepared/uncertain action is recovered via a tool's `recover_action`; unknown outcomes enter manual confirmation and are not replayed. Runtime leases use optimistic state versions, renew during longer runs and release in `finally`.
- `PersistentAutonomyService` persists a unified owner/run lease and heartbeat, rejects an unexpired competing lease, permits acquisition after expiry, persists control/run state and propagates pause/stop to child workers. The CLI `autonomy-run` wires supervisor, scheduler and optional model guardian as workers. This is a foreground process entry point, not an installed Windows logon service.
- `config.py` validates monitor/restart policy and requires an explicit script for opt-in model autorestart. Configuration tests do not execute that script.

Exact test commands and actual results:

1. `& 'C:\Users\Cypress\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe' -m unittest tests.test_store tests.test_runtime tests.test_autonomy tests.test_config -v` — **passed**, exit code 0; Python 3.12.14; `Ran 39 tests in 2.097s`, `OK`.
2. `git diff --check` — completed; exit code 0. Git emitted line-ending conversion warnings for pre-existing tracked files. The new untracked handoff was separately checked; it had one trailing blank-line issue on the first check, which was removed, after which the whitespace check reported no errors (the no-index command returns 1 for a clean diff because the compared files differ).

By module: `tests.test_store` 11 tests passed; `tests.test_runtime` 18 passed; `tests.test_autonomy` 6 passed; `tests.test_config` 4 passed. Total: 39 passed, 0 failed, 0 errors.

What the executed tests establish: deterministic fixtures for SQLite append order/cursors, idempotency/conflict behavior, atomic version checks, database close/reopen recovery, online backup recovery, migration fixtures, runtime action recovery/no replay, per-goal lease exclusion, and lifecycle worker control/lease behavior. Config tests cover parsing/defaults and CLI configuration error handling. They do not establish real abrupt OS process termination at arbitrary instruction boundaries, SQLite behavior under production contention or corruption, Windows startup-at-logon registration, power-loss recovery, service supervision by the OS, or hour-scale resource/stability bounds. Lifecycle “crash lease” coverage seeds an already-expired lease and then invokes another lifecycle in the same test process; it is evidence for the durable lease logic, not a real process-crash integration test.

Final path review: the only task-created path is `docs/handoffs/runtime-persistence-baseline.md`. All other modified and untracked paths were present in the initial `git status` output and were preserved.

## Gate conclusion

**Passed for the first-phase gate within the deterministic test scope.** The targeted suite passed, including database close/reopen state and event recovery, durable event cursors, backup restore, migration fixtures, and runtime recovery without duplicate action execution. This meets the first-phase gate (“persistent state recovers after process restart and event records remain traceable”) within the deterministic unit-test scope. Windows resident startup and M13d long-duration stability are outside this task's completion criteria and remain open per project status.

## Known issues and limitations

- The tests ran with the provided bundled Python 3.12.14 interpreter; no dependencies were installed.
- Automated recovery fixtures model database reopen and seeded lease/action states; they do not kill and relaunch an OS process.
- Lease expiry/reacquisition is covered, while scheduling behavior under actual wall-clock expiry, multi-process contention and abrupt host termination is not proven here.
- This review does not evaluate Windows service/logon integration, long-duration stability, production SQLite backup restoration procedures, or M13d acceptance.

## Cross-module impact

No changes. Persistence and runtime boundaries connect to goals, scheduler, supervisor, models, memory and skills. Existing shared interfaces were read as context; no conflict was established by inspection, and the targeted module tests passed.

## Decisions requiring approval

None proposed. This evidence does not establish recovery across an actual abruptly terminated and relaunched OS process; a separate crash/relaunch acceptance task may be assigned if the controller requires that stronger evidence. No interface change is indicated.

## Recommended next step

If stronger evidence is required, run a separate controlled subprocess crash/reopen acceptance task. Keep Windows logon startup and M13d soak as separate operational-acceptance tasks.
