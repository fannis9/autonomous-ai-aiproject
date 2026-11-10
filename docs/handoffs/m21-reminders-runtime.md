# M21 reminder lifecycle handoff — 2026-11-03

## Goal and scope

Add the approved independent optional reminder worker to the existing lifecycle and production CLI assembly, preserving M20 notes/approval and injected recovery capabilities. All tests use disposable databases. No production database, running service, pending approval or desktop-assistant file was touched. No actual user reminder was created.

## Modified files

- autonomous_ai/autonomy.py: optional reminder_worker constructor parameter, independently supervised thread and workers.reminders metadata through existing lifecycle startup/control/fault/result/join paths.
- autonomous_ai/__main__.py: production reminder closure opens its own SQLite connection, binds current parent run, polls once per second; production component reminder_inbox_worker. Injected test dependencies omit the worker/component.
- tests/test_autonomy.py: optional-worker stop, absence, fault/peer-stop/redaction and actual reminder pause/resume/due delivery checks.
- tests/test_autonomy_cli_injection.py: existing injected service fixture asserts no reminders worker/status is present.
- tests/test_cli_reminders.py: production assembly uses distinct connection/current parent/poll interval and advertises correct component without model calls or creating a reminder.
- docs/project/INTERFACES.md and this handoff.

## Interfaces and cross-module impact

PersistentAutonomyService now accepts keyword reminder_worker=None, preserving existing callers. A supplied callback receives threading.Event and returns a bounded dict through existing worker handling. Worker snapshot name is reminders, native thread name autonomous-ai-reminders. Production ReminderWorker API coordinated with backend: ReminderWorker(store, parent_run_id, poll_interval=1.0).run(stop_event). Production closure lazily imports backend and owns its connection lifetime. No goal, scheduler, note action, model schema, approval binding, control endpoint or service configuration semantics changed.

Backend remains responsible for exact reminder CRUD/receipts, parent CAS/lease/control gate, independent firing and bounded reminders:worker status. Dashboard reads that bounded state and durable inbox; neither polling nor this assembly creates/fires directly. Absence in injected fixtures is absence, never an advertised running reminder component.

## Actual verification

    python -m unittest tests.test_autonomy tests.test_autonomy_cli_injection tests.test_cli_reminders -q

Result: 21 tests passed in 2.120 seconds on Windows. Actual ReminderWorker integration starts parent paused with an overdue disposable reminder: scheduled remains unchanged, then parent resumes, firing occurs exactly once with no model/browser worker, and all workers stop cooperatively. The test checks title exclusion from events/worker status. Lifecycle fault test records only RuntimeError type, stops peers and releases lease. Existing lifecycle control/injected fixture coverage remains passing. Assembly test proves different SQLiteStore instances and one-second parent-bound worker configuration; it does not run a production service.

    python -m compileall -q autonomous_ai/autonomy.py autonomous_ai/__main__.py tests/test_autonomy.py tests/test_autonomy_cli_injection.py tests/test_cli_reminders.py

Result: exit 0.

    git diff --check -- autonomous_ai/autonomy.py autonomous_ai/__main__.py tests/test_autonomy.py tests/test_autonomy_cli_injection.py tests/test_cli_reminders.py docs/project/INTERFACES.md docs/handoffs/m21-reminders-runtime.md

Result: exit 0. Reviewed the added constructor/thread, production closure/component, targeted tests and interface sections. All changes stayed within this task's owned paths; existing dirty files remained intact. No full suite was run. The lifecycle already atomically publishes running/paused before launching threads; the historical event name run_starting does not indicate a current startup-status race.

## Integration test synchronization correction

Controller's combined check exposed a fixture timeout. Reproduced with the requested predecessor order (notes, note integration, reminders, runtime, action approval, then the actual reminder lifecycle test) and initially in isolation. Diagnostic evidence: parent remained paused, reminder remained scheduled, reminders:worker had not published, yet the worker returned stopped normally when the controller stopped; no worker fault. Low-overhead instrumentation over ten isolated passing repetitions counted 40 expected parent-snapshot CAS conflicts and 50 successful reminder status writes. Worker status publication deliberately drops a CAS race and retries on a later tick; the fixture incorrectly treated this optional telemetry row as worker liveness under 20 ms parent heartbeats.

The lifecycle test now signals an Event only after the actual repository fire_due method returns paused, then checks durable reminder scheduled and parent paused before explicit resume. It subsequently requires actual durable fired state and exactly one firing event. Test cadence is heartbeat 100 ms/lease 5 seconds, leaving lease-expiry behavior to the dedicated lease tests; timeout includes safe run/worker/status diagnostics. No production gate, lifecycle/backend logic or arbitrary delay was changed.

    python -m unittest tests.test_notes tests.test_notes_integration tests.test_reminders tests.test_runtime tests.test_action_approval tests.test_autonomy.AutonomyTests.test_real_reminder_worker_gates_pause_then_fires_without_model_and_stops -q

Result after correction: 69 tests passed in 5.737 seconds. Final lifecycle/CLI command above: 21 tests passed in 2.120 seconds. No production service/database touched. Controller can resume bounded integration; this does not assert the whole combined project suite was rerun.

## Timer failure propagation followup

Controller later reproduced a concurrent first-open migration failure in a timed control writer. Backend owns the separately approved store migration fix; this fixture does not preinitialize normal databases to hide that race. Previously threading.Timer printed its exception outside the test thread, leaving the service waiting indefinitely for a stop request that never arrived.

_request_later now records callback exceptions and signals the test lifecycle's external-stop Event. All lifecycle runs in this test module receive that Event. Timer cleanup cancels and joins callback threads, then re-raises the original exception on the main test thread; teardown also handles leftovers. A fault-injection test opens its lifecycle store before patching only the control-store constructor, proves external-stop exit/peer joins/lease release and identity-preserving propagation of the injected error. Its independent watchdog bounds the regression test itself and must remain unused for success.

    python -m unittest tests.test_autonomy -q

Result: 18 tests passed in 1.475 seconds after the helper correction. This focused command covers the new failure channel, actual reminder lifecycle gate, pause/resume, faults and existing checked controls. Normal concurrent first-open tests remain intact. No store/lifecycle production code, running services or production data changed by this followup. No combined suite claim is made here; controller integrates the separate store fix before rerunning its affected group.

## Known issues and remaining work

No implementation blocker found in this scope. Existing guardian-style lifecycle policy is retained. Backend and Dashboard acceptance are separate owners. Controller still needs to restart only when the active M20 process-bound proposal is finished, then perform one short real reminder and record final Stage 1 acceptance. This task alone does not establish OS notifications or later product-stage completion. No additional architecture decision needs approval beyond M21_REMINDERS_APPROVAL.md.

## Recommended next step

Controller reviews the lifecycle diff alongside reminder backend/Dashboard, completes pending M20 consent first, then integrates/restarts and verifies one explicit short reminder without browser/model dependence and durable acknowledgement/reload behavior.
